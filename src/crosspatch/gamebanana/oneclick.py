"""1-Click (`crosspatch:`) URL parsing and validation (docs/ARCHITEKTUR.md section 6, ADR-013).

Pure Python, no Qt. All input originates from a web browser and is untrusted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from crosspatch.errors import OneClickUrlError

ONECLICK_KNOWN_TYPES: tuple[str, ...] = ("Mod", "Sound", "Wip", "Spray", "Map", "Gui", "Tool")
ONECLICK_INSTALLABLE_TYPES: tuple[str, ...] = ("Mod", "Sound", "Wip")
ONECLICK_FILE_EXTENSIONS: tuple[str, ...] = ("zip", "7z", "rar")

_SCHEME = "crosspatch:"
_DEFAULT_EXT = "zip"
_GB_HOSTS = frozenset({"gamebanana.com", "www.gamebanana.com"})
_FILES_HOST = "files.gamebanana.com"
_DL_PATH = re.compile(r"/(mmdl|dl)/([0-9]+)")
_ITEM_ID = re.compile(r"[0-9]{1,10}")
_PAGE_PATH = re.compile(r"/(mods|wips|sounds|sprays|maps|guis|tools)/([0-9]{1,10})/?")
_DOUBLED_PREFIX = re.compile(r"(?i)https://(?:www\.)?gamebanana\.com/(?=https://)")
_FILES_PATH = re.compile(r"[A-Za-z0-9._/%-]+")
_ENCODED_DOT_SLASH = re.compile(r"(?i)%2[ef]")
MAX_URL_LENGTH = 2048
_CONTROL_CHARS = re.compile(r"[\x00-\x20\x7f]")
_TYPE_BY_LOWER = {t.lower(): t for t in ONECLICK_KNOWN_TYPES}
_TYPE_BY_PLURAL = {t.lower() + "s": t for t in ONECLICK_KNOWN_TYPES}

_HINT_GENERIC = "This link is not a valid CrossPatch install link."
_HINT_HOST = "Only downloads from GameBanana can be installed."
_HINT_TYPE = "This item type cannot be installed as a mod."
_HINT_UNKNOWN_TYPE = "This link points to an unknown GameBanana item type."


@dataclass(frozen=True)
class SchemaInstallRequest:
    """
    Class: SchemaInstallRequest
    Description: Parsed Format A link (GameBanana 1-Click button).

    Attributes:
        download_url (str): Validated https download URL.
        item_type (str): Normalised item type, for example "Sound".
        item_id (int): GameBanana item ID.
        file_ext (str): Lower-case archive extension (zip, 7z, rar).
        file_id (int | None): File ID taken from /mmdl/<id> or /dl/<id>, else None.
        page_url (str): Item page URL, built exactly like v1.1.5.
    """

    download_url: str
    item_type: str
    item_id: int
    file_ext: str
    file_id: int | None
    page_url: str


@dataclass(frozen=True)
class PageInstallRequest:
    """
    Class: PageInstallRequest
    Description: Parsed Format B link (crosspatch://install?url=<page url>).

    Attributes:
        page_url (str): Normalised GameBanana item page URL.
        item_type (str): Normalised singular item type.
        item_id (int): GameBanana item ID.
    """

    page_url: str
    item_type: str
    item_id: int


OneClickRequest = SchemaInstallRequest | PageInstallRequest


def _fail(message: str, hint: str = _HINT_GENERIC) -> OneClickUrlError:
    """
    Function: _fail
    Description: Builds an OneClickUrlError with a user hint.

    Args:
        message (str): English log message.
        hint (str): Plain-language hint for the user.

    Returns:
        OneClickUrlError: The error, ready to be raised.
    """
    return OneClickUrlError(message, user_hint=hint)


FILECACHE_HOST_RE = re.compile(r"filecache[0-9]{1,3}\.gamebanana\.com")


def _split_host_path(url: str) -> tuple[str, str, str, str, str] | None:
    """
    Function: _split_host_path
    Description: Splits a URL into scheme, netloc, path, query and fragment,
        rejecting control characters, whitespace and malformed input.

    Args:
        url (str): URL to split.

    Returns:
        tuple[str, str, str, str, str] | None: Components (netloc lower-cased),
            or None if the URL is unusable.
    """
    if _CONTROL_CHARS.search(url) or "\\" in url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return parts.scheme.lower(), parts.netloc.lower(), parts.path, parts.query, parts.fragment


def _is_safe_files_path(path: str, query: str, fragment: str) -> bool:
    """
    Function: _is_safe_files_path
    Description: Checks the path of a files.gamebanana.com or filecacheNN URL:
        only [A-Za-z0-9._/%-], no query or fragment, no encoded dot or slash
        (%2e, %2f), no empty, "." or ".." segment before or after percent-decoding and no
        backslash or control character after decoding.

    Args:
        path (str): URL path.
        query (str): URL query.
        fragment (str): URL fragment.

    Returns:
        bool: True if the path is acceptable.
    """
    if query or fragment or not path or path == "/":
        return False
    if _FILES_PATH.fullmatch(path) is None or _ENCODED_DOT_SLASH.search(path):
        return False
    decoded = unquote(path)
    if "\\" in decoded or _CONTROL_CHARS.search(decoded.replace(" ", "")):
        return False
    for segments in (path.split("/")[1:], decoded.split("/")[1:]):
        if any(seg in ("", ".", "..") for seg in segments):
            return False
    return True


def is_allowed_download_url(url: str, *, redirect: bool = False) -> bool:
    """
    Function: is_allowed_download_url
    Description: Checks that a download URL is https and points to GameBanana
        (/mmdl/<id> or /dl/<id> on gamebanana.com / www.gamebanana.com, or
        a restricted path on files.gamebanana.com, see _is_safe_files_path).
        Hosts filecacheNN.gamebanana.com (ARCHITECTURE 5.9.5, ADR-033) are
        accepted only as redirect targets.

    Args:
        url (str): URL to check.
        redirect (bool): True if the URL is a redirect target (hop >= 1);
            only then filecache hosts are allowed. Defaults to False.

    Returns:
        bool: True if the URL may be downloaded.
    """
    split = _split_host_path(url) if isinstance(url, str) else None
    if split is None:
        return False
    scheme, netloc, path, query, fragment = split
    if scheme != "https":
        return False
    if netloc == _FILES_HOST or (redirect and FILECACHE_HOST_RE.fullmatch(netloc)):
        return _is_safe_files_path(path, query, fragment)
    if netloc in _GB_HOSTS:
        return _DL_PATH.fullmatch(path) is not None and not query and not fragment
    return False


def parse_gb_page_url(url: str) -> tuple[str, int] | None:
    """
    Function: parse_gb_page_url
    Description: Extracts item type and ID from a GameBanana item page URL
        (https://gamebanana.com/<plural>/<id>). Replaces the legacy
        get_gb_item_details_from_url. Exactly one leading
        "https://(www.)gamebanana.com/" in front of an absolute https URL is
        tolerated, because v1.1.5 stored such doubled mod_page values.

    Args:
        url (str): Page URL; query and fragment are ignored.

    Returns:
        tuple[str, int] | None: (singular item type, item id), or None if the
            URL is not a valid GameBanana item page.
    """
    if not isinstance(url, str):
        return None
    text = _DOUBLED_PREFIX.sub("", url.strip(), count=1)
    split = _split_host_path(text)
    if split is None:
        return None
    scheme, netloc, path, _query, _fragment = split
    if scheme != "https" or netloc not in _GB_HOSTS:
        return None
    match = _PAGE_PATH.fullmatch(path)
    if match is None:
        return None
    return _TYPE_BY_PLURAL[match.group(1)], int(match.group(2))


def _normalize_type(raw: str) -> str:
    """
    Function: _normalize_type
    Description: Normalises an item type and ensures it may be installed.

    Args:
        raw (str): Item type as found in the link.

    Returns:
        str: Canonical type spelling (for example "Mod").

    Raises:
        OneClickUrlError: If the type is unknown or not installable.
    """
    item_type = _TYPE_BY_LOWER.get(raw.lower())
    if item_type is None:
        raise _fail("Unknown item type in 1-Click URL", _HINT_UNKNOWN_TYPE)
    if item_type not in ONECLICK_INSTALLABLE_TYPES:
        raise _fail(f"Item type {item_type} is not installable", _HINT_TYPE)
    return item_type


def _parse_page(url: str) -> PageInstallRequest:
    """
    Function: _parse_page
    Description: Parses the page URL carried by a Format B link.

    Args:
        url (str): Raw or percent-decoded page URL.

    Returns:
        PageInstallRequest: The validated request.

    Raises:
        OneClickUrlError: If the URL is not an installable GameBanana page.
    """
    if re.match(r"(?i)https?%3a", url):
        url = unquote(url)
    parsed = parse_gb_page_url(url)
    if parsed is None:
        raise _fail("Invalid page URL in 1-Click URL", _HINT_HOST)
    item_type, item_id = parsed
    _normalize_type(item_type)
    return PageInstallRequest(
        page_url=f"https://gamebanana.com/{item_type.lower()}s/{item_id}",
        item_type=item_type,
        item_id=item_id,
    )


def _parse_schema(rest: str) -> SchemaInstallRequest:
    """
    Function: _parse_schema
    Description: Parses and validates the body of a Format A link.

    Args:
        rest (str): Text after the "crosspatch:" scheme.

    Returns:
        SchemaInstallRequest: The validated request.

    Raises:
        OneClickUrlError: If the body is malformed or fails validation.
    """
    if rest.startswith("//") and rest[2:].lower().startswith("http"):
        rest = rest[2:]
    rest = re.sub(r"(?i)^(https?)(?::/{0,1}|/{1,2})(?=[^/])", r"\1://", rest)
    if re.match(r"(?i)https?%3a", rest):
        rest = unquote(rest)
    rest = rest.rstrip("/")
    parts = rest.split(",")
    if len(parts) < 3:
        raise _fail("Too few parts in 1-Click URL")
    download_url, raw_type, raw_id = parts[0], parts[1], parts[2]
    file_ext = parts[3].lower() if len(parts) > 3 else _DEFAULT_EXT
    if not is_allowed_download_url(download_url):
        raise _fail("Download URL is not allowed", _HINT_HOST)
    item_type = _normalize_type(raw_type)
    if _ITEM_ID.fullmatch(raw_id) is None:
        raise _fail("Invalid item id in 1-Click URL")
    if file_ext not in ONECLICK_FILE_EXTENSIONS:
        raise _fail("Unsupported file extension in 1-Click URL")
    item_id = int(raw_id)
    match = _DL_PATH.fullmatch(urlsplit(download_url).path)
    return SchemaInstallRequest(
        download_url=download_url,
        item_type=item_type,
        item_id=item_id,
        file_ext=file_ext,
        file_id=int(match.group(2)) if match else None,
        page_url=f"https://gamebanana.com/{item_type.lower()}s/{item_id}",
    )


def parse_oneclick_url(url: str) -> OneClickRequest:
    """
    Function: parse_oneclick_url
    Description: Parses a crosspatch: URL (Format A or Format B) received from
        the browser or operating system and validates it strictly.

    Args:
        url (str): Raw URL as passed on the command line.

    Returns:
        OneClickRequest: SchemaInstallRequest (Format A) or PageInstallRequest (Format B).

    Raises:
        OneClickUrlError: If the URL is malformed, not from GameBanana, or of
            an uninstallable item type, or longer than 2048 characters
            (carries a user_hint).
    """
    if not isinstance(url, str):
        raise _fail("1-Click URL is not a string")
    if len(url) > MAX_URL_LENGTH:
        raise _fail("1-Click URL is too long")
    text = url.strip().strip("\"'").strip()
    if not text.lower().startswith(_SCHEME):
        raise _fail("Unknown URL scheme")
    rest = text[len(_SCHEME) :]
    if rest.lower().startswith("//install?"):
        query = rest[len("//install?") :]
        index = query.find("url=")
        if index < 0:
            raise _fail("Missing url parameter in 1-Click URL")
        return _parse_page(query[index + len("url=") :])
    return _parse_schema(rest)
