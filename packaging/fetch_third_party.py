#!/usr/bin/env python3
"""
Fetch third-party build artifacts listed in packaging/third_party.lock.json.

Function: fetch_third_party
Description: Downloads fonts and license texts from fixed official https
    sources, verifies every SHA-256 from the lock file and aborts on any
    mismatch. Standard library only (ADR-030).

Usage:
    python packaging/fetch_third_party.py --platform linux|windows
    CROSSPATCH_THIRD_PARTY_CACHE=/path/to/cache  # offline build, no network

Cache layout (offline): <cache>/<sha256-of-download> for each lock entry.
Without the variable, downloads are kept in build/third_party_cache.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, BinaryIO

ROOT = Path(__file__).resolve().parent.parent
LOCK_FILE = Path(__file__).resolve().parent / "third_party.lock.json"
CACHE_ENV = "CROSSPATCH_THIRD_PARTY_CACHE"
DEFAULT_CACHE = ROOT / "build" / "third_party_cache"
ALLOWED_HOSTS = frozenset(
    {"github.com", "raw.githubusercontent.com", "fonts.google.com", "www.rarlab.com"}
)
MAX_BYTES = 100 * 1024 * 1024
TIMEOUT = 60
REQUIRED = ("name", "version", "url", "sha256", "license", "dest", "platforms")


class FetchError(Exception):
    """Raised for any failure that must abort the build."""


def sha256_bytes(data: bytes) -> str:
    """
    Function: sha256_bytes
    Description: Hex SHA-256 of a byte string.

    Args:
        data (bytes): Content to hash.

    Returns:
        str: Lower-case hex digest.
    """
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """
    Function: sha256_file
    Description: Hex SHA-256 of a file, read in chunks.

    Args:
        path (Path): File to hash.

    Returns:
        str: Lower-case hex digest.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_lock(path: Path = LOCK_FILE) -> list[dict[str, Any]]:
    """
    Function: load_lock
    Description: Reads and validates the lock file (fields, https, host).

    Args:
        path (Path): Lock file path.

    Returns:
        list[dict[str, Any]]: Validated artifact entries.

    Raises:
        FetchError: If the file is unreadable or an entry is invalid.
    """
    import json

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data["artifacts"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FetchError(f"Cannot read lock file {path}: {exc}") from exc
    for entry in entries:
        missing = [k for k in REQUIRED if k not in entry]
        if missing:
            raise FetchError(f"Lock entry {entry.get('name', '?')}: missing {missing}")
        parts = urllib.parse.urlsplit(entry["url"])
        if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
            raise FetchError(f"Lock entry {entry['name']}: URL not allowed: {entry['url']}")
        dest = Path(entry["dest"])
        if dest.is_absolute() or ".." in dest.parts:
            raise FetchError(f"Lock entry {entry['name']}: unsafe dest {entry['dest']}")
        if ("member" in entry) != ("member_sha256" in entry):
            raise FetchError(f"Lock entry {entry['name']}: member/member_sha256 mismatch")
    return [dict(e) for e in entries]


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses redirects to anything but https."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        """Function: redirect_request. Description: Reject non-https targets."""
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise FetchError(f"Refusing non-https redirect to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str) -> BinaryIO:
    """
    Function: _open
    Description: Opens an https URL (the single network entry point; tests mock it).

    Args:
        url (str): https URL.

    Returns:
        BinaryIO: Readable response.
    """
    if urllib.parse.urlsplit(url).scheme != "https":
        raise FetchError(f"Only https is allowed: {url}")
    opener = urllib.request.build_opener(_HttpsOnlyRedirect)
    request = urllib.request.Request(  # noqa: S310 (scheme checked above)
        url, headers={"User-Agent": "crosspatch-build"}
    )
    response: BinaryIO = opener.open(request, timeout=TIMEOUT)
    return response


def _download(url: str, expected: str, target: Path) -> None:
    """
    Function: _download
    Description: Streams url into a temp file, verifies SHA-256 and only then
        moves it to target. No partial file is ever left behind.

    Args:
        url (str): Source URL.
        expected (str): Expected SHA-256 of the download.
        target (Path): Final path.

    Raises:
        FetchError: On network error, size limit or checksum mismatch.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".part-")
    tmp = Path(tmp_name)
    try:
        digest = hashlib.sha256()
        size = 0
        with os.fdopen(fd, "wb") as out, _open(url) as response:
            while chunk := response.read(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise FetchError(f"Download too large: {url}")
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != expected:
            raise FetchError(
                f"SHA-256 mismatch for {url}: expected {expected}, got {digest.hexdigest()}"
            )
        tmp.replace(target)
    except (OSError, urllib.error.URLError) as exc:
        raise FetchError(f"Download failed for {url}: {exc}") from exc
    finally:
        tmp.unlink(missing_ok=True)


def _source_file(entry: dict[str, Any], cache_dir: Path | None) -> Path:
    """
    Function: _source_file
    Description: Returns a verified local copy of the entry's download, taken
        from the cache or (when no offline cache is set) downloaded.

    Args:
        entry (dict[str, Any]): Lock entry.
        cache_dir (Path | None): Offline cache (CROSSPATCH_THIRD_PARTY_CACHE) or None.

    Returns:
        Path: Verified file.

    Raises:
        FetchError: If missing offline or the checksum does not match.
    """
    expected: str = entry["sha256"]
    if cache_dir is not None:
        cached = cache_dir / expected
        if not cached.is_file():
            raise FetchError(f"{entry['name']}: not in offline cache: {cached}")
        if sha256_file(cached) != expected:
            raise FetchError(f"SHA-256 mismatch in offline cache for {entry['name']}: {cached}")
        return cached
    cached = DEFAULT_CACHE / expected
    if cached.is_file() and sha256_file(cached) == expected:
        return cached
    _download(entry["url"], expected, cached)
    return cached


def _write_atomic(dest: Path, data: bytes | Path) -> None:
    """
    Function: _write_atomic
    Description: Writes dest via temp file and rename (no partial files).

    Args:
        dest (Path): Final path.
        data (bytes | Path): Content, or a file to copy.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".part-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            if isinstance(data, bytes):
                out.write(data)
            else:
                with data.open("rb") as src:
                    shutil.copyfileobj(src, out)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def fetch_entry(entry: dict[str, Any], root: Path, cache_dir: Path | None) -> str:
    """
    Function: fetch_entry
    Description: Makes sure one artifact exists at its destination with the
        locked checksum. Existing correct files are left untouched.

    Args:
        entry (dict[str, Any]): Lock entry.
        root (Path): Repository root (dest is relative to it).
        cache_dir (Path | None): Offline cache or None.

    Returns:
        str: "present" or "fetched".

    Raises:
        FetchError: On any verification or download failure.
    """
    dest = root / entry["dest"]
    final_sha = entry.get("member_sha256", entry["sha256"])
    if dest.is_file() and sha256_file(dest) == final_sha:
        return "present"
    source = _source_file(entry, cache_dir)
    if "member" not in entry:
        _write_atomic(dest, source)
        return "fetched"
    try:
        with zipfile.ZipFile(source) as archive:
            data = archive.read(entry["member"])
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise FetchError(f"{entry['name']}: cannot read {entry['member']}: {exc}") from exc
    if sha256_bytes(data) != final_sha:
        raise FetchError(
            f"SHA-256 mismatch for {entry['name']} ({entry['member']}): "
            f"expected {final_sha}, got {sha256_bytes(data)}"
        )
    _write_atomic(dest, data)
    return "fetched"


def fetch_all(
    platform: str,
    lock: Path = LOCK_FILE,
    root: Path = ROOT,
    cache_dir: Path | None = None,
) -> list[str]:
    """
    Function: fetch_all
    Description: Fetches all lock entries of one platform.

    Args:
        platform (str): "linux" or "windows".
        lock (Path): Lock file.
        root (Path): Repository root.
        cache_dir (Path | None): Offline cache or None.

    Returns:
        list[str]: Destination paths that are now in place.

    Raises:
        FetchError: On the first failing entry.
    """
    done: list[str] = []
    for entry in load_lock(lock):
        if platform not in entry["platforms"]:
            continue
        state = fetch_entry(entry, root, cache_dir)
        print(
            f"[{state}] {entry['name']} {entry['version']} -> {entry['dest']} ({entry['license']})"
        )
        done.append(entry["dest"])
    return done


def main(argv: list[str] | None = None) -> int:
    """
    Function: main
    Description: Command line entry point.

    Args:
        argv (list[str] | None): Arguments (default sys.argv).

    Returns:
        int: 0 on success, 1 on any failure.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--platform", choices=("linux", "windows"), required=True)
    args = parser.parse_args(argv)
    env = os.environ.get(CACHE_ENV)
    cache_dir = Path(env) if env else None
    try:
        fetch_all(args.platform, cache_dir=cache_dir)
    except FetchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
