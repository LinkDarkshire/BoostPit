"""One-time takeover of the user data of the former application folders (ADR-044).

The old folders are only ever read. Data is copied into sibling ``*.partial-migration``
folders and moved into place; a marker file written last is the single commit point.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import platform
import shutil
import stat
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal

from crosspatch.constants import APP_NAME, APP_VERSION, LEGACY_APP_DIR_NAME
from crosspatch.errors import ConfigError
from crosspatch.paths import AppPaths, build_app_paths, is_portable

MARKER_FILE: Final = "migrated_from_crosspatch.json"
PARTIAL_SUFFIX: Final = ".partial-migration"
EXCLUDED_NAMES: Final = frozenset({"mods", "cache", "logs", "temp_downloads"})
MAX_FILES: Final = 20_000
MAX_BYTES: Final = 512 * 1024 * 1024
_MARKER_SCHEMA: Final = 1
_CONFIG_NAME: Final = "config.json"
_LOG = logging.getLogger(__name__)

Kind = Literal["config", "data", "state"]


class MigrationStatus(StrEnum):
    """
    Class: MigrationStatus
    Description: Outcome of a takeover attempt.

    Attributes:
        NOT_NEEDED: No old config.json or portable mode.
        ALREADY_DONE: A marker exists (migrated or skipped_by_user).
        MIGRATED: Data was copied and the marker written.
        FAILED: The takeover did not complete; no marker was written.
    """

    NOT_NEEDED = "not_needed"
    ALREADY_DONE = "already_done"
    MIGRATED = "migrated"
    FAILED = "failed"


@dataclass(frozen=True)
class MigrationItem:
    """
    Class: MigrationItem
    Description: One folder that is copied from the old to the new location.

    Attributes:
        kind (Literal["config", "data", "state"]): Role of the folder.
        source (Path): Old folder (read only).
        target (Path): New folder.
        excluded (tuple[str, ...]): POSIX-style paths below source that are not copied.
    """

    kind: Kind
    source: Path
    target: Path
    excluded: tuple[str, ...] = ()


@dataclass(frozen=True)
class MigrationReport:
    """
    Class: MigrationReport
    Description: Result of migrate_user_data.

    Attributes:
        status (MigrationStatus): Outcome.
        items (tuple[MigrationItem, ...]): Planned folders.
        files_copied (int): Number of files copied.
        bytes_copied (int): Number of bytes copied.
        kept_existing (tuple[str, ...]): "<kind>:<rel>" entries already present in the target.
        skipped (tuple[str, ...]): "<kind>:<rel> (symlink|special|excluded)" entries.
        duration_s (float): Duration in seconds.
        error (str | None): English cause without file contents.
        user_hint (str | None): Next step for the user.
    """

    status: MigrationStatus
    items: tuple[MigrationItem, ...] = ()
    files_copied: int = 0
    bytes_copied: int = 0
    kept_existing: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    duration_s: float = 0.0
    error: str | None = None
    user_hint: str | None = None


class _TooLargeError(Exception):
    """
    Class: _TooLargeError
    Description: Raised when the old data exceeds MAX_FILES or MAX_BYTES.

    Attributes:
        source (Path): The folder in which the limit was exceeded.
    """

    def __init__(self, source: Path, files: int, size: int) -> None:
        """
        Function: _TooLargeError.__init__
        Description: Stores the offending folder and the counted totals.

        Args:
            source (Path): Folder in which the limit was exceeded.
            files (int): Files counted so far.
            size (int): Bytes counted so far.

        Returns:
            None
        """
        super().__init__(f"old data too large ({files} files, {size} bytes)")
        self.source = source


class _OverlapError(Exception):
    """
    Class: _OverlapError
    Description: Raised when a new folder lies inside an old folder or vice versa.

    Attributes:
        source (Path): The old folder involved.
    """

    def __init__(self, source: Path, target: Path) -> None:
        """
        Function: _OverlapError.__init__
        Description: Stores the overlapping folders.

        Args:
            source (Path): Old folder.
            target (Path): New folder.

        Returns:
            None
        """
        super().__init__(f"old folder {source} and new folder {target} overlap")
        self.source = source


@dataclass
class _RunState:
    """
    Class: _RunState
    Description: Mutable progress of one run, used for error reporting and cleanup.

    Attributes:
        items (tuple[MigrationItem, ...]): Planned items.
        target (Path | None): Target currently being written.
        partials (list[Path]): Partial folders that may need cleanup.
        files (int): Files copied.
        size (int): Bytes copied.
        kept (list[str]): Entries kept in the target.
        skipped (list[str]): Entries skipped.
    """

    items: tuple[MigrationItem, ...] = ()
    target: Path | None = None
    partials: list[Path] = field(default_factory=list)
    files: int = 0
    size: int = 0
    kept: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def legacy_app_paths(
    env: Mapping[str, str] | None = None,
    system: str | None = None,
    home: Path | None = None,
) -> AppPaths:
    """
    Function: legacy_app_paths
    Description: Computes the folders of the former application. On Linux
        ~/.config/<old name> wins if it holds a config.json. Creates nothing.

    Args:
        env (Mapping[str, str] | None): Environment; defaults to os.environ.
        system (str | None): Platform name; defaults to platform.system().
        home (Path | None): Home directory; defaults to Path.home().

    Returns:
        AppPaths: The old directories.
    """
    env = os.environ if env is None else env
    system = platform.system() if system is None else system
    home = Path.home() if home is None else home
    paths = build_app_paths(env, system, home, LEGACY_APP_DIR_NAME)
    if system.lower() != "windows":
        legacy = home / ".config" / LEGACY_APP_DIR_NAME
        if (legacy / _CONFIG_NAME).is_file():
            return AppPaths(legacy, paths.cache_dir, paths.state_dir, paths.data_dir)
    return paths


def _marker_path(new: AppPaths) -> Path:
    """
    Function: _marker_path
    Description: Returns the location of the marker file.

    Args:
        new (AppPaths): The new directories.

    Returns:
        Path: new.config_dir / MARKER_FILE.
    """
    return new.config_dir / MARKER_FILE


def _is_regular_file(path: Path) -> bool:
    """
    Function: _is_regular_file
    Description: Checks for a regular file without following symlinks.

    Args:
        path (Path): Path to test.

    Returns:
        bool: True for a regular file, False otherwise (including errors).
    """
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _is_real_dir(path: Path) -> bool:
    """
    Function: _is_real_dir
    Description: Checks for a directory that is not a symlink.

    Args:
        path (Path): Path to test.

    Returns:
        bool: True for a real directory, False otherwise (including errors).
    """
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _case_insensitive() -> bool:
    """
    Function: _case_insensitive
    Description: Tells whether the file system naming is case-insensitive (Windows).

    Args:
        None

    Returns:
        bool: True on Windows.
    """
    return os.name == "nt"


def _fold(rel: str) -> str:
    """
    Function: _fold
    Description: Normalises a relative path for exclusion matching (case-folded on Windows).

    Args:
        rel (str): POSIX-style relative path.

    Returns:
        str: The comparable form.
    """
    return rel.casefold() if _case_insensitive() else rel


def _relative_parts(folder: Path, source: Path) -> tuple[str, ...] | None:
    """
    Function: _relative_parts
    Description: Computes folder relative to source, case-insensitively on Windows.

    Args:
        folder (Path): Candidate folder.
        source (Path): Base folder.

    Returns:
        tuple[str, ...] | None: Path parts below source, or None if outside.
    """
    f_parts, s_parts = folder.parts, source.parts
    if len(f_parts) < len(s_parts):
        return None
    if [_fold(x) for x in f_parts[: len(s_parts)]] != [_fold(x) for x in s_parts]:
        return None
    return f_parts[len(s_parts) :]


def needs_migration(new: AppPaths, old: AppPaths, env: Mapping[str, str] | None = None) -> bool:
    """
    Function: needs_migration
    Description: Decides whether a takeover is due.

    Args:
        new (AppPaths): The new directories.
        old (AppPaths): The old directories.
        env (Mapping[str, str] | None): Environment; defaults to os.environ.

    Returns:
        bool: True if not portable, the old config.json is a regular file,
            the folders differ and no marker exists.
    """
    if is_portable(env):
        return False
    if old.config_dir == new.config_dir:
        return False
    if not _is_regular_file(old.config_file):
        return False
    return not os.path.lexists(_marker_path(new))


def _configured_mods_folder(config: Path, source: Path) -> str | None:
    """
    Function: _configured_mods_folder
    Description: Finds the mods folder configured in the old config.json, if it
        lies inside the given source folder.

    Args:
        config (Path): The old config.json.
        source (Path): Old folder to test against.

    Returns:
        str | None: POSIX-style path relative to source, or None (also for unreadable JSON).
    """
    try:
        if not _is_regular_file(config):
            return None
        data = json.loads(config.read_text(encoding="utf-8"))
        value = data.get("mods_folder") if isinstance(data, dict) else None
        if not isinstance(value, str) or not value:
            return None
        folder = Path(value)
        if not folder.is_absolute():
            return None
        parts = _relative_parts(folder, source)
        if parts is None:
            parts = _relative_parts(folder.resolve(), source.resolve())
        if parts is None:
            return None
        rel = Path(*parts)
    except (OSError, ValueError):
        return None
    return rel.as_posix() if rel.parts else None


def plan_migration(new: AppPaths, old: AppPaths) -> tuple[MigrationItem, ...]:
    """
    Function: plan_migration
    Description: Lists the folders to copy (order: data, state, config). Only
        existing real folders are used; identical sources appear once.

    Args:
        new (AppPaths): The new directories.
        old (AppPaths): The old directories.

    Returns:
        tuple[MigrationItem, ...]: The planned items.

    Raises:
        _OverlapError: If a new folder lies inside an old one or vice versa.
    """
    candidates: tuple[tuple[Kind, Path, Path], ...] = (
        ("data", old.data_dir, new.data_dir),
        ("state", old.state_dir, new.state_dir),
        ("config", old.config_dir, new.config_dir),
    )
    seen: set[Path] = set()
    items: list[MigrationItem] = []
    new_dirs = (new.config_dir, new.data_dir, new.state_dir)
    for kind, source, target in candidates:
        if source in seen or source == target or not _is_real_dir(source):
            continue
        real_source = Path(os.path.realpath(source))
        for new_dir in new_dirs:
            real_new = Path(os.path.realpath(new_dir))
            if real_new.is_relative_to(real_source) or real_source.is_relative_to(real_new):
                raise _OverlapError(source, new_dir)
        seen.add(source)
        excluded = set(EXCLUDED_NAMES)
        mods = _configured_mods_folder(old.config_file, source)
        if mods is not None:
            excluded.add(mods)
        items.append(MigrationItem(kind, source, target, tuple(sorted(excluded))))
    return tuple(items)


def _scan(item: MigrationItem, files: int, size: int) -> tuple[int, int]:
    """
    Function: _scan
    Description: Counts the regular files and bytes that would be copied for an
        item (no symlink following) and enforces the limits.

    Args:
        item (MigrationItem): The item to scan.
        files (int): Files counted for earlier items.
        size (int): Bytes counted for earlier items.

    Returns:
        tuple[int, int]: Updated totals (files, bytes).

    Raises:
        _TooLargeError: If MAX_FILES or MAX_BYTES is exceeded.
        OSError: If a folder cannot be read.
    """
    excluded = {_fold(x) for x in item.excluded}
    stack: list[tuple[Path, str]] = [(item.source, "")]
    while stack:
        folder, prefix = stack.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                rel = prefix + entry.name
                if _fold(rel) in excluded:
                    continue
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    stack.append((Path(entry.path), rel + "/"))
                elif stat.S_ISREG(info.st_mode):
                    files += 1
                    size += info.st_size
                    if files > MAX_FILES or size > MAX_BYTES:
                        raise _TooLargeError(item.source, files, size)
    return files, size


def _remove_path(path: Path) -> None:
    """
    Function: _remove_path
    Description: Removes a file, symlink (only the link) or folder tree if present.

    Args:
        path (Path): Path to remove.

    Returns:
        None
    """
    if not os.path.lexists(path):
        return
    if _is_real_dir(path):
        shutil.rmtree(path)
    else:
        path.unlink()


def _copy_tree(item: MigrationItem, partial: Path, state: _RunState) -> None:
    """
    Function: _copy_tree
    Description: Copies the regular files and folders of an item into the
        partial folder. Symlinks, special files and excluded paths are skipped.

    Args:
        item (MigrationItem): The item to copy.
        partial (Path): Partial target folder (created here with mode 0o700).
        state (_RunState): Progress counters and skip list.

    Returns:
        None

    Raises:
        OSError: On any read or write failure.
        _TooLargeError: If the limits are exceeded while copying.
    """
    excluded = {_fold(x) for x in item.excluded}
    partial.mkdir(mode=0o700)
    stack: list[tuple[Path, Path, str]] = [(item.source, partial, "")]
    while stack:
        src_dir, dst_dir, prefix = stack.pop()
        with os.scandir(src_dir) as entries:
            children = sorted(entries, key=lambda e: e.name)
        for entry in children:
            rel = prefix + entry.name
            if _fold(rel) in excluded:
                state.skipped.append(f"{item.kind}:{rel} (excluded)")
                continue
            info = entry.stat(follow_symlinks=False)
            dst = dst_dir / entry.name
            if stat.S_ISDIR(info.st_mode):
                dst.mkdir(mode=0o700)
                stack.append((Path(entry.path), dst, rel + "/"))
            elif stat.S_ISREG(info.st_mode):
                shutil.copy2(entry.path, dst, follow_symlinks=False)
                if os.name == "posix":
                    dst.chmod((stat.S_IMODE(info.st_mode) & 0o700) | 0o600)  # no group/other access
                state.files += 1
                state.size += info.st_size
                if state.files > MAX_FILES or state.size > MAX_BYTES:
                    raise _TooLargeError(item.source, state.files, state.size)
            elif stat.S_ISLNK(info.st_mode):
                state.skipped.append(f"{item.kind}:{rel} (symlink)")
            else:
                state.skipped.append(f"{item.kind}:{rel} (special)")


def _merge(partial: Path, target: Path, kind: str, prefix: str, kept: list[str]) -> None:
    """
    Function: _merge
    Description: Moves everything that is missing from the partial folder into
        an existing target without overwriting; existing files are recorded.

    Args:
        partial (Path): Folder with the copied data.
        target (Path): Existing target folder.
        kind (str): Item kind for the kept_existing entries.
        prefix (str): Relative path prefix of target below the item root.
        kept (list[str]): Collects "<kind>:<rel>" for entries that were kept.

    Returns:
        None

    Raises:
        OSError: If the target is not a folder or a move fails.
    """
    if not _is_real_dir(target):
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(target))
    with os.scandir(partial) as entries:
        children = sorted(entries, key=lambda e: (not prefix and e.name == _CONFIG_NAME, e.name))
    for entry in children:
        dest = target / entry.name
        rel = prefix + entry.name
        if not os.path.lexists(dest):
            Path(entry.path).replace(dest)
        elif entry.is_dir(follow_symlinks=False) and _is_real_dir(dest):
            _merge(Path(entry.path), dest, kind, rel + "/", kept)
        else:
            kept.append(f"{kind}:{rel}")


def _run_item(item: MigrationItem, state: _RunState) -> None:
    """
    Function: _run_item
    Description: Copies one item through its partial folder into the target.

    Args:
        item (MigrationItem): The item to process.
        state (_RunState): Progress and cleanup bookkeeping.

    Returns:
        None

    Raises:
        OSError: On any file system failure.
    """
    target = item.target
    state.target = target
    partial = target.with_name(target.name + PARTIAL_SUFFIX)
    state.partials.append(partial)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _remove_path(partial)
    _copy_tree(item, partial, state)
    if os.path.lexists(target):
        _merge(partial, target, item.kind, "", state.kept)
        shutil.rmtree(partial)
    else:
        partial.replace(target)


def _write_marker(new: AppPaths, status: str, items: tuple[MigrationItem, ...], files: int) -> None:
    """
    Function: _write_marker
    Description: Writes the marker file atomically (temporary file, fsync, replace).

    Args:
        new (AppPaths): The new directories.
        status (str): "migrated" or "skipped_by_user".
        items (tuple[MigrationItem, ...]): Items whose sources are recorded.
        files (int): Number of copied files.

    Returns:
        None

    Raises:
        OSError: If the marker cannot be written.
    """
    marker = _marker_path(new)
    marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = {
        "schema": _MARKER_SCHEMA,
        "status": status,
        "sources": {item.kind: str(item.source) for item in items},
        "files": files,
        "app_version": APP_VERSION,
        "completed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    tmp = marker.with_name(marker.name + ".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(marker)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _hint_for(exc: BaseException, target: Path) -> str:
    """
    Function: _hint_for
    Description: Chooses the next-step hint for a failure.

    Args:
        exc (BaseException): The failure.
        target (Path): Folder that was being written.

    Returns:
        str: English hint for the user.
    """
    code = exc.errno if isinstance(exc, OSError) else None
    if code == errno.ENOSPC:
        return f"Free up disk space and restart {APP_NAME}."
    if code in (errno.EACCES, errno.EPERM, errno.EROFS):
        return f"Check write permissions for {target} and restart {APP_NAME}."
    return f"Restart {APP_NAME} to try again. Details are in the log file."


def _failed(
    exc: BaseException, new: AppPaths, state: _RunState, started: float, now: float
) -> MigrationReport:
    """
    Function: _failed
    Description: Cleans up partial folders and builds the FAILED report.

    Args:
        exc (BaseException): The failure.
        new (AppPaths): The new directories.
        state (_RunState): Progress of the run.
        started (float): Clock value at the start.
        now (float): Clock value now.

    Returns:
        MigrationReport: A FAILED report.
    """
    for partial in state.partials:
        try:
            _remove_path(partial)
        except OSError:
            _LOG.debug("Could not remove %s", partial)
    if isinstance(exc, _OverlapError):
        error = str(exc)
        hint = (
            f"The new {APP_NAME} folders overlap your old {LEGACY_APP_DIR_NAME} folder "
            f"{exc.source}. Change the folder settings, or start without old data."
        )
    elif isinstance(exc, _TooLargeError):
        error = str(exc)
        hint = (
            f"Your old {LEGACY_APP_DIR_NAME} folder {exc.source} is unusually large. "
            "Move mods out of it, or start without old data."
        )
    else:
        error = f"{type(exc).__name__}: {exc}"
        hint = _hint_for(exc, state.target or new.config_dir)
    return MigrationReport(
        status=MigrationStatus.FAILED,
        items=state.items,
        duration_s=max(0.0, now - started),
        error=error,
        user_hint=hint,
    )


def migrate_user_data(
    new: AppPaths,
    *,
    env: Mapping[str, str] | None = None,
    system: str | None = None,
    home: Path | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> MigrationReport:
    """
    Function: migrate_user_data
    Description: Copies the user data of the former application folders to the
        new ones once. Never writes to the old folders and never raises
        (except KeyboardInterrupt/SystemExit).

    Args:
        new (AppPaths): The new directories.
        env (Mapping[str, str] | None): Environment; defaults to os.environ.
        system (str | None): Platform name; defaults to platform.system().
        home (Path | None): Home directory; defaults to Path.home().
        clock (Callable[[], float]): Monotonic clock. Defaults to time.monotonic.

    Returns:
        MigrationReport: Outcome of the attempt.
    """
    started = clock()
    state = _RunState()
    try:
        if is_portable(env):
            return MigrationReport(MigrationStatus.NOT_NEEDED, duration_s=clock() - started)
        old = legacy_app_paths(env, system, home)
        if os.path.lexists(_marker_path(new)):
            return MigrationReport(MigrationStatus.ALREADY_DONE, duration_s=clock() - started)
        if not needs_migration(new, old, env):
            return MigrationReport(MigrationStatus.NOT_NEEDED, duration_s=clock() - started)
        items = plan_migration(new, old)
        state.items = items
        files = size = 0
        for item in items:
            files, size = _scan(item, files, size)
        for item in items:
            _run_item(item, state)
        _write_marker(new, "migrated", items, state.files)
        return MigrationReport(
            status=MigrationStatus.MIGRATED,
            items=items,
            files_copied=state.files,
            bytes_copied=state.size,
            kept_existing=tuple(state.kept),
            skipped=tuple(state.skipped),
            duration_s=clock() - started,
        )
    except Exception as exc:  # noqa: BLE001 - the takeover must never crash the start
        return _failed(exc, new, state, started, clock())


def mark_skipped(new: AppPaths, report: MigrationReport) -> None:
    """
    Function: mark_skipped
    Description: Records that the user chose to start without the old data, so
        no further takeover is attempted. The old data stays untouched.

    Args:
        new (AppPaths): The new directories.
        report (MigrationReport): The failed report (its items are recorded).

    Returns:
        None

    Raises:
        ConfigError: If the marker cannot be written.
    """
    try:
        _write_marker(new, "skipped_by_user", report.items, 0)
    except OSError as exc:
        raise ConfigError(
            f"Cannot write marker {_marker_path(new)}: {exc}",
            user_hint=f"The folder {new.config_dir} is not writable.",
        ) from exc


def log_migration_report(report: MigrationReport, logger: logging.Logger | None = None) -> None:
    """
    Function: log_migration_report
    Description: Logs the outcome (no file contents): INFO for MIGRATED,
        WARNING for FAILED, DEBUG otherwise.

    Args:
        report (MigrationReport): The report to log.
        logger (logging.Logger | None): Target logger; defaults to the module logger.

    Returns:
        None
    """
    log = _LOG if logger is None else logger
    if report.status is MigrationStatus.MIGRATED:
        log.info(
            "Migrated user data from %s to %s: %d files, %d bytes in %.2f s",
            ", ".join(str(i.source) for i in report.items),
            ", ".join(str(i.target) for i in report.items),
            report.files_copied,
            report.bytes_copied,
            report.duration_s,
        )
    elif report.status is MigrationStatus.FAILED:
        log.warning("User data migration failed: %s", report.error)
    else:
        log.debug("User data migration status: %s", report.status.value)
