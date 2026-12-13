"""Central text sanitising helpers for strings that come from outside (API, paths)."""

from __future__ import annotations

import unicodedata
from typing import Final

_DANGEROUS_CATEGORIES: Final = frozenset({"Cf", "Cc", "Zl", "Zp"})


def is_dangerous_char(char: str) -> bool:
    """
    Function: is_dangerous_char
    Description: Tells whether a character is a control, format, line or paragraph separator
        character (Unicode categories Cc, Cf, Zl, Zp, for example U+202E or U+200B).

    Args:
        char (str): A single character.

    Returns:
        bool: True if the character can reorder, hide or break displayed text.
    """
    return unicodedata.category(char) in _DANGEROUS_CATEGORIES


def strip_dangerous_chars(text: str) -> str:
    """
    Function: strip_dangerous_chars
    Description: Removes all control, format, line and paragraph separator characters.

    Args:
        text (str): The text to clean.

    Returns:
        str: The text without those characters.
    """
    return "".join(c for c in text if not is_dangerous_char(c))


def safe_display_path(text: str) -> str:
    """
    Function: safe_display_path
    Description: Makes a path safe to show: format, line and paragraph separator characters
        (Unicode categories Cf, Zl, Zp, for example the right-to-left override U+202E) and
        other control characters are replaced by a visible U+FFFD, so they cannot reorder or
        hide parts of the displayed text. The stored path is not changed.

    Args:
        text (str): The path as stored.

    Returns:
        str: The path with dangerous characters replaced.
    """
    return "".join("�" if is_dangerous_char(c) else c for c in text)
