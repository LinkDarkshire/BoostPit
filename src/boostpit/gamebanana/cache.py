"""On-disk TTL cache for GameBanana responses (docs/ARCHITEKTUR.md section 5.9.3)."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import stat
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

_LOG = logging.getLogger(__name__)

_KEY_RE = re.compile(r"[0-9a-f]{64}")
_O_NOFOLLOW: int = getattr(os, "O_NOFOLLOW", 0)
_O_BINARY: int = getattr(os, "O_BINARY", 0)
_TMP_SUFFIX = ".tmp"


class DiskCache:
    """
    Class: DiskCache
    Description: Stores response bodies as files named by their key. Freshness is
        derived from the file mtime; eviction removes the oldest files first.

    Attributes:
        root (Path): Directory that holds the cache files.
        max_bytes (int): Upper bound for the total size of all entries.
    """

    def __init__(self, root: Path, max_bytes: int = 200 * 1024**2) -> None:
        """
        Function: DiskCache.__init__
        Description: Creates the cache handle; the directory is created lazily on put.

        Args:
            root (Path): Cache directory.
            max_bytes (int): Maximum total size in bytes. Defaults to 200 MiB.

        Returns:
            None
        """
        self.root = root
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    @staticmethod
    def key_for(url: str, params: Mapping[str, Any] | None) -> str:
        """
        Function: DiskCache.key_for
        Description: Builds a stable cache key from a URL and its query parameters,
            independent of the parameter order.

        Args:
            url (str): Request URL without query string.
            params (Mapping[str, Any] | None): Query parameters or None.

        Returns:
            str: Hex SHA-256 digest (64 characters).
        """
        items = sorted((str(k), str(v)) for k, v in (params or {}).items())
        material = url + "\n" + urlencode(items)
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _path_for(self, key: str) -> Path:
        """
        Function: DiskCache._path_for
        Description: Maps a key to its file path after validating the key format.

        Args:
            key (str): Cache key as produced by key_for.

        Returns:
            Path: File path inside the cache root.

        Raises:
            ValueError: If the key is not a 64 character lowercase hex string.
        """
        if not _KEY_RE.fullmatch(key):
            raise ValueError("invalid cache key")
        return self.root / key

    def get(self, key: str, ttl: int, *, allow_stale: bool = False) -> bytes | None:
        """
        Function: DiskCache.get
        Description: Returns a cached body if it is fresh (or stale and allowed).
            Unreadable, oversized or non-regular entries count as a miss.

        Args:
            key (str): Cache key.
            ttl (int): Maximum age in seconds; 0 or less never counts as fresh.
            allow_stale (bool): If True, expired entries are returned too.

        Returns:
            bytes | None: The cached body or None on a miss.

        Raises:
            ValueError: If the key format is invalid.
        """
        path = self._path_for(key)
        try:
            fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_BINARY)
        except OSError:
            return None
        try:
            with os.fdopen(fd, "rb") as handle:
                info = os.fstat(handle.fileno())
                if not _is_regular(info.st_mode) or info.st_size > self.max_bytes:
                    return None
                if not allow_stale and (ttl <= 0 or not 0 <= time.time() - info.st_mtime <= ttl):
                    return None
                data = handle.read(self.max_bytes + 1)
        except OSError as exc:
            _LOG.warning("Cache read failed: %s", type(exc).__name__)
            return None
        return data if len(data) <= self.max_bytes else None

    def put(self, key: str, data: bytes) -> None:
        """
        Function: DiskCache.put
        Description: Writes an entry atomically (exclusive temp file, fsync, rename)
            and evicts the oldest entries when the size limit is exceeded. Failures
            are logged and swallowed because the cache is only an optimisation.

        Args:
            key (str): Cache key.
            data (bytes): Body to store.

        Returns:
            None

        Raises:
            ValueError: If the key format is invalid.
        """
        path = self._path_for(key)
        if len(data) > self.max_bytes:
            return
        tmp = self.root / f".{key}.{uuid.uuid4().hex}{_TMP_SUFFIX}"
        with self._lock:
            try:
                self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY
                fd = os.open(tmp, flags, 0o600)
                try:
                    with os.fdopen(fd, "wb") as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    tmp.replace(path)
                except BaseException:
                    with contextlib.suppress(OSError):
                        tmp.unlink()
                    raise
                self._evict()
            except OSError as exc:
                _LOG.warning("Cache write failed: %s", type(exc).__name__)

    def _evict(self) -> None:
        """
        Function: DiskCache._evict
        Description: Deletes the oldest entries (by mtime) until the total size
            is at most max_bytes. Must be called with the lock held.

        Args:
            None

        Returns:
            None
        """
        entries: list[tuple[float, int, Path]] = []
        total = 0
        with os.scandir(self.root) as it:
            for entry in it:
                if entry.name.startswith(".") or not _KEY_RE.fullmatch(entry.name):
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not _is_regular(info.st_mode):
                    continue
                entries.append((info.st_mtime, info.st_size, Path(entry.path)))
                total += info.st_size
        entries.sort(key=lambda item: item[0])
        for _mtime, size, victim in entries:
            if total <= self.max_bytes:
                break
            try:
                victim.unlink()
            except OSError:
                continue
            total -= size


def _is_regular(mode: int) -> bool:
    """
    Function: _is_regular
    Description: Tells whether a stat mode describes a regular file.

    Args:
        mode (int): The st_mode value.

    Returns:
        bool: True for regular files.
    """
    return stat.S_ISREG(mode)
