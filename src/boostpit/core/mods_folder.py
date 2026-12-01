"""Safety checks for the user-chosen mod folder (T-017 security finding, reused by T-029)."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path, PurePath, PureWindowsPath
from typing import Final

from boostpit.core.game import GameTargets, game_targets
from boostpit.errors import BoostPitError

_LOG = logging.getLogger(__name__)

# Reason codes of ModsFolderError (the UI maps them to translated texts).
CODE_NOT_ABSOLUTE: Final = "not_absolute"
CODE_NETWORK: Final = "network"
CODE_ROOT: Final = "root"
CODE_HOME: Final = "home"
CODE_SYSTEM: Final = "system"
CODE_OVERLAP: Final = "overlap"
CODE_NOT_A_FOLDER: Final = "not_a_folder"
CODE_NO_PARENT: Final = "no_parent"
CODE_CREATE: Final = "create"

# First path components below "/" that are never a mod folder on Linux.
_LINUX_SYSTEM_TOPS: Final = frozenset(
    {
        "etc",
        "usr",
        "bin",
        "sbin",
        "lib",
        "lib32",
        "lib64",
        "libx32",
        "boot",
        "proc",
        "sys",
        "dev",
        "opt",
        "srv",
        "var",
        "run",
        "root",
    }  # fmt: skip
)
# Exceptions below those tops: (top, second) pairs that stay allowed.
_LINUX_ALLOWED: Final = frozenset(
    {("var", "home"), ("var", "mnt"), ("var", "media"), ("run", "media")}
)
_WINDOWS_ENV_KEYS: Final = ("WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA")
_SCAN_LIMIT: Final = 200


class ModsFolderError(BoostPitError):
    """
    Class: ModsFolderError
    Description: The chosen mod folder is unsafe or unusable. The English user_hint is a
        fallback; the UI shows a translated text chosen by code.

    Attributes:
        code (str): One of the CODE_* reasons.
        user_hint (str | None): Inherited, see BoostPitError.
    """

    def __init__(self, code: str, message: str, *, user_hint: str | None = None) -> None:
        """
        Function: ModsFolderError.__init__
        Description: Creates the error with a reason code.

        Args:
            code (str): One of the CODE_* reasons.
            message (str): English message for the log.
            user_hint (str | None): Plain-language fallback hint.
        """
        super().__init__(message, user_hint=user_hint)
        self.code = code


def _system_name(system: str | None) -> str:
    """
    Function: _system_name
    Description: Returns the effective platform name.

    Args:
        system (str | None): Explicit name ("windows" or "linux") or None for this system.

    Returns:
        str: "windows" or "linux".
    """
    if system is not None:
        return system
    return "windows" if sys.platform == "win32" else "linux"


def _related(a: PurePath, b: PurePath) -> bool:
    """
    Function: _related
    Description: Tells whether two folders are equal or one lies inside the other.

    Args:
        a (PurePath): First folder.
        b (PurePath): Second folder.

    Returns:
        bool: True if they overlap.
    """
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def steam_library_of(game_root: PurePath) -> PurePath | None:
    """
    Function: steam_library_of
    Description: Derives the Steam library root from a game folder laid out as
        <library>/steamapps/common/<game>.

    Args:
        game_root (PurePath): The game folder.

    Returns:
        PurePath | None: The library root, or None if the layout is different.
    """
    parent = game_root.parent
    if parent.name.lower() == "common" and parent.parent.name.lower() == "steamapps":
        return parent.parent.parent
    return None


def check_overlap(
    mods_folder: Path,
    game_root: Path | None,
    targets: GameTargets | None = None,
) -> None:
    """
    Function: check_overlap
    Description: Refuses a mod folder that equals, contains or lies inside the game folder,
        one of its target folders (~mods, LogicMods, UE4SS, Win64) or the Steam library of the
        game. Also used when the game folder is chosen later.

    Args:
        mods_folder (Path): Resolved mod folder.
        game_root (Path | None): Resolved game folder; None skips the check.
        targets (GameTargets | None): Target folders; derived from game_root if None.

    Returns:
        None

    Raises:
        ModsFolderError: With CODE_OVERLAP if the folders overlap.
    """
    if game_root is None:
        return
    derived = targets if targets is not None else game_targets(game_root)
    protected: list[PurePath] = [
        game_root,
        derived.pak_mods,
        derived.ue4ss_mods,
        derived.ue4ss_logic_mods,
        derived.win64,
    ]
    library = steam_library_of(game_root)
    if library is not None:
        protected.append(library)
    for folder in protected:
        if _related(mods_folder, folder):
            raise ModsFolderError(
                CODE_OVERLAP,
                f"Mod folder {mods_folder} overlaps {folder}",
                user_hint="The mod folder must be separate from the game folder.",
            )


def _windows_blocked(path: PurePath, env: Mapping[str, str]) -> bool:
    """
    Function: _windows_blocked
    Description: Tells whether a path lies in a protected Windows system location.

    Args:
        path (PurePath): The resolved path.
        env (Mapping[str, str]): Environment with WINDIR, PROGRAMFILES and so on.

    Returns:
        bool: True if the path is or lies below one of those locations.
    """
    wpath = PureWindowsPath(str(path))
    for key in _WINDOWS_ENV_KEYS:
        value = env.get(key)
        if value and _related(wpath, PureWindowsPath(value)):
            return True
    return False


def _linux_blocked(path: PurePath) -> bool:
    """
    Function: _linux_blocked
    Description: Tells whether a path lies in a protected Linux system location.

    Args:
        path (PurePath): The resolved absolute path.

    Returns:
        bool: True for /etc, /usr, /var (except /var/home) and the other system trees.
    """
    parts = path.parts
    if len(parts) < 2 or parts[1] not in _LINUX_SYSTEM_TOPS:
        return False
    return not (len(parts) >= 3 and (parts[1], parts[2]) in _LINUX_ALLOWED)


def check_mods_folder(
    path: Path,
    game_root: Path | None = None,
    targets: GameTargets | None = None,
    *,
    home: Path | None = None,
    system: str | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """
    Function: check_mods_folder
    Description: Checks a user-chosen mod folder on its resolved path, before anything is
        created. Refused are: relative paths, network/device paths (Windows), a drive or
        filesystem root, the home folder or a parent of it, system folders, overlaps with the
        game (see check_overlap) and existing non-folders.

    Args:
        path (Path): The chosen folder (not yet resolved).
        game_root (Path | None): The game folder, if known.
        targets (GameTargets | None): Game target folders; derived from game_root if None.
        home (Path | None): Home folder; None uses Path.home().
        system (str | None): "windows" or "linux"; None uses this system. A foreign platform
            name skips resolving (tests only).
        env (Mapping[str, str] | None): Environment; None uses os.environ.

    Returns:
        Path: The resolved mod folder.

    Raises:
        ModsFolderError: With the reason in code.
    """
    name = _system_name(system)
    environ = env if env is not None else os.environ
    raw = str(path)
    if name == "windows" and (raw.startswith(("\\\\", "//"))):
        raise ModsFolderError(
            CODE_NETWORK,
            f"Network or device path refused: {raw!r}",
            user_hint="Network and device paths cannot be used as mod folder.",
        )
    native = (name == "windows") == (sys.platform == "win32")
    resolved: PurePath
    try:
        if native:
            if not path.is_absolute():
                raise ModsFolderError(
                    CODE_NOT_ABSOLUTE, f"Relative path: {raw!r}", user_hint="Use a full path."
                )
            resolved = path.resolve()
        else:
            resolved = PureWindowsPath(raw) if name == "windows" else PurePath(raw)
    except (OSError, RuntimeError) as exc:
        raise ModsFolderError(
            CODE_CREATE, f"Cannot resolve {raw!r}: {exc}", user_hint="Folder cannot be used."
        ) from exc
    if resolved.parent == resolved:
        raise ModsFolderError(
            CODE_ROOT, f"Root folder refused: {resolved}", user_hint="Do not use a drive root."
        )
    try:
        home_dir = (home if home is not None else Path.home()).resolve() if native else home
    except (OSError, RuntimeError):
        home_dir = None
    if home_dir is not None and (resolved == home_dir or home_dir.is_relative_to(resolved)):
        raise ModsFolderError(
            CODE_HOME,
            f"Home folder or its parent refused: {resolved}",
            user_hint="Do not use your home folder itself.",
        )
    blocked = _windows_blocked(resolved, environ) if name == "windows" else _linux_blocked(resolved)
    if blocked:
        raise ModsFolderError(
            CODE_SYSTEM,
            f"System folder refused: {resolved}",
            user_hint="System folders cannot be used as mod folder.",
        )
    if isinstance(resolved, Path):
        check_overlap(resolved, game_root.resolve() if game_root else None, targets)
        if resolved.exists() and not resolved.is_dir():
            raise ModsFolderError(
                CODE_NOT_A_FOLDER, f"Not a folder: {resolved}", user_hint="This is not a folder."
            )
    elif game_root is not None:
        check_overlap(resolved, game_root, targets)  # type: ignore[arg-type]
    return resolved if isinstance(resolved, Path) else Path(str(resolved))


def looks_like_mods_folder(path: Path) -> bool:
    """
    Function: looks_like_mods_folder
    Description: Decides whether an existing folder may be used silently: it is empty, or one
        of its first subfolders holds an info.json or a .pak file.

    Args:
        path (Path): Existing folder.

    Returns:
        bool: True if it is empty or looks like a mod folder; False if it holds other things.
    """
    try:
        entries = []
        with os.scandir(path) as it:
            for entry in it:
                entries.append(entry)
                if len(entries) >= _SCAN_LIMIT:
                    break
        if not entries:
            return True
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and _holds_mod_files(Path(entry.path)):
                return True
    except OSError:
        _LOG.debug("Cannot scan %s", path, exc_info=True)
    return False


def _holds_mod_files(folder: Path) -> bool:
    """
    Function: _holds_mod_files
    Description: Tells whether a folder directly holds an info.json or a .pak file.

    Args:
        folder (Path): A possible mod folder.

    Returns:
        bool: True if such a file is present.
    """
    try:
        with os.scandir(folder) as it:
            for i, entry in enumerate(it):
                if i >= _SCAN_LIMIT:
                    break
                lowered = entry.name.lower()
                if lowered == "info.json" or lowered.endswith(".pak"):
                    return True
    except OSError:
        return False
    return False


def create_mods_folder(path: Path) -> None:
    """
    Function: create_mods_folder
    Description: Creates the mod folder itself. Only the last component may be new; a missing
        parent (typically a typo) is refused instead of creating a chain of folders.

    Args:
        path (Path): Resolved mod folder.

    Returns:
        None

    Raises:
        ModsFolderError: With CODE_NO_PARENT if the parent is missing, CODE_CREATE if the
            folder cannot be created.
    """
    if path.is_dir():
        return
    if not path.parent.is_dir():
        raise ModsFolderError(
            CODE_NO_PARENT,
            f"Parent folder missing: {path.parent}",
            user_hint="The parent folder does not exist.",
        )
    try:
        path.mkdir()
    except OSError as exc:
        raise ModsFolderError(
            CODE_CREATE, f"Cannot create {path}: {exc}", user_hint="Folder cannot be created."
        ) from exc
