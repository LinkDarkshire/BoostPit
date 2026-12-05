"""HTTP client for the GameBanana API with rate limit, cache and error mapping.

See docs/ARCHITEKTUR.md section 5.9.3 and ADR-009. Response bodies are never logged.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
from collections.abc import Mapping
from http.cookiejar import DefaultCookiePolicy
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

from boostpit.constants import GB_API_BASE, USER_AGENT
from boostpit.errors import ApiError, DownloadCancelled, GameBananaError, NetworkError
from boostpit.gamebanana.cache import DiskCache

_LOG = logging.getLogger(__name__)

IMAGE_HOST = "images.gamebanana.com"
MAX_IMAGE_BYTES = 5 * 1024**2
MAX_JSON_BYTES = 16 * 1024**2
_CHUNK = 64 * 1024
MAX_REDIRECTS = 3
READ_DEADLINE = 60.0
_API_HOSTS = frozenset({"gamebanana.com", "www.gamebanana.com"})
_SOCKET_CHAIN_LOGGED = False
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_PATH_RE = re.compile(r"[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*")


class _RateLimiter:
    """
    Class: _RateLimiter
    Description: Thread-safe token bucket with a burst of one, so calls are
        spaced at least 1/rate seconds apart.

    Attributes:
        interval (float): Minimum spacing between two calls in seconds.
    """

    def __init__(self, rate: float) -> None:
        """
        Function: _RateLimiter.__init__
        Description: Creates the limiter.

        Args:
            rate (float): Maximum calls per second; must be positive.

        Returns:
            None

        Raises:
            ValueError: If rate is not positive.
        """
        if rate <= 0:
            raise ValueError("rate must be positive")
        self.interval = 1.0 / rate
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def acquire(self) -> None:
        """
        Function: _RateLimiter.acquire
        Description: Reserves the next time slot and sleeps until it is reached.

        Args:
            None

        Returns:
            None
        """
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.interval
        delay = slot - now
        if delay > 0:
            time.sleep(delay)


class GameBananaClient:
    """
    Class: GameBananaClient
    Description: Thread-safe HTTP client for GameBanana. Uses one session,
        a 5 requests/second limit, optional disk caching and maps all failures
        to GameBananaError subclasses.

    Attributes:
        timeout (tuple[float, float]): Connect and read timeout in seconds.
    """

    def __init__(
        self,
        cache: DiskCache | None = None,
        *,
        session: requests.Session | None = None,
        max_requests_per_second: float = 5.0,
        timeout: tuple[float, float] = (5.0, 15.0),
        user_agent: str = USER_AGENT,
    ) -> None:
        """
        Function: GameBananaClient.__init__
        Description: Creates the client.

        Args:
            cache (DiskCache | None): Response cache or None to disable caching.
            session (requests.Session | None): Session to use; a new one if None.
            max_requests_per_second (float): Rate limit. Defaults to 5.0.
            timeout (tuple[float, float]): Connect/read timeout. Defaults to (5, 15).
            user_agent (str): User-Agent header value. Defaults to USER_AGENT.

        Returns:
            None
        """
        self._cache = cache
        self._session = session if session is not None else requests.Session()
        # Browse client must never store or send cookies, netrc credentials or CA overrides.
        self._session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self._session.trust_env = False
        self._limiter = _RateLimiter(max_requests_per_second)
        self.timeout = timeout
        self._headers = {"User-Agent": user_agent, "Accept": "application/json"}

    def get_json(
        self,
        path: str,
        params: Mapping[str, str | int] | None = None,
        *,
        cache_ttl: int | None = None,
        allow_stale: bool = False,
    ) -> Any:
        """
        Function: GameBananaClient.get_json
        Description: Fetches and parses a JSON document from the GameBanana API,
            using the cache when a TTL is given.

        Args:
            path (str): API path relative to GB_API_BASE.
            params (Mapping[str, str | int] | None): Query parameters.
            cache_ttl (int | None): Cache lifetime in seconds; None or 0 disables caching.
            allow_stale (bool): If True, an expired cache entry is returned when
                the network fails.

        Returns:
            Any: The parsed JSON value.

        Raises:
            GameBananaError: If the path is invalid.
            NetworkError: On connection failure or timeout without usable cache.
            ApiError: On HTTP errors or unparsable responses.
        """
        if not _PATH_RE.fullmatch(path.strip("/")):
            raise GameBananaError("invalid API path")
        url = f"{GB_API_BASE}/{path.lstrip('/')}"
        cache = self._cache
        use_cache = cache is not None and (cache_ttl or 0) > 0
        key = DiskCache.key_for(url, params) if use_cache else ""
        if cache is not None and use_cache:
            hit = cache.get(key, cache_ttl or 0)
            if hit is not None:
                parsed = _try_parse(hit)
                if parsed is not _INVALID:
                    return parsed
        try:
            body = self._fetch(url, params, MAX_JSON_BYTES, path)
        except NetworkError:
            if cache is not None and allow_stale:
                stale = cache.get(key or DiskCache.key_for(url, params), 0, allow_stale=True)
                if stale is not None:
                    parsed = _try_parse(stale)
                    if parsed is not _INVALID:
                        _LOG.info("Serving stale cache entry for %r", path)
                        return parsed
            raise
        parsed = _try_parse(body)
        if parsed is _INVALID:
            raise ApiError("Response is not valid JSON", status=200)
        if cache is not None and use_cache:
            cache.put(key, body)
        return parsed

    def get_bytes(
        self,
        url: str,
        *,
        cache_ttl: int | None = None,
        cancel: threading.Event | None = None,
    ) -> bytes:
        """
        Function: GameBananaClient.get_bytes
        Description: Downloads a small binary resource (preview image) from the
            GameBanana image host, with optional caching.

        Args:
            url (str): Absolute https URL on images.gamebanana.com.
            cache_ttl (int | None): Cache lifetime in seconds; None or 0 disables caching.
            cancel (threading.Event | None): If set (also during the download), the
                download is aborted, the connection closed and nothing is cached.

        Returns:
            bytes: The response body (at most 5 MiB).

        Raises:
            GameBananaError: If the URL is not an allowed image URL or the body is too large.
            NetworkError: On connection failure or timeout.
            ApiError: On HTTP errors.
            DownloadCancelled: If the cancel event was set before or during the download.
        """
        _check_image_url(url)
        _raise_if_cancelled(cancel)
        cache = self._cache
        use_cache = cache is not None and (cache_ttl or 0) > 0
        key = DiskCache.key_for(url, None) if use_cache else ""
        if cache is not None and use_cache:
            hit = cache.get(key, cache_ttl or 0)
            if hit is not None and len(hit) <= MAX_IMAGE_BYTES:
                return hit
        body = self._fetch(
            url, None, MAX_IMAGE_BYTES, urlsplit(url).path, redirects=False, cancel=cancel
        )
        _raise_if_cancelled(cancel)
        if cache is not None and use_cache:
            cache.put(key, body)
        return body

    def _fetch(
        self,
        url: str,
        params: Mapping[str, str | int] | None,
        limit: int,
        label: str,
        *,
        redirects: bool = True,
        cancel: threading.Event | None = None,
    ) -> bytes:
        """
        Function: GameBananaClient._fetch
        Description: Performs one rate-limited GET request, maps failures to domain
            errors and reads the body with a size limit. Logs only path, status
            and duration. More than MAX_REDIRECTS redirects end in BAD_REDIRECT.

        Args:
            url (str): Absolute request URL.
            params (Mapping[str, str | int] | None): Query parameters.
            limit (int): Maximum accepted body size in bytes.
            label (str): Path used for log messages.
            redirects (bool): Whether redirects are followed. Defaults to True.
            cancel (threading.Event | None): Optional cancellation flag. Defaults to None.

        Returns:
            bytes: The response body.

        Raises:
            NetworkError: On connection failure or timeout.
            ApiError: On HTTP errors, oversized responses or too many redirects
                (code BAD_REDIRECT).
            GameBananaError: If an image response is too large.
            DownloadCancelled: If the cancel event is set.
        """
        for _hop in range(MAX_REDIRECTS + 1):
            target = self._fetch_once(url, params, limit, label, follow=redirects, cancel=cancel)
            if isinstance(target, bytes):
                return target
            url = target
            params = None
        raise ApiError("Too many redirects", code="BAD_REDIRECT")

    def _fetch_once(
        self,
        url: str,
        params: Mapping[str, str | int] | None,
        limit: int,
        label: str,
        *,
        follow: bool,
        cancel: threading.Event | None = None,
    ) -> bytes | str:
        """
        Function: GameBananaClient._fetch_once
        Description: Performs a single rate-limited GET without automatic redirects.
            Returns the validated redirect target if one should be followed.

        Args:
            url (str): Absolute request URL.
            params (Mapping[str, str | int] | None): Query parameters.
            limit (int): Maximum accepted body size in bytes.
            label (str): Path used for log messages.
            follow (bool): Whether a redirect response may be followed.
            cancel (threading.Event | None): Optional cancellation flag, checked before the
                request, between chunks and watched while a read blocks. Defaults to None.

        Returns:
            bytes | str: The body, or the next URL if a valid redirect was received.

        Raises:
            NetworkError: On connection failure, timeout or exceeded read deadline.
            ApiError: On HTTP errors, bad redirects or oversized responses.
            GameBananaError: If a response is too large.
            DownloadCancelled: If the cancel event is set (not counted as a network error).
        """
        _raise_if_cancelled(cancel)
        self._limiter.acquire()
        _raise_if_cancelled(cancel)
        started = time.monotonic()
        try:
            resp = self._session.get(
                url,
                params=dict(params) if params else None,
                headers=self._headers,
                timeout=self.timeout,
                verify=True,
                stream=True,
                allow_redirects=False,
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            _LOG.warning("GET %r failed: %s", label, type(exc).__name__)
            raise NetworkError(
                f"Network failure: {type(exc).__name__}",
                user_hint="GameBanana cannot be reached.",
            ) from exc
        except requests.RequestException as exc:
            _LOG.warning("GET %r failed: %s", label, type(exc).__name__)
            raise NetworkError(f"Request failed: {type(exc).__name__}", retryable=False) from exc
        with resp:
            status = resp.status_code
            _LOG.info("GET %r -> %d in %.3fs", label, status, time.monotonic() - started)
            if follow and status in _REDIRECT_STATUSES:
                return _redirect_target(resp.headers.get("Location", ""), url)
            if status != 200:
                raise _map_status(resp, status, limit)
            declared = resp.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > limit:
                raise _too_large(limit)
            remaining = READ_DEADLINE - (time.monotonic() - started)
            if remaining <= 0:
                raise NetworkError("Read deadline exceeded")
            expired = threading.Event()

            def _on_deadline() -> None:
                """Marks the deadline as hit and aborts the blocked read."""
                expired.set()
                _abort_response(resp)

            watchdog = threading.Timer(remaining, _on_deadline)
            watchdog.daemon = True
            watchdog.start()
            finished = threading.Event()
            if cancel is not None:
                threading.Thread(
                    target=_watch_cancel,
                    args=(cancel, finished, resp),
                    name="gb-cancel-watch",
                    daemon=True,
                ).start()
            chunks: list[bytes] = []
            size = 0
            try:
                for chunk in resp.iter_content(_CHUNK):
                    _raise_if_cancelled(cancel)
                    size += len(chunk)
                    if size > limit:
                        raise _too_large(limit)
                    if expired.is_set() or time.monotonic() - started > READ_DEADLINE:
                        raise NetworkError("Read deadline exceeded")
                    chunks.append(chunk)
            except (requests.ConnectionError, requests.Timeout) as exc:
                _raise_if_cancelled(cancel)
                if expired.is_set():
                    raise NetworkError("Read deadline exceeded") from exc
                raise NetworkError(f"Network failure: {type(exc).__name__}") from exc
            except requests.RequestException as exc:
                _raise_if_cancelled(cancel)
                if expired.is_set():
                    raise NetworkError("Read deadline exceeded") from exc
                raise NetworkError(
                    f"Request failed: {type(exc).__name__}", retryable=False
                ) from exc
            except (AttributeError, ValueError, OSError) as exc:
                # A read cut off by the watchdog may fail with low-level errors.
                _raise_if_cancelled(cancel)
                if expired.is_set():
                    raise NetworkError("Read deadline exceeded") from exc
                raise
            finally:
                watchdog.cancel()
                finished.set()
            _raise_if_cancelled(cancel)
            if expired.is_set():
                raise NetworkError("Read deadline exceeded")
            return b"".join(chunks)


def _raise_if_cancelled(cancel: threading.Event | None) -> None:
    """
    Function: _raise_if_cancelled
    Description: Raises DownloadCancelled if the optional cancel event is set.

    Args:
        cancel (threading.Event | None): Cancellation flag or None.

    Returns:
        None

    Raises:
        DownloadCancelled: If the event is set.
    """
    if cancel is not None and cancel.is_set():
        raise DownloadCancelled("Download cancelled")


def _watch_cancel(
    cancel: threading.Event, finished: threading.Event, resp: requests.Response
) -> None:
    """
    Function: _watch_cancel
    Description: Helper thread body: aborts a blocked read of the response as soon as the
        cancel event is set, and ends when the download is finished.

    Args:
        cancel (threading.Event): Cancellation flag of the caller.
        finished (threading.Event): Set by the reader when the download ended.
        resp (requests.Response): The streaming response to abort.

    Returns:
        None
    """
    while not finished.is_set():
        if cancel.wait(0.05):
            if not finished.is_set():
                _abort_response(resp)
            return


def _abort_response(resp: requests.Response) -> None:
    """
    Function: _abort_response
    Description: Aborts a streaming response from another thread. A plain
        close() does not wake a read blocked in recv(), so the underlying
        socket is shut down (best effort, private urllib3 attributes). The
        response itself is NOT closed here: closing from this thread races with
        the blocked read; the reading thread closes it when the read fails.

    Args:
        resp (requests.Response): The response to abort.

    Returns:
        None
    """
    global _SOCKET_CHAIN_LOGGED  # noqa: PLW0603 - log the missing chain only once
    try:
        raw: Any = resp.raw
        raw._fp.fp.raw._sock.shutdown(socket.SHUT_RDWR)
    except AttributeError:
        if not _SOCKET_CHAIN_LOGGED:
            _SOCKET_CHAIN_LOGGED = True
            _LOG.debug(
                "Socket chain of the response not found; "
                "deadline relies on the per-chunk check and the socket timeout"
            )
    except (OSError, ValueError):
        pass


def _redirect_target(location: str, base: str) -> str:
    """
    Function: _redirect_target
    Description: Resolves and validates a redirect target; only https on
        gamebanana.com without credentials or odd ports is accepted.

    Args:
        location (str): Value of the Location header.
        base (str): URL of the response that carried the header.

    Returns:
        str: The absolute, validated target URL.

    Raises:
        ApiError: With code BAD_REDIRECT if the target is not allowed.
    """
    if not location:
        raise ApiError("Redirect without target", code="BAD_REDIRECT")
    try:
        target = urljoin(base, location)
        parts = urlsplit(target)
        port = parts.port
    except ValueError as exc:
        raise ApiError("Malformed redirect target", code="BAD_REDIRECT") from exc
    if (
        parts.scheme != "https"
        or parts.hostname not in _API_HOSTS
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
    ):
        raise ApiError("Redirect target not allowed", code="BAD_REDIRECT")
    return target


_INVALID: Any = object()


def _too_large(limit: int) -> GameBananaError:
    """
    Function: _too_large
    Description: Builds the error for a response exceeding the size limit.

    Args:
        limit (int): The exceeded limit in bytes.

    Returns:
        GameBananaError: Error to raise.
    """
    return GameBananaError(f"Response exceeds {limit} bytes")


def _try_parse(data: bytes) -> Any:
    """
    Function: _try_parse
    Description: Parses JSON bytes without raising.

    Args:
        data (bytes): Raw JSON document.

    Returns:
        Any: The parsed value, or the _INVALID sentinel if parsing failed.
    """
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        return _INVALID


def _check_image_url(url: str) -> None:
    """
    Function: _check_image_url
    Description: Verifies that a URL points to the GameBanana image host via https.

    Args:
        url (str): URL to check.

    Returns:
        None

    Raises:
        GameBananaError: If scheme, host, port or credentials are not allowed.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise GameBananaError("Image URL is malformed") from exc
    if (
        parts.scheme != "https"
        or parts.hostname != IMAGE_HOST
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
    ):
        raise GameBananaError("Image URL is not allowed")


def _map_status(resp: requests.Response, status: int, limit: int) -> ApiError:
    """
    Function: _map_status
    Description: Converts a non-200 HTTP response into an ApiError.

    Args:
        resp (requests.Response): The response (body not yet consumed).
        status (int): HTTP status code.
        limit (int): Maximum number of body bytes inspected for an error code.

    Returns:
        ApiError: The mapped error.
    """
    if status in (403, 429):
        return ApiError(
            f"Rate limited or forbidden (HTTP {status})",
            status=status,
            code="RATE_LIMITED",
            retryable=True,
            user_hint="GameBanana is limiting requests. Try again in a moment.",
        )
    if status >= 500:
        return ApiError(f"Server error (HTTP {status})", status=status, retryable=True)
    code: str | None = None
    if 400 <= status < 500:
        try:
            raw = resp.raw.read(min(limit, 64 * 1024), decode_content=True)
            data = json.loads(raw)
            value = data.get("_sErrorCode") if isinstance(data, dict) else None
            if isinstance(value, str) and 0 < len(value) <= 64:
                code = value
        except (ValueError, RecursionError, OSError, AttributeError, requests.RequestException):
            code = None
    return ApiError(f"HTTP error {status}", status=status, code=code)
