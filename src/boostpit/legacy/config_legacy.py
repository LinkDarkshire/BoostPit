import platform
import os
import json
import sys
import ctypes
from pathlib import Path
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox
from boostpit.platform.qt_args import qt_argv

from .. import config as _config
from ..core.game import validate_game_dir
from ..core.mods_folder import (
    CONFIRM_NO_PERMISSIONS,
    CONFIRM_SHARED,
    ModsFolderError,
    check_mods_folder,
    create_mods_folder,
    mods_folder_confirmation,
)
from ..core.steam import find_game_installs
from ..errors import ConfigError, InvalidGameFolderError
from ..constants import APP_NAME
from ..paths import is_portable, resolve_app_paths
from ..platform.url_handler import register_url_handler
from ..ui.first_run import mods_folder_message

def is_packaged():
    """Checks if the application is running as a packaged executable."""
    return getattr(sys, 'frozen', False) or "__compiled__" in globals()


def get_config_dir():
    """Returns the configuration directory (delegates to boostpit.paths; creates nothing)."""
    return str(resolve_app_paths().config_dir)

CONFIG_DIR = get_config_dir()
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

def _ensure_app():
    """Returns the running QApplication or creates one with hardened Qt arguments (T-018)."""
    return QApplication.instance() or QApplication(qt_argv(sys.argv))


def _ask_folder(title):
    """Shows a folder chooser and returns the chosen path ("" if cancelled)."""
    return QFileDialog.getExistingDirectory(None, title)


def _choose_game_install(installs):
    """
    Lets the user pick one of several detected game installations.

    Args:
        installs: list of boostpit.core.steam.GameInstall (at least two).

    Returns:
        The chosen game folder as str, or "" if the dialog was cancelled.
    """
    labels = [f"{inst.game_root}  ({inst.steam.kind.value})" for inst in installs]
    label, ok = QInputDialog.getItem(
        None,
        "Setup: Game Directory",
        "The game was found in several places. Which one do you want to use?",
        labels,
        0,
        False,
    )
    if not ok:
        return ""
    return str(installs[labels.index(label)].game_root)


def _confirm_mods_folder(reason):
    """Asks whether a folder that needs confirmation may be used; returns True if so."""
    texts = {
        CONFIRM_NO_PERMISSIONS: "Drive without access permissions - other users could change your mods. Use anyway?",
        CONFIRM_SHARED: "Other users may be able to change this folder. Use it anyway?",
    }
    text = texts.get(reason, "This folder is not empty and does not look like a mod folder. Use it anyway?")
    answer = QMessageBox.question(None, "Mod folder", text)
    return answer == QMessageBox.StandardButton.Yes


def default_mods_folder(game_root=None):
    """
    Determines the default mods folder path based on operating mode.

    The chosen folder must pass core.mods_folder.check_mods_folder; a refusal shows the
    reason and asks again. Cancelling still exits (until T-057).
    """
    if is_portable():
        path = os.path.join(os.getcwd(), "mods")
        os.makedirs(path, exist_ok=True)
        return path

    _ensure_app()

    QMessageBox.information(None, f"Welcome to {APP_NAME}!", "Please select a folder to store your mods.\nNote: this is NOT your game's ~mods folder.")
    game = Path(game_root) if game_root else None
    while True:
        folder = _ask_folder("Select a folder to store your mods")
        if not folder:
            sys.exit("No mods folder selected. Exiting.")
        try:
            resolved = check_mods_folder(Path(folder), game.resolve() if game else None)
            reason = mods_folder_confirmation(resolved)
            if reason is not None and not _confirm_mods_folder(reason):
                continue
            create_mods_folder(resolved)
        except ModsFolderError as e:
            QMessageBox.warning(None, "Mod folder", mods_folder_message(e))
            continue
        except (OSError, RuntimeError) as e:
            print(f"Cannot use mod folder {folder}: {e}")
            QMessageBox.warning(None, "Mod folder", "This folder cannot be used. Please choose another one.")
            continue
        return str(resolved)

def default_game_folder():
    """
    Tries to auto-detect the game folder (all Steam libraries, Flatpak, Snap via
    core.steam.find_game_installs), and prompts the user if it fails or several are found.
    """
    default_root = ""
    detected = False
    try:
        installs = find_game_installs()
    except Exception as e:  # detection must never stop the setup
        print(f"Game detection failed: {e}")
        installs = []
    if len(installs) == 1:
        default_root = str(installs[0].game_root)
        detected = True
    elif installs:
        _ensure_app()
        default_root = _choose_game_install(installs)
        detected = bool(default_root)

    if not default_root:
        # Auto-detection failed, prompt the user.
        _ensure_app()
        QMessageBox.information(
            None,
            "Setup: Game Directory",
            "Could not automatically find Sonic Racing Crossworlds. Please select the game's installation folder."
        )
        while True:
            folder = _ask_folder("Select Sonic Racing Crossworlds Folder")
            if not folder:
                sys.exit("No game folder selected. Exiting.")
            try:
                default_root = str(validate_game_dir(Path(folder)))
                break
            except InvalidGameFolderError as e:
                QMessageBox.warning(None, "Game folder", e.user_hint or "This is not the game folder.")
    return default_root, detected

_original_stdout = sys.stdout
_original_stderr = sys.stderr
_console_streams = None

def show_console():
    if platform.system() != "Windows":
        print("Console toggling is only supported on Windows.")
        return
    global _console_streams
    try:
        if ctypes.windll.kernel32.AllocConsole():
            _console_streams = (
                open("CONOUT$", "w", buffering=1),
                open("CONOUT$", "w", buffering=1)
            )
            sys.stdout = _console_streams[0]
            sys.stderr = _console_streams[1]
            print(f"Welcome to {APP_NAME}'s Console logs! If you're a regular user there's really no point in having this enabled\nYou should only use this for debugging purposes, serves no other purpose really")
    except Exception as e:
        print(f"Failed to show console: {e}")
        sys.stdout = _original_stdout
        sys.stderr = _original_stderr

def hide_console():
    if platform.system() != "Windows":
        # Nothing to do on non-Windows platforms
        return
    global _console_streams
    try:
        sys.stdout = _original_stdout
        sys.stderr = _original_stderr
        if _console_streams:
            try:
                _console_streams[0].close()
                _console_streams[1].close()
            except:
                pass
            _console_streams = None
        ctypes.windll.kernel32.FreeConsole()
    except Exception as e:
        print(f"Failed to hide console: {e}")

def load_config():
    """Loads the configuration via boostpit.config; runs first-time setup dialogs if needed."""
    result = _config.load_config(Path(CONFIG_FILE))
    if result.status == _config.LoadStatus.OK:
        return _config.apply_defaults(result.config)

    if result.status == _config.LoadStatus.CORRUPT_BACKED_UP:
        QApplication.instance() or QApplication(qt_argv(sys.argv))
        QMessageBox.warning(
            None,
            "Configuration Error",
            f"Your config.json file was corrupt and has been backed up to:\n{result.backup_path}\n\nA new configuration will be created."
        )
    elif result.status == _config.LoadStatus.CORRUPT_NOT_BACKED_UP:
        QApplication.instance() or QApplication(qt_argv(sys.argv))
        QMessageBox.critical(
            None,
            "Configuration Error",
            f"Your config.json file is corrupt, but could not be backed up.\n\nError: {result.error}"
        )

    # No valid config exists. Create a new one.
    print("No valid configuration found. Creating a new one.")
    try:
        default_root, detected = default_game_folder()
        cfg = {
            "mods_folder": default_mods_folder(default_root),
            "game_root": default_root,
            **_config.derive_game_paths(Path(default_root)),
            "enabled_mods": {},
            "show_cmd_logs": False,
            "steam_detected": detected,
            "mod_priority": [],
            "window_size": "580x720"
        }
        cfg = _config.apply_defaults(cfg)
        save_config(cfg)
        return cfg
    except SystemExit as e:
        # This happens if the user cancels a folder dialog during first-time setup.
        sys.exit(f"Configuration setup cancelled. {e}")

def save_config(cfg):
    """Saves the configuration atomically via boostpit.config."""
    try:
        _config.save_config(Path(CONFIG_FILE), cfg)
    except ConfigError as e:
        print(f"Error saving config.json: {e}")
        raise

def register_url_protocol():
    """
    Registers the 1-Click URL scheme on Windows via platform.url_handler.register_url_handler
    (never raises; failures are logged). On other platforms nothing happens until T-091, so a
    foreign crosspatch: handler is never displaced (FA-31).
    """
    if platform.system() != "Windows":
        return
    register_url_handler(resolve_app_paths())
