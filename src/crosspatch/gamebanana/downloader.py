"""Safe file download from GameBanana with progress, cancel and size limit.

See docs/ARCHITEKTUR.md section 5.9.5 (NFA-12, NFA-14). Every redirect target is
validated again; the file is written to a ``.part`` file and moved atomically.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from crosspatch.constants import USER_AGENT
from crosspatch.errors import DownloadCancelled, DownloadError
from crosspatch.gamebanana.oneclick import FILECACHE_HOST_RE, is_allowed_download_url

_LOG = logging.getLogger(__name__)

ALLOWED_DOWNLOAD_HOSTS = frozenset({"gamebanana.com", "www.gamebanana.com", "files.gamebanana.com"})
MAX_DOWNLOAD_BYTES = 4 * 1024**3
MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 5
_CHUNK = 64 * 1024
_TIMEOUT = (5.0, 30.0)
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_MD5_RE = re.compile(r"[0-9a-fA-F]{32}")
_PROGRESS_INTERVAL = 0.05


@dataclass(frozen=True)
class DownloadProgress:
    """
    Class: DownloadProgress
    Description: Snapshot of a running download.

    Attributes:
        received (int): Bytes written so far.
        total (int | None): Expected total size, or None if the server sent none.
    """

    received: int
    total: int | None


def _check_url(url: str, *, redirect: bool = False) -> None:
    """
    Function: _check_url
    Description: Validates a download or redirect URL: length, https, allowed
        host, no credentials or custom port, and the GameBanana path rules.
        Hosts filecacheNN.gamebanana.com (exact pattern, no wildcard) are only
        accepted as redirect targets, never as the start URL.

    Args:
        url (str): Absolute URL to check.
        redirect (bool): True for redirect targets (hop >= 1). Defaults to False.

    Returns:
        None

    Raises:
        DownloadError: If the URL is not allowed.
    """
    if not isinstance(url, str) or len(url) > MAX_URL_LENGTH:
        raise DownloadError("Download URL missing or too long")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise DownloadError("Download URL is malformed") from exc
    if (
        parts.scheme != "https"
        or not (
            parts.hostname in ALLOWED_DOWNLOAD_HOSTS
            or (
                redirect
                and parts.hostname is not None
                and FILECACHE_HOST_RE.fullmatch(parts.hostname) is not None
            )
        )
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or not is_allowed_download_url(url, redirect=redirect)
    ):
        raise DownloadError(
            "Download URL is not allowed", user_hint="Only downloads from GameBanana are allowed."
        )


def _part_path(dest: Path) -> Path:
    """
    Function: _part_path
    Description: Returns the temporary file path used while downloading.

    Args:
        dest (Path): Final destination path.

    Returns:
        Path: dest with ".part" appended to its suffix.
    """
    return dest.with_suffix(dest.suffix + ".part")


def _open_part(part: Path) -> int:
    """
    Function: _open_part
    Description: Creates the .part file fresh (never following an existing
        file or symlink) with owner-only permissions.

    Args:
        part (Path): Path of the temporary file.

    Returns:
        int: Open file descriptor.

    Raises:
        DownloadError: If the file cannot be created.
    """
    try:
        part.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            part.unlink()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        return os.open(part, flags, 0o600)
    except OSError as exc:
        raise DownloadError(f"Cannot create download file: {exc.strerror}") from exc


def _open_response(
    session: requests.Session, url: str, headers: dict[str, str]
) -> requests.Response:
    """
    Function: _open_response
    Description: Issues the GET request and follows redirects manually, so
        every hop is validated before it is requested.

    Args:
        session (requests.Session): Session used for the requests.
        url (str): Initial, already validated URL.
        headers (dict[str, str]): Request headers.

    Returns:
        requests.Response: Open streaming response with status 200.

    Raises:
        DownloadError: On bad redirects, HTTP errors or network failure.
    """
    for _hop in range(MAX_REDIRECTS + 1):
        try:
            resp = session.get(
                url,
                headers=headers,
                timeout=_TIMEOUT,
                verify=True,
                stream=True,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            _LOG.warning("Download request failed: %s", type(exc).__name__)
            raise DownloadError(
                f"Network failure: {type(exc).__name__}",
                user_hint="The download could not be started. Check your connection.",
            ) from exc
        if resp.status_code in _REDIRECT_STATUSES:
            location = resp.headers.get("Location", "")
            resp.close()
            if not location:
                raise DownloadError("Redirect without target")
            url = urljoin(url, location)
            _check_url(url, redirect=True)
            continue
        if resp.status_code != 200:
            status = resp.status_code
            resp.close()
            raise DownloadError(
                f"Download failed with HTTP {status}",
                user_hint="GameBanana refused the download.",
            )
        return resp
    raise DownloadError("Too many redirects")


def download_file(
    session: requests.Session,
    url: str,
    dest: Path,
    *,
    progress: Callable[[DownloadProgress], None] | None = None,
    cancel: threading.Event | None = None,
    expected_md5: str | None = None,
) -> Path:
    """
    Function: download_file
    Description: Downloads a GameBanana file to dest. Validates the URL and every
        redirect target, enforces the size limit, reports progress, honours
        cancellation, optionally verifies the MD5 and publishes the file
        atomically via a .part file. The session is hardened (no cookies,
        no environment proxies/credentials).

    Args:
        session (requests.Session): HTTP session to use.
        url (str): Download URL (https, GameBanana host).
        dest (Path): Final file path; parent folders are created.
        progress (Callable[[DownloadProgress], None] | None): Progress callback.
        cancel (threading.Event | None): Set to abort the download.
        expected_md5 (str | None): Expected MD5 hex digest, or None to skip the check.

    Returns:
        Path: dest after a successful download.

    Raises:
        DownloadCancelled: If cancel was set; the .part file is removed.
        DownloadError: On disallowed URLs or redirects, HTTP/network errors,
            size limit violations, write errors or MD5 mismatch.
    """
    _check_url(url)
    if expected_md5 is not None and not _MD5_RE.fullmatch(expected_md5):
        raise DownloadError("Expected MD5 is not a valid hex digest")
    session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
    session.trust_env = False
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    part = _part_path(dest)
    limit = MAX_DOWNLOAD_BYTES
    try:
        with _open_response(session, url, headers) as resp:
            total = _declared_length(resp, limit)
            _stream_to_file(resp, part, total, limit, progress, cancel, expected_md5)
        part.replace(dest)
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink()
        raise
    return dest


def _declared_length(resp: requests.Response, limit: int) -> int | None:
    """
    Function: _declared_length
    Description: Reads Content-Length and rejects responses above the limit.

    Args:
        resp (requests.Response): Open response.
        limit (int): Maximum accepted size in bytes.

    Returns:
        int | None: Declared size, or None if absent or unusable.

    Raises:
        DownloadError: If the declared size exceeds the limit.
    """
    raw = resp.headers.get("Content-Length", "")
    if not raw.isascii() or not raw.isdigit():
        return None
    total = int(raw)
    if total > limit:
        raise DownloadError(f"Download exceeds {limit} bytes")
    return total


def _stream_to_file(
    resp: requests.Response,
    part: Path,
    total: int | None,
    limit: int,
    progress: Callable[[DownloadProgress], None] | None,
    cancel: threading.Event | None,
    expected_md5: str | None,
) -> None:
    """
    Function: _stream_to_file
    Description: Copies the response body into the .part file chunk by chunk,
        checking cancel and size limit, then verifies length and MD5.

    Args:
        resp (requests.Response): Open response.
        part (Path): Temporary file path.
        total (int | None): Declared size or None.
        limit (int): Maximum accepted size in bytes.
        progress (Callable[[DownloadProgress], None] | None): Progress callback.
        cancel (threading.Event | None): Cancellation flag.
        expected_md5 (str | None): Expected MD5 digest or None.

    Returns:
        None

    Raises:
        DownloadCancelled: If cancel is set.
        DownloadError: On limit, network, write, length or checksum failure.
    """
    digest = hashlib.md5(usedforsecurity=False)
    received = 0
    last_report = 0.0
    fd = _open_part(part)
    try:
        with os.fdopen(fd, "wb") as out:
            for chunk in resp.iter_content(_CHUNK):
                if cancel is not None and cancel.is_set():
                    raise DownloadCancelled("Download cancelled")
                received += len(chunk)
                if received > limit:
                    raise DownloadError(f"Download exceeds {limit} bytes")
                out.write(chunk)
                digest.update(chunk)
                now = time.monotonic()
                if progress is not None and now - last_report >= _PROGRESS_INTERVAL:
                    last_report = now
                    progress(DownloadProgress(received, total))
            if cancel is not None and cancel.is_set():
                raise DownloadCancelled("Download cancelled")
    except requests.RequestException as exc:
        raise DownloadError(
            f"Network failure while downloading: {type(exc).__name__}",
            user_hint="The download was interrupted.",
        ) from exc
    except OSError as exc:
        raise DownloadError(f"Cannot write download file: {exc.strerror}") from exc
    if total is not None and received != total:
        raise DownloadError("Download is incomplete")
    if expected_md5 is not None and digest.hexdigest() != expected_md5.lower():
        raise DownloadError(
            "Checksum mismatch", user_hint="The downloaded file is damaged. Please try again."
        )
    if progress is not None:
        progress(DownloadProgress(received, total))
