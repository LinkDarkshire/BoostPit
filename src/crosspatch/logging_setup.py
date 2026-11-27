"""Rotating log file setup (see docs/ARCHITEKTUR.md section 7.2)."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from crosspatch.errors import ConfigError
from crosspatch.paths import AppPaths

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_BYTES = 1024 * 1024
BACKUP_COUNT = 3
_HANDLER_MARK = "_crosspatch_handler"


def _level_from_env() -> int:
    """
    Function: _level_from_env
    Description: Reads CROSSPATCH_LOG_LEVEL; unknown or missing values mean INFO.

    Args:
        None

    Returns:
        int: A logging level constant.
    """
    value = os.environ.get("CROSSPATCH_LOG_LEVEL", "").strip().upper()
    level = logging.getLevelName(value) if value else logging.INFO
    return level if isinstance(level, int) else logging.INFO


def setup_logging(paths: AppPaths, *, level: int | None = None, console: bool = False) -> Path:
    """
    Function: setup_logging
    Description: Configures the root logger with a rotating UTF-8 log file
        (1 MiB, 3 backups) and optionally a console handler. Handlers from
        earlier calls are replaced, so repeated calls do not duplicate output.

    Args:
        paths (AppPaths): Application directories; the log goes to paths.log_file.
        level (int | None): Log level; defaults to CROSSPATCH_LOG_LEVEL or INFO.
        console (bool): If True, also log to stderr. Defaults to False.

    Returns:
        Path: The log file path.

    Raises:
        ConfigError: If the log directory or file cannot be created.
    """
    log_file = paths.log_file
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
    except OSError as exc:
        raise ConfigError(
            f"Cannot open log file {log_file}: {exc}",
            user_hint=f"The log file {log_file} could not be created.",
        ) from exc

    effective = _level_from_env() if level is None else level
    formatter = logging.Formatter(LOG_FORMAT)
    handlers: list[logging.Handler] = [file_handler]
    if console:
        handlers.append(logging.StreamHandler(sys.stderr))

    root = logging.getLogger()
    for old in [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]:
        root.removeHandler(old)
        old.close()
    for handler in handlers:
        handler.setFormatter(formatter)
        setattr(handler, _HANDLER_MARK, True)
        root.addHandler(handler)
    root.setLevel(effective)
    return log_file
