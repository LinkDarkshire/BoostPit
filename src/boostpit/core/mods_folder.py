"""Safety checks for the user-chosen mod folder (T-017 security finding, reused by T-029)."""

from __future__ import annotations

import logging
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path, PurePath, PureWindowsPath
from typing import Final

from boostpit.core.game import GameTargets, game_targets
from boostpit.core.text import is_dangerous_char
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
CODE_ACCESS: Final = "access"
CODE_FOREIGN_OWNER: Final = "foreign_owner"
CODE_WORLD_WRITABLE: Final = "world_writable"
CODE_NAME: Final = "bad_name"
# Confirmation reasons of mods_folder_confirmation (not errors).
CONFIRM_UNRELATED: Final = "unrelated"
CONFIRM_SHARED: Final = "shared"
CONFIRM_NO_PERMISSIONS: Final = "no_permissions"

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
_MOUNTINFO: Final = Path("/proc/self/mountinfo")
_MOUNTINFO_MAX_BYTES: Final = 1024 * 1024
# Filesystems without Unix permissions: the mount shows every folder as 0777 for its owner.
_NO_PERMISSION_FS: Final = frozenset({"vfat", "msdos", "exfat", "ntfs", "ntfs3", "fuseblk"})
_OCTAL_ESCAPE: Final = re.compile(rb"\\([0-7]{3})")
# Folder-name rules for a new mod folder (portable: the strictest platform wins).
_MAX_NAME_BYTES: Final = 255
_NAME_FORBIDDEN_CHARS: Final = frozenset('<>:"/\\|?*')
# Invisible or blank-looking characters outside the Unicode categories Cc/Cf/Zl/Zp: combining
# grapheme joiner, Hangul fillers, Braille blank, Khmer inherent vowels, Mongolian and
# variation selectors. They would make two folders look identical.
_NAME_INVISIBLE_CHARS: Final = frozenset(
    "\u034f\u115f\u1160\u3164\uffa0\u2800\u17b4\u17b5"
    + "".join(chr(c) for c in range(0x180B, 0x180E))
    + "".join(chr(c) for c in range(0xFE00, 0xFE10))
    + "".join(chr(c) for c in range(0xE0100, 0xE01F0))
)
_WINDOWS_RESERVED: Final = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"com{c}" for c in "0123456789\u00b9\u00b2\u00b3"}
    | {f"lpt{c}" for c in "0123456789\u00b9\u00b2\u00b3"}
)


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
    # The shared temp folders themselves; private subfolders pass the ownership check.
    if parts[1:] in (("tmp",), ("var", "tmp")):
        return True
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
    resolve: Callable[[Path], PurePath] | None = None,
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
        resolve (Callable[[Path], PurePath] | None): Replacement for Path.resolve (tests, e.g.
            a mapped drive that resolves to a network path).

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
        if resolve is not None:
            resolved = resolve(path)
        elif native:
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
    if name == "windows":
        resolved = _strip_local_prefix(resolved)
    if name == "windows" and str(resolved).startswith(("\\\\", "//")):
        raise ModsFolderError(
            CODE_NETWORK,
            f"Resolved to a network or device path: {resolved}",
            user_hint="Network and device paths cannot be used as mod folder.",
        )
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
        try:
            check_overlap(resolved, game_root.resolve() if game_root else None, targets)
            if resolved.exists() and not resolved.is_dir():
                raise ModsFolderError(
                    CODE_NOT_A_FOLDER,
                    f"Not a folder: {resolved}",
                    user_hint="This is not a folder.",
                )
            _check_owner(resolved)
        except OSError as exc:
            raise _access_error(resolved, exc) from exc
    elif game_root is not None:
        check_overlap(resolved, game_root, targets)  # type: ignore[arg-type]
    return resolved if isinstance(resolved, Path) else Path(str(resolved))


def _strip_local_prefix(path: PurePath) -> PurePath:
    """
    Function: _strip_local_prefix
    Description: Removes the Windows extended-length prefix from a local drive path (the
        long form of a drive path). UNC and device forms keep their prefix so that they are refused.

    Args:
        path (PurePath): A resolved path.

    Returns:
        PurePath: The path without the prefix if it names a local drive, else unchanged.
    """
    text = str(path)
    if text.startswith("\\\\?\\") and len(text) > 6 and text[5] == ":" and text[4].isalpha():
        return PureWindowsPath(text[4:])
    return path


def _access_error(path: PurePath, exc: OSError) -> ModsFolderError:
    """
    Function: _access_error
    Description: Wraps a filesystem error (for example PermissionError) for the user.

    Args:
        path (PurePath): The folder that could not be examined.
        exc (OSError): The original error.

    Returns:
        ModsFolderError: With CODE_ACCESS.
    """
    return ModsFolderError(
        CODE_ACCESS,
        f"Cannot access {path}: {exc}",
        user_hint="This folder cannot be accessed. Check the permissions.",
    )


def _owner_probe(path: Path) -> Path:
    """
    Function: _owner_probe
    Description: Returns the folder whose owner matters: the folder itself if it exists,
        otherwise its parent (where it would be created).

    Args:
        path (Path): Resolved mod folder.

    Returns:
        Path: The existing folder to examine.
    """
    return path if path.exists() else path.parent


def _fs_type(path: Path) -> str | None:
    """
    Function: _fs_type
    Description: Finds the filesystem type of the mount that holds a path by reading
        /proc/self/mountinfo (at most 1 MiB). The longest matching mount point wins; octal
        escapes (a space is written as a backslash and 040) in mount points are decoded.

    Args:
        path (Path): Resolved absolute path.

    Returns:
        str | None: The type (for example "ext4" or "vfat"), or None if unknown or unreadable.
    """
    try:
        with _MOUNTINFO.open("rb") as handle:
            raw = handle.read(_MOUNTINFO_MAX_BYTES + 1)
        if len(raw) > _MOUNTINFO_MAX_BYTES:
            return None
        best: tuple[int, str] | None = None
        for line in raw.split(b"\n"):
            left, sep, right = line.partition(b" - ")
            fields = left.split(b" ")
            if not sep or len(fields) < 5 or not right:
                continue
            point = os.fsdecode(_OCTAL_ESCAPE.sub(lambda m: bytes([int(m[1], 8)]), fields[4]))
            mount = Path(point)
            if path == mount or path.is_relative_to(mount):
                fs_type = os.fsdecode(right.split(b" ")[0])
                if best is None or len(mount.parts) > best[0]:
                    best = (len(mount.parts), fs_type)
        return best[1] if best else None
    except (OSError, ValueError):
        return None


def _check_owner(path: Path) -> None:
    """
    Function: _check_owner
    Description: On POSIX systems refuses a folder (or, for a new one, its parent) that is
        owned by another user (which excludes foreign home folders) or writable for everybody,
        and refuses an ancestor that everybody may write to without the sticky bit. The only
        exception is a folder of your own on a filesystem without Unix permissions (FAT, exFAT,
        NTFS, fuseblk), which shows 0777 for everything; mods_folder_confirmation asks then.
        Does nothing on Windows, where st_mode carries no permission bits worth checking.

    Args:
        path (Path): Resolved mod folder.

    Returns:
        None

    Raises:
        ModsFolderError: With CODE_FOREIGN_OWNER or CODE_WORLD_WRITABLE.
        OSError: If the folder cannot be examined.
    """
    if not hasattr(os, "getuid"):
        return
    probe = _owner_probe(path)
    if not probe.exists():
        return  # reported later as missing parent
    info = probe.stat()
    if info.st_uid != os.getuid():
        raise ModsFolderError(
            CODE_FOREIGN_OWNER,
            f"Folder belongs to another user: {probe}",
            user_hint="This folder belongs to another user.",
        )
    # Writable for everybody (0777, also with the sticky bit like /tmp): anyone could plant
    # files that the game would load, so this is refused, not asked. Group write is only asked.
    if info.st_mode & stat.S_IWOTH and _fs_type(probe) not in _NO_PERMISSION_FS:
        raise ModsFolderError(
            CODE_WORLD_WRITABLE,
            f"Folder is writable for everybody: {probe}",
            user_hint="This folder can be changed by every user.",
        )
    for ancestor in probe.parents:
        mode = ancestor.stat().st_mode
        if (
            mode & stat.S_IWOTH
            and not mode & stat.S_ISVTX
            and _fs_type(ancestor) not in _NO_PERMISSION_FS
        ):
            raise ModsFolderError(
                CODE_WORLD_WRITABLE,
                f"Parent folder is writable for everybody: {ancestor}",
                user_hint="A parent folder can be changed by every user.",
            )


def mods_folder_confirmation(path: Path) -> str | None:
    """
    Function: mods_folder_confirmation
    Description: Tells whether the user has to confirm a folder that passed check_mods_folder:
        a non-empty folder without mod files (CONFIRM_UNRELATED), or a folder (or, for a new
        one, its parent) that the group can write to (CONFIRM_SHARED; group write is common
        with umask 002, so it is asked, not refused), or a folder on a drive without access
        permissions (CONFIRM_NO_PERMISSIONS). Other world-writable folders were already
        refused by check_mods_folder.

    Args:
        path (Path): Resolved mod folder.

    Returns:
        str | None: A CONFIRM_* reason, or None if no question is needed.

    Raises:
        ModsFolderError: With CODE_ACCESS if the folder cannot be examined.
    """
    try:
        probe = _owner_probe(path)
        if probe.exists() and os.name != "nt":
            mode = probe.stat().st_mode
            if mode & stat.S_IWOTH and _fs_type(probe) in _NO_PERMISSION_FS:
                return CONFIRM_NO_PERMISSIONS
            if mode & stat.S_IWGRP:
                return CONFIRM_SHARED
        if path.is_dir() and not looks_like_mods_folder(path):
            return CONFIRM_UNRELATED
    except OSError as exc:
        raise _access_error(path, exc) from exc
    return None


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
    try:
        if path.is_dir():
            return
        parent_ok = path.parent.is_dir()
    except OSError as exc:
        raise _access_error(path, exc) from exc
    if not parent_ok:
        raise ModsFolderError(
            CODE_NO_PARENT,
            f"Parent folder missing: {path.parent}",
            user_hint="The parent folder does not exist.",
        )
    try:
        # 0o700: the folder holds the user's own mods; with umask 002 a plain mkdir would
        # make it group-writable.
        path.mkdir(mode=0o700)
    except PermissionError as exc:
        raise _access_error(path, exc) from exc
    except OSError as exc:
        raise ModsFolderError(
            CODE_CREATE, f"Cannot create {path}: {exc}", user_hint="Folder cannot be created."
        ) from exc


def check_new_folder_name(name: str) -> str:
    """
    Function: check_new_folder_name
    Description: Validates the name of a folder that is about to be created inside a chosen
        parent folder (at most 255 UTF-8 bytes). Only a single path component is accepted: no
        separators, no "." or "..", no control or Windows-forbidden characters, no trailing
        dot or space and no reserved Windows device names (also with an extension). Invisible
        characters (Unicode categories Cc, Cf, Zl and Zp, for example U+202E, U+200B, U+0085 or
        U+2028, plus a fixed list such as U+034F, U+3164 and U+2800) are
        refused and the name is normalized to NFC. The rules are the same on every platform so
        a folder made on Linux stays usable on Windows.

    Args:
        name (str): The name typed by the user.

    Returns:
        str: The name without surrounding whitespace, in NFC.

    Raises:
        ModsFolderError: With CODE_NAME if the name cannot be used.
    """
    stripped = unicodedata.normalize("NFC", name.strip())
    problem: str | None = None
    if not stripped or len(stripped.encode("utf-8", "replace")) > _MAX_NAME_BYTES:
        problem = "empty or too long (UTF-8 bytes)"
    elif stripped in (".", ".."):
        problem = "relative component"
    elif any(c in _NAME_FORBIDDEN_CHARS or ord(c) < 0x20 or ord(c) == 0x7F for c in stripped):
        problem = "forbidden character"
    elif any(c in _NAME_INVISIBLE_CHARS or is_dangerous_char(c) for c in stripped):
        problem = "invisible character"
    elif stripped.endswith("."):
        problem = "trailing dot"
    elif stripped.split(".", 1)[0].rstrip().lower() in _WINDOWS_RESERVED:
        problem = "reserved name"
    if problem is not None:
        raise ModsFolderError(
            CODE_NAME,
            f"Folder name rejected ({problem}): {name!r}",
            user_hint="This folder name cannot be used.",
        )
    return stripped
