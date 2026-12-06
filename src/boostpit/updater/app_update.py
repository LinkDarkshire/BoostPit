"""Notice about a newer application release (FA-42, docs/ARCHITEKTUR.md section 5.1, ADR-056).

Only checks the GitHub releases API of the repository and reports the result. Only
releases that carry an own package asset count; tags of the former product are ignored. It never
downloads or runs an update; the user is pointed to the release page instead.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests
from requests.cookies import RequestsCookieJar

from boostpit.constants import APP_NAME, APP_VERSION, RELEASES_URL, UPDATE_URL, USER_AGENT

_LOG = logging.getLogger(__name__)

ALLOWED_HOSTS = frozenset({"api.github.com"})
# Release assets live on github.com and are redirected to GitHub's CDN hosts
# (objects.githubusercontent.com historically, release-assets.githubusercontent.com
# since 2025). No other host is accepted.
DOWNLOAD_HOSTS = frozenset(
    {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)
MAX_ASSET_BYTES = 500 * 1024**2
MAX_CHECKSUM_BYTES = 4096
_ASSET_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,99}")
_SHA256_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{64}(?![0-9A-Fa-f])")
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
        version (str): Release tag as published, for example "v0.4.0".
        url (str): Fixed release page the user is pointed to.
    """

    version: str
    url: str


def is_newer_version(local: str | None, remote: str | None) -> bool:
    """
    Function: is_newer_version
    Description: Tells whether the remote version is newer than the local one.
        A leading "v" is tolerated, a pre-release or build suffix ("-beta", "+build")
        is cut off ("v0.4.0-beta" is read as 0.4.0) and missing parts count as zero.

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
            value (str): Version text such as "v0.4.0-beta".

        Returns:
            list[int]: The numeric parts.
        """
        core = re.split(r"[-+]", str(value), maxsplit=1)[0]
        cleaned = re.sub(r"[^0-9.]", "", core)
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


def _is_allowed_url(url: str, hosts: frozenset[str] | None = None) -> bool:
    """
    Function: _is_allowed_url
    Description: Checks that a URL is plain https on an allowed host.

    Args:
        url (str): URL to check.
        hosts (frozenset[str] | None): Allowed host names; defaults to ALLOWED_HOSTS.

    Returns:
        bool: True if scheme, host, port and credentials are acceptable.
    """
    allowed = ALLOWED_HOSTS if hosts is None else hosts
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname in allowed
            and parts.port in (None, 443)
            and parts.username is None
        )
    except ValueError:
        return False


def is_allowed_download_url(url: str) -> bool:
    """
    Function: is_allowed_download_url
    Description: Checks that a release asset URL is https on a GitHub download host.

    Args:
        url (str): URL taken from the release data.

    Returns:
        bool: True if the URL may be downloaded.
    """
    return _is_allowed_url(url, DOWNLOAD_HOSTS)


_WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(0, 10)}
    | {f"LPT{i}" for i in range(0, 10)}
)


def safe_asset_name(name: object) -> str | None:
    """
    Function: safe_asset_name
    Description: Reduces a release asset name to a harmless file name. Directory parts
        (both separators) are dropped and the rest must match a strict whitelist and
        end in .zip, so no traversal, absolute path or drive prefix can survive.
        Reserved Windows device names (CON, NUL, COM1, ... also with extension) are rejected.

    Args:
        name (object): Asset name from the release data (untrusted).

    Returns:
        str | None: The safe file name, or None if the name is unacceptable.
    """
    if not isinstance(name, str):
        _LOG.warning("Update asset: name is not a string")
        return None
    base = PureWindowsPath(name).name
    if not _ASSET_NAME_RE.fullmatch(base) or ".." in base or not base.lower().endswith(".zip"):
        _LOG.warning("Update asset: unacceptable asset name rejected")
        return None
    if base.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_DEVICE_NAMES:
        _LOG.warning("Update asset: reserved Windows device name rejected")
        return None
    return base


def _read_limited(resp: requests.Response, limit: int = MAX_RESPONSE_BYTES) -> bytes | None:
    """
    Function: _read_limited
    Description: Reads a response body but gives up above the limit.

    Args:
        resp (requests.Response): Streamed response.
        limit (int): Maximum number of bytes. Defaults to MAX_RESPONSE_BYTES.

    Returns:
        bytes | None: The body, or None (logged) if it is too large.
    """
    declared = resp.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > limit:
        _LOG.warning("Update check: declared response size exceeds the limit")
        return None
    chunks: list[bytes] = []
    size = 0
    for chunk in resp.iter_content(_CHUNK):
        size += len(chunk)
        if size > limit:
            _LOG.warning("Update check: response body exceeds the limit")
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _open_following_redirects(
    sess: requests.Session, url: str, hosts: frozenset[str] | None = None
) -> requests.Response | None:
    """
    Function: _open_following_redirects
    Description: Requests a URL and manually follows at most MAX_REDIRECTS redirects.
        Every target must pass _is_allowed_url before a request is sent to it.
        An empty Location or a redirect to the same URL ends the chain at once.

    Args:
        sess (requests.Session): Session used for all requests.
        url (str): Initial, already validated URL.
        hosts (frozenset[str] | None): Allowed hosts; defaults to ALLOWED_HOSTS.

    Returns:
        requests.Response | None: The open streamed 200 response (caller must close it),
            or None (reason logged) on HTTP error, bad redirect or too many redirects.

    Raises:
        requests.RequestException: On network errors.
    """
    current = url
    for hops in range(MAX_REDIRECTS + 1):
        resp = sess.get(current, timeout=TIMEOUT, stream=True, verify=True, allow_redirects=False)
        if resp.status_code in _REDIRECT_CODES:
            location = resp.headers.get("Location", "").strip()
            resp.close()
            if hops == MAX_REDIRECTS:
                _LOG.warning("Update check: too many redirects")
                return None
            if not location:
                _LOG.warning("Update check: redirect without Location ignored")
                return None
            target = urljoin(current, location)
            if target == current:
                _LOG.warning("Update check: redirect to the same URL ignored")
                return None
            if not _is_allowed_url(target, hosts):
                _LOG.warning("Update check: redirect to a disallowed target ignored")
                return None
            current = target
            continue
        if resp.status_code != 200:
            resp.close()
            _LOG.info("Update check: HTTP %d", resp.status_code)
            return None
        return resp
    return None  # pragma: no cover - loop always returns


def _fetch_following_redirects(
    sess: requests.Session,
    url: str,
    hosts: frozenset[str] | None = None,
    limit: int = MAX_RESPONSE_BYTES,
) -> bytes | None:
    """
    Function: _fetch_following_redirects
    Description: Fetches a URL with checked manual redirects and returns the
        size-limited body.

    Args:
        sess (requests.Session): Session used for all requests.
        url (str): Initial, already validated URL.
        hosts (frozenset[str] | None): Allowed hosts; defaults to ALLOWED_HOSTS.
        limit (int): Maximum body size in bytes. Defaults to MAX_RESPONSE_BYTES.

    Returns:
        bytes | None: The response body, or None (reason logged where it arises).

    Raises:
        requests.RequestException: On network errors.
    """
    resp = _open_following_redirects(sess, url, hosts)
    if resp is None:
        return None
    with resp:
        return _read_limited(resp, limit)


def fetch_release_data(session: requests.Session | None = None) -> dict[str, Any] | None:
    """
    Function: fetch_release_data
    Description: Fetches the latest release JSON (including the asset list) through
        the hardened client. Failures are logged and yield None.

    Args:
        session (requests.Session | None): Session to use; a hardened one is created if None.

    Returns:
        dict[str, Any] | None: The release object, or None on any failure.
    """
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
        return None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _LOG.info("Update check: invalid JSON")
        return None
    if not isinstance(data, dict):
        _LOG.info("Update check: unexpected JSON structure")
        return None
    return data


def _find_checksum(assets: list[Any], asset_name: str) -> str | None:
    """
    Function: _find_checksum
    Description: Looks for the download URL of a published checksum file
        (<asset>.sha256) in the asset list.

    Args:
        assets (list[Any]): Asset objects of the release.
        asset_name (str): Safe name of the archive.

    Returns:
        str | None: URL of the checksum asset, or None if none is published.
    """
    wanted = f"{asset_name}.sha256".lower()
    for asset in assets:
        if isinstance(asset, dict) and str(asset.get("name", "")).lower() == wanted:
            url = asset.get("browser_download_url")
            return url if isinstance(url, str) else None
    return None


def fetch_expected_sha256(
    sess: requests.Session, assets: list[Any], asset_name: str
) -> tuple[bool, str | None]:
    """
    Function: fetch_expected_sha256
    Description: Determines the published SHA-256 of an archive. Policy: if the release
        publishes no <asset>.sha256 file, the update proceeds without verification
        (current releases do not ship one; a WARNING is logged). If a checksum file is
        published but cannot be fetched or parsed, the update must be aborted.

    Args:
        sess (requests.Session): Session used for the checksum request.
        assets (list[Any]): Asset objects of the release.
        asset_name (str): Safe name of the archive.

    Returns:
        tuple[bool, str | None]: (ok, digest). ok=False means abort; digest is the
            lowercase hex SHA-256, or None if none is published.
    """
    url = _find_checksum(assets, asset_name)
    if url is None:
        _LOG.warning("Update asset: no SHA-256 checksum published, integrity not verified")
        return True, None
    if not is_allowed_download_url(url):
        _LOG.warning("Update asset: checksum URL not allowed")
        return False, None
    try:
        body = _fetch_following_redirects(sess, url, DOWNLOAD_HOSTS, MAX_CHECKSUM_BYTES)
    except requests.RequestException as exc:
        _LOG.warning("Update asset: checksum download failed: %s", type(exc).__name__)
        return False, None
    if body is None:
        return False, None
    match = _SHA256_RE.search(body.decode("utf-8", errors="replace"))
    if match is None:
        _LOG.warning("Update asset: checksum file has no valid SHA-256")
        return False, None
    return True, match.group(0).lower()


def download_asset(
    sess: requests.Session,
    url: str,
    dest: Path,
    expected_sha256: str | None = None,
    max_bytes: int = MAX_ASSET_BYTES,
    progress: Callable[[int], None] | None = None,
) -> bool:
    """
    Function: download_asset
    Description: Downloads a release asset to a file. Only GitHub download hosts are
        accepted (redirects checked manually), the size is limited and an optional
        SHA-256 is verified. On any failure the partial file is removed.

    Args:
        sess (requests.Session): Session used for the requests.
        url (str): Asset URL from the release data (untrusted).
        dest (Path): Target file; its parent directory must exist.
        expected_sha256 (str | None): Lowercase hex digest to verify, or None to skip.
        max_bytes (int): Maximum size in bytes. Defaults to MAX_ASSET_BYTES.
        progress (Callable[[int], None] | None): Receives percent (0-100) if the size is known.

    Returns:
        bool: True if the file was fully downloaded and verified.

    Raises:
        requests.RequestException: On network errors.
        OSError: If the target file cannot be written.
    """
    if not is_allowed_download_url(url):
        _LOG.warning("Update asset: download URL not allowed")
        return False
    resp = _open_following_redirects(sess, url, DOWNLOAD_HOSTS)
    if resp is None:
        return False
    digest = hashlib.sha256()
    ok = False
    try:
        with resp:
            declared = resp.headers.get("Content-Length", "")
            total = int(declared) if declared.isdigit() else 0
            if total > max_bytes:
                _LOG.warning("Update asset: declared size exceeds the limit")
                return False
            size = 0
            with dest.open("wb") as handle:
                for chunk in resp.iter_content(_CHUNK):
                    size += len(chunk)
                    if size > max_bytes:
                        _LOG.warning("Update asset: download exceeds the size limit")
                        return False
                    handle.write(chunk)
                    digest.update(chunk)
                    if progress is not None and total > 0:
                        progress(min(100, size * 100 // total))
        if expected_sha256 is not None and digest.hexdigest() != expected_sha256.lower():
            _LOG.warning("Update asset: SHA-256 mismatch, file discarded")
            return False
        ok = True
        return True
    finally:
        if not ok:
            dest.unlink(missing_ok=True)


def _platform_asset_re(version: str) -> re.Pattern[str]:
    """
    Function: _platform_asset_re
    Description: Builds the asset name pattern of the current platform for one
        version: <app>-<version>-x86_64.AppImage on Linux and
        <app>-<version>-windows*.zip on Windows (ADR-056).

    Args:
        version (str): Version without prefix, for example "0.2.0".

    Returns:
        re.Pattern[str]: Pattern that must match the complete asset name.
    """
    ver = re.escape(version)
    name = re.escape(APP_NAME)
    if sys.platform.startswith("win"):
        return re.compile(rf"{name}-{ver}-windows[A-Za-z0-9._+\-]*\.zip")
    return re.compile(rf"{name}-{ver}-x86_64\.AppImage")


def has_boostpit_asset(data: Mapping[str, Any], tag: str) -> bool:
    """
    Function: has_boostpit_asset
    Description: Tells whether a release carries a package asset of the application naming
        scheme for the current platform and the version of its tag (ADR-056). Old
        Releases of the former product have no such asset.

    Args:
        data (Mapping[str, Any]): Release object from the GitHub API (untrusted).
        tag (str): Validated release tag, for example "v0.2.0".

    Returns:
        bool: True if a matching asset exists.
    """
    assets = data.get("assets")
    if not isinstance(assets, list):
        return False
    pattern = _platform_asset_re(tag[1:] if tag[:1] in "vV" else tag)
    return any(
        isinstance(asset, dict)
        and isinstance(asset.get("name"), str)
        and pattern.fullmatch(asset["name"]) is not None
        for asset in assets
    )


def check_latest_release(
    session: requests.Session | None = None, current: str = APP_VERSION
) -> ReleaseInfo | None:
    """
    Function: check_latest_release
    Description: Asks the GitHub API for the latest release and returns it if it is an
        application release (package asset of the naming scheme, ADR-056) and newer
        than the running version. Every failure (offline, HTTP
        error, bad data) is only logged and yields None.

    Args:
        session (requests.Session | None): Session to use; a hardened one is created if None.
        current (str): Running version. Defaults to the application version.

    Returns:
        ReleaseInfo | None: The newer release, or None if there is none or the check failed.
    """
    if not _is_allowed_url(UPDATE_URL):  # pragma: no cover - constant guard
        return None
    data = fetch_release_data(session)
    if data is None:
        return None
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag):
        _LOG.info("Update check: missing or invalid tag")
        return None
    if not has_boostpit_asset(data, tag):
        _LOG.info("Update check: latest release has no matching package asset")
        return None
    if not is_newer_version(current, tag):
        return None
    return ReleaseInfo(version=tag, url=RELEASES_URL)
