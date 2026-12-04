"""Safe removal of mod files from the game folder (security finding T-012).

Every deletion inside the game folder goes through ``_safe_remove``: the game root must be a
valid game folder, the base folder comes from ``GameTargets`` (never from free-form settings),
the mod name must be a plain folder name, and the resolved target must lie strictly inside the
resolved base folder. Anything else is refused with an ERROR log and nothing is deleted.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath, PureWindowsPath
from typing import Final

from boostpit.core.game import GameTargets, game_targets, validate_game_dir

# Deliberate internal import: the protected-location rules live only in mods_folder (which must
# stay unchanged here); duplicating them would let the two copies drift apart.
from boostpit.core.mods_folder import _linux_blocked, _system_name, _windows_blocked
from boostpit.errors import InvalidGameFolderError

_LOG = logging.getLogger(__name__)

MOD_TYPES: Final = ("pak", "ue4ss-script", "ue4ss-logic")
_PAK_PREFIX: Final = r"^\d{3,}\."
RmTree = Callable[[Path], None]


def _default_rmtree(path: Path) -> None:
    """
    Function: _default_rmtree
    Description: Removes a directory tree (the production deletion function).

    Args:
        path (Path): Directory to remove.

    Returns:
        None
    """
    shutil.rmtree(path)


_RESERVED: Final = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}
)


def is_plain_name(name: str) -> bool:
    """
    Function: is_plain_name
    Description: Tells whether a mod name is a single, harmless folder name on every platform.

    Args:
        name (str): Mod folder name.

    Returns:
        bool: False for empty names, "." / "..", path separators, NUL, drive letters, names
            ending in a dot or space and reserved Windows device names (CON, NUL, COM1, ...).
    """
    if not name or name in {".", ".."} or name != name.strip() or name.endswith("."):
        return False
    if any(c in name for c in ("/", "\\", "\x00", ":")):
        return False
    return name.split(".", 1)[0].casefold() not in _RESERVED


def _base_for(targets: GameTargets, mod_type: str) -> Path | None:
    """
    Function: _base_for
    Description: Picks the game base folder of a mod type.

    Args:
        targets (GameTargets): Target folders derived from the game root.
        mod_type (str): "pak", "ue4ss-script" or "ue4ss-logic".

    Returns:
        Path | None: The base folder, or None for an unknown type.
    """
    if mod_type == "pak":
        return targets.pak_mods
    if mod_type == "ue4ss-script":
        return targets.ue4ss_mods
    if mod_type == "ue4ss-logic":
        return targets.ue4ss_logic_mods
    return None


_REMOVED: Final = "removed"
_MISSING: Final = "missing"
_REFUSED: Final = "refused"


def _outside_base_blocked(
    resolved: PurePath,
    *,
    home: PurePath | None = None,
    system: str | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """
    Function: _outside_base_blocked
    Description: Applies the minimum rules of core.mods_folder to a resolved base folder that
        lies outside the game folder: no UNC/device paths, no drive or filesystem root, not
        the home folder or one of its parents and no protected system location.

    Args:
        resolved (PurePath): The resolved base folder.
        home (PurePath | None): Home folder; None uses Path.home().
        system (str | None): "windows" or "linux"; None uses this system.
        env (Mapping[str, str] | None): Environment; None uses os.environ.

    Returns:
        bool: True if deleting inside this base must be refused.
    """
    name = _system_name(system)
    environ = env if env is not None else os.environ
    if name == "windows" and str(resolved).startswith(("\\\\", "//")):
        return True
    if resolved.parent == resolved:
        return True
    if home is None:
        try:
            home = Path.home().resolve()
        except (OSError, RuntimeError):
            home = None
    if home is not None and (resolved == home or home.is_relative_to(resolved)):
        return True
    if name == "windows":
        return _windows_blocked(PureWindowsPath(str(resolved)), environ)
    return _linux_blocked(resolved)


def _base_allowed(root: Path, base: Path) -> Path | None:
    """
    Function: _base_allowed
    Description: Resolves a base folder once and decides whether deleting inside it is allowed.
        A base that is a symlink or junction (mods on another disk) is supported if it
        resolves to a real directory; a target outside the game folder must, on POSIX, be
        owned by the current user, not be world-writable and pass the minimum rules of
        core.mods_folder (see _outside_base_blocked).

    Args:
        root (Path): Resolved game root.
        base (Path): Base folder derived from GameTargets.

    Returns:
        Path | None: The resolved base, or None (with an ERROR log) if it is refused.
    """
    try:
        resolved = base.resolve(strict=True)
        if not resolved.is_dir() or resolved == root:
            _LOG.error("Refusing to clean %s: not a usable directory", base)
            return None
        if resolved.is_relative_to(root) and not base.is_symlink():
            return resolved
        if _outside_base_blocked(resolved):
            _LOG.error("Refusing to clean %s: protected or too broad location", resolved)
            return None
        info = resolved.stat()
        if hasattr(os, "getuid") and (info.st_uid != os.getuid() or info.st_mode & stat.S_IWOTH):
            _LOG.error("Refusing to clean %s: not owned by the user or world-writable", resolved)
            return None
    except (OSError, RuntimeError) as exc:
        _LOG.error("Refusing to clean %s: %s", base, exc)
        return None
    return resolved


def _remove_entry(root: Path, base: Path, target: Path, *, rmtree: RmTree) -> str:
    """
    Function: _remove_entry
    Description: Deletes one entry of a base folder after all containment checks passed.
        The base is resolved once; the entry itself is never followed if it is a link.

    Args:
        root (Path): Resolved game root.
        base (Path): Base folder derived from GameTargets (may be a link).
        target (Path): Entry to delete, expected directly below base.
        rmtree (RmTree): Deletion function (replaced in tests).

    Returns:
        str: "removed", "missing" (nothing to do) or "refused" (unsafe or failed).
    """
    resolved_base = _base_allowed(root, base)
    if resolved_base is None:
        return _REFUSED
    entry = resolved_base / target.name
    try:
        try:
            st = entry.lstat()
        except FileNotFoundError:
            return _MISSING
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
        ):
            # Symlink or Windows junction: remove the link itself, never follow or rmtree it.
            try:
                os.unlink(entry)  # noqa: PTH108
            except OSError:
                os.rmdir(entry)  # noqa: PTH106 - junctions are removed with rmdir
            return _REMOVED
        if not stat.S_ISDIR(st.st_mode):
            return _MISSING
        resolved = entry.resolve(strict=True)
        if resolved != resolved_base / target.name:
            _LOG.error("Refusing to delete %s: it leaves the base folder", target)
            return _REFUSED
        rmtree(resolved)
    except (OSError, RuntimeError) as exc:
        _LOG.error("Could not remove %s: %s", target, exc)
        return _REFUSED
    return _REMOVED


def _safe_remove(root: Path, base: Path, target: Path, *, rmtree: RmTree) -> bool:
    """
    Function: _safe_remove
    Description: Deletes one entry of a base folder; see _remove_entry.

    Args:
        root (Path): Resolved game root.
        base (Path): Base folder derived from GameTargets.
        target (Path): Entry to delete.
        rmtree (RmTree): Deletion function.

    Returns:
        bool: True if the entry was deleted.
    """
    return _remove_entry(root, base, target, rmtree=rmtree) == _REMOVED


def checked_game_root(game_root: Path) -> Path | None:
    """
    Function: checked_game_root
    Description: Validates the game root for a deletion run.

    Args:
        game_root (Path): Configured game folder.

    Returns:
        Path | None: The resolved root, or None (with an ERROR log) if it is not an absolute
            path to a game folder.
    """
    if not game_root.is_absolute():
        _LOG.error("Refusing to clean the game folder: %r is not an absolute path", str(game_root))
        return None
    try:
        return validate_game_dir(game_root)
    except InvalidGameFolderError as exc:
        _LOG.error("Refusing to clean the game folder: %s", exc)
        return None


@dataclass(frozen=True)
class CleanResult:
    """
    Class: CleanResult
    Description: Outcome of cleaning pak folders.

    Attributes:
        removed (int): Number of folders removed.
        failed (tuple[str, ...]): Entries (or the base folder / "<game folder>") that were
            refused or could not be removed; the caller must not install new files then.
    """

    removed: int = 0
    failed: tuple[str, ...] = ()


def _remove_pak_entries(
    root: Path, base: Path, pattern: re.Pattern[str], rmtree: RmTree
) -> CleanResult:
    """
    Function: _remove_pak_entries
    Description: Removes the entries of the ~mods folder whose names match a pattern.

    Args:
        root (Path): Resolved game root.
        base (Path): The ~mods folder derived from GameTargets (may be a link).
        pattern (re.Pattern[str]): Names to remove.
        rmtree (RmTree): Deletion function.

    Returns:
        CleanResult: Removed count and refused entries.
    """
    try:
        resolved = base.resolve(strict=True)
    except (OSError, RuntimeError):
        return CleanResult()  # no ~mods folder yet: nothing to clean
    if _base_allowed(root, base) is None:
        return CleanResult(0, (str(base),))
    try:
        entries = sorted(resolved.iterdir())
    except OSError as exc:
        _LOG.error("Cannot list %s: %s", base, exc)
        return CleanResult(0, (str(base),))
    removed = 0
    failed: list[str] = []
    for entry in entries:
        if not pattern.match(entry.name):
            continue
        outcome = _remove_entry(root, base, entry, rmtree=rmtree)
        if outcome == _REMOVED:
            removed += 1
        elif outcome == _REFUSED:
            failed.append(entry.name)
    return CleanResult(removed, tuple(failed))


def remove_managed_pak_folders(
    game_root: Path,
    mod_name: str | None = None,
    *,
    rmtree: RmTree = _default_rmtree,
) -> CleanResult:
    """
    Function: remove_managed_pak_folders
    Description: Removes priority-prefixed pak folders (``007.<name>``) from ~mods: those of
        one mod, or all managed ones. A symlinked or junctioned ~mods folder is supported.

    Args:
        game_root (Path): Game installation folder.
        mod_name (str | None): Mod folder name; None removes every managed folder.
        rmtree (RmTree): Deletion function; tests replace it to count calls.

    Returns:
        CleanResult: Removed count and the refused entries. An unsafe game root or name
            yields one failed entry and nothing is deleted.
    """
    if mod_name is not None and not is_plain_name(mod_name):
        _LOG.error("Refusing to remove a mod with an unsafe name: %r", mod_name)
        return CleanResult(0, (mod_name,))
    root = checked_game_root(game_root)
    if root is None:
        return CleanResult(0, ("<game folder>",))
    suffix = re.escape(mod_name) + "$" if mod_name is not None else ".+"
    pattern = re.compile(r"^\d{3,}\." + suffix)
    return _remove_pak_entries(root, game_targets(root).pak_mods, pattern, rmtree)


def _extra_script_base(root: Path, override: str | None) -> Path | None:
    """
    Function: _extra_script_base
    Description: Validates the configured UE4SS mods folder as an additional cleanup base.

    Args:
        root (Path): Resolved game root.
        override (str | None): Value of cfg["ue4ss_mods_folder"].

    Returns:
        Path | None: The folder if it is absolute and strictly inside the game folder.
    """
    if not override:
        return None
    path = Path(override)
    if not path.is_absolute():
        return None
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        return None
    if resolved == root or not resolved.is_relative_to(root):
        return None
    return resolved


def remove_mod_from_game(
    game_root: Path,
    mod_name: str,
    mod_type: str,
    *,
    rmtree: RmTree = _default_rmtree,
    ue4ss_override: str | None = None,
) -> int:
    """
    Function: remove_mod_from_game
    Description: Like remove_mod_result, but returns only the number of removed directories.

    Args:
        game_root (Path): Game installation folder.
        mod_name (str): Folder name of the mod in the mods folder.
        mod_type (str): "pak", "ue4ss-script" or "ue4ss-logic".
        rmtree (RmTree): Deletion function; tests replace it to count calls.
        ue4ss_override (str | None): cfg["ue4ss_mods_folder"].

    Returns:
        int: Number of directories removed (0 if anything looked unsafe).
    """
    return remove_mod_result(
        game_root, mod_name, mod_type, rmtree=rmtree, ue4ss_override=ue4ss_override
    ).removed


def remove_mod_result(
    game_root: Path,
    mod_name: str,
    mod_type: str,
    *,
    rmtree: RmTree = _default_rmtree,
    ue4ss_override: str | None = None,
) -> CleanResult:
    """
    Function: remove_mod_result
    Description: Removes the deployed files of one mod from the game folder: the
        priority-prefixed folder of a pak mod (``007.<name>``) or the folder of a UE4SS mod.

    Args:
        game_root (Path): Game installation folder.
        mod_name (str): Folder name of the mod in the mods folder.
        mod_type (str): "pak", "ue4ss-script" or "ue4ss-logic".
        rmtree (RmTree): Deletion function; tests replace it to count calls.
        ue4ss_override (str | None): cfg["ue4ss_mods_folder"]; also cleaned if it is inside
            the game folder.

    Returns:
        CleanResult: Removed count and the refused or failed entries (an unsafe name, root,
            type or base yields one failed entry and nothing is deleted).
    """
    if not is_plain_name(mod_name):
        _LOG.error("Refusing to remove a mod with an unsafe name: %r", mod_name)
        return CleanResult(0, (mod_name,))
    root = checked_game_root(game_root)
    if root is None:
        return CleanResult(0, ("<game folder>",))
    base = _base_for(game_targets(root), mod_type)
    if base is None:
        _LOG.error("Unknown mod type %r, nothing removed", mod_type)
        return CleanResult(0, (mod_type,))
    if mod_type == "pak":
        return _remove_pak_entries(
            root, base, re.compile(_PAK_PREFIX + re.escape(mod_name) + "$"), rmtree
        )
    bases = [base]
    extra = _extra_script_base(root, ue4ss_override) if mod_type == "ue4ss-script" else None
    if extra is not None and extra != base.resolve():
        bases.append(extra)
    removed = 0
    failed: list[str] = []
    for each in bases:
        outcome = _remove_entry(root, each, each / mod_name, rmtree=rmtree)
        if outcome == _REMOVED:
            removed += 1
        elif outcome == _REFUSED:
            failed.append(str(each / mod_name))
    return CleanResult(removed, tuple(failed))


def clean_ue4ss_mods(
    game_root: Path,
    known_mods: Iterable[str],
    types: dict[str, str],
    *,
    rmtree: RmTree = _default_rmtree,
    ue4ss_override: str | None = None,
) -> int:
    """
    Function: clean_ue4ss_mods
    Description: Removes the deployed copies of known UE4SS mods so that the next apply
        installs them again cleanly. Only folders whose names are known mod folders go.

    Args:
        game_root (Path): Game installation folder.
        known_mods (Iterable[str]): Folder names of the mods in the mods folder.
        types (dict[str, str]): Mod folder name to mod type.
        rmtree (RmTree): Deletion function; tests replace it to count calls.
        ue4ss_override (str | None): cfg["ue4ss_mods_folder"]; also cleaned if it is inside
            the game folder.

    Returns:
        int: Number of directories removed.
    """
    root = checked_game_root(game_root)
    if root is None:
        return 0
    targets = game_targets(root)
    removed = 0
    for name in known_mods:
        if not is_plain_name(name):
            _LOG.error("Skipping a mod with an unsafe name: %r", name)
            continue
        mod_type = types.get(name, "pak")
        if mod_type not in ("ue4ss-script", "ue4ss-logic"):
            continue
        base = _base_for(targets, mod_type)
        if base is not None and _safe_remove(root, base, base / name, rmtree=rmtree):
            removed += 1
        extra = _extra_script_base(root, ue4ss_override) if mod_type == "ue4ss-script" else None
        if extra is not None and base is not None and extra != base.resolve():
            removed += 1 if _safe_remove(root, extra, extra / name, rmtree=rmtree) else 0
    return removed
