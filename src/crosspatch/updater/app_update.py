"""Notice about a newer CrossPatch release (FA-42, docs/ARCHITEKTUR.md section 5.1).

Only checks the GitHub releases API of the fork and reports the result. It never
downloads or runs an update; the user is pointed to the release page instead.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests
from requests.cookies import RequestsCookieJar

from crosspatch.constants import APP_VERSION, RELEASES_URL, UPDATE_URL, USER_AGENT

_LOG = logging.getLogger(__name__)

ALLOWED_HOSTS = frozenset({"api.github.com"})
TIMEOUT = (5.0, 10.0)
MAX_RESPONSE_BYTES = 1024**2
MAX_REDIRECTS = 3
_REDIRECT_CODES = frozenset({301, 302, 307, 308})
_CHUNK = 16 * 1024
_TAG_RE = re.compile(r"[A-Za-z0-9._+\-]{1,64}")
DISABLE_ENV = "BOOSTPIT_DISABLE_UPDATES"


@dataclass(frozen=True)
class ReleaseInfo:
    """
    Class: ReleaseInfo
    Description: A newer release of the application.

    Attributes:
        version (str): Release tag as published, for example "v3.4.0".
        url (str): Fixed release page the user is pointed to.
    """

    version: str
    url: str


def is_newer_version(local: str | None, remote: str | None) -> bool:
    """
    Function: is_newer_version
    Description: Tells whether the remote version is newer than the local one.
        Same rules as the original app: every character except digits and dots is dropped
        ("v3.4.0-beta" is read as 3.4.0) and missing parts count as zero.

    Args:
        local (str | None): Installed version.
        remote (str | None): Version of the release.

    Returns:
        bool: True only if remote is strictly greater than local.
    """

    def to_nums(value: str) -> list[int]:
        """
        Function: to_nums
        Description: Converts a version string into a list of integers.

        Args:
            value (str): Version text such as "v3.4.0-beta".

        Returns:
            list[int]: The numeric parts.
        """
        cleaned = re.sub(r"[^0-9.]", "", str(value))
        return [int(part) for part in cleaned.split(".") if part.isdigit()]

    lv, rv = to_nums(local or "0"), to_nums(remote or "0")
    length = max(len(lv), len(rv))
    lv += [0] * (length - len(lv))
    rv += [0] * (length - len(rv))
    return rv > lv


def updates_enabled(cfg: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> bool:
    """
    Function: updates_enabled
    Description: Decides whether the update check may run: the setting
        check_app_updates must not be false and BOOSTPIT_DISABLE_UPDATES must not be "1".

    Args:
        cfg (Mapping[str, Any]): Application configuration.
        environ (Mapping[str, str] | None): Environment to read; defaults to os.environ.

    Returns:
        bool: True if the check is allowed.
    """
    env = os.environ if environ is None else environ
    if env.get(DISABLE_ENV) == "1":
        return False
    return cfg.get("check_app_updates", True) is not False


def create_session() -> requests.Session:
    """
    Function: create_session
    Description: Creates a hardened session for the update check: no cookies,
        no environment proxies/netrc, fixed User-Agent.

    Args:
        None

    Returns:
        requests.Session: The prepared session.
    """
    session = requests.Session()
    session.trust_env = False
    jar = RequestsCookieJar()
    jar.set_policy(DefaultCookiePolicy(allowed_domains=[]))
    session.cookies = jar
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    return session


def _is_allowed_url(url: str) -> bool:
    """
    Function: _is_allowed_url
    Description: Checks that a URL is plain https on an allowed host.

    Args:
        url (str): URL to check.

    Returns:
        bool: True if scheme, host, port and credentials are acceptable.
    """
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname in ALLOWED_HOSTS
            and parts.port in (None, 443)
            and parts.username is None
        )
    except ValueError:
        return False


def _read_limited(resp: requests.Response) -> bytes | None:
    """
    Function: _read_limited
    Description: Reads a response body but gives up above MAX_RESPONSE_BYTES.

    Args:
        resp (requests.Response): Streamed response.

    Returns:
        bytes | None: The body, or None if it is too large.
    """
    declared = resp.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
        return None
    chunks: list[bytes] = []
    size = 0
    for chunk in resp.iter_content(_CHUNK):
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _fetch_following_redirects(sess: requests.Session, url: str) -> bytes | None:
    """
    Function: _fetch_following_redirects
    Description: Fetches a URL and manually follows at most MAX_REDIRECTS redirects.
        Every target must pass _is_allowed_url before a request is sent to it.

    Args:
        sess (requests.Session): Session used for all requests.
        url (str): Initial, already validated URL.

    Returns:
        bytes | None: The response body, or None on HTTP error, forbidden redirect
            target, too many redirects or oversized body.

    Raises:
        requests.RequestException: On network errors.
    """
    current = url
    for hops in range(MAX_REDIRECTS + 1):
        resp = sess.get(current, timeout=TIMEOUT, stream=True, verify=True, allow_redirects=False)
        with resp:
            if resp.status_code in _REDIRECT_CODES:
                if hops == MAX_REDIRECTS:
                    _LOG.warning("Update check: too many redirects")
                    return None
                target = urljoin(current, resp.headers.get("Location", ""))
                if not _is_allowed_url(target):
                    _LOG.warning("Update check: redirect to a disallowed target ignored")
                    return None
                current = target
                continue
            if resp.status_code != 200:
                _LOG.info("Update check: HTTP %d", resp.status_code)
                return None
            return _read_limited(resp)
    return None  # pragma: no cover - loop always returns


def check_latest_release(
    session: requests.Session | None = None, current: str = APP_VERSION
) -> ReleaseInfo | None:
    """
    Function: check_latest_release
    Description: Asks the GitHub API for the latest release of the fork and returns
        it if it is newer than the running version. Every failure (offline, HTTP
        error, bad data) is only logged and yields None.

    Args:
        session (requests.Session | None): Session to use; a hardened one is created if None.
        current (str): Running version. Defaults to the application version.

    Returns:
        ReleaseInfo | None: The newer release, or None if there is none or the check failed.
    """
    if not _is_allowed_url(UPDATE_URL):  # pragma: no cover - constant guard
        return None
    own = session is None
    sess = create_session() if session is None else session
    try:
        body = _fetch_following_redirects(sess, UPDATE_URL)
    except requests.RequestException as exc:
        _LOG.info("Update check failed: %s", type(exc).__name__)
        return None
    finally:
        if own:
            sess.close()
    if body is None:
        _LOG.info("Update check: response too large")
        return None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _LOG.info("Update check: invalid JSON")
        return None
    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag):
        _LOG.info("Update check: missing or invalid tag")
        return None
    if not is_newer_version(current, tag):
        return None
    return ReleaseInfo(version=tag, url=RELEASES_URL)
