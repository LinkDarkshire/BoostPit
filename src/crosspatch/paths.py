"""Resolution of per-user application directories (see docs/ARCHITEKTUR.md section 5.2)."""

from __future__ import annotations

import contextlib
import os
import platform
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from crosspatch.constants import APP_DIR_NAME
from crosspatch.errors import ConfigError

_CONFIG_FILE_NAME = "config.json"


@dataclass(frozen=True)
class AppPaths:
    """
    Class: AppPaths
    Description: Immutable set of directories used by the application.

    Attributes:
        config_dir (Path): Holds config.json and other settings files.
        cache_dir (Path): HTTP cache and images.
        state_dir (Path): Holds the logs/ directory.
        data_dir (Path): Base for user data; the suggested mod folder is data_dir / "mods".
    """

    config_dir: Path
    cache_dir: Path
    state_dir: Path
    data_dir: Path

    @property
    def config_file(self) -> Path:
        """
        Function: AppPaths.config_file
        Description: Returns the location of the main configuration file.

        Args:
            None

        Returns:
            Path: config_dir / "config.json".
        """
        return self.config_dir / _CONFIG_FILE_NAME

    @property
    def log_file(self) -> Path:
        """
        Function: AppPaths.log_file
        Description: Returns the location of the application log file.

        Args:
            None

        Returns:
            Path: state_dir / "logs" / "boostpit.log".
        """
        return self.state_dir / "logs" / "boostpit.log"


def _xdg_dir(env: Mapping[str, str], name: str, default: Path) -> Path:
    """
    Function: _xdg_dir
    Description: Reads an XDG base directory variable; empty or relative values
        are ignored as required by the XDG specification.

    Args:
        env (Mapping[str, str]): Environment variables.
        name (str): Variable name, for example "XDG_CACHE_HOME".
        default (Path): Fallback used when the variable is unusable.

    Returns:
        Path: The absolute base directory.
    """
    value = env.get(name, "")
    if value and Path(value).is_absolute():
        return Path(value)
    return default


def _windows_env_dir(env: Mapping[str, str], name: str, default: Path) -> Path:
    """
    Function: _windows_env_dir
    Description: Reads a Windows base directory variable; empty or relative
        values are discarded so the application never writes relative to the
        current working directory.

    Args:
        env (Mapping[str, str]): Environment variables.
        name (str): Variable name, for example "APPDATA".
        default (Path): Fallback used when the variable is unusable.

    Returns:
        Path: The absolute base directory.
    """
    value = env.get(name, "")
    if value and PureWindowsPath(value).is_absolute():
        return Path(value)
    return default


def _resolve_windows(env: Mapping[str, str], home: Path) -> AppPaths:
    """
    Function: _resolve_windows
    Description: Builds the Windows directory layout (APPDATA / LOCALAPPDATA).

    Args:
        env (Mapping[str, str]): Environment variables.
        home (Path): Home directory used when APPDATA/LOCALAPPDATA are missing.

    Returns:
        AppPaths: The Windows paths.
    """
    roaming = _windows_env_dir(env, "APPDATA", home / "AppData" / "Roaming")
    local = _windows_env_dir(env, "LOCALAPPDATA", home / "AppData" / "Local")
    return AppPaths(
        config_dir=roaming / APP_DIR_NAME,
        cache_dir=local / APP_DIR_NAME / "cache",
        state_dir=local / APP_DIR_NAME,
        data_dir=local / APP_DIR_NAME,
    )


def _resolve_posix(env: Mapping[str, str], home: Path) -> AppPaths:
    """
    Function: _resolve_posix
    Description: Builds the XDG layout; keeps the legacy config directory if it
        already contains a config.json.

    Args:
        env (Mapping[str, str]): Environment variables.
        home (Path): The user's home directory.

    Returns:
        AppPaths: The Linux/other paths.
    """
    legacy = home / ".config" / APP_DIR_NAME
    if (legacy / _CONFIG_FILE_NAME).is_file():
        config_dir = legacy
    else:
        config_dir = _xdg_dir(env, "XDG_CONFIG_HOME", home / ".config") / APP_DIR_NAME
    return AppPaths(
        config_dir=config_dir,
        cache_dir=_xdg_dir(env, "XDG_CACHE_HOME", home / ".cache") / APP_DIR_NAME,
        state_dir=_xdg_dir(env, "XDG_STATE_HOME", home / ".local" / "state") / APP_DIR_NAME,
        data_dir=_xdg_dir(env, "XDG_DATA_HOME", home / ".local" / "share") / APP_DIR_NAME,
    )


def resolve_app_paths(
    env: Mapping[str, str] | None = None,
    system: str | None = None,
    home: Path | None = None,
    cwd: Path | None = None,
) -> AppPaths:
    """
    Function: resolve_app_paths
    Description: Determines all application directories without creating them.
        Order: portable mode, Windows, Linux/other (with legacy config path).

    Args:
        env (Mapping[str, str] | None): Environment; defaults to os.environ.
        system (str | None): Platform name such as "Linux" or "Windows";
            defaults to platform.system().
        home (Path | None): Home directory; defaults to Path.home().
        cwd (Path | None): Working directory for portable mode; defaults to Path.cwd().

    Returns:
        AppPaths: The resolved directories.
    """
    env = os.environ if env is None else env
    system = platform.system() if system is None else system
    home = Path.home() if home is None else home

    if env.get("CROSSPATCH_PORTABLE") == "1":
        base = Path.cwd() if cwd is None else cwd
        # data_dir = base so that the suggested mod folder data_dir / "mods" is cwd/mods
        return AppPaths(config_dir=base, cache_dir=base / "cache", state_dir=base, data_dir=base)
    if system.lower() == "windows":
        return _resolve_windows(env, home)
    return _resolve_posix(env, home)


def _tighten_dir(directory: Path) -> None:
    """
    Function: _tighten_dir
    Description: Sets an existing directory owned by the current user to 0o700
        if group or others have access (older versions created 0o755).

    Args:
        directory (Path): Application directory.

    Returns:
        None
    """
    with contextlib.suppress(OSError):
        info = directory.stat()
        if info.st_uid == os.getuid() and info.st_mode & 0o077:
            directory.chmod(0o700)


def ensure_dirs(paths: AppPaths) -> None:
    """
    Function: ensure_dirs
    Description: Creates all four application directories if they are missing.
        On POSIX the config, state and data directories are created with mode
        0o700 (user only); existing directories named after the application and
        owned by the current user are tightened to 0o700 as well.

    Args:
        paths (AppPaths): The directories to create.

    Returns:
        None

    Raises:
        ConfigError: If a directory cannot be created.
    """
    private = (paths.config_dir, paths.state_dir, paths.data_dir)
    for directory in (paths.config_dir, paths.cache_dir, paths.state_dir, paths.data_dir):
        try:
            if os.name == "posix" and directory in private:
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                if directory.name == APP_DIR_NAME:  # never touch a portable base folder
                    _tighten_dir(directory)
            else:
                directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigError(
                f"Cannot create directory {directory}: {exc}",
                user_hint=f"The folder {directory} could not be created.",
            ) from exc
