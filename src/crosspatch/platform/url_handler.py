"""Registration of the crosspatch: URL scheme (Linux .desktop/xdg-mime, Windows registry).

A foreign program that already handles the scheme is never displaced silently; it is only
replaced when the caller passes claim_default=True (architecture section 15.6, R-19).
"""

from __future__ import annotations

import configparser
import contextlib
import importlib
import io
import itertools
import logging
import os
import secrets
import shutil
import stat
import subprocess
import sys
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Any

from crosspatch.constants import (
    APP_ID,
    APP_NAME,
    APP_SUBTITLE,
    ONECLICK_SCHEME,
    URL_PROTOCOL_DESCRIPTION,
)
from crosspatch.paths import AppPaths
from crosspatch.platform.procenv import clean_subprocess_env

logger = logging.getLogger(__name__)

DESKTOP_FILE_NAME = f"{APP_ID}.desktop"
LEGACY_DESKTOP_FILE_NAME = "crosspatch-url-handler.desktop"
LEGACY_DESKTOP_COMMENT = "Comment=Sonic Racing CrossWorlds mod manager (1-Click handler)"
STARTUP_WM_CLASS = APP_NAME  # measured under X11: WM_CLASS class part == Qt applicationName
SCHEME = ONECLICK_SCHEME
MIME_TYPE = f"x-scheme-handler/{SCHEME}"
ENV_DISABLE = "BOOSTPIT_NO_URL_HANDLER"
_XDG_TIMEOUT = 5
_ICON_SOURCE = Path(__file__).resolve().parent.parent / "assets" / "logo" / "boostpit-mark.svg"
_MAX_TEXT_BYTES = 1024 * 1024
_MAX_ICON_BYTES = 64 * 1024
_MAX_DASHES = 10
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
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
        FOREIGN: Another program is the default handler; nothing was changed.
    """

    REGISTERED = "registered"
    UNCHANGED = "unchanged"
    SKIPPED = "skipped"
    FAILED = "failed"
    FOREIGN = "foreign"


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


def _appimage_is_plausible(appimage: str) -> bool:
    """
    Function: _appimage_is_plausible
    Description: Checks that an inherited APPIMAGE value really belongs to this process:
        absolute existing file, absolute APPDIR, and sys.executable located below APPDIR.

    Args:
        appimage (str): Value of the APPIMAGE environment variable.

    Returns:
        bool: True when the value may be used as launch path.
    """
    appdir = os.environ.get("APPDIR", "")
    if not Path(appimage).is_absolute() or not appdir or not Path(appdir).is_absolute():
        return False
    try:
        if not Path(appimage).is_file():
            return False
        resolved_appdir = Path(appdir).resolve()
        if resolved_appdir == Path(resolved_appdir.anchor):
            return False
        return Path(sys.executable).resolve().is_relative_to(resolved_appdir)
    except (OSError, RuntimeError):
        return False


def current_launch_argv() -> list[str]:
    """
    Function: current_launch_argv
    Description: Returns the command line that starts this application.

    Args:
        None

    Returns:
        list[str]: [$APPIMAGE] (only if plausible, see _appimage_is_plausible), [sys.executable]
            when frozen, otherwise [sys.executable, "-m", "crosspatch"].
    """
    appimage = os.environ.get("APPIMAGE")
    if appimage:
        if sys.platform == "win32":
            if Path(appimage).is_absolute() or PureWindowsPath(appimage).is_absolute():
                return [appimage]
        elif _appimage_is_plausible(appimage):
            return [appimage]
        else:
            logger.warning("Ignoring implausible APPIMAGE value; using the interpreter path")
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


def build_desktop_entry(argv: Sequence[str], icon_name: str = APP_ID) -> str:
    """
    Function: build_desktop_entry
    Description: Builds the content of the URL handler .desktop file.

    Args:
        argv (Sequence[str]): Launch command line.
        icon_name (str): Icon theme name. Defaults to the application id.

    Returns:
        str: File content ending with a newline.
    """
    exec_line = " ".join([*(desktop_exec_quote(a) for a in argv), "%u"])
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        f"GenericName={APP_SUBTITLE}\n"
        f"Comment={APP_SUBTITLE}\n"
        f"Exec={exec_line}\n"
        f"Icon={icon_name}\n"
        "Terminal=false\n"
        f"StartupWMClass={STARTUP_WM_CLASS}\n"
        f"MimeType={MIME_TYPE};\n"
        "Categories=Game;Utility;\n"
        f"X-{APP_NAME}-Managed=true\n"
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
        created with O_EXCL (retrying on name collisions); the data is fsynced before
        os.replace. The mode of an existing destination is preserved
        (group/other write bits cleared), new files get
        0o666 & ~umask applied by the kernel (the process umask is never changed).
        The temporary file is removed on failure.

    Args:
        path (Path): Destination.
        content (str | bytes): Text (written as UTF-8 with LF) or binary content.

    Returns:
        None

    Raises:
        OSError: If the file cannot be written or replaced.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    mode: int | None = None
    if os.name != "nt":
        with contextlib.suppress(OSError):
            mode = stat.S_IMODE(path.stat().st_mode) & ~0o022
    # Create the temporary file ourselves with 0o666 so the kernel applies the umask;
    # the process umask is never modified (thread safe).
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = -1
    tmp_name = ""
    for _ in range(100):
        tmp_name = str(path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp")
        try:
            fd = os.open(tmp_name, flags, 0o666)
            break
        except FileExistsError:
            continue
    if fd < 0:
        raise FileExistsError(f"Could not create a unique temporary file next to {path}")
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            handle.write(data)
            handle.flush()
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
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


def _read_limited(
    path: Path, limit: int, *, follow: bool = True, head: int | None = None
) -> bytes | None:
    """
    Function: _read_limited
    Description: Reads at most a bounded number of bytes from a regular file. The
        file type and size are checked on the open handle (fstat); O_NONBLOCK keeps
        FIFOs from blocking.

    Args:
        path (Path): File to read.
        limit (int): Maximum allowed file size in bytes.
        follow (bool): If False, symlinks are refused (O_NOFOLLOW). Defaults to True.
        head (int | None): If set, only this many leading bytes are read.

    Returns:
        bytes | None: Content, or None when missing, not a regular file, too large
            or unreadable.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    if not follow:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        chunks: list[bytes] = []
        remaining = info.st_size if head is None else min(head, info.st_size)
        while remaining > 0:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def _read_text(path: Path) -> str | None:
    """
    Function: _read_text
    Description: Reads a UTF-8 file (regular files up to 1 MiB only), returning
        None when missing, unsuitable or unreadable.

    Args:
        path (Path): File to read.

    Returns:
        str | None: Content or None.
    """
    data = _read_limited(path, _MAX_TEXT_BYTES)
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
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
    text = _read_text(path)
    if text is None:
        return None
    try:
        parser.read_string(text)
    except configparser.Error:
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
        resolved = path.resolve()
        if resolved.exists():
            text = _read_text(resolved)
            if text is None:
                logger.warning("mimeapps.list is not a readable regular file; not touching it")
                return False
            parser.read_string(text)
        if not parser.has_section("Default Applications"):
            parser.add_section("Default Applications")
        parser.set("Default Applications", MIME_TYPE, DESKTOP_FILE_NAME)
        buffer = io.StringIO()
        parser.write(buffer, space_around_delimiters=False)
        _atomic_write(resolved, buffer.getvalue())
    except (OSError, RuntimeError, configparser.Error, UnicodeDecodeError) as exc:
        logger.warning("Could not update mimeapps.list: %s", exc)
        return False
    return True


def _icon_matches(icon: Path, source: bytes) -> bool:
    """
    Function: _icon_matches
    Description: Compares an installed icon with the expected bytes without reading
        symlinks, non-regular files, files above 64 KiB or whose size differs.

    Args:
        icon (Path): Installed icon location.
        source (bytes): Expected icon content.

    Returns:
        bool: True when the icon is a regular file with identical content.
    """
    try:
        info = icon.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size != len(source)
            or info.st_size > _MAX_ICON_BYTES
        ):
            return False
        return _read_limited(icon, _MAX_ICON_BYTES, follow=False) == source
    except OSError:
        return False


def _remove_legacy_icon(data_home: Path) -> bool:
    """
    Function: _remove_legacy_icon
    Description: Removes the 256x256 PNG icon written by earlier registrations, which
        would shadow the scalable SVG. Only that single file is removed: a symlink is
        unlinked itself (never followed); a regular file only when it is at most 1 MiB
        and starts with the PNG signature.

    Args:
        data_home (Path): XDG data home directory.

    Returns:
        bool: True when a file was removed.
    """
    legacy = data_home / "icons" / "hicolor" / "256x256" / "apps" / "crosspatch.png"
    try:
        info = legacy.lstat()
    except OSError:
        return False
    try:
        if stat.S_ISLNK(info.st_mode):
            legacy.unlink()
            return True
        head = None
        if stat.S_ISREG(info.st_mode) and info.st_size <= _MAX_TEXT_BYTES:
            head = _read_limited(legacy, _MAX_TEXT_BYTES, follow=False, head=len(_PNG_SIGNATURE))
        if head != _PNG_SIGNATURE:
            logger.debug("Leaving legacy icon in place (not a small PNG file)")
            return False
        legacy.unlink()
        return True
    except OSError as exc:
        logger.warning("Could not remove legacy icon: %s", exc)
    return False


def _remove_legacy_desktop(data_home: Path) -> bool:
    """
    Function: _remove_legacy_desktop
    Description: Removes the .desktop file written by the fork, but only when it is a
        regular file of at most 64 KiB (symlinks are never followed) that contains both
        the scheme MimeType line and the legacy Comment line. Anything else is left alone.

    Args:
        data_home (Path): XDG data home directory.

    Returns:
        bool: True when the file was removed.
    """
    legacy = data_home / "applications" / LEGACY_DESKTOP_FILE_NAME
    try:
        info = legacy.lstat()
    except OSError:
        return False
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_ICON_BYTES:
            return False
        data = _read_limited(legacy, _MAX_ICON_BYTES, follow=False)
        if data is None:
            return False
        lines = {line.strip() for line in data.decode("utf-8", errors="replace").splitlines()}
        if f"MimeType={MIME_TYPE};" not in lines or LEGACY_DESKTOP_COMMENT not in lines:
            logger.debug("Leaving legacy desktop file in place (not written by the fork)")
            return False
        legacy.unlink()
        return True
    except OSError as exc:
        logger.warning("Could not remove legacy desktop file: %s", exc)
    return False


def _remove_legacy_svg(data_home: Path, source: bytes) -> bool:
    """
    Function: _remove_legacy_svg
    Description: Removes the old scalable crosspatch.svg icon, but only when it is a regular
        file of at most 64 KiB that is byte-identical with the current mark.

    Args:
        data_home (Path): XDG data home directory.
        source (bytes): Content of the current icon.

    Returns:
        bool: True when the file was removed.
    """
    legacy = data_home / "icons" / "hicolor" / "scalable" / "apps" / "crosspatch.svg"
    if not _icon_matches(legacy, source):
        return False
    try:
        legacy.unlink()
    except OSError as exc:
        logger.warning("Could not remove legacy icon: %s", exc)
        return False
    return True


def _applications_dirs() -> list[Path]:
    """
    Function: _applications_dirs
    Description: Lists all applications/ directories of XDG_DATA_HOME and XDG_DATA_DIRS.

    Args:
        None

    Returns:
        list[Path]: Absolute directories in lookup order.
    """
    raw = os.environ.get("XDG_DATA_DIRS", "") or "/usr/local/share:/usr/share"
    bases = [_xdg_home("XDG_DATA_HOME", ".local/share")]
    bases.extend(Path(p) for p in raw.split(os.pathsep) if p and Path(p).is_absolute())
    return [base / "applications" for base in bases]


def _desktop_id_exists(desktop_id: str) -> bool:
    """
    Function: _desktop_id_exists
    Description: Checks whether a desktop file ID exists in any applications/ directory.
        Dashes may stand for sub directories, as defined by the desktop entry specification.

    Args:
        desktop_id (str): Desktop file ID such as "firefox.desktop".

    Returns:
        bool: True when a matching file exists.
    """
    if not desktop_id or "/" in desktop_id or desktop_id in {".", ".."}:
        return False
    dashes = [i for i, ch in enumerate(desktop_id) if ch == "-"]
    if len(dashes) > _MAX_DASHES:
        return True  # too ambiguous to check; assume it exists (never displace)
    candidates: list[str] = []
    for mask in itertools.product((False, True), repeat=len(dashes)):
        chars = list(desktop_id)
        for idx, as_dir in zip(dashes, mask, strict=True):
            if as_dir:
                chars[idx] = "/"
        candidates.append("".join(chars))
    for directory in _applications_dirs():
        for candidate in candidates:
            try:
                if (directory / candidate).exists():
                    return True
            except OSError:
                continue
    return False


def _config_dirs() -> list[Path]:
    """
    Function: _config_dirs
    Description: Lists the absolute directories of XDG_CONFIG_DIRS (default /etc/xdg).

    Args:
        None

    Returns:
        list[Path]: System wide configuration directories in priority order.
    """
    raw = os.environ.get("XDG_CONFIG_DIRS", "") or "/etc/xdg"
    return [Path(p) for p in raw.split(os.pathsep) if p and Path(p).is_absolute()]


def _mimeapps_files() -> list[Path]:
    """
    Function: _mimeapps_files
    Description: Lists all mimeapps.list files in specification order: $XDG_CONFIG_HOME,
        $XDG_CONFIG_DIRS, $XDG_DATA_HOME/applications, $XDG_DATA_DIRS/applications.

    Args:
        None

    Returns:
        list[Path]: Candidate files, highest priority first.
    """
    files = [_xdg_home("XDG_CONFIG_HOME", ".config") / "mimeapps.list"]
    files.extend(d / "mimeapps.list" for d in _config_dirs())
    files.extend(d / "mimeapps.list" for d in _applications_dirs())
    return files


def _mimeapps_lookup() -> str | None:
    """
    Function: _mimeapps_lookup
    Description: Finds the scheme default across all mimeapps.list files. The first file
        with an entry wins; of a list value the first existing desktop ID is preferred.

    Args:
        None

    Returns:
        str | None: Desktop file ID or None when no file configures the scheme.
    """
    for path in _mimeapps_files():
        value = _mimeapps_default(path)
        if value is None:
            continue
        ids = [v.strip() for v in value.split(";") if v.strip()]
        if not ids:
            continue
        for desktop_id in ids:
            if _desktop_id_exists(desktop_id):
                return desktop_id
        return ids[0]
    return None


def current_handler(system: str | None = None) -> str | None:
    """
    Function: current_handler
    Description: Returns the current default handler of the crosspatch: scheme.

    Args:
        system (str | None): Platform override ("linux" or "windows").

    Returns:
        str | None: Linux: desktop file ID of the default; Windows: program path from
            the shell open command; None when none is set or it cannot be determined.
    """
    try:
        name = _system(system)
        if name == "windows":
            return _windows_handler()
        if name.startswith("linux"):
            xdg_mime = shutil.which("xdg-mime", path=clean_subprocess_env().get("PATH"))
            value = _query_default(xdg_mime) if xdg_mime else None
            if not value:
                value = _mimeapps_lookup()
            return (value or "").strip() or None
    except Exception:
        logger.debug("current_handler failed", exc_info=True)
    return None


def _register_linux(claim_default: bool) -> RegistrationStatus:
    """
    Function: _register_linux
    Description: Registers the handler via .desktop file, icon and xdg-mime
        (or mimeapps.list as fallback). Replaces the fork's files, and leaves a foreign
        default handler untouched unless claim_default is set.

    Args:
        claim_default (bool): Take over the default even from a foreign handler.

    Returns:
        RegistrationStatus: REGISTERED, UNCHANGED, FOREIGN or FAILED.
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
    if _remove_legacy_desktop(data_home):
        changed = True

    icon = data_home / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
    try:
        if _ICON_SOURCE.is_file():
            source = _ICON_SOURCE.read_bytes()
            if not _icon_matches(icon, source):
                _atomic_write(icon, source)
                changed = True
            if _remove_legacy_svg(data_home, source):
                changed = True
    except OSError as exc:
        logger.warning("Could not install icon: %s", exc)
    if _remove_legacy_icon(data_home):
        changed = True

    status = _ensure_default_linux(claim_default, config_home)
    if status is RegistrationStatus.FAILED:
        return status
    if status is RegistrationStatus.REGISTERED:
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
    if status is RegistrationStatus.FOREIGN:
        return status
    return RegistrationStatus.REGISTERED if changed else RegistrationStatus.UNCHANGED


def _ensure_default_linux(claim_default: bool, config_home: Path) -> RegistrationStatus:
    """
    Function: _ensure_default_linux
    Description: Makes this application the default handler of the scheme unless a foreign,
        existing handler is set and claim_default is False (R-19).

    Args:
        claim_default (bool): Take over the default even from a foreign handler.
        config_home (Path): XDG config home directory (location of mimeapps.list).

    Returns:
        RegistrationStatus: UNCHANGED (already ours), REGISTERED (default written),
            FOREIGN (left untouched) or FAILED.
    """
    current = current_handler("linux")
    if current == DESKTOP_FILE_NAME:
        return RegistrationStatus.UNCHANGED
    # The fork's ID counts as ours only through the removal of its own file: a legacy file
    # that is still present (foreign content) makes the ID exist and therefore foreign.
    ours_to_replace = current is None or not _desktop_id_exists(current)
    if not (claim_default or ours_to_replace):
        logger.info("Another application handles %s links (%s); not changing it", SCHEME, current)
        return RegistrationStatus.FOREIGN
    xdg_mime = shutil.which("xdg-mime", path=clean_subprocess_env().get("PATH"))
    if xdg_mime and _set_default_xdg(xdg_mime):
        return RegistrationStatus.REGISTERED
    mimeapps = config_home / "mimeapps.list"
    if _mimeapps_default(mimeapps) != DESKTOP_FILE_NAME and not _update_mimeapps(mimeapps):
        return RegistrationStatus.FAILED
    return RegistrationStatus.REGISTERED


def _windows_program(command: str) -> str | None:
    """
    Function: _windows_program
    Description: Extracts the program path (first token) from a registry shell command.

    Args:
        command (str): Value of the shell open command.

    Returns:
        str | None: Program path, or None for an empty command.
    """
    text = command.strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        token = text[1:end] if end > 0 else text[1:]
    else:
        token = text.split(None, 1)[0]
    return token or None


def _read_windows_command(winreg: Any, hive: Any) -> str | None:
    """
    Function: _read_windows_command
    Description: Reads the crosspatch: shell open command of a registry hive. REG_EXPAND_SZ
        values are expanded.

    Args:
        winreg (Any): The winreg module (or a stand-in).
        hive (Any): Root key such as HKEY_CURRENT_USER.

    Returns:
        str | None: Command string, or None when the key or value does not exist.

    Raises:
        OSError: If the value cannot be read or has an unexpected type.
    """
    try:
        with winreg.OpenKey(hive, _WIN_KEY_PATH + r"\shell\open\command") as key:
            value, kind = winreg.QueryValueEx(key, "")
    except FileNotFoundError:
        return None
    if not isinstance(value, str):
        raise OSError("unexpected registry value type")
    if kind == winreg.REG_EXPAND_SZ:
        value = winreg.ExpandEnvironmentStrings(value)
    return str(value)


def _windows_command_is_free(command: str, own_command: str) -> bool:
    """
    Function: _windows_command_is_free
    Description: Decides whether an existing command may be replaced without asking (R-19):
        only the own command, an empty command, or a quoted absolute path of a program that
        no longer exists. Everything else (unquoted, relative, unexpanded variables,
        existing program) counts as foreign.

    Args:
        command (str): Existing shell open command.
        own_command (str): Command this application would write.

    Returns:
        bool: True when it is safe to overwrite.
    """
    text = command.strip()
    if not text or os.path.normcase(text) == os.path.normcase(own_command):
        return True
    if not text.startswith('"'):
        return False
    program = _windows_program(text)
    if program is None or "%" in program:
        return False
    if not (Path(program).is_absolute() or PureWindowsPath(program).is_absolute()):
        return False
    try:
        return not os.path.exists(program)  # noqa: PTH110
    except OSError:
        return False


def _windows_handler() -> str | None:
    """
    Function: _windows_handler
    Description: Reads the program that currently opens crosspatch: links (HKCU first,
        then HKLM).

    Args:
        None

    Returns:
        str | None: Program path or None when nothing is set or it cannot be read.
    """
    winreg: Any = importlib.import_module("winreg")
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            command = _read_windows_command(winreg, hive)
        except OSError:
            return None
        if command is not None:
            return _windows_program(command)
    return None


def _register_windows(claim_default: bool) -> RegistrationStatus:
    """
    Function: _register_windows
    Description: Writes the HKCU registry entries for the crosspatch: scheme, unless an
        existing foreign program handles it (HKLM is only consulted when HKCU has no entry,
        because HKCU shadows HKLM), or the existing
        value cannot be judged, and claim_default is False (R-19).

    Args:
        claim_default (bool): Take over the scheme even from a foreign program.

    Returns:
        RegistrationStatus: REGISTERED on success or FOREIGN when left untouched.
    """
    winreg: Any = importlib.import_module("winreg")

    argv = current_launch_argv()
    command = build_windows_command(argv)
    if not claim_default:
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                existing = _read_windows_command(winreg, hive)
            except OSError as exc:
                logger.info("Cannot read the %s handler (%s); not changing it", SCHEME, exc)
                return RegistrationStatus.FOREIGN
            if existing is None:
                continue  # key missing: the next (system wide) hive is the effective handler
            if not _windows_command_is_free(existing, command):
                logger.info("Another program handles %s links; not changing it", SCHEME)
                return RegistrationStatus.FOREIGN
            break  # HKCU shadows HKLM, so a free HKCU entry decides

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _WIN_KEY_PATH) as key:
        winreg.SetValue(key, None, winreg.REG_SZ, URL_PROTOCOL_DESCRIPTION)
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(key, r"shell\open\command") as command_key:
            winreg.SetValue(command_key, None, winreg.REG_SZ, command)
    return RegistrationStatus.REGISTERED


def register_url_handler(
    paths: AppPaths, *, system: str | None = None, claim_default: bool = False
) -> RegistrationStatus:
    """
    Function: register_url_handler
    Description: Registers the crosspatch: scheme for the current platform. A foreign
        existing default handler is kept unless claim_default is set. Never raises;
        failures are logged and reported as FAILED.

    Args:
        paths (AppPaths): Application directories (reserved for logging context).
        system (str | None): Platform override ("linux" or "windows").
        claim_default (bool): Replace a foreign default handler. Defaults to False.

    Returns:
        RegistrationStatus: Result of the registration.
    """
    try:
        if os.environ.get(ENV_DISABLE) == "1":
            return RegistrationStatus.SKIPPED
        name = _system(system)
        if name == "windows":
            return _register_windows(claim_default)
        if name.startswith("linux"):
            return _register_linux(claim_default)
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

            value = _read_windows_command(winreg, winreg.HKEY_CURRENT_USER)
            return value == build_windows_command(current_launch_argv())
        if name.startswith("linux"):
            desktop = (
                _xdg_home("XDG_DATA_HOME", ".local/share") / "applications" / DESKTOP_FILE_NAME
            )
            return _read_text(desktop) == build_desktop_entry(current_launch_argv())
    except Exception:
        logger.debug("is_registered_handler failed", exc_info=True)
    return False
