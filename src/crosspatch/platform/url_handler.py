"""Registration of the crosspatch: URL scheme (Linux .desktop/xdg-mime, Windows registry)."""

from __future__ import annotations

import configparser
import contextlib
import importlib
import io
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Any

from crosspatch.paths import AppPaths
from crosspatch.platform.procenv import clean_subprocess_env

logger = logging.getLogger(__name__)

DESKTOP_FILE_NAME = "crosspatch-url-handler.desktop"
SCHEME = "crosspatch"
MIME_TYPE = f"x-scheme-handler/{SCHEME}"
ENV_DISABLE = "CROSSPATCH_NO_URL_HANDLER"
_XDG_TIMEOUT = 5
_ICON_SOURCE = Path(__file__).resolve().parent.parent / "assets" / "logo" / "crosspatch-mark.svg"
_WIN_KEY_PATH = r"Software\Classes\crosspatch"


class RegistrationStatus(StrEnum):
    """
    Class: RegistrationStatus
    Description: Outcome of a URL handler registration attempt.

    Attributes:
        REGISTERED: Something was written or changed.
        UNCHANGED: Registration was already up to date.
        SKIPPED: Registration was disabled or unsupported.
        FAILED: Registration failed; details are logged.
    """

    REGISTERED = "registered"
    UNCHANGED = "unchanged"
    SKIPPED = "skipped"
    FAILED = "failed"


def _system(system: str | None) -> str:
    """
    Function: _system
    Description: Normalizes the platform name ("linux", "windows" or other).

    Args:
        system (str | None): Explicit override or None to detect.

    Returns:
        str: Lower-case platform name.
    """
    if system is not None:
        return system.lower()
    return "windows" if sys.platform == "win32" else sys.platform


def current_launch_argv() -> list[str]:
    """
    Function: current_launch_argv
    Description: Returns the command line that starts this application.

    Args:
        None

    Returns:
        list[str]: [$APPIMAGE] (only if absolute), [sys.executable] when frozen, otherwise
            [sys.executable, "-m", "crosspatch"].
    """
    appimage = os.environ.get("APPIMAGE")
    if appimage and (Path(appimage).is_absolute() or PureWindowsPath(appimage).is_absolute()):
        return [appimage]
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "crosspatch"]


def build_windows_command(argv: Sequence[str]) -> str:
    r"""
    Function: build_windows_command
    Description: Builds the registry shell command with every argument quoted.

    Args:
        argv (Sequence[str]): Launch command line.

    Returns:
        str: Command such as '"C:\\x.exe" "%1"'.
    """
    return " ".join([*(f'"{a}"' for a in argv), '"%1"'])


def desktop_exec_quote(arg: str) -> str:
    r"""
    Function: desktop_exec_quote
    Description: Quotes one argument for the Exec key of a desktop entry.

    Args:
        arg (str): Raw argument.

    Returns:
        str: Quoted argument with escapes for ", `, $, \\ and %% for literal percent.
    """
    out = arg.replace("%", "%%")
    for ch in ("\\", '"', "`", "$"):
        out = out.replace(ch, "\\" + ch)
    # The desktop file string level requires backslashes to be doubled again.
    out = out.replace("\\", "\\\\")
    out = out.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return f'"{out}"'


def build_desktop_entry(argv: Sequence[str], icon_name: str = "crosspatch") -> str:
    """
    Function: build_desktop_entry
    Description: Builds the content of the URL handler .desktop file.

    Args:
        argv (Sequence[str]): Launch command line.
        icon_name (str): Icon theme name. Defaults to "crosspatch".

    Returns:
        str: File content ending with a newline.
    """
    exec_line = " ".join([*(desktop_exec_quote(a) for a in argv), "%u"])
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=CrossPatch\n"
        "Comment=Sonic Racing CrossWorlds mod manager (1-Click handler)\n"
        f"Exec={exec_line}\n"
        f"Icon={icon_name}\n"
        "Terminal=false\n"
        "NoDisplay=true\n"
        f"MimeType={MIME_TYPE};\n"
        "Categories=Game;Utility;\n"
    )


def _xdg_home(name: str, default: str) -> Path:
    """
    Function: _xdg_home
    Description: Resolves an XDG base directory from the environment.

    Args:
        name (str): Variable name.
        default (str): Path relative to the home directory if unset.

    Returns:
        Path: Absolute base directory.
    """
    value = os.environ.get(name, "")
    if value and Path(value).is_absolute():
        return Path(value)
    return Path.home() / default


def _atomic_write(path: Path, content: str | bytes) -> None:
    """
    Function: _atomic_write
    Description: Writes a file atomically through a unique temporary sibling
        created with mkstemp; the temporary file is removed on failure.

    Args:
        path (Path): Destination.
        content (str | bytes): Text (written as UTF-8 with LF) or binary content.

    Returns:
        None
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_name, path)  # noqa: PTH105
    except BaseException:
        with contextlib.suppress(OSError):
            Path(tmp_name).unlink()
        raise


def _has_control_chars(argv: Sequence[str]) -> bool:
    """
    Function: _has_control_chars
    Description: Detects control characters (below 0x20 or 0x7f) in arguments.

    Args:
        argv (Sequence[str]): Arguments to check.

    Returns:
        bool: True when any argument contains a control character.
    """
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for arg in argv for ch in arg)


def _read_text(path: Path) -> str | None:
    """
    Function: _read_text
    Description: Reads a UTF-8 file, returning None when missing or unreadable.

    Args:
        path (Path): File to read.

    Returns:
        str | None: Content or None.
    """
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _query_default(xdg_mime: str) -> str | None:
    """
    Function: _query_default
    Description: Asks xdg-mime for the current default handler of the scheme.

    Args:
        xdg_mime (str): Path of the xdg-mime executable.

    Returns:
        str | None: Desktop file name or None when the call failed.
    """
    try:
        proc = subprocess.run(  # noqa: S603
            [xdg_mime, "query", "default", MIME_TYPE],
            env=clean_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=_XDG_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def _set_default_xdg(xdg_mime: str) -> bool:
    """
    Function: _set_default_xdg
    Description: Runs "xdg-mime default" for the scheme.

    Args:
        xdg_mime (str): Path of the xdg-mime executable.

    Returns:
        bool: True when the command succeeded.
    """
    try:
        proc = subprocess.run(  # noqa: S603
            [xdg_mime, "default", DESKTOP_FILE_NAME, MIME_TYPE],
            env=clean_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=_XDG_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("xdg-mime failed: %s", exc)
        return False
    return proc.returncode == 0


def _mimeapps_default(path: Path) -> str | None:
    """
    Function: _mimeapps_default
    Description: Reads the scheme default from a mimeapps.list file.

    Args:
        path (Path): mimeapps.list location.

    Returns:
        str | None: Configured value or None.
    """
    parser = _new_parser()
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error, UnicodeDecodeError):
        return None
    return parser.get("Default Applications", MIME_TYPE, fallback=None)


def _new_parser() -> configparser.ConfigParser:
    """
    Function: _new_parser
    Description: Creates a ConfigParser suited for mimeapps.list.

    Args:
        None

    Returns:
        configparser.ConfigParser: Case-preserving, non-interpolating parser.
    """
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    return parser


def _update_mimeapps(path: Path) -> bool:
    """
    Function: _update_mimeapps
    Description: Sets the scheme default directly in mimeapps.list, keeping
        all other content.

    Args:
        path (Path): mimeapps.list location.

    Returns:
        bool: True when the file was written.
    """
    parser = _new_parser()
    try:
        if path.exists():
            parser.read(path, encoding="utf-8")
        if not parser.has_section("Default Applications"):
            parser.add_section("Default Applications")
        parser.set("Default Applications", MIME_TYPE, DESKTOP_FILE_NAME)
        buffer = io.StringIO()
        parser.write(buffer, space_around_delimiters=False)
        _atomic_write(path.resolve(), buffer.getvalue())
    except (OSError, configparser.Error, UnicodeDecodeError) as exc:
        logger.warning("Could not update mimeapps.list: %s", exc)
        return False
    return True


def _register_linux() -> RegistrationStatus:
    """
    Function: _register_linux
    Description: Registers the handler via .desktop file, icon and xdg-mime
        (or mimeapps.list as fallback).

    Args:
        None

    Returns:
        RegistrationStatus: REGISTERED, UNCHANGED or FAILED.
    """
    data_home = _xdg_home("XDG_DATA_HOME", ".local/share")
    config_home = _xdg_home("XDG_CONFIG_HOME", ".config")
    changed = False

    argv = current_launch_argv()
    if _has_control_chars(argv):
        logger.error("Refusing to register URL handler: control characters in launch path")
        return RegistrationStatus.FAILED

    desktop = data_home / "applications" / DESKTOP_FILE_NAME
    expected = build_desktop_entry(argv)
    if _read_text(desktop) != expected:
        _atomic_write(desktop, expected)
        changed = True

    icon = data_home / "icons" / "hicolor" / "scalable" / "apps" / "crosspatch.svg"
    try:
        if _ICON_SOURCE.is_file() and (
            not icon.is_file() or icon.read_bytes() != _ICON_SOURCE.read_bytes()
        ):
            _atomic_write(icon, _ICON_SOURCE.read_bytes())
            changed = True
    except OSError as exc:
        logger.warning("Could not install icon: %s", exc)

    xdg_mime = shutil.which("xdg-mime", path=clean_subprocess_env().get("PATH"))
    mimeapps = config_home / "mimeapps.list"
    if xdg_mime and _query_default(xdg_mime) == DESKTOP_FILE_NAME:
        pass
    elif xdg_mime and _set_default_xdg(xdg_mime):
        changed = True
    elif _mimeapps_default(mimeapps) != DESKTOP_FILE_NAME:
        if not _update_mimeapps(mimeapps):
            return RegistrationStatus.FAILED
        changed = True

    if changed:
        updater = shutil.which("update-desktop-database", path=clean_subprocess_env().get("PATH"))
        if updater:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(  # noqa: S603
                    [updater, str(desktop.parent)],
                    env=clean_subprocess_env(),
                    capture_output=True,
                    timeout=_XDG_TIMEOUT,
                    check=False,
                )
    return RegistrationStatus.REGISTERED if changed else RegistrationStatus.UNCHANGED


def _register_windows() -> RegistrationStatus:
    """
    Function: _register_windows
    Description: Writes the HKCU registry entries for the crosspatch: scheme,
        identical to v1.1.5.

    Args:
        None

    Returns:
        RegistrationStatus: REGISTERED on success.
    """
    winreg: Any = importlib.import_module("winreg")

    command = build_windows_command(current_launch_argv())
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _WIN_KEY_PATH) as key:
        winreg.SetValue(key, None, winreg.REG_SZ, "URL:CrossPatch Protocol")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(key, r"shell\open\command") as command_key:
            winreg.SetValue(command_key, None, winreg.REG_SZ, command)
    return RegistrationStatus.REGISTERED


def register_url_handler(paths: AppPaths, *, system: str | None = None) -> RegistrationStatus:
    """
    Function: register_url_handler
    Description: Registers the crosspatch: scheme for the current platform.
        Never raises; failures are logged and reported as FAILED.

    Args:
        paths (AppPaths): Application directories (reserved for logging context).
        system (str | None): Platform override ("linux" or "windows").

    Returns:
        RegistrationStatus: Result of the registration.
    """
    try:
        if os.environ.get(ENV_DISABLE) == "1":
            return RegistrationStatus.SKIPPED
        name = _system(system)
        if name == "windows":
            return _register_windows()
        if name.startswith("linux"):
            return _register_linux()
        return RegistrationStatus.SKIPPED
    except Exception:
        logger.exception("URL handler registration failed (config dir: %s)", paths.config_dir)
        return RegistrationStatus.FAILED


def is_registered_handler(system: str | None = None) -> bool:
    """
    Function: is_registered_handler
    Description: Checks whether the handler is registered for the current user.

    Args:
        system (str | None): Platform override ("linux" or "windows").

    Returns:
        bool: True when the registration is present and points to this app.
    """
    try:
        name = _system(system)
        if name == "windows":
            winreg: Any = importlib.import_module("winreg")

            sub = _WIN_KEY_PATH + r"\shell\open\command"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub) as key:
                value = winreg.QueryValue(key, None)
            return bool(value == build_windows_command(current_launch_argv()))
        if name.startswith("linux"):
            desktop = (
                _xdg_home("XDG_DATA_HOME", ".local/share") / "applications" / DESKTOP_FILE_NAME
            )
            return _read_text(desktop) == build_desktop_entry(current_launch_argv())
    except Exception:
        logger.debug("is_registered_handler failed", exc_info=True)
    return False
