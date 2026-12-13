"""Preview images for QML without Python code in Qt's pixmap loader thread (T-101).

Loading and decoding run in own Python threads. The finished QImage is stored in a cache that
lives in the GUI thread. QML gets it through a synchronous image provider that only reads this
cache (``Image.asynchronous: false``), addressed by ``image://preview/<id>?rev=<n>``. The worker
threads never touch a QObject, so no signal/slot lock is taken outside the GUI thread
(docs/ARCHITEKTUR.md section 5.11).
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import itertools
import logging
import os
import queue
import re
import stat
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal
from urllib.parse import parse_qs

from PySide6.QtCore import QObject, QSize, QTimer, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtQuick import QQuickImageProvider

from boostpit import perf
from boostpit.core.previews import (
    MAX_PREVIEW_BYTES,
    PreviewSource,
    is_allowed_image_url,
    preview_entry_from_gb,
)
from boostpit.errors import DownloadCancelled, GameBananaError, ImageDecodeError
from boostpit.gamebanana.api import GameBananaApi
from boostpit.gamebanana.cache import DiskCache
from boostpit.gamebanana.client import GameBananaClient
from boostpit.ui.images.decode import decode_scaled, preload_image_plugins

_LOG = logging.getLogger(__name__)

IMAGE_TTL: Final = 7 * 24 * 60 * 60
MAX_IMAGE_WORKERS: Final = 6
MAX_CACHE_BYTES: Final = 60 * 1024 * 1024
MAX_DELIVERIES_PER_TICK: Final = 4
PUMP_INTERVAL_MS: Final = 20
FAILED_RETRY_S: Final = 30.0
DEFAULT_SIZE: Final = QSize(530, 298)
MAX_TARGET_EDGE: Final = 4096
MAX_PREVIEW_EDGE: Final = 1024
DRAIN_TIMEOUT_MS: Final = 1000
URL_PREFIX: Final = "image://preview/"
_REF_RE = re.compile(r"(Mod|Sound|Wip):([1-9][0-9]{0,11})")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")
_KINDS: Final = ("local", "remote", "gb")
_GROUP_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")


@dataclass(frozen=True)
class GroupLimit:
    """
    Class: GroupLimit
    Description: Limits of one image group (key prefix such as "gallery/"); the group's images
        also count into the global budget.

    Attributes:
        max_bytes (int): Most bytes the group may hold (0 means no group limit).
        max_edge (int): Longest edge in pixels that images of the group may be decoded to.
    """

    max_bytes: int = 0
    max_edge: int = MAX_PREVIEW_EDGE


# Limits per group prefix. Groups that are not listed use the default (no byte limit, edge
# MAX_PREVIEW_EDGE), so every page can use its own prefix ("installed/", "browse/", ...).
GROUP_LIMITS: Final[dict[str, GroupLimit]] = {
    "gallery/": GroupLimit(max_bytes=24 * 1024 * 1024, max_edge=MAX_TARGET_EDGE),
}
_DEFAULT_GROUP_LIMIT: Final = GroupLimit()
# Process-wide revision counter: a URL is never reused, not even by another engine, so Qt's
# global pixmap cache cannot return a stale image for it.
_REVISIONS = itertools.count(1)


class PreviewCancelled(Exception):  # noqa: N818 - internal control flow marker
    """
    Class: PreviewCancelled
    Description: Raised inside a worker when the request was cancelled.

    Attributes:
        None
    """


def split_group(image_id: str) -> tuple[str, str]:
    """
    Function: split_group
    Description: Splits the optional group prefix ("gallery/") from an image id.

    Args:
        image_id (str): "[<group>/]<kind>/<base64>[?...]".

    Returns:
        tuple[str, str]: Group prefix including the slash ("" if none) and the remaining id.
    """
    head, sep, rest = image_id.partition("/")
    if sep and head not in _KINDS and _GROUP_RE.fullmatch(head) is not None:
        return head + "/", rest
    return "", image_id


def group_of(key: str) -> str:
    """
    Function: group_of
    Description: Returns the group prefix of a cache key.

    Args:
        key (str): Cache key.

    Returns:
        str: Group prefix including the slash, or "" for keys without a group.
    """
    return split_group(key)[0]


def group_limit(group: str) -> GroupLimit:
    """
    Function: group_limit
    Description: Looks up the limits of a group.

    Args:
        group (str): Group prefix including the slash, or "".

    Returns:
        GroupLimit: The configured limits, or the default limits for unknown groups.
    """
    return GROUP_LIMITS.get(group, _DEFAULT_GROUP_LIMIT)


def _is_local_key(key: str) -> bool:
    """
    Function: _is_local_key
    Description: Tells whether a cache key (with or without group) addresses a local image.

    Args:
        key (str): Cache key.

    Returns:
        bool: True for keys of kind "local".
    """
    return split_group(key)[1].startswith("local/")


def clamp_target(width: int, height: int, group: str) -> QSize:
    """
    Function: clamp_target
    Description: Computes the decode size of a request: invalid sizes become DEFAULT_SIZE and the
        long edge is limited to the group's maximum (1024 px for previews, 4096 px for
        galleries) while keeping the aspect ratio.

    Args:
        width (int): Requested width in pixels.
        height (int): Requested height in pixels.
        group (str): Group prefix of the key ("" if none).

    Returns:
        QSize: The size to decode to.
    """
    if width <= 0 or height <= 0:
        return QSize(DEFAULT_SIZE)
    limit = group_limit(group).max_edge
    longest = max(width, height)
    if longest > limit:
        width = max(1, width * limit // longest)
        height = max(1, height * limit // longest)
    return QSize(width, height)


def preview_url(
    source: PreviewSource,
    mode: Literal["cover", "contain"] = "cover",
    group: str = "",
) -> str:
    """
    Function: preview_url
    Description: Builds the QML image source URL for a preview source.

    Args:
        source (PreviewSource): The preview source.
        mode (Literal["cover", "contain"]): Scaling mode. Defaults to "cover".
        group (str): Optional group prefix with trailing slash, for example "gallery/".

    Returns:
        str: "image://preview/[<group>]<kind>/<urlsafe-base64(location)>", or "" for kind
            "none".
    """
    if source.kind not in _KINDS or not source.location:
        return ""
    token = base64.urlsafe_b64encode(source.location.encode("utf-8")).decode("ascii").rstrip("=")
    suffix = "?mode=contain" if mode == "contain" else ""
    return f"{URL_PREFIX}{group}{source.kind}/{token}{suffix}"


def parse_preview_id(image_id: str) -> tuple[PreviewSource, Literal["cover", "contain"]]:
    """
    Function: parse_preview_id
    Description: Parses the id part of an image://preview URL (a "rev" query parameter is
        ignored).

    Args:
        image_id (str): "[<group>/]<kind>/<base64>[?mode=contain][&rev=<n>]".

    Returns:
        tuple[PreviewSource, Literal["cover", "contain"]]: Source (empty seed) and mode.

    Raises:
        ImageDecodeError: If the id is malformed.
    """
    path, _, query = image_id.partition("?")
    kind, _, token = split_group(path)[1].partition("/")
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


def canonical_key(image_id: str) -> str:
    """
    Function: canonical_key
    Description: Reduces an image id to the cache key: path plus the scaling mode, without the
        revision parameter.

    Args:
        image_id (str): "<kind>/<base64>[?mode=contain][&rev=<n>]".

    Returns:
        str: "<kind>/<base64>" or "<kind>/<base64>?mode=contain".
    """
    path, _, query = image_id.partition("?")
    contain = parse_qs(query).get("mode") == ["contain"]
    return f"{path}?mode=contain" if contain else path


class _Job:
    """
    Class: _Job
    Description: One queued or running image request.

    Attributes:
        key (str): Cache key of the image.
        size (QSize): Target size in pixels.
        cancel (threading.Event): Set when nobody wants the result any more.
    """

    def __init__(self, key: str, size: QSize) -> None:
        """
        Function: _Job.__init__
        Description: Creates a job.

        Args:
            key (str): Cache key of the image.
            size (QSize): Target size in pixels.

        Returns:
            None
        """
        self.key = key
        self.size = size
        self.cancel = threading.Event()


class PreviewStore(QObject):
    """
    Class: PreviewStore
    Description: GUI-thread owner of the preview cache and the QML-facing API (QML singleton
        "Previews"). Remote images come only from images.gamebanana.com through
        GameBananaClient.get_bytes (disk cache, stale entries when offline), local images only
        from inside the mods folder. Loading and decoding run in daemon threads that never use
        Qt objects; their results are handed to the GUI thread through a queue that a timer
        drains in small batches.

    Attributes:
        ready (Signal): Emitted with (source URL, URL with revision) when an image arrived.
    """

    ready = Signal(str, str)

    def __init__(
        self,
        client: GameBananaClient,
        mods_root: Callable[[], Path | None],
        *,
        cache: DiskCache | None = None,
        api: GameBananaApi | None = None,
        workers: int = MAX_IMAGE_WORKERS,
        max_cache_bytes: int = MAX_CACHE_BYTES,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: PreviewStore.__init__
        Description: Creates the store. Must be created in the GUI thread. Worker threads are
            started lazily on the first request.

        Args:
            client (GameBananaClient): Client used for image downloads.
            mods_root (Callable[[], Path | None]): Returns the current mods folder; None or a
                missing folder rejects local previews.
            cache (DiskCache | None): Disk cache of the client; used for stale
                fallback and for remembering looked-up image URLs.
            api (GameBananaApi | None): API for the "gb" backfill; None disables it.
            workers (int): Number of loader threads. Defaults to MAX_IMAGE_WORKERS.
            max_cache_bytes (int): Size limit of the in-memory image cache.
            parent (QObject | None): Qt parent.

        Returns:
            None
        """
        super().__init__(parent)
        self._client = client
        self._mods_root = mods_root
        self._cache = cache
        self._api = api
        preload_image_plugins()
        self._max_workers = max(1, workers)
        self._max_cache_bytes = max_cache_bytes
        self._budget_warned = False
        # Thread-shared state (guarded by _cond).
        self._cond = threading.Condition()
        self._queue: deque[_Job] = deque()
        self._threads: list[threading.Thread] = []
        self._running = 0
        self._closed = False
        self._done: queue.SimpleQueue[tuple[_Job, QImage | None, str]] = queue.SimpleQueue()
        # GUI-thread state.
        self._images: OrderedDict[str, QImage] = OrderedDict()
        self._bytes = 0
        self._rev: dict[str, int] = {}
        self._jobs: dict[str, _Job] = {}
        # Sizes of shown local images (for reloading after a folder change) and the keys
        # being reloaded; both only hold keys that are still wanted.
        self._sizes: dict[str, QSize] = {}
        self._reloading: set[str] = set()
        self._wanted: dict[str, dict[str, int]] = {}
        self._failed: dict[str, tuple[float, str]] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(PUMP_INTERVAL_MS)
        self._timer.timeout.connect(self.pump)

    # ----- QML API (GUI thread) ---------------------------------------

    @Slot(str, int, int, result=str)
    def request(self, source: str, width: int, height: int) -> str:
        """
        Function: PreviewStore.request
        Description: Asks for a preview image. Sources that are not image://preview URLs are
            returned unchanged. A cached image is returned at once; otherwise loading starts
            and ready is emitted when the image arrived.

        Args:
            source (str): Image source URL from QML.
            width (int): Wanted width in pixels (0 or less: default size).
            height (int): Wanted height in pixels (0 or less: default size).

        Returns:
            str: URL for the Image element, or "" while the image is loading or if it failed.
        """
        if not source.startswith(URL_PREFIX):
            return source
        key = canonical_key(source[len(URL_PREFIX) :])
        sources = self._wanted.setdefault(key, {})
        sources[source] = sources.get(source, 0) + 1
        if key in self._images:
            self._images.move_to_end(key)
            return self._url_for(source, key)
        failed = self._failed.get(key)
        if failed is not None:
            if time.monotonic() - failed[0] < FAILED_RETRY_S:
                return ""
            del self._failed[key]
        job = self._jobs.get(key)
        if job is None or job.cancel.is_set():
            size = clamp_target(width, height, group_of(key))
            if _is_local_key(key):
                self._sizes[key] = size
            self._enqueue(_Job(key, size))
        return ""

    @Slot(str)
    def release(self, source: str) -> None:
        """
        Function: PreviewStore.release
        Description: Tells that one user of a source URL is gone. If nobody wants the image
            any more, a queued request is dropped and a running one is cancelled.

        Args:
            source (str): The URL that was passed to request.

        Returns:
            None
        """
        if not source.startswith(URL_PREFIX):
            return
        key = canonical_key(source[len(URL_PREFIX) :])
        sources = self._wanted.get(key)
        if sources is None or source not in sources:
            return
        sources[source] -= 1
        if sources[source] <= 0:
            del sources[source]
        if sources:
            return
        del self._wanted[key]
        self._sizes.pop(key, None)
        self._reloading.discard(key)
        job = self._jobs.pop(key, None)
        if job is not None:
            job.cancel.set()
            with self._cond, contextlib.suppress(ValueError):
                self._queue.remove(job)

    @Slot(str)
    def releaseGroup(self, prefix: str) -> None:  # noqa: N802 - QML-facing slot name
        """
        Function: PreviewStore.releaseGroup
        Description: Frees every image of a group at once (for example "gallery/" when the
            detail view closes): cached images are dropped, queued jobs are removed, running
            jobs are cancelled and the wanted entries of the group are forgotten.

        Args:
            prefix (str): Group prefix with trailing slash, for example "gallery/". An empty
                prefix is ignored (it would match every image).

        Returns:
            None
        """
        if not prefix:
            return
        for key in [k for k in self._images if k.startswith(prefix)]:
            self._bytes -= self._images.pop(key).sizeInBytes()
        for key in [k for k in self._wanted if k.startswith(prefix)]:
            del self._wanted[key]
        for key in [k for k in self._jobs if k.startswith(prefix)]:
            job = self._jobs.pop(key)
            job.cancel.set()
            with self._cond, contextlib.suppress(ValueError):
                self._queue.remove(job)
        for key in [k for k in self._sizes if k.startswith(prefix)]:
            del self._sizes[key]
        self._reloading = {k for k in self._reloading if not k.startswith(prefix)}
        for key in [k for k in self._rev if k.startswith(prefix)]:
            del self._rev[key]

    def set_budget(self, max_bytes: int) -> None:
        """
        Function: PreviewStore.set_budget
        Description: Changes the size limit of the in-memory cache and evicts at once down to
            the new limit (images that are shown stay). The "budget exceeded" warning stays
            once per session: a limit change does not re-arm it.

        Args:
            max_bytes (int): New limit in bytes.

        Returns:
            None
        """
        self._max_cache_bytes = max(0, max_bytes)
        self._evict(None)

    def set_workers(self, count: int) -> None:
        """
        Function: PreviewStore.set_workers
        Description: Changes the number of loader threads (profile switch S5). Running jobs are
            never cancelled; new jobs start only while fewer jobs than the limit are running.

        Args:
            count (int): New limit; values below 1 count as 1.

        Returns:
            None
        """
        with self._cond:
            self._max_workers = max(1, count)
            self._cond.notify_all()

    def lookup(self, image_id: str) -> QImage:
        """
        Function: PreviewStore.lookup
        Description: Returns the cached image for an image id. Called by the synchronous
            provider in the GUI thread; never loads anything.

        Args:
            image_id (str): The id part of an image://preview URL.

        Returns:
            QImage: The cached image, or a null image if there is none.
        """
        key = canonical_key(image_id)
        image = self._images.get(key)
        if image is None:
            return QImage()
        self._images.move_to_end(key)
        return image

    def _url_for(self, source: str, key: str) -> str:
        """
        Function: PreviewStore._url_for
        Description: Adds the current revision to a source URL so QML reloads it.

        Args:
            source (str): Source URL as requested by QML (revision parameter excluded).
            key (str): Cache key of the image.

        Returns:
            str: ``<source>?rev=<n>`` or ``<source>&rev=<n>``.
        """
        joiner = "&" if "?" in source else "?"
        return f"{source}{joiner}rev={self._rev.get(key, 0)}"

    # ----- queue and delivery (GUI thread) -----------------------------

    def _enqueue(self, job: _Job) -> None:
        """
        Function: PreviewStore._enqueue
        Description: Queues a job (newest first) and makes sure threads and timer run.

        Args:
            job (_Job): The job to queue.

        Returns:
            None
        """
        old = self._jobs.get(job.key)
        if old is not None:
            old.cancel.set()
        self._jobs[job.key] = job
        with self._cond:
            if self._closed:
                self._jobs.pop(job.key, None)
                return
            self._queue.appendleft(job)
            idle = len(self._threads) - self._running
            if len(self._threads) < self._max_workers and idle < len(self._queue):
                thread = threading.Thread(
                    target=self._worker_loop, name="preview-loader", daemon=True
                )
                self._threads.append(thread)
                thread.start()
            self._cond.notify()
        if not self._timer.isActive():
            self._timer.start()

    def pump(self) -> None:
        """
        Function: PreviewStore.pump
        Description: Takes finished results from the worker threads and publishes at most
            MAX_DELIVERIES_PER_TICK of them; stops the timer when nothing is pending.

        Args:
            None

        Returns:
            None
        """
        delivered = 0
        while delivered < MAX_DELIVERIES_PER_TICK:
            try:
                job, image, error = self._done.get_nowait()
            except queue.Empty:
                break
            if self._jobs.get(job.key) is not job:
                continue  # abandoned or replaced meanwhile
            del self._jobs[job.key]
            if image is None:
                _LOG.debug("Preview request failed: %s", error)
                self._failed[job.key] = (time.monotonic(), error)
                if job.key in self._reloading:
                    self._reloading.discard(job.key)
                    for source in list(self._wanted.get(job.key, ())):
                        self.ready.emit(source, "")  # placeholder instead of the old image
                continue
            self._reloading.discard(job.key)
            self._store(job.key, image)
            delivered += 1
            for source in list(self._wanted.get(job.key, ())):
                self.ready.emit(source, self._url_for(source, job.key))
        now = time.monotonic()
        for failed_key in [k for k, (at, _e) in self._failed.items() if now - at >= FAILED_RETRY_S]:
            del self._failed[failed_key]
        for rev_key in [k for k in self._rev if k not in self._images and k not in self._wanted]:
            del self._rev[rev_key]
        if not self._jobs and self._done.empty():
            self._timer.stop()

    def _store(self, key: str, image: QImage) -> None:
        """
        Function: PreviewStore._store
        Description: Puts an image into the cache, assigns a new revision and evicts the least
            recently used images beyond the size limit.

        Args:
            key (str): Cache key.
            image (QImage): The decoded image.

        Returns:
            None
        """
        previous = self._images.pop(key, None)
        if previous is not None:
            self._bytes -= previous.sizeInBytes()
        self._images[key] = image
        self._bytes += image.sizeInBytes()
        self._rev[key] = next(_REVISIONS)
        if perf.active_settings().enabled:
            perf.recorder().event(
                "image_decoded",
                key=key,
                w=image.width(),
                h=image.height(),
                bytes=image.sizeInBytes(),
            )
        self._evict(key)

    def _evict(self, keep: str | None) -> None:
        """
        Function: PreviewStore._evict
        Description: Evicts the least recently used images that are not shown until the group
            limits and the global budget hold. Images that are shown are never evicted; if they
            alone exceed the budget, one warning per session (and a measurement event) is
            written.

        Args:
            keep (str | None): Key that was just stored and must stay, or None.

        Returns:
            None
        """
        for group, limit in GROUP_LIMITS.items():
            if limit.max_bytes <= 0:
                continue
            used = sum(i.sizeInBytes() for k, i in self._images.items() if k.startswith(group))
            for old_key in list(self._images):
                if used <= limit.max_bytes:
                    break
                if old_key == keep or old_key in self._wanted or not old_key.startswith(group):
                    continue
                size = self._images.pop(old_key).sizeInBytes()
                self._bytes -= size
                used -= size
                self._rev.pop(old_key, None)
        for old_key in list(self._images):
            if self._bytes <= self._max_cache_bytes:
                break
            if old_key == keep or old_key in self._wanted:
                continue
            self._bytes -= self._images.pop(old_key).sizeInBytes()
            self._rev.pop(old_key, None)
        if self._bytes > self._max_cache_bytes and not self._budget_warned:
            self._budget_warned = True
            _LOG.warning(
                "Displayed images exceed the image budget: %d bytes > %d bytes",
                self._bytes,
                self._max_cache_bytes,
            )
            if perf.active_settings().enabled:
                perf.recorder().event(
                    "image_budget_exceeded", bytes=self._bytes, limit=self._max_cache_bytes
                )

    # ----- worker threads ----------------------------------------------

    def _worker_loop(self) -> None:
        """
        Function: PreviewStore._worker_loop
        Description: Thread body: takes jobs from the queue until the store is closed. Uses no
            Qt object, only plain Python synchronisation.

        Args:
            None

        Returns:
            None
        """
        while True:
            with self._cond:
                while (not self._queue or self._running >= self._max_workers) and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                job = self._queue.popleft()
                self._running += 1
            try:
                if job.cancel.is_set():
                    continue
                try:
                    result: tuple[_Job, QImage | None, str] = (
                        job,
                        self._load(job.key, job.size, job.cancel),
                        "",
                    )
                except PreviewCancelled:
                    continue
                except Exception as exc:  # noqa: BLE001 - a worker must never die
                    result = (job, None, type(exc).__name__)
                self._done.put(result)
            finally:
                with self._cond:
                    self._running -= 1
                    self._cond.notify_all()

    def close(self) -> None:
        """
        Function: PreviewStore.close
        Description: Cancels all requests and ends the worker threads. Call in the GUI thread.

        Args:
            None

        Returns:
            None
        """
        with self._cond:
            self._closed = True
            self._queue.clear()
            self._cond.notify_all()
        for job in self._jobs.values():
            job.cancel.set()
        self._jobs.clear()
        self._timer.stop()

    def clear_local(self) -> None:
        """
        Function: PreviewStore.clear_local
        Description: Forgets all cached and failed local previews, cancels running local
            loads and requests the still displayed ones again. Call it after the mods folder
            changed, so images of the old folder are neither shown nor trusted. Call in the
            GUI thread.

        Args:
            None

        Returns:
            None
        """
        for key in [k for k in self._images if _is_local_key(k)]:
            self._bytes -= self._images.pop(key).sizeInBytes()
            self._rev.pop(key, None)
        for key in [k for k in self._failed if _is_local_key(k)]:
            del self._failed[key]
        for key in [k for k in self._jobs if _is_local_key(k)]:
            job = self._jobs.pop(key)
            job.cancel.set()
            with self._cond, contextlib.suppress(ValueError):
                self._queue.remove(job)
        for key in [k for k in self._sizes if _is_local_key(k) and k not in self._wanted]:
            del self._sizes[key]
        # Images that are still shown are requested again (from the new folder); QML gets
        # ready() when they arrive, or keeps the placeholder if the new folder has no such file.
        for key in [k for k in self._wanted if _is_local_key(k)]:
            self._reloading.add(key)
            for source in list(self._wanted.get(key, {})):
                self.ready.emit(source, "")  # show the placeholder until the new image arrives
            self._enqueue(_Job(key, self._sizes.get(key, DEFAULT_SIZE)))

    def drain(self, timeout_ms: int = DRAIN_TIMEOUT_MS) -> bool:
        """
        Function: PreviewStore.drain
        Description: Closes the store and waits until running loads have ended. Call it before
            the QML engine is deleted.

        Args:
            timeout_ms (int): Longest wait in milliseconds.

        Returns:
            bool: True if no worker is still running.
        """
        self.close()
        deadline = time.monotonic() + timeout_ms / 1000
        with self._cond:
            while self._running and (left := deadline - time.monotonic()) > 0:
                self._cond.wait(left)
            return self._running == 0

    def _load(self, image_id: str, size: QSize, cancel: threading.Event) -> QImage:
        """
        Function: PreviewStore._load
        Description: Worker body: resolves the source, fetches the bytes and decodes
            them. Runs in a loader thread (no Qt objects).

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
        Function: PreviewStore._read_local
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
            configured = self._mods_root()
            if configured is None or not str(configured):
                raise ImageDecodeError("No mods folder configured")
            root = configured.resolve()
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
        Function: PreviewStore._fetch_remote
        Description: Loads an image through the client (7 day disk cache). If that
            fails, an expired cache entry is used instead.

        Args:
            url (str): Image URL, must pass is_allowed_image_url.
            cancel (threading.Event): Cancellation flag, passed on to the client so a
                running download is aborted too.

        Returns:
            bytes: Image data.

        Raises:
            PreviewCancelled: If cancelled before or during the download (no stale
                fallback, no failure entry).
            ImageDecodeError: If the URL is not allowed.
            GameBananaError: If the download failed and no cache entry exists.
        """
        if not is_allowed_image_url(url):
            raise ImageDecodeError("Image URL not allowed")
        if cancel.is_set():
            raise PreviewCancelled
        try:
            return self._client.get_bytes(url, cache_ttl=IMAGE_TTL, cancel=cancel)
        except DownloadCancelled as exc:
            raise PreviewCancelled from exc
        except GameBananaError:
            if self._cache is not None:
                stale = self._cache.get(DiskCache.key_for(url, None), IMAGE_TTL, allow_stale=True)
                if stale is not None:
                    return stale
            raise

    def _lookup_url(self, reference: str) -> str:
        """
        Function: PreviewStore._lookup_url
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


class PreviewProvider(QQuickImageProvider):
    """
    Class: PreviewProvider
    Description: Synchronous QML image provider for image://preview/. It only reads the
        PreviewStore cache and must be used by Image elements with ``asynchronous: false``, so
        every call runs in the GUI thread. It is deliberately not an async provider: no Python
        code may run in Qt's pixmap loader thread (T-101).

    Attributes:
        None
    """

    def __init__(self, store: PreviewStore) -> None:
        """
        Function: PreviewProvider.__init__
        Description: Creates the provider.

        Args:
            store (PreviewStore): The store whose cache is served.

        Returns:
            None
        """
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._store = store

    def requestImage(  # noqa: N802 - Qt override
        self,
        id: str,
        size: QSize,
        requestedSize: QSize,  # noqa: A002, N803 - Qt API names
    ) -> QImage:
        """
        Function: PreviewProvider.requestImage
        Description: Returns the cached image for an id. A null image (QML keeps the
            placeholder) is returned if the image is not cached.

        Args:
            id (str): "<kind>/<urlsafe-base64(location)>[?mode=contain][&rev=<n>]".
            size (QSize): Output size reported to QML (unused in Python bindings).
            requestedSize (QSize): sourceSize from QML (unused; images are decoded to size).

        Returns:
            QImage: The cached image or a null image.
        """
        return self._store.lookup(id)
