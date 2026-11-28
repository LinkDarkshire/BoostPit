"""Qt-free filter, grouping and sorting logic for the "Installed Mods" list (FA-20, FA-22, FA-23).

Only content categories (item types Mod, Sound, Wip) are ever offered as category or
type. Anything else, for example GameBanana requests, is treated as "no category".
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from crosspatch.core.modinfo import UNCATEGORIZED, ModInfo

logger = logging.getLogger(__name__)

KEY_ALL: Final = "all"
KEY_UNCATEGORIZED: Final = "uncategorized"

CONTENT_TYPES: Final[tuple[str, ...]] = ("Mod", "Sound", "Wip")
MOD_TYPES: Final[tuple[str, ...]] = ("pak", "ue4ss-script", "ue4ss-logic")
MOD_TYPE_UE4SS: Final = "ue4ss"
_UE4SS_TYPES: Final = frozenset({"ue4ss-script", "ue4ss-logic"})
SORT_KEYS: Final[tuple[str, ...]] = ("priority", "name", "category", "type", "author")
_CONTENT_BY_LOWER: Final = {t.lower(): t for t in CONTENT_TYPES}


@dataclass(frozen=True)
class CategoryChip:
    """
    Class: CategoryChip
    Description: One entry of the category chip bar.

    Attributes:
        key (str): Filter key ("all", "uncategorized" or a root category name).
        label (str): Display label (category names are not translated).
        count (int): Number of mods matching the chip.
    """

    key: str
    label: str
    count: int


@dataclass(frozen=True)
class ModGroup:
    """
    Class: ModGroup
    Description: A group of mods sharing one root category.

    Attributes:
        name (str): Category name or UNCATEGORIZED.
        mods (tuple[ModInfo, ...]): Mods of the group in input order.
    """

    name: str
    mods: tuple[ModInfo, ...]


@dataclass(frozen=True)
class InstalledView:
    """
    Class: InstalledView
    Description: Persisted filter state of the installed list (cfg["installed_view"]).

    Attributes:
        category (str | None): Category key or None for all.
        mod_type (str | None): Mod type filter or None for all.
        group_by_category (bool): Whether the list is grouped by category.
    """

    category: str | None = None
    mod_type: str | None = None
    group_by_category: bool = False


def normalize_content_type(item_type: str | None) -> str | None:
    """
    Function: normalize_content_type
    Description: Maps a GameBanana item type to Mod, Sound or Wip (case-insensitive).

    Args:
        item_type (str | None): Raw item type.

    Returns:
        str | None: The canonical content type, or None for anything else (e.g. Request).
    """
    if item_type is None:
        return None
    return _CONTENT_BY_LOWER.get(item_type.strip().lower())


def category_name(mod: ModInfo) -> str | None:
    """
    Function: category_name
    Description: Returns the root category name of a mod for filtering and grouping.

    Args:
        mod (ModInfo): The mod.

    Returns:
        str | None: Root category name, or None if the mod has no usable category
            (missing, blank, invalid mod or a non-content type such as Request).
    """
    cat = mod.category
    if cat is None or not mod.valid:
        return None
    if normalize_content_type(cat.item_type) is None:
        return None
    name = cat.group_name.strip()
    if not name or name.casefold() == KEY_UNCATEGORIZED:
        return None
    return name


def content_type(mod: ModInfo) -> str | None:
    """
    Function: content_type
    Description: Returns the content type (Mod, Sound, Wip) of a mod.

    Args:
        mod (ModInfo): The mod.

    Returns:
        str | None: Content type from the category's item type, or from the GameBanana
            origin; None if unknown or not a content type.
    """
    if mod.category is not None:
        return normalize_content_type(mod.category.item_type)
    if mod.gb is not None:
        return normalize_content_type(mod.gb.item_type)
    return None


def _matches_category(mod: ModInfo, key: str | None) -> bool:
    """
    Function: _matches_category
    Description: Tests a mod against a category key.

    Args:
        mod (ModInfo): The mod.
        key (str | None): "all"/None, "uncategorized" or a category name.

    Returns:
        bool: True if the mod passes.
    """
    if key is None or not key.strip() or key.strip().casefold() == KEY_ALL:
        return True
    name = category_name(mod)
    wanted = key.strip().casefold()
    if wanted == KEY_UNCATEGORIZED:
        return name is None
    return name is not None and name.casefold() == wanted


def _matches_mod_type(mod: ModInfo, mod_type: str | None) -> bool:
    """
    Function: _matches_mod_type
    Description: Tests a mod against a type filter.

    Args:
        mod (ModInfo): The mod.
        mod_type (str | None): None, a mod type ("pak", "ue4ss-script", "ue4ss-logic"),
            "ue4ss" (both UE4SS types) or a content type (Mod, Sound, Wip).

    Returns:
        bool: True if the mod passes. Unknown filter values match nothing.
    """
    if mod_type is None or not mod_type.strip():
        return True
    wanted = mod_type.strip().lower()
    if wanted == MOD_TYPE_UE4SS:
        return mod.mod_type in _UE4SS_TYPES
    if wanted in MOD_TYPES:
        return mod.mod_type == wanted
    canonical = _CONTENT_BY_LOWER.get(wanted)
    return canonical is not None and content_type(mod) == canonical


def filter_mods(
    mods: Iterable[ModInfo],
    category: str | None = None,
    mod_type: str | None = None,
) -> list[ModInfo]:
    """
    Function: filter_mods
    Description: Filters mods by root category and by type; both filters are combined.

    Args:
        mods (Iterable[ModInfo]): Mods in display order.
        category (str | None): None or "all" for no filter, "uncategorized" for mods
            without category, otherwise a root category name (case-insensitive).
        mod_type (str | None): None for no filter, "pak", "ue4ss-script", "ue4ss-logic",
            "ue4ss" or a content type "Mod", "Sound", "Wip".

    Returns:
        list[ModInfo]: Matching mods, order preserved.
    """
    return [m for m in mods if _matches_category(m, category) and _matches_mod_type(m, mod_type)]


def group_mods(mods: Iterable[ModInfo]) -> list[ModGroup]:
    """
    Function: group_mods
    Description: Groups mods by root category. Groups are sorted alphabetically
        (case-insensitive), Uncategorized comes last; mod order within a group is kept.

    Args:
        mods (Iterable[ModInfo]): Mods in display order.

    Returns:
        list[ModGroup]: Non-empty groups.
    """
    buckets: dict[str, list[ModInfo]] = {}
    names: dict[str, str] = {}
    uncategorized: list[ModInfo] = []
    for mod in mods:
        name = category_name(mod)
        if name is None:
            uncategorized.append(mod)
            continue
        folded = name.casefold()
        names.setdefault(folded, name)
        buckets.setdefault(folded, []).append(mod)
    groups = [ModGroup(names[k], tuple(buckets[k])) for k in sorted(buckets)]
    if uncategorized:
        groups.append(ModGroup(UNCATEGORIZED, tuple(uncategorized)))
    return groups


def category_chips(mods: Iterable[ModInfo]) -> list[CategoryChip]:
    """
    Function: category_chips
    Description: Builds the chip list: "All", root categories alphabetically, and
        "Uncategorized" (only if at least one mod has no category).

    Args:
        mods (Iterable[ModInfo]): All installed mods.

    Returns:
        list[CategoryChip]: Chips with mod counts.
    """
    items = list(mods)
    chips = [CategoryChip(KEY_ALL, "All", len(items))]
    for group in group_mods(items):
        key = KEY_UNCATEGORIZED if group.name == UNCATEGORIZED else group.name
        chips.append(CategoryChip(key, group.name, len(group.mods)))
    return chips


def sort_mods(
    mods: Iterable[ModInfo], key: str = "priority", reverse: bool = False
) -> list[ModInfo]:
    """
    Function: sort_mods
    Description: Sorts mods by a column; ties keep their input order (stable sort).
        "priority" keeps the input order (reversed if requested).

    Args:
        mods (Iterable[ModInfo]): Mods in priority order.
        key (str): One of SORT_KEYS.
        reverse (bool): Reverse the order.

    Returns:
        list[ModInfo]: Sorted copy.

    Raises:
        ValueError: If key is not a known sort key.
    """
    items = list(mods)
    if key not in SORT_KEYS:
        raise ValueError(f"unknown sort key: {key!r}")
    if key == "priority":
        return items[::-1] if reverse else items

    def sort_key(mod: ModInfo) -> tuple[int, str]:
        """
        Function: sort_mods.sort_key
        Description: Builds the comparison key; mods without category sort last.

        Args:
            mod (ModInfo): The mod.

        Returns:
            tuple[int, str]: Rank and case-folded text.
        """
        if key == "name":
            return (0, mod.name.casefold())
        if key == "author":
            return (0, mod.author.casefold())
        if key == "type":
            return (0, mod.mod_type)
        cat = category_name(mod)
        return (1, "") if cat is None else (0, cat.casefold())

    return sorted(items, key=sort_key, reverse=reverse)


def status_of(mod: ModInfo) -> str:
    """
    Function: status_of
    Description: Returns the status text of a mod; invalid mods cannot be enabled.

    Args:
        mod (ModInfo): The mod.

    Returns:
        str: "invalid" for damaged mods, otherwise "ok".
    """
    return "ok" if mod.valid else "invalid"


def is_reorder_allowed(view: InstalledView) -> bool:
    """
    Function: is_reorder_allowed
    Description: Drag and drop of the order is only allowed without filter and grouping,
        so that mod_priority stays unambiguous.

    Args:
        view (InstalledView): Current filter state.

    Returns:
        bool: True if reordering is allowed.
    """
    return view.category in (None, KEY_ALL) and view.mod_type is None and not view.group_by_category


def view_from_config(raw: object) -> InstalledView:
    """
    Function: view_from_config
    Description: Reads cfg["installed_view"] tolerantly; malformed values fall back to defaults.

    Args:
        raw (object): The stored value, normally a mapping.

    Returns:
        InstalledView: Sanitized filter state.
    """
    if not isinstance(raw, Mapping):
        return InstalledView()
    data: Mapping[str, Any] = raw
    cat = data.get("category")
    typ = data.get("mod_type")
    category = cat.strip() if isinstance(cat, str) and cat.strip() else None
    if category is not None and category.casefold() == KEY_ALL:
        category = None
    mod_type = typ.strip() if isinstance(typ, str) and typ.strip() else None
    group = data.get("group_by_category")
    return InstalledView(category, mod_type, group if isinstance(group, bool) else False)


def view_to_config(
    view: InstalledView, previous: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """
    Function: view_to_config
    Description: Serializes the filter state for cfg["installed_view"], keeping unrelated
        keys (e.g. the view mode set elsewhere) from the previous value.

    Args:
        view (InstalledView): Filter state.
        previous (Mapping[str, Any] | None): Previously stored value.

    Returns:
        dict[str, Any]: Value to store.
    """
    out: dict[str, Any] = dict(previous) if previous else {}
    out.update(
        category=view.category,
        mod_type=view.mod_type,
        group_by_category=view.group_by_category,
    )
    return out


def validate_view(view: InstalledView, mods: Sequence[ModInfo]) -> InstalledView:
    """
    Function: validate_view
    Description: Resets a stored category filter that no longer matches any chip
        (e.g. the last mod of a category was deleted).

    Args:
        view (InstalledView): Stored filter state.
        mods (Sequence[ModInfo]): Currently installed mods.

    Returns:
        InstalledView: The view, with category reset to None if it has no chip.
    """
    if view.category is None:
        return view
    keys = {c.key.casefold() for c in category_chips(mods)}
    if view.category.casefold() in keys:
        return view
    logger.info("Stored category filter %r no longer exists, resetting", view.category)
    return InstalledView(None, view.mod_type, view.group_by_category)
