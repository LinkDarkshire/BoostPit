"""Shared strict URL allow-list check for links taken from remote data (Qt-free)."""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Final
from urllib.parse import urlsplit

MAX_URL_LENGTH: Final = 2048
_PCT_CONTROL: Final = re.compile(r"%(?:[01][0-9a-fA-F]|7[fF])")


def is_strict_https_url(url: str, hosts: Collection[str]) -> bool:
    """
    Function: is_strict_https_url
    Description: Tells whether a URL is https on one of the given hosts (exact
        match, no normalisation), without credentials, with port 443 only, ASCII
        only, no backslash, whitespace or control characters (also
        percent-encoded, %00-%1F and %7F), a non-empty path and at most
        2048 characters.

    Args:
        url (str): URL to check.
        hosts (Collection[str]): Allowed lower-case host names.

    Returns:
        bool: True if the URL is allowed. Never raises.
    """
    try:
        if (
            not isinstance(url, str)
            or not url
            or len(url) > MAX_URL_LENGTH
            or not url.isascii()
            or _PCT_CONTROL.search(url) is not None
            or "\\" in url
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url)
        ):
            return False
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname in hosts
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
        and bool(parts.path)
    )
