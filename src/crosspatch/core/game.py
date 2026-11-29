"""Game folder validation, mod target folders and game start via Steam (FA-05, FA-17, FA-18)."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from crosspatch.constants import STEAM_APP_ID
from crosspatch.errors import InvalidGameFolderError, LaunchError
from crosspatch.platform.procenv import clean_subprocess_env

if TYPE_CHECKING:
    from crosspatch.core.steam import SteamKind

logger = logging.getLogger(__name__)

_FLATPAK_STEAM_ID = "com.valvesoftware.Steam"


@dataclass(frozen=True)
class GameTargets:
    """
    Class: GameTargets
    Description: The mod target folders derived from a game root.

    Attributes:
        pak_mods (Path): <root>/UNION/Content/Paks/~mods
        ue4ss_mods (Path): <root>/UNION/Binaries/Win64/ue4ss/Mods
        ue4ss_logic_mods (Path): <root>/UNION/Content/Paks/LogicMods
        win64 (Path): <root>/UNION/Binaries/Win64
    """

    pak_mods: Path
    ue4ss_mods: Path
    ue4ss_logic_mods: Path
    win64: Path


_INVALID_HINT = (
    "This folder does not contain Sonic Racing CrossWorlds. Please select the game "
    "folder that contains the 'UNION' folder."
)


def is_valid_game_dir(path: Path) -> bool:
    """
    Function: is_valid_game_dir
    Description: Checks whether a folder looks like the game installation.

    Args:
        path (Path): Candidate game folder.

    Returns:
        bool: True if UNION/Content/Paks exists below the folder.
    """
    try:
        return (path / "UNION" / "Content" / "Paks").is_dir()
    except OSError:
        return False


def validate_game_dir(path: Path) -> Path:
    """
    Function: validate_game_dir
    Description: Validates a user-selected game folder and returns its resolved path.

    Args:
        path (Path): Folder chosen by the user.

    Returns:
        Path: The resolved game folder.

    Raises:
        InvalidGameFolderError: If the folder is not a game installation.
    """
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as exc:
        raise InvalidGameFolderError(
            f"Cannot resolve game folder {path}: {exc}",
            user_hint=_INVALID_HINT,
        ) from exc
    if not is_valid_game_dir(resolved):
        raise InvalidGameFolderError(
            f"Not a game folder (UNION/Content/Paks missing): {resolved}",
            user_hint=_INVALID_HINT,
        )
    return resolved


def game_targets(game_root: Path) -> GameTargets:
    """
    Function: game_targets
    Description: Derives the mod target folders from the game root (no filesystem access).

    Args:
        game_root (Path): The game installation folder.

    Returns:
        GameTargets: The four derived paths.
    """
    win64 = game_root / "UNION" / "Binaries" / "Win64"
    paks = game_root / "UNION" / "Content" / "Paks"
    return GameTargets(
        pak_mods=paks / "~mods",
        ue4ss_mods=win64 / "ue4ss" / "Mods",
        ue4ss_logic_mods=paks / "LogicMods",
        win64=win64,
    )


def is_ue4ss_installed(game_root: Path) -> bool:
    """
    Function: is_ue4ss_installed
    Description: Checks whether UE4SS is installed in the game folder.

    Args:
        game_root (Path): The game installation folder.

    Returns:
        bool: True if Win64/ue4ss is a folder and Win64/dwmapi.dll exists.
    """
    win64 = game_targets(game_root).win64
    try:
        return (win64 / "ue4ss").is_dir() and (win64 / "dwmapi.dll").exists()
    except OSError:
        return False


def build_launch_command(steam_kind: SteamKind | None, system: str) -> list[str]:
    """
    Function: build_launch_command
    Description: Builds the argument list that starts the game through Steam.

    Args:
        steam_kind (SteamKind | None): Steam flavour, or None if unknown.
        system (str): Platform name as returned by platform.system().

    Returns:
        list[str]: Command arguments; empty on Windows (os.startfile is used instead).
    """
    if system.lower() == "windows":
        return []
    url = f"steam://rungameid/{STEAM_APP_ID}"
    if steam_kind is not None and str(steam_kind) == "flatpak":
        return ["flatpak", "run", _FLATPAK_STEAM_ID, url]
    if shutil.which("steam"):
        return ["steam", url]
    return ["xdg-open", url]


def launch_game(steam_kind: SteamKind | None) -> None:
    """
    Function: launch_game
    Description: Starts the game through Steam in a detached process.

    Args:
        steam_kind (SteamKind | None): Steam flavour, or None if unknown.

    Returns:
        None

    Raises:
        LaunchError: If the start command is missing or cannot be executed.
    """
    system = platform.system()
    if system.lower() == "windows":
        try:
            os.startfile(f"steam://run/{STEAM_APP_ID}")  # type: ignore[attr-defined,unused-ignore]  # noqa: S606
        except OSError as exc:
            raise LaunchError(
                f"Failed to start game via os.startfile: {exc}",
                user_hint="Steam could not be started. Please start the game from Steam.",
            ) from exc
        return
    command = build_launch_command(steam_kind, system)
    logger.info("Launching game: %s", command)
    try:
        subprocess.Popen(  # noqa: S603
            command,
            start_new_session=True,
            env=clean_subprocess_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        raise LaunchError(
            f"Failed to start game with {command[0]}: {exc}",
            user_hint=(
                f"'{command[0]}' was not found or could not be started. "
                "Please start the game from Steam."
            ),
        ) from exc
