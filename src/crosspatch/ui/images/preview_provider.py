"""Asynchronous QML image provider for mod preview images (docs/DESIGN.md section 9)."""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
import stat
import threading
import time
from collections import deque
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Final, Literal
from urllib.parse import parse_qs

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QEventLoop,
    QObject,
    QSize,
    QThreadPool,
)
from PySide6.QtGui import QImage
from PySide6.QtQuick import (
    QQuickAsyncImageProvider,
    QQuickImageResponse,
    QQuickTextureFactory,
)

from crosspatch.core.previews import (
    MAX_PREVIEW_BYTES,
    PreviewSource,
    is_allowed_image_url,
    preview_entry_from_gb,
)
from crosspatch.errors import GameBananaError, ImageDecodeError
from crosspatch.gamebanana.api import GameBananaApi
from crosspatch.gamebanana.cache import DiskCache
from crosspatch.gamebanana.client import GameBananaClient
from crosspatch.ui.images.decode import decode_scaled
from crosspatch.ui.workers import Worker, keep_alive

_LOG = logging.getLogger(__name__)

IMAGE_TTL: Final = 7 * 24 * 60 * 60
MAX_IMAGE_WORKERS: Final = 4
# Seconds a destroyed response's Python wrapper is kept so ~QObject can finish safely.
# A heuristic: the C++ destructor normally ends within microseconds after "destroyed".
RELEASE_DELAY_S: Final = 1.0
DEFAULT_SIZE: Final = QSize(530, 298)
_REF_RE = re.compile(r"(Mod|Sound|Wip):([1-9][0-9]{0,11})")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")
_KINDS: Final = ("local", "remote", "gb")


class PreviewCancelled(Exception):  # noqa: N818 - internal control flow marker
    """
    Class: PreviewCancelled
    Description: Raised inside a worker when the response was cancelled.

    Attributes:
        None
    """


def preview_url(source: PreviewSource, mode: Literal["cover", "contain"] = "cover") -> str:
    """
    Function: preview_url
    Description: Builds the QML image source URL for a preview source.

    Args:
        source (PreviewSource): The preview source.
        mode (Literal["cover", "contain"]): Scaling mode. Defaults to "cover".

    Returns:
        str: "image://preview/<kind>/<urlsafe-base64(location)>", or "" for kind "none".
    """
    if source.kind not in _KINDS or not source.location:
        return ""
    token = base64.urlsafe_b64encode(source.location.encode("utf-8")).decode("ascii").rstrip("=")
    suffix = "?mode=contain" if mode == "contain" else ""
    return f"image://preview/{source.kind}/{token}{suffix}"


def parse_preview_id(image_id: str) -> tuple[PreviewSource, Literal["cover", "contain"]]:
    """
    Function: parse_preview_id
    Description: Parses the id part of an image://preview URL.

    Args:
        image_id (str): "<kind>/<base64>[?mode=contain]".

    Returns:
        tuple[PreviewSource, Literal["cover", "contain"]]: Source (empty seed) and mode.

    Raises:
        ImageDecodeError: If the id is malformed.
    """
    path, _, query = image_id.partition("?")
    kind, _, token = path.partition("/")
    if kind not in _KINDS or _TOKEN_RE.fullmatch(token) is None:
        raise ImageDecodeError("Malformed preview id")
    try:
        padded = token + "=" * (-len(token) % 4)
        location = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeError) as exc:
        raise ImageDecodeError("Malformed preview id") from exc
    mode: Literal["cover", "contain"] = (
        "contain" if parse_qs(query).get("mode") == ["contain"] else "cover"
    )
    return PreviewSource(kind, location, ""), mode  # type: ignore[arg-type]


class PreviewResponse(QQuickImageResponse):
    """
    Class: PreviewResponse
    Description: Response of one image request. The work runs in the provider pool;
        the result is handed over in the thread this object lives in.

    Attributes:
        None
    """

    def __init__(self) -> None:
        """
        Function: PreviewResponse.__init__
        Description: Creates an empty response.

        Args:
            None

        Returns:
            None
        """
        super().__init__()
        self._image = QImage()
        self._error = ""
        self._cancelled = False
        self._done = False
        self._worker: Worker | None = None

    def start(self, worker: Worker, pool: QThreadPool) -> None:
        """
        Function: PreviewResponse.start
        Description: Connects the worker signals and queues it in the pool.

        Args:
            worker (Worker): Worker that produces a QImage.
            pool (QThreadPool): Pool to run it in.

        Returns:
            None
        """
        self._worker = worker
        worker.signals.result.connect(self._on_result)
        worker.signals.error.connect(self._on_error)
        # The worker (and its signal object) must outlive run(): a slot of this response may
        # drop self._worker in another thread while the pool thread is still emitting.
        keep_alive(worker)
        pool.start(worker)

    def _on_result(self, image: object) -> None:
        """
        Function: PreviewResponse._on_result
        Description: Stores the image and announces completion unless cancelled.

        Args:
            image (object): The decoded QImage.

        Returns:
            None
        """
        if isinstance(image, QImage) and not self._cancelled:
            self._image = image
        self._finish()

    def _on_error(self, exc: object) -> None:
        """
        Function: PreviewResponse._on_error
        Description: Stores a short error text and announces completion.

        Args:
            exc (object): The exception raised in the worker.

        Returns:
            None
        """
        if not self._cancelled:
            self._error = type(exc).__name__
        _LOG.debug("Preview request failed: %s", exc)
        self._finish()

    def _finish(self) -> None:
        """
        Function: PreviewResponse._finish
        Description: Emits finished exactly once when the worker ends, also after cancel()
            (Qt requires it so the engine can release the response).

        Args:
            None

        Returns:
            None
        """
        self._worker = None
        if self._done:
            return
        self._done = True
        if self._cancelled:
            self._image = QImage()
            self._error = "Cancelled"
        self.finished.emit()

    def textureFactory(self) -> QQuickTextureFactory:  # noqa: N802 - Qt API
        """
        Function: PreviewResponse.textureFactory
        Description: Provides the decoded image to the scene graph.

        Args:
            None

        Returns:
            QQuickTextureFactory: Factory wrapping the image (null image on error).
        """
        return QQuickTextureFactory.textureFactoryForImage(self._image)

    def errorString(self) -> str:  # noqa: N802 - Qt API
        """
        Function: PreviewResponse.errorString
        Description: Returns the error text; QML then keeps the placeholder.

        Args:
            None

        Returns:
            str: Error class name or "" on success.
        """
        return self._error

    def cancel(self) -> None:
        """
        Function: PreviewResponse.cancel
        Description: Discards the result and asks the worker to stop.

        Args:
            None

        Returns:
            None
        """
        self._cancelled = True
        if self._worker is not None:
            self._worker.cancel()


class PreviewProvider(QQuickAsyncImageProvider):
    """
    Class: PreviewProvider
    Description: Serves image://preview/... requests. Remote images come only from
        images.gamebanana.com through GameBananaClient.get_bytes (disk cache, stale
        entries when offline), local images only from inside the mods folder.
        Decoding always happens in an own pool of four threads.

    Attributes:
        pool (QThreadPool): Pool for image workers (max 4 threads).
    """

    def __init__(
        self,
        client: GameBananaClient,
        mods_root: Callable[[], Path],
        *,
        cache: DiskCache | None = None,
        api: GameBananaApi | None = None,
        pool: QThreadPool | None = None,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: PreviewProvider.__init__
        Description: Creates the provider.

        Args:
            client (GameBananaClient): Client used for image downloads.
            mods_root (Callable[[], Path]): Returns the current mods folder.
            cache (DiskCache | None): Disk cache of the client; used for stale
                fallback and for remembering looked-up image URLs.
            api (GameBananaApi | None): API for the "gb" backfill; None disables it.
            pool (QThreadPool | None): Pool to use; an own pool with 4 threads if None.
            parent (QObject | None): Qt parent.

        Returns:
            None
        """
        super().__init__()
        del parent
        self._client = client
        self._mods_root = mods_root
        self._cache = cache
        self._live: dict[int, PreviewResponse] = {}
        self._dead: deque[tuple[int, float]] = deque()
        self._api = api
        if pool is None:
            pool = QThreadPool()
            pool.setMaxThreadCount(MAX_IMAGE_WORKERS)
        self.pool = pool

    def requestImageResponse(  # noqa: N802 - Qt API
        self,
        id: str,
        requestedSize: QSize,  # noqa: A002, N803 - Qt API names
    ) -> QQuickImageResponse:
        """
        Function: PreviewProvider.requestImageResponse
        Description: Starts loading and decoding one preview image.

        Args:
            id (str): "<kind>/<urlsafe-base64(location)>[?mode=contain]".
            requestedSize (QSize): sourceSize from QML; a default 16:9 size if invalid.

        Returns:
            QQuickImageResponse: Response that finishes when the image is ready.
        """
        size = (
            requestedSize
            if requestedSize.isValid() and not requestedSize.isEmpty()
            else DEFAULT_SIZE
        )
        response = PreviewResponse()
        # Qt keeps only the C++ object; without a Python reference the wrapper could be
        # collected while the loader thread still calls its virtual methods (crash).
        # The reference is dropped when the C++ object is destroyed.
        self._prune()
        key = hash(response)
        self._live[key] = response
        response.destroyed.connect(partial(self._release, key))
        worker = Worker(self._load, id, size)
        response.start(worker, self.pool)
        return response

    def drain(self, timeout_ms: int = 2000) -> bool:
        """
        Function: PreviewProvider.drain
        Description: Lets the event loop run until all image requests are finished or released
            by Qt (cancelled requests finish quickly). Call it before the QML engine is
            deleted: Qt's global pixmap cache must not keep entries of requests that die
            with the engine.

        Args:
            timeout_ms (int): Longest wait in milliseconds.

        Returns:
            bool: True if no request is left.
        """
        deadline = time.monotonic() + timeout_ms / 1000
        while (self._pending() or self.pool.activeThreadCount()) and time.monotonic() < deadline:
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            self._prune()
        return not self._pending()

    def _pending(self) -> bool:
        """
        Function: PreviewProvider._pending
        Description: Tells whether responses exist whose C++ object is still alive.

        Args:
            None

        Returns:
            bool: True if at least one response has not been destroyed yet.
        """
        return len(self._live) > len(self._dead)

    def _release(self, key: int, *_args: object) -> None:
        """
        Function: PreviewProvider._release
        Description: Called when the C++ object of a response is being destroyed (possibly in
            the Qt loader thread, from inside ~QObject). The Python wrapper must not be freed
            here: its C++ destructor is still running. The key is only queued and the wrapper
            is dropped later by _prune.

        Args:
            key (int): Key under which the response was stored.

        Returns:
            None
        """
        self._dead.append((key, time.monotonic()))

    def _prune(self, min_age: float = RELEASE_DELAY_S) -> None:
        """
        Function: PreviewProvider._prune
        Description: Drops the Python references of responses that were destroyed at least
            min_age seconds ago (the C++ destructor has finished by then).

        Args:
            min_age (float): Minimum age in seconds.

        Returns:
            None
        """
        now = time.monotonic()
        while self._dead and now - self._dead[0][1] >= min_age:
            key, _ = self._dead.popleft()
            self._live.pop(key, None)

    def _load(self, image_id: str, size: QSize, cancel: threading.Event) -> QImage:
        """
        Function: PreviewProvider._load
        Description: Worker body: resolves the source, fetches the bytes and decodes
            them. Runs in a pool thread.

        Args:
            image_id (str): The id part of the image URL.
            size (QSize): Target size in pixels.
            cancel (threading.Event): Set when the request was cancelled.

        Returns:
            QImage: The scaled image.

        Raises:
            PreviewCancelled: If cancelled before or during the work.
            ImageDecodeError: If the id, path or data is invalid.
            GameBananaError: If a remote image cannot be loaded and no cache entry exists.
        """
        source, mode = parse_preview_id(image_id)
        if cancel.is_set():
            raise PreviewCancelled
        if source.kind == "local":
            data = self._read_local(source.location)
        else:
            url = source.location
            if source.kind == "gb":
                url = self._lookup_url(source.location)
            data = self._fetch_remote(url, cancel)
        if cancel.is_set():
            raise PreviewCancelled
        image = decode_scaled(data, size, mode=mode)
        if cancel.is_set():
            raise PreviewCancelled
        return image

    def _read_local(self, location: str) -> bytes:
        """
        Function: PreviewProvider._read_local
        Description: Reads a local preview file after checking that it lies inside
            the mods folder. The file is opened without blocking (so a FIFO cannot
            hang the worker) and type and size are checked on the open handle,
            which avoids a check-then-open race.

        Args:
            location (str): Absolute file path.

        Returns:
            bytes: File content.

        Raises:
            ImageDecodeError: If the path is outside the mods folder, not a
                regular file, too large or unreadable.
        """
        try:
            root = self._mods_root().resolve()
            path = Path(location).resolve()
            if not path.is_relative_to(root):
                raise ImageDecodeError("Local preview outside the mods folder")
            flags = (
                os.O_RDONLY
                | getattr(os, "O_NONBLOCK", 0)
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_BINARY", 0)
            )
            fd = os.open(path, flags)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise ImageDecodeError("Local preview is not a regular file")
                if info.st_size > MAX_PREVIEW_BYTES:
                    raise ImageDecodeError("Local preview too large")
                with os.fdopen(fd, "rb", closefd=False) as handle:
                    data = handle.read(MAX_PREVIEW_BYTES + 1)
            finally:
                os.close(fd)
        except OSError as exc:
            raise ImageDecodeError("Local preview not readable") from exc
        if len(data) > MAX_PREVIEW_BYTES:
            raise ImageDecodeError("Local preview too large")
        return data

    def _fetch_remote(self, url: str, cancel: threading.Event) -> bytes:
        """
        Function: PreviewProvider._fetch_remote
        Description: Loads an image through the client (7 day disk cache). If that
            fails, an expired cache entry is used instead.

        Args:
            url (str): Image URL, must pass is_allowed_image_url.
            cancel (threading.Event): Cancellation flag, checked before the download.

        Returns:
            bytes: Image data.

        Raises:
            PreviewCancelled: If cancelled before the download.
            ImageDecodeError: If the URL is not allowed.
            GameBananaError: If the download failed and no cache entry exists.
        """
        if not is_allowed_image_url(url):
            raise ImageDecodeError("Image URL not allowed")
        if cancel.is_set():
            raise PreviewCancelled
        try:
            return self._client.get_bytes(url, cache_ttl=IMAGE_TTL)
        except GameBananaError:
            if self._cache is not None:
                stale = self._cache.get(DiskCache.key_for(url, None), IMAGE_TTL, allow_stale=True)
                if stale is not None:
                    return stale
            raise

    def _lookup_url(self, reference: str) -> str:
        """
        Function: PreviewProvider._lookup_url
        Description: Resolves "<Type>:<id>" to a preview image URL via ProfilePage
            and remembers it only in the disk cache (info.json stays unchanged).

        Args:
            reference (str): Item reference such as "Mod:123".

        Returns:
            str: Preview image URL.

        Raises:
            ImageDecodeError: If the reference is malformed, backfill is disabled
                or the item has no preview.
            GameBananaError: If the ProfilePage cannot be loaded.
        """
        match = _REF_RE.fullmatch(reference)
        if match is None or self._api is None:
            raise ImageDecodeError("Preview lookup not available")
        key = DiskCache.key_for(f"crosspatch:preview-url/{reference}", None)
        if self._cache is not None:
            hit = self._cache.get(key, IMAGE_TTL)
            if hit is not None:
                return hit.decode("utf-8", "replace")
        entry = preview_entry_from_gb(self._api.get_item(match.group(1), int(match.group(2))))
        if entry is None:
            raise ImageDecodeError("Item has no preview image")
        if self._cache is not None:
            self._cache.put(key, entry["url"].encode("utf-8"))
        return entry["url"]
