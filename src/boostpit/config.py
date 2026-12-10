"""Qt-free loading, migration and atomic saving of config.json (docs/ARCHITEKTUR.md 5.3)."""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from boostpit.errors import ConfigError

_LOG = logging.getLogger(__name__)

CONFIG_VERSION = 2
MAX_CONFIG_BYTES = 5 * 1024 * 1024
MAX_NESTING_DEPTH = 64

_DEFAULTS: dict[str, Any] = {
    "hide_sensitive_content": False,
    "blur_sensitive_previews": True,
    "check_app_updates": True,
    "browser": {"section": "Mod", "sort": "Generic_Newest"},
    "installed_view": {"category": None, "mod_type": None, "group_by_category": False},
}


class LoadStatus(StrEnum):
    """
    Class: LoadStatus
    Description: Outcome of load_config.

    Attributes:
        OK: The file was read successfully.
        MISSING: The file does not exist.
        CORRUPT_BACKED_UP: The file was invalid and has been renamed.
        CORRUPT_NOT_BACKED_UP: The file was invalid or unreadable and could not be renamed.
    """

    OK = "ok"
    MISSING = "missing"
    CORRUPT_BACKED_UP = "corrupt_backed_up"
    CORRUPT_NOT_BACKED_UP = "corrupt_not_backed_up"


@dataclass
class ConfigLoadResult:
    """
    Class: ConfigLoadResult
    Description: Result of load_config; never raised, always returned.

    Attributes:
        config (dict[str, Any]): The loaded configuration, {} unless status is OK.
        status (LoadStatus): What happened while loading.
        backup_path (Path | None): Location of the renamed corrupt file, if any.
        error (str | None): English description of the problem, if any.
    """

    config: dict[str, Any]
    status: LoadStatus
    backup_path: Path | None = None
    error: str | None = None


def _reject_constant(name: str) -> Any:
    """
    Function: _reject_constant
    Description: json parse_constant hook that rejects NaN/Infinity literals.

    Args:
        name (str): The offending literal.

    Returns:
        Any: Never returns.

    Raises:
        ValueError: Always.
    """
    raise ValueError(f"Non-finite number {name!r} is not allowed")


def _backup_corrupt(path: Path) -> Path:
    """
    Function: _backup_corrupt
    Description: Renames a corrupt config file to config.json.corrupt, or to a
        timestamped name if that already exists.

    Args:
        path (Path): The corrupt file.

    Returns:
        Path: The new location.

    Raises:
        OSError: If the rename fails.
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    names = [f"{path.name}.corrupt", f"{path.name}.corrupt.{stamp}"]
    names += [f"{path.name}.corrupt.{stamp}-{i}" for i in range(1, 100)]
    for name in names:
        target = path.with_name(name)
        if target.exists() or target.is_symlink():
            continue
        if _link_then_unlink(path, target):
            return target
    raise OSError(f"No free backup name for {path}")


def _link_then_unlink(path: Path, target: Path) -> bool:
    """
    Function: _link_then_unlink
    Description: Moves path to target without ever overwriting target: creates a
        hard link (fails if target exists) and removes the original. Falls back
        to os.replace where hard links are unavailable.

    Args:
        path (Path): Source file.
        target (Path): Destination, must not exist.

    Returns:
        bool: True if moved, False if target appeared meanwhile.

    Raises:
        OSError: If the move fails.
    """
    try:
        os.link(path, target)
    except FileExistsError:
        return False
    except (OSError, NotImplementedError, AttributeError):
        os.replace(path, target)  # noqa: PTH105 - fallback without hard-link support
        return True
    path.unlink()
    return True


def _corrupt(path: Path, reason: str) -> ConfigLoadResult:
    """
    Function: _corrupt
    Description: Builds the result for an invalid file and tries to back it up.

    Args:
        path (Path): The invalid file.
        reason (str): English description of the problem.

    Returns:
        ConfigLoadResult: CORRUPT_BACKED_UP or CORRUPT_NOT_BACKED_UP.
    """
    _LOG.warning("Configuration %s is invalid: %s", path, reason)
    try:
        backup = _backup_corrupt(path)
    except OSError as exc:
        _LOG.error("Could not back up corrupt configuration %s: %s", path, exc)
        return ConfigLoadResult({}, LoadStatus.CORRUPT_NOT_BACKED_UP, None, f"{reason}; {exc}")
    return ConfigLoadResult({}, LoadStatus.CORRUPT_BACKED_UP, backup, reason)


def _exceeds_depth(data: Any, limit: int) -> bool:
    """
    Function: _exceeds_depth
    Description: Iteratively checks whether lists/dicts are nested deeper than limit.

    Args:
        data (Any): Parsed JSON value.
        limit (int): Maximum allowed nesting depth.

    Returns:
        bool: True if the nesting exceeds limit.
    """
    stack: list[tuple[Any, int]] = [(data, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, dict):
            children: list[Any] = list(item.values())
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth > limit:
            return True
        stack.extend((child, depth + 1) for child in children)
    return False


def load_config(path: Path) -> ConfigLoadResult:
    """
    Function: load_config
    Description: Loads config.json without Qt. A missing file yields MISSING; an
        invalid file (bad JSON, not an object, too large) is renamed to
        config.json.corrupt. Never raises.

    Args:
        path (Path): Path of config.json.

    Returns:
        ConfigLoadResult: Configuration, status and optional backup path.
    """
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return ConfigLoadResult({}, LoadStatus.MISSING)
    except OSError as exc:
        return ConfigLoadResult({}, LoadStatus.CORRUPT_NOT_BACKED_UP, None, str(exc))
    if size > MAX_CONFIG_BYTES:
        return _corrupt(path, f"file too large ({size} bytes)")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ConfigLoadResult({}, LoadStatus.MISSING)
    except UnicodeDecodeError as exc:
        return _corrupt(path, f"invalid UTF-8: {exc}")
    except OSError as exc:
        return ConfigLoadResult({}, LoadStatus.CORRUPT_NOT_BACKED_UP, None, str(exc))
    try:
        data = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        return _corrupt(path, f"invalid JSON: {exc}")
    if not isinstance(data, dict):
        return _corrupt(path, f"top-level value is {type(data).__name__}, expected object")
    if _exceeds_depth(data, MAX_NESTING_DEPTH):
        return _corrupt(path, f"nesting deeper than {MAX_NESTING_DEPTH} levels")
    return ConfigLoadResult(data, LoadStatus.OK)


def apply_defaults(cfg: dict[str, Any]) -> dict[str, Any]:
    """
    Function: apply_defaults
    Description: Returns a copy of cfg with missing new keys added and
        config_version raised to the current version. Existing values and
        unknown keys are left untouched.

    Args:
        cfg (dict[str, Any]): The loaded configuration.

    Returns:
        dict[str, Any]: A new dictionary; cfg itself is not modified.
    """
    try:
        result = copy.deepcopy(cfg)
    except RecursionError:
        _LOG.warning("Configuration too deeply nested to copy; using a shallow copy")
        result = dict(cfg)
    for key, value in _DEFAULTS.items():
        if key not in result:
            result[key] = json.loads(json.dumps(value))
    version = result.get("config_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < CONFIG_VERSION:
        result["config_version"] = CONFIG_VERSION
    return result


def derive_game_paths(game_root: Path) -> dict[str, str]:
    """
    Function: derive_game_paths
    Description: Derives the three target folders from the game root as in v1.1.5.

    Args:
        game_root (Path): The game's installation folder.

    Returns:
        dict[str, str]: Keys game_mods_folder, ue4ss_mods_folder, ue4ss_logic_mods_folder.
    """
    union = Path(game_root) / "UNION"
    return {
        "game_mods_folder": str(union / "Content" / "Paks" / "~mods"),
        "ue4ss_mods_folder": str(union / "Binaries" / "Win64" / "ue4ss" / "Mods"),
        "ue4ss_logic_mods_folder": str(union / "Content" / "Paks" / "LogicMods"),
    }


def needs_first_run(cfg: Mapping[str, Any]) -> bool:
    """
    Function: needs_first_run
    Description: Tells whether the first-run setup is required.

    Args:
        cfg (Mapping[str, Any]): The configuration.

    Returns:
        bool: True if mods_folder or game_root is missing, empty or not a string.
    """
    for key in ("mods_folder", "game_root"):
        value = cfg.get(key)
        if not isinstance(value, str) or not value.strip():
            return True
    return False


def _write_tmp(tmp: Path, payload: bytes) -> None:
    """
    Function: _write_tmp
    Description: Creates a new temporary file exclusively (no symlink following)
        and writes payload durably.

    Args:
        tmp (Path): Path of the temporary file; must not exist.
        payload (bytes): Bytes to write.

    Returns:
        None

    Raises:
        OSError: If creation, writing or fsync fails.
    """
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(tmp, flags, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def _fsync_dir(directory: Path) -> None:
    """
    Function: _fsync_dir
    Description: Best-effort fsync of a directory so the rename is durable (POSIX only).

    Args:
        directory (Path): The directory to sync.

    Returns:
        None
    """
    if os.name != "posix":
        return
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save_config(path: Path, cfg: Mapping[str, Any]) -> None:
    """
    Function: save_config
    Description: Writes cfg atomically as UTF-8 JSON (indent 2): serialises
        first, writes a temporary file next to the target, fsyncs and replaces.
        The old file stays intact on any failure.

    Args:
        path (Path): Path of config.json.
        cfg (Mapping[str, Any]): The configuration; unknown keys are preserved.

    Returns:
        None

    Raises:
        ConfigError: If cfg is not serialisable or the file cannot be written.
    """
    try:
        payload = json.dumps(dict(cfg), indent=2, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ConfigError(
            f"Configuration is not serialisable: {exc}",
            user_hint="The settings could not be saved.",
        ) from exc
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_tmp(tmp, payload)
        os.replace(tmp, path)  # noqa: PTH105 - os.replace is the documented atomic primitive
    except OSError as exc:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise ConfigError(
            f"Cannot write configuration {path}: {exc}",
            user_hint="The settings could not be saved.",
        ) from exc
    _fsync_dir(path.parent)
