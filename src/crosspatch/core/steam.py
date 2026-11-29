"""Finds Steam installations, their libraries and the game inside them (FA-01 to FA-04)."""

from __future__ import annotations

import contextlib
import importlib
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Any

from crosspatch.constants import STEAM_APP_ID
from crosspatch.core.game import is_valid_game_dir
from crosspatch.core.vdf import parse_vdf
from crosspatch.errors import VdfParseError

logger = logging.getLogger(__name__)

_DEFAULT_INSTALLDIR = "SonicRacingCrossWorlds"
_MAX_VDF_BYTES = 1024 * 1024
_MAX_LIBRARIES = 64
_FLATPAK_BASE = Path(".var") / "app" / "com.valvesoftware.Steam"


class SteamKind(StrEnum):
    """
    Class: SteamKind
    Description: Packaging flavour of a Steam installation.

    Attributes:
        NATIVE: Distribution package or Valve bootstrap installation.
        FLATPAK: Flatpak sandboxed Steam.
        SNAP: Snap packaged Steam.
        WINDOWS: Steam on Windows.
    """

    NATIVE = "native"
    FLATPAK = "flatpak"
    SNAP = "snap"
    WINDOWS = "windows"


@dataclass(frozen=True)
class SteamInstall:
    """
    Class: SteamInstall
    Description: A detected Steam installation.

    Attributes:
        root (Path): Resolved Steam root directory.
        kind (SteamKind): Packaging flavour.
    """

    root: Path
    kind: SteamKind


@dataclass(frozen=True)
class GameInstall:
    """
    Class: GameInstall
    Description: A valid installation of the game inside a Steam library.

    Attributes:
        game_root (Path): The game folder (.../steamapps/common/<installdir>).
        library (Path): Root of the library containing the game.
        steam (SteamInstall): The Steam installation that owns the library.
    """

    game_root: Path
    library: Path
    steam: SteamInstall


def _safe_is_file(path: Path) -> bool:
    """
    Function: _safe_is_file
    Description: Like Path.is_file() but treats permission and other OS errors
        as "not a file" so one unreadable library cannot abort detection.

    Args:
        path (Path): Path to check.

    Returns:
        bool: True if the path is a readable regular file.
    """
    try:
        return path.is_file()
    except OSError:
        return False


def _get_ci(data: dict[str, Any], key: str) -> Any:
    """
    Function: _get_ci
    Description: Looks up a key in a parsed VDF dictionary case-insensitively.

    Args:
        data (dict[str, Any]): Parsed VDF mapping.
        key (str): Key to find.

    Returns:
        Any: The value, or None if no key matches.
    """
    wanted = key.lower()
    for name, value in data.items():
        if isinstance(name, str) and name.lower() == wanted:
            return value
    return None


def _windows_registry_steam_path() -> Path | None:
    """
    Function: _windows_registry_steam_path
    Description: Reads the Steam path from the HKCU Valve Steam registry key (Windows only).

    Args:
        None

    Returns:
        Path | None: The registered path, or None if unavailable, not a
            string or not an absolute path.
    """
    try:
        winreg: Any = importlib.import_module("winreg")

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            value, _ = winreg.QueryValueEx(key, "SteamPath")
    except (ImportError, OSError):
        return None
    if not isinstance(value, str) or not value or not PureWindowsPath(value).is_absolute():
        return None
    return Path(value)


def candidate_steam_roots(home: Path, system: str) -> list[tuple[Path, SteamKind]]:
    """
    Function: candidate_steam_roots
    Description: Lists possible Steam root directories in display order,
        without checking whether they exist.

    Args:
        home (Path): The user's home directory.
        system (str): Platform name as returned by platform.system().

    Returns:
        list[tuple[Path, SteamKind]]: Candidate roots with their kind.
    """
    if system == "Windows":
        found: list[tuple[Path, SteamKind]] = []
        registered = _windows_registry_steam_path()
        if registered is not None:
            found.append((registered, SteamKind.WINDOWS))
        found.append((Path(r"C:\Program Files (x86)\Steam"), SteamKind.WINDOWS))
        return found
    flatpak = home / _FLATPAK_BASE
    return [
        (home / ".local" / "share" / "Steam", SteamKind.NATIVE),
        (home / ".steam" / "steam", SteamKind.NATIVE),
        (home / ".steam" / "root", SteamKind.NATIVE),
        (flatpak / ".local" / "share" / "Steam", SteamKind.FLATPAK),
        (flatpak / "data" / "Steam", SteamKind.FLATPAK),
        (home / "snap" / "steam" / "common" / ".local" / "share" / "Steam", SteamKind.SNAP),
    ]


def _system_name() -> str:
    """
    Function: _system_name
    Description: Returns the current platform name in platform.system() style.

    Args:
        None

    Returns:
        str: "Windows" on Windows, "Linux" otherwise.
    """
    return "Windows" if sys.platform == "win32" else "Linux"


def find_steam_installs(home: Path | None = None, system: str | None = None) -> list[SteamInstall]:
    """
    Function: find_steam_installs
    Description: Finds existing Steam installations; roots that resolve to the
        same directory (symlinks) are reported once.

    Args:
        home (Path | None): Home directory; defaults to Path.home().
        system (str | None): Platform name; defaults to the current platform.

    Returns:
        list[SteamInstall]: Installations in display order (native before Flatpak).
    """
    base = home if home is not None else Path.home()
    name = system if system is not None else _system_name()
    installs: list[SteamInstall] = []
    seen: set[Path] = set()
    for candidate, kind in candidate_steam_roots(base, name):
        try:
            if not (candidate / "steamapps").is_dir():
                continue
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        installs.append(SteamInstall(root=resolved, kind=kind))
    return installs


def _extract_library_paths(data: dict[str, Any]) -> list[str]:
    """
    Function: _extract_library_paths
    Description: Extracts library path strings from a parsed libraryfolders
        document in the new or the legacy format.

    Args:
        data (dict[str, Any]): Parsed VDF document.

    Returns:
        list[str]: Raw library paths in file order.
    """
    section = _get_ci(data, "libraryfolders")
    if not isinstance(section, dict):
        return []
    paths: list[str] = []
    for key, value in section.items():
        if not str(key).isdigit():
            continue
        if isinstance(value, dict):
            raw = _get_ci(value, "path")
            if isinstance(raw, str) and raw:
                paths.append(raw)
        elif isinstance(value, str) and value:
            paths.append(value)
    return paths


def _read_vdf_file(path: Path) -> dict[str, Any] | None:
    """
    Function: _read_vdf_file
    Description: Reads and parses a VDF file, logging a warning on failure.
        Files larger than 1 MiB are rejected without being parsed.

    Args:
        path (Path): File to read.

    Returns:
        dict[str, Any] | None: Parsed data, or None if missing or malformed.
    """
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_VDF_BYTES + 1)
        if len(raw) > _MAX_VDF_BYTES:
            logger.warning("Ignoring oversized Steam file %s (> %d bytes)", path, _MAX_VDF_BYTES)
            return None
        return parse_vdf(raw.decode("utf-8", errors="replace"))
    except (OSError, VdfParseError, RecursionError) as exc:
        logger.warning("Cannot read Steam file %s: %s", path, exc)
        return None


def _is_unc_or_device_path(raw: str) -> bool:
    """
    Function: _is_unc_or_device_path
    Description: Tells whether a Windows path string is a UNC share or a
        device/extended-length path, that is, it starts with two path
        separators (backslash or slash).

    Args:
        raw (str): The raw path string from a VDF file.

    Returns:
        bool: True if the path starts with two path separators.
    """
    normalized = raw.replace("/", "\\")
    return normalized.startswith("\\\\")


def read_library_folders(steam_root: Path, system: str | None = None) -> list[Path]:
    """
    Function: read_library_folders
    Description: Returns all existing library directories of a Steam root. The
        root itself is always the first entry; unmounted or missing libraries
        are skipped. A missing or broken libraryfolders.vdf only yields a warning.
        At most 64 library entries are considered; on Windows UNC and device
        paths are rejected.

    Args:
        steam_root (Path): Steam root directory.
        system (str | None): Platform name; defaults to the current platform.

    Returns:
        list[Path]: Existing library roots without duplicates.
    """
    libraries: list[Path] = [steam_root]
    seen: set[Path] = set()
    with contextlib.suppress(OSError):
        seen.add(steam_root.resolve())
    data: dict[str, Any] | None = None
    existed = False
    for candidate in (
        steam_root / "steamapps" / "libraryfolders.vdf",
        steam_root / "config" / "libraryfolders.vdf",
    ):
        if _safe_is_file(candidate):
            existed = True
            data = _read_vdf_file(candidate)
            if data is not None:
                break
    if not existed:
        logger.warning("No libraryfolders.vdf found below %s", steam_root)
    if data is None:
        return libraries
    windows = (system if system is not None else _system_name()) == "Windows"
    raw_paths = _extract_library_paths(data)
    if len(raw_paths) > _MAX_LIBRARIES:
        logger.warning(
            "Too many Steam libraries (%d); using the first %d", len(raw_paths), _MAX_LIBRARIES
        )
        raw_paths = raw_paths[:_MAX_LIBRARIES]
    for raw in raw_paths:
        if windows and _is_unc_or_device_path(raw):
            logger.warning("Ignoring UNC or device Steam library %r", raw)
            continue
        path = Path(raw)
        try:
            if not path.is_absolute() or not path.is_dir():
                logger.debug("Skipping unavailable Steam library %s", raw)
                continue
            resolved = path.resolve()
        except OSError:
            logger.debug("Skipping unreadable Steam library %s", raw)
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        libraries.append(path)
    return libraries


def _manifest_installdir(library: Path, app_id: int) -> str | None:
    """
    Function: _manifest_installdir
    Description: Reads the install directory name from an appmanifest file.

    Args:
        library (Path): Library root.
        app_id (int): Steam app id.

    Returns:
        str | None: The plain folder name, or None if missing or unsafe.
    """
    manifest = library / "steamapps" / f"appmanifest_{app_id}.acf"
    if not _safe_is_file(manifest):
        return None
    data = _read_vdf_file(manifest)
    if data is None:
        return None
    state = _get_ci(data, "AppState")
    if not isinstance(state, dict):
        return None
    name = _get_ci(state, "installdir")
    if not isinstance(name, str) or not name or name in {".", ".."}:
        return None
    if Path(name).name != name or "/" in name or "\\" in name or ":" in name:
        logger.warning("Ignoring unsafe installdir %r in %s", name, manifest)
        return None
    return name


def find_game_installs(
    app_id: int = STEAM_APP_ID, installs: Sequence[SteamInstall] | None = None
) -> list[GameInstall]:
    """
    Function: find_game_installs
    Description: Finds valid game installations in all libraries of the given
        (or detected) Steam installations. Results are deduplicated by their
        resolved game folder.

    Args:
        app_id (int): Steam app id of the game. Defaults to STEAM_APP_ID.
        installs (Sequence[SteamInstall] | None): Installations to search;
            detected automatically if None.

    Returns:
        list[GameInstall]: Valid installations, native before Flatpak.
    """
    steam_installs = list(installs) if installs is not None else find_steam_installs()
    results: list[GameInstall] = []
    seen: set[Path] = set()
    for steam in steam_installs:
        for library in read_library_folders(steam.root):
            names: list[str] = []
            from_manifest = _manifest_installdir(library, app_id)
            if from_manifest is not None:
                names.append(from_manifest)
            if _DEFAULT_INSTALLDIR not in names:
                names.append(_DEFAULT_INSTALLDIR)
            for name in names:
                game_root = library / "steamapps" / "common" / name
                if not is_valid_game_dir(game_root):
                    continue
                try:
                    resolved = game_root.resolve()
                except OSError:
                    continue
                if resolved not in seen:
                    seen.add(resolved)
                    results.append(GameInstall(game_root=game_root, library=library, steam=steam))
                break
    return results
