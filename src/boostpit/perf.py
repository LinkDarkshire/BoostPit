"""Measurement mode: the "UI ready" mark and optional JSONL phase marks (ARCHITEKTUR 16.1).

Qt-free and standard library only. The "UI ready" log line is always written (once per
process); everything else runs only when ``BOOSTPIT_PERF`` is set. Without the variable no
file, thread or timer is created.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Literal, cast, get_args

_START_NS: Final = time.monotonic_ns()
_LOG = logging.getLogger(__name__)

PERF_ENV: Final = "BOOSTPIT_PERF"
PERF_DIR_ENV: Final = "BOOSTPIT_PERF_DIR"
PERF_SCENARIO_ENV: Final = "BOOSTPIT_PERF_SCENARIO"
STALL_THRESHOLD_MS: Final = 200
HEARTBEAT_MS: Final = 50
SCENARIOS: Final = frozenset({"idle", "scroll", "browse3", "soak"})

PerfFeature = Literal["marks", "frames", "watchdog"]
_ALL_FEATURES: Final = frozenset(get_args(PerfFeature))


@dataclass(frozen=True)
class PerfSettings:
    """
    Class: PerfSettings
    Description: Parsed measurement-mode configuration.

    Attributes:
        features (frozenset[PerfFeature]): Enabled features; empty means measurement is off.
        out_dir (Path | None): Output folder; None while measurement is off.
        scenario (str | None): Automatic scenario name, or None.
    """

    features: frozenset[PerfFeature]
    out_dir: Path | None
    scenario: str | None

    @property
    def enabled(self) -> bool:
        """
        Function: PerfSettings.enabled
        Description: Tells whether any measurement feature is on.

        Args:
            None

        Returns:
            bool: True if at least one feature is enabled.
        """
        return bool(self.features)


_OFF: Final = PerfSettings(frozenset(), None, None)


def _parse_features(raw: str) -> frozenset[PerfFeature] | None:
    """
    Function: _parse_features
    Description: Parses the value of BOOSTPIT_PERF.

    Args:
        raw (str): Raw variable value.

    Returns:
        frozenset[PerfFeature] | None: The features (empty for an unset/empty value), or None
            if the value contains an unknown word.
    """
    text = raw.strip().lower()
    if not text:
        return frozenset()
    if text in ("1", "all"):
        return cast("frozenset[PerfFeature]", _ALL_FEATURES)
    words = {w.strip() for w in text.split(",") if w.strip()}
    if not words or not words <= _ALL_FEATURES:
        return None
    return cast("frozenset[PerfFeature]", frozenset(words))


def _owned_privately(path: Path) -> bool:
    """
    Function: _owned_privately
    Description: On POSIX checks that the folder belongs to the current user and is not
        writable for group or others. Always True on other systems.

    Args:
        path (Path): Existing folder.

    Returns:
        bool: True if the folder is acceptable as output folder.
    """
    if os.name != "posix":
        return True
    info = path.stat()
    return info.st_uid == os.geteuid() and not info.st_mode & 0o022


def _usable_dir(path: Path) -> bool:
    """
    Function: _usable_dir
    Description: Creates the output folder if needed (mode 0700) and checks that it is
        writable and, on POSIX, owned by the user and closed for group and others.

    Args:
        path (Path): Candidate output folder.

    Returns:
        bool: True if the folder exists and may be used.
    """
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path.is_dir() and os.access(path, os.W_OK | os.X_OK) and _owned_privately(path)
    except OSError:
        return False


def open_private(path: Path, *, append: bool = False) -> IO[str]:
    """
    Function: open_private
    Description: Opens a measurement file for writing with mode 0600 and without following
        a symlink at the final path component (UTF-8, LF line ends).

    Args:
        path (Path): File to create or replace.
        append (bool): True appends, False truncates. Defaults to False.

    Returns:
        IO[str]: The open text file.

    Raises:
        OSError: If the file cannot be created (for example a symlink in its place).
    """
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        return os.fdopen(fd, "a" if append else "w", encoding="utf-8", newline="\n")
    except BaseException:
        os.close(fd)
        raise


def perf_settings(env: Mapping[str, str], state_dir: Path) -> PerfSettings:
    """
    Function: perf_settings
    Description: Reads the measurement variables. Invalid input switches the measurement
        mode off and logs a warning; the function never raises.

    Args:
        env (Mapping[str, str]): Environment variables.
        state_dir (Path): State folder; ``<state_dir>/perf`` is the default output folder.

    Returns:
        PerfSettings: The settings (``enabled`` is False when off).
    """
    raw = env.get(PERF_ENV, "")
    features = _parse_features(raw)
    if features is None:
        _LOG.warning("Unknown value in %s: measurement mode stays off", PERF_ENV)
        return _OFF
    if not features:
        return _OFF
    custom = env.get(PERF_DIR_ENV, "").strip()
    out_dir = Path(custom) if custom else state_dir / "perf"
    if not _usable_dir(out_dir):
        _LOG.warning("%s is not a writable folder: measurement mode stays off", PERF_DIR_ENV)
        return _OFF
    scenario = env.get(PERF_SCENARIO_ENV, "").strip().lower() or None
    if scenario is not None and scenario not in SCENARIOS:
        _LOG.warning("Unknown measurement scenario ignored: %.40r", scenario)
        scenario = None
    return PerfSettings(features, out_dir, scenario)


def process_start_ns() -> int:
    """
    Function: process_start_ns
    Description: Returns the monotonic time at which this module was imported.

    Args:
        None

    Returns:
        int: ``time.monotonic_ns()`` value of the import.
    """
    return _START_NS


class PerfRecorder:
    """
    Class: PerfRecorder
    Description: Thread-safe JSONL writer (one valid JSON object per line, UTF-8, LF,
        flushed immediately).

    Attributes:
        settings (PerfSettings): Settings of the open recording (off while closed).
        path (Path | None): The JSONL file while open.
    """

    def __init__(self) -> None:
        """
        Function: PerfRecorder.__init__
        Description: Creates a closed recorder.

        Args:
            None

        Returns:
            None
        """
        self.settings = _OFF
        self.path: Path | None = None
        self._file: IO[str] | None = None
        self._lock = threading.Lock()

    def open(self, settings: PerfSettings) -> None:
        """
        Function: PerfRecorder.open
        Description: Opens ``perf-<pid>.jsonl`` in the output folder. Does nothing for
            disabled settings or an already open recorder; a file error is logged and
            leaves the recorder closed.

        Args:
            settings (PerfSettings): Settings with an output folder.

        Returns:
            None
        """
        with self._lock:
            if self._file is not None or not settings.enabled or settings.out_dir is None:
                return
            path = settings.out_dir / f"perf-{os.getpid()}.jsonl"
            try:
                handle = open_private(path, append=True)
            except OSError:
                _LOG.warning("Cannot open the measurement file", exc_info=True)
                return
            self._file = handle
            self.path = path
            self.settings = settings
        self.event("open", start_ns=_START_NS, features=sorted(settings.features))

    def event(self, ev: str, **fields: object) -> None:
        """
        Function: PerfRecorder.event
        Description: Writes one event line. Does nothing while closed; write errors are
            ignored after the first warning so measurement never breaks the app.

        Args:
            ev (str): Event type (for example "mark" or "stall").
            **fields (object): Additional JSON-serializable fields.

        Returns:
            None
        """
        record = {"ev": ev, "t_ns": time.monotonic_ns(), "pid": os.getpid(), **fields}
        try:
            line = json.dumps(record, ensure_ascii=False, default=str, allow_nan=False) + "\n"
        except (TypeError, ValueError):
            return
        with self._lock:
            if self._file is None:
                return
            try:
                self._file.write(line)
                self._file.flush()
            except (OSError, ValueError):
                _LOG.warning("Cannot write the measurement file", exc_info=True)
                self._file = None

    def close(self) -> None:
        """
        Function: PerfRecorder.close
        Description: Closes the file; calling it again is harmless.

        Args:
            None

        Returns:
            None
        """
        with self._lock:
            handle, self._file = self._file, None
            self.settings = _OFF
        if handle is not None:
            try:
                handle.close()
            except OSError:
                _LOG.warning("Cannot close the measurement file", exc_info=True)


_RECORDER = PerfRecorder()
_STATE_LOCK = threading.Lock()
_STATE: dict[str, bool] = {"configured": False, "ui_ready": False, "atexit": False}


def recorder() -> PerfRecorder:
    """
    Function: recorder
    Description: Returns the process-wide recorder.

    Args:
        None

    Returns:
        PerfRecorder: The singleton recorder.
    """
    return _RECORDER


def configure(env: Mapping[str, str], state_dir: Path) -> PerfSettings:
    """
    Function: configure
    Description: Reads the settings once per process and opens the recorder when the
        measurement mode is on. Later calls return the active settings unchanged.

    Args:
        env (Mapping[str, str]): Environment variables.
        state_dir (Path): State folder for the default output folder.

    Returns:
        PerfSettings: The settings in effect.
    """
    with _STATE_LOCK:
        if _STATE["configured"]:
            return _RECORDER.settings
        _STATE["configured"] = True
    settings = perf_settings(env, state_dir)
    if settings.enabled:
        _RECORDER.open(settings)
        if not _RECORDER.settings.enabled:
            return _OFF
        with _STATE_LOCK:
            if not _STATE["atexit"]:
                _STATE["atexit"] = True
                atexit.register(_RECORDER.close)
    return _RECORDER.settings


def active_settings() -> PerfSettings:
    """
    Function: active_settings
    Description: Returns the settings of the open recorder.

    Args:
        None

    Returns:
        PerfSettings: Active settings; disabled when nothing was configured.
    """
    return _RECORDER.settings


def mark(name: str, **fields: int | float | str) -> None:
    """
    Function: mark
    Description: Writes a phase mark when the "marks" feature is on; otherwise does nothing.

    Args:
        name (str): Mark name (for example "qml_loaded").
        **fields (int | float | str): Additional fields.

    Returns:
        None
    """
    if "marks" in _RECORDER.settings.features:
        _RECORDER.event("mark", name=name, **fields)


def log_ui_ready(*, ui: Literal["qml", "legacy"], mods: int) -> None:
    """
    Function: log_ui_ready
    Description: Logs the "UI ready" line (always, exactly once per process) and writes
        the "ui_ready" mark in measurement mode.

    Args:
        ui (Literal["qml", "legacy"]): Which user interface became ready.
        mods (int): Number of mods found by the scan.

    Returns:
        None
    """
    with _STATE_LOCK:
        if _STATE["ui_ready"]:
            return
        _STATE["ui_ready"] = True
    now = time.monotonic_ns()
    _LOG.info(
        "UI ready after %.3f s (ui=%s, mods=%d, t_mono_ns=%d)",
        (now - _START_NS) / 1e9,
        ui,
        mods,
        now,
    )
    mark("ui_ready", ui=ui, mods=mods)


def reset() -> None:
    """
    Function: reset
    Description: Closes the recorder and forgets the once-per-process state (for tests).

    Args:
        None

    Returns:
        None
    """
    _RECORDER.close()
    with _STATE_LOCK:
        _STATE["configured"] = False
        _STATE["ui_ready"] = False
