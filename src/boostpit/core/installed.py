"""Qt-free state logic of the Installed Mods page: scanning, profile data, order, conflicts.

The profile data lives in the configuration (``profiles[<active>]`` with ``enabled_mods`` and
``mod_priority``, same layout as v1.1.5). Nothing here touches the game folder.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from boostpit.core.game_cleanup import is_plain_name
from boostpit.core.modinfo import ModInfo, read_mod_info
from boostpit.errors import InstallError

if TYPE_CHECKING:
    from boostpit.core import pak_inspector

_LOG = logging.getLogger(__name__)

DEFAULT_PROFILE: Final = "Default"
MAX_MODS: Final = 5000
MAX_CONFIG_SCAN: Final = 200

BADGE_UPDATE: Final = "UPDATE"
BADGE_CONFLICT: Final = "CONFLICT"
BADGE_UNCHECKED: Final = "UNCHECKED"
BADGE_INVALID: Final = "INVALID"


@dataclass(frozen=True)
class ConflictState:
    """
    Class: ConflictState
    Description: Conflict badges of the enabled mods.

    Attributes:
        conflicting (dict[str, tuple[str, ...]]): Mod folder to the other mods it overlaps with.
        unchecked (dict[str, str]): Mod folder to the reason why it could not be checked.
        content_unchecked (dict[str, str]): Mod folder to a hint that the content of some
            archives is not verifiable (names were checked; no UNCHECKED badge).
    """

    conflicting: dict[str, tuple[str, ...]] = field(default_factory=dict)
    unchecked: dict[str, str] = field(default_factory=dict)
    content_unchecked: dict[str, str] = field(default_factory=dict)


def list_mod_folders(mods_root: Path) -> list[str]:
    """
    Function: list_mod_folders
    Description: Lists the mod folders directly inside the mods folder (no hidden entries such
        as the staging folder, no files, no symlinks), sorted case-insensitively.

    Args:
        mods_root (Path): The mods folder.

    Returns:
        list[str]: Folder names; empty if the folder is missing or unreadable.
    """
    try:
        names = [
            e.name
            for e in os.scandir(mods_root)
            if not e.name.startswith(".") and e.is_dir(follow_symlinks=False)
        ]
    except OSError as exc:
        _LOG.warning("Cannot list the mods folder %s: %s", mods_root, exc)
        return []
    names.sort(key=str.casefold)
    return names[:MAX_MODS]


def scan_mods(mods_root: Path) -> list[ModInfo]:
    """
    Function: scan_mods
    Description: Reads the info.json of every mod folder. Damaged mods come back with
        ``valid=False`` instead of raising.

    Args:
        mods_root (Path): The mods folder.

    Returns:
        list[ModInfo]: One entry per mod folder, sorted by folder name.
    """
    return [read_mod_info(mods_root / name) for name in list_mod_folders(mods_root)]


def has_configuration(info: ModInfo, mod_dir: Path) -> bool:
    """
    Function: has_configuration
    Description: Tells whether a mod offers options: a ``configuration`` entry in info.json or
        at least one folder with two option folders that each carry a desc.ini.

    Args:
        info (ModInfo): The mod.
        mod_dir (Path): The mod folder.

    Returns:
        bool: True if the Configure action makes sense.
    """
    if "configuration" in info.extra:
        return True
    try:
        for category in list(os.scandir(mod_dir))[:MAX_CONFIG_SCAN]:
            if not category.is_dir(follow_symlinks=False):
                continue
            options = 0
            for option in list(os.scandir(category.path))[:MAX_CONFIG_SCAN]:
                if (
                    option.is_dir(follow_symlinks=False)
                    and (Path(option.path) / "desc.ini").exists()
                ):
                    options += 1
                    if options >= 2:
                        return True
    except OSError:
        return False
    return False


def synchronize_priority(current: Iterable[str], on_disk: Sequence[str]) -> list[str]:
    """
    Function: synchronize_priority
    Description: Aligns the stored order with the mods on disk: vanished mods and duplicates
        are dropped, new mods are appended; the order of known mods is kept.

    Args:
        current (Iterable[str]): Stored mod_priority.
        on_disk (Sequence[str]): Mod folders found on disk.

    Returns:
        list[str]: The synchronized order.
    """
    present = set(on_disk)
    result: list[str] = []
    seen: set[str] = set()
    for name in current:
        if isinstance(name, str) and name in present and name not in seen:
            result.append(name)
            seen.add(name)
    result.extend(n for n in on_disk if n not in seen)
    return result


def profile_names(cfg: Mapping[str, Any]) -> list[str]:
    """
    Function: profile_names
    Description: Lists the profile names of the configuration.

    Args:
        cfg (Mapping[str, Any]): The configuration.

    Returns:
        list[str]: Profile names, at least the default profile.
    """
    profiles = cfg.get("profiles")
    names = [n for n in profiles if isinstance(n, str)] if isinstance(profiles, dict) else []
    return names or [DEFAULT_PROFILE]


def active_profile_name(cfg: Mapping[str, Any]) -> str:
    """
    Function: active_profile_name
    Description: Returns the name of the active profile, falling back to the default.

    Args:
        cfg (Mapping[str, Any]): The configuration.

    Returns:
        str: Name of an existing profile, or the default name.
    """
    name = cfg.get("active_profile")
    names = profile_names(cfg)
    return name if isinstance(name, str) and name in names else names[0]


def active_profile(cfg: dict[str, Any]) -> dict[str, Any]:
    """
    Function: active_profile
    Description: Returns the data dict of the active profile and repairs its structure
        (creates the profile and the ``enabled_mods`` / ``mod_priority`` entries if missing or
        of the wrong type).

    Args:
        cfg (dict[str, Any]): The configuration; modified in place when repairing.

    Returns:
        dict[str, Any]: The profile dict stored in the configuration.
    """
    profiles = cfg.get("profiles")
    if not isinstance(profiles, dict):
        profiles = {}
        cfg["profiles"] = profiles
    name = active_profile_name(cfg)
    profile = profiles.get(name)
    if not isinstance(profile, dict):
        profile = {}
        profiles[name] = profile
    if not isinstance(profile.get("enabled_mods"), dict):
        profile["enabled_mods"] = {}
    if not isinstance(profile.get("mod_priority"), list):
        profile["mod_priority"] = []
    cfg.setdefault("active_profile", name)
    return profile


def order_mods(infos: Iterable[ModInfo], priority: Sequence[str]) -> list[ModInfo]:
    """
    Function: order_mods
    Description: Sorts mods by the stored priority; mods missing from it come last by name.

    Args:
        infos (Iterable[ModInfo]): Mods in any order.
        priority (Sequence[str]): Stored mod_priority.

    Returns:
        list[ModInfo]: Mods in display order.
    """
    by_name = {m.folder_name: m for m in infos}
    ordered = [by_name[n] for n in priority if n in by_name]
    rest = [m for n, m in by_name.items() if n not in set(priority)]
    rest.sort(key=lambda m: m.folder_name.casefold())
    return ordered + rest


def move_in_order(order: Sequence[str], folder: str, target: int) -> list[str]:
    """
    Function: move_in_order
    Description: Moves one mod to a new position in the order.

    Args:
        order (Sequence[str]): Current order of mod folders.
        folder (str): Mod folder to move.
        target (int): New index (clamped to the list).

    Returns:
        list[str]: The new order; unchanged if the folder is unknown.
    """
    items = list(order)
    if folder not in items:
        return items
    items.remove(folder)
    items.insert(max(0, min(int(target), len(items))), folder)
    return items


def detect_conflicts(
    infos: Iterable[ModInfo],
    enabled: Mapping[str, bool],
) -> ConflictState:
    """
    Function: detect_conflicts
    Description: Checks the enabled pak mods against each other using the stored pak_data.
        Mods without usable pak_data are UNCHECKED (never "conflict-free"); mods that only
        have unverifiable archive content get a hint but no badge (ADR-029).

    Args:
        infos (Iterable[ModInfo]): All installed mods.
        enabled (Mapping[str, bool]): Enabled state per mod folder (including pending changes).

    Returns:
        ConflictState: Badges per mod folder.
    """
    active = [
        info
        for info in infos
        if info.valid and info.mod_type == "pak" and enabled.get(info.folder_name, False)
    ]
    if not active:
        # No enabled pak mod: the parser module is not needed (start path, 16.9).
        return ConflictState()
    from boostpit.core import pak_inspector

    reports: dict[str, pak_inspector.ParseReport | None] = {
        info.folder_name: pak_inspector.pak_data_to_report(info.extra.get("pak_data"))
        for info in active
    }
    result = pak_inspector.check_conflicts(reports)
    overlaps: dict[str, set[str]] = {}
    for mods in result.conflicts.values():
        for mod in mods:
            overlaps.setdefault(mod, set()).update(m for m in mods if m != mod)
    return ConflictState(
        conflicting={m: tuple(sorted(o)) for m, o in overlaps.items()},
        unchecked={m: "; ".join(r) for m, r in result.unchecked.items()},
        content_unchecked={m: ", ".join(a) for m, a in result.content_unchecked.items()},
    )


def count_pending(
    pending_toggles: Mapping[str, bool],
    saved_enabled: Mapping[str, bool],
    order_dirty: bool,
) -> int:
    """
    Function: count_pending
    Description: Counts the changes that are not applied yet: toggles that differ from the
        saved state, plus one for a changed order.

    Args:
        pending_toggles (Mapping[str, bool]): Toggled states not applied yet.
        saved_enabled (Mapping[str, bool]): Applied states from the profile.
        order_dirty (bool): True if the order changed since the last apply.

    Returns:
        int: Number of open changes.
    """
    changed = sum(1 for k, v in pending_toggles.items() if bool(saved_enabled.get(k, False)) != v)
    return changed + (1 if order_dirty else 0)


def delete_mod_folder(mods_root: Path, name: str) -> None:
    """
    Function: delete_mod_folder
    Description: Deletes one mod folder from the mods folder. Symlinks and junctions are unlinked
        and never followed; the folder must be a direct child of the mods folder.

    Args:
        mods_root (Path): The mods folder.
        name (str): Mod folder name.

    Returns:
        None

    Raises:
        InstallError: If the name is not a plain folder name or the folder is outside the
            mods folder.
    """
    if not is_plain_name(name) or name.startswith("."):
        raise InstallError(f"Refusing to delete unsafe mod name {name!r}")
    target = mods_root / name
    try:
        st = target.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
    ):
        # Symlink or Windows junction: remove the link only, never its content.
        try:
            os.unlink(target)  # noqa: PTH108
        except OSError:
            os.rmdir(target)  # noqa: PTH106 - junctions are removed with rmdir
        return
    base = mods_root.resolve()
    resolved = target.resolve(strict=True)
    if resolved != base / name:
        raise InstallError(f"Refusing to delete {resolved}: not directly inside {base}")
    shutil.rmtree(resolved)
