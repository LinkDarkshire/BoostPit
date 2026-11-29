"""Rotating log file setup (see docs/ARCHITEKTUR.md section 7.2)."""

from __future__ import annotations

import contextlib
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from crosspatch.errors import ConfigError
from crosspatch.paths import AppPaths

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_BYTES = 1024 * 1024
BACKUP_COUNT = 3
_HANDLER_MARK = "_crosspatch_handler"


class _SafeFormatter(logging.Formatter):
    """
    Class: _SafeFormatter
    Description: Formatter that prevents log injection by escaping CR and LF
        in the message part of a record; traceback continuation lines are
        prefixed so they cannot look like log entries.

    Attributes:
        None
    """

    def formatMessage(self, record: logging.LogRecord) -> str:  # noqa: N802
        """
        Function: _SafeFormatter.formatMessage
        Description: Formats the record and replaces CR/LF in the result by
            the literal sequences backslash-r and backslash-n.

        Args:
            record (logging.LogRecord): The record being formatted.

        Returns:
            str: The single-line formatted message.
        """
        text = super().formatMessage(record)
        return text.replace("\r", "\\r").replace("\n", "\\n")

    def format(self, record: logging.LogRecord) -> str:
        """
        Function: _SafeFormatter.format
        Description: Formats the record without reusing a traceback text that
            another handler cached on the record, so the prefixing always applies.

        Args:
            record (logging.LogRecord): The record being formatted.

        Returns:
            str: The formatted entry.
        """
        cached = record.exc_text
        record.exc_text = None
        try:
            return super().format(record)
        finally:
            record.exc_text = cached

    def formatException(self, ei: Any) -> str:  # noqa: N802
        """
        Function: _SafeFormatter.formatException
        Description: Formats the traceback and prefixes every line after the
            first with "  | " so exception text containing line breaks cannot
            forge a log entry.

        Args:
            ei (Any): Exception info tuple.

        Returns:
            str: The prefixed traceback text.
        """
        return _prefix_lines(super().formatException(ei))

    def formatStack(self, stack_info: str) -> str:  # noqa: N802
        """
        Function: _SafeFormatter.formatStack
        Description: Formats the stack text with the same line prefix as tracebacks.

        Args:
            stack_info (str): Stack text.

        Returns:
            str: The prefixed stack text.
        """
        return _prefix_lines(super().formatStack(stack_info))


def _prefix_lines(text: str) -> str:
    """
    Function: _prefix_lines
    Description: Prefixes all lines but the first with "  | " and normalises CR.

    Args:
        text (str): Multi-line text.

    Returns:
        str: Text whose continuation lines cannot look like log entries.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join([lines[0], *("  | " + line for line in lines[1:])])


class _PrivateRotatingFileHandler(RotatingFileHandler):
    """
    Class: _PrivateRotatingFileHandler
    Description: RotatingFileHandler that creates every log file (also after a
        rollover) with mode 0o600 on POSIX instead of using the umask.

    Attributes:
        None
    """

    def _open(self) -> Any:
        """
        Function: _PrivateRotatingFileHandler._open
        Description: Opens the log file for appending; on POSIX a missing file
            is created with mode 0o600 first.

        Args:
            None

        Returns:
            Any: The opened text stream.
        """
        if os.name == "posix":
            fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            os.close(fd)
        return super()._open()


def _tighten_dir(path: Path) -> None:
    """
    Function: _tighten_dir
    Description: Sets an existing directory owned by the current user to 0o700
        if group or others have access (older versions created 0o755).

    Args:
        path (Path): Directory belonging to the application.

    Returns:
        None
    """
    if os.name != "posix":
        return
    with contextlib.suppress(OSError):
        info = path.stat()
        if info.st_uid == os.getuid() and info.st_mode & 0o077:
            path.chmod(0o700)


def _open_log_file(log_file: Path) -> None:
    """
    Function: _open_log_file
    Description: Creates the log directory and, on POSIX, makes sure the log
        file exists with mode 0o600 and the directory with mode 0o700.

    Args:
        log_file (Path): The log file path.

    Returns:
        None

    Raises:
        OSError: If the directory or file cannot be created.
    """
    if os.name == "posix":
        log_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _tighten_dir(log_file.parent)
        if not log_file.exists():
            fd = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            os.close(fd)
    else:
        log_file.parent.mkdir(parents=True, exist_ok=True)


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
        _open_log_file(log_file)
        file_handler = _PrivateRotatingFileHandler(
            log_file, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
    except OSError as exc:
        raise ConfigError(
            f"Cannot open log file {log_file}: {exc}",
            user_hint=f"The log file {log_file} could not be created.",
        ) from exc

    effective = _level_from_env() if level is None else level
    formatter = _SafeFormatter(LOG_FORMAT)
    handlers: list[logging.Handler] = [file_handler]
    if console and sys.stderr is not None:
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
