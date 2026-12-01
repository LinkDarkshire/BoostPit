"""Mapping of GameBanana root categories to icon names (docs/DESIGN.md, section 8.2). Qt-free."""

from __future__ import annotations

from typing import Final

_RULES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("cat-skin", ("skin", "character", "kart", "vehicle")),
    ("cat-hud", ("hud", "gui", "ui", "menu")),
    ("cat-track", ("track", "map", "stage", "course")),
    ("cat-sound", ("sound", "audio", "music", "voice")),
)
_DEFAULT_ICON: Final = "cat-other"


def category_icon_name(root_category_name: str | None, item_type: str | None = None) -> str:
    """
    Function: category_icon_name
    Description: Picks the category icon for a GameBanana root category. The first keyword
        (in rule order: skin, hud, track, sound) contained in the name wins.

    Args:
        root_category_name (str | None): Root category name, case-insensitive.
        item_type (str | None): GameBanana item type; "Sound" always yields "cat-sound".

    Returns:
        str: Icon name such as "cat-skin"; "cat-other" if nothing matches.
    """
    if item_type is not None and item_type.strip().lower() == "sound":
        return "cat-sound"
    name = (root_category_name or "").strip().lower()
    if not name:
        return _DEFAULT_ICON
    for icon, keywords in _RULES:
        if any(keyword in name for keyword in keywords):
            return icon
    return _DEFAULT_ICON
