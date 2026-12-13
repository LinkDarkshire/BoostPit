"""Application entry point: start-up sequence of ARCHITEKTUR 8.1 (T-018).

Order: take over old data, directories and logging, QApplication and translator,
single-instance check, configuration, QML window, first-run setup, then the background
jobs (URL handler, staging cleanup, update check, parser hint) and the URL from argv.
Nothing that may block on the network runs before the window is visible.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
import types
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from boostpit import perf
from boostpit.constants import APP_NAME
from boostpit.paths import AppPaths
from boostpit.platform.qt_args import qt_argv

if TYPE_CHECKING:
    from PySide6.QtQml import QQmlApplicationEngine

    from boostpit.ui.qml_app import UiContext
    from boostpit.updater.app_update import ReleaseInfo

_LOG = logging.getLogger(__name__)

UI_ENV: Final = "BOOSTPIT_UI"
URL_PREFIX: Final = "crosspatch:"
PARSER_HINT: Final = "Conflict detection unavailable"
STATUS_SEPARATOR: Final = "  |  "
MAX_DIALOG_CHARS: Final = 300
_CONTEXT: Final = "App"

_IN_EXCEPTHOOK = threading.local()


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a string in the start-up context.

    Args:
        text (str): English source text.

    Returns:
        str: The translated text.
    """
    return QCoreApplication.translate(_CONTEXT, text)


def _take_over_old_data() -> AppPaths:
    """
    Function: _take_over_old_data
    Description: Runs the one-time takeover of the old data before any other
        start-up step (ADR-044), prepares directories and logging, and asks the
        user what to do if the takeover failed.

    Args:
        None

    Returns:
        AppPaths: The resolved application directories.

    Raises:
        SystemExit: With code 1 if the user chose to quit after a failure.
    """
    from boostpit.logging_setup import setup_logging
    from boostpit.migration import (
        MigrationStatus,
        log_migration_report,
        mark_skipped,
        migrate_user_data,
    )
    from boostpit.paths import ensure_dirs, resolve_app_paths

    paths = resolve_app_paths()
    report = migrate_user_data(paths)
    ensure_dirs(paths)
    setup_logging(paths)
    log_migration_report(report)
    if report.status is MigrationStatus.FAILED:
        from boostpit.ui.migration_prompt import MigrationChoice, ask_migration_failure

        if ask_migration_failure(report) is MigrationChoice.QUIT:
            logging.getLogger(__name__).info("Quit after failed data migration")
            raise SystemExit(1)
        mark_skipped(paths, report)
    return paths


def url_from_argv(argv: list[str]) -> str | None:
    """
    Function: url_from_argv
    Description: Takes the 1-Click URL from the command line. Only argv[1] is looked at and
        only if it starts with "crosspatch:"; every further argument and every option is
        ignored (a quote inside the URL may add extra arguments on Windows). The URL is not
        validated here; gamebanana.oneclick.parse_oneclick_url does that.

    Args:
        argv (list[str]): Full command line including the program name.

    Returns:
        str | None: The raw URL argument, or None if there is none.
    """
    if len(argv) > 1 and argv[1].lower().startswith(URL_PREFIX):
        return argv[1]
    return None


def _short(text: str) -> str:
    """
    Function: _short
    Description: Shortens a text for a dialog and replaces control characters.

    Args:
        text (str): Raw text.

    Returns:
        str: Single-purpose text of at most MAX_DIALOG_CHARS characters.
    """
    clean = "".join(" " if ord(c) < 0x20 or ord(c) == 0x7F else c for c in text)
    return clean if len(clean) <= MAX_DIALOG_CHARS else clean[: MAX_DIALOG_CHARS - 3] + "..."


def _excepthook(
    exc_type: type[BaseException], exc: BaseException, tb: types.TracebackType | None
) -> None:
    """
    Function: _excepthook
    Description: Replacement for sys.excepthook: logs the exception with its traceback and
        shows a short dialog (GUI thread only, never recursively) instead of letting the
        application die silently.

    Args:
        exc_type (type[BaseException]): Exception class.
        exc (BaseException): The exception.
        tb (types.TracebackType | None): Traceback.

    Returns:
        None
    """
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    _LOG.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
    if getattr(_IN_EXCEPTHOOK, "active", False):
        return
    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        return
    _IN_EXCEPTHOOK.active = True
    try:
        QMessageBox.critical(
            None,
            APP_NAME,
            _tr("An unexpected error occurred: {error}\n\nDetails are in the log file.").format(
                error=_short(f"{exc_type.__name__}: {exc}")
            ),
        )
    except Exception:  # noqa: BLE001 - the hook must never raise
        _LOG.exception("Could not show the error dialog")
    finally:
        _IN_EXCEPTHOOK.active = False


def install_excepthook() -> None:
    """
    Function: install_excepthook
    Description: Installs the application's sys.excepthook.

    Args:
        None

    Returns:
        None
    """
    sys.excepthook = _excepthook


def _forward_to_primary(instance: Any, url: str | None) -> int:
    """
    Function: _forward_to_primary
    Description: Hands the URL (or a "raise your window" request) to the running instance.
        No window is shown unless the primary instance cannot be reached.

    Args:
        instance (Any): The SingleInstance object.
        url (str | None): Raw URL from argv, or None.

    Returns:
        int: 0 if the message was delivered, otherwise 1.
    """
    if instance.send_to_primary(f"OPEN {url}" if url else ""):
        return 0
    _LOG.warning("A running instance exists but could not be reached")
    QMessageBox.warning(
        None,
        APP_NAME,
        _tr(
            "{app} is already running but could not be reached.\n"
            "The link was not forwarded. Please close the other instance and try again."
        ).format(app=APP_NAME),
    )
    return 1


def notify_corrupt_config(result: Any) -> None:
    """
    Function: notify_corrupt_config
    Description: Tells the user that the configuration was unreadable, where the backup
        lies, and that the app starts with fresh settings (FA-16).

    Args:
        result (Any): The ConfigLoadResult with status CORRUPT_*.

    Returns:
        None
    """
    if result.backup_path is not None:
        text = _tr(
            "The settings file was damaged. A copy was saved as:\n{path}\n\n"
            "{app} starts with default settings."
        ).format(path=result.backup_path, app=APP_NAME)
    else:
        text = _tr(
            "The settings file was damaged and could not be backed up.\n\n"
            "{app} starts with default settings."
        ).format(app=APP_NAME)
    QMessageBox.warning(None, APP_NAME, text)


def cleanup_job(config: dict[str, Any], started_at: float) -> bool:
    """
    Function: cleanup_job
    Description: Worker job: checks the configured mod folder and, only if the check
        passes, removes old staging leftovers that are older than the start of the
        application. Never raises.

    Args:
        config (dict[str, Any]): Live configuration.
        started_at (float): Epoch seconds taken as the first step of main().

    Returns:
        bool: True if the cleanup ran, False if there was no usable mod folder.
    """
    from boostpit.core.installer import cleanup_staging
    from boostpit.core.mods_folder import ModsFolderError, check_mods_folder

    mods = config.get("mods_folder")
    if not isinstance(mods, str) or not mods.strip():
        return False
    game = config.get("game_root")
    game_root = Path(game) if isinstance(game, str) and game.strip() else None
    try:
        checked = check_mods_folder(Path(mods), game_root)
    except (ModsFolderError, OSError) as exc:
        _LOG.warning("Staging cleanup skipped, mod folder check failed: %s", exc)
        return False
    cleanup_staging(checked, older_than=started_at)
    return True


def update_job(config: Mapping[str, Any]) -> ReleaseInfo | None:
    """
    Function: update_job
    Description: Worker job: asks for a newer application release unless updates are
        disabled. The updater module is imported here, in the worker, so that it stays
        out of the start path (ARCHITEKTUR 16.9). Never raises.

    Args:
        config (Mapping[str, Any]): Application configuration (read for check_app_updates).

    Returns:
        ReleaseInfo | None: The newer release or None (also when updates are disabled).
    """
    from boostpit.updater.app_update import check_latest_release, updates_enabled

    if not updates_enabled(config):
        _LOG.info("Update check is disabled")
        return None
    return check_latest_release()


def parser_missing_job() -> bool:
    """
    Function: parser_missing_job
    Description: Worker job: tells whether no runnable pak parser exists.

    Args:
        None

    Returns:
        bool: True if the conflict detection is unavailable.
    """
    from boostpit.core.pak_inspector import find_parser

    return find_parser() is None


class Session(QObject):
    """
    Class: Session
    Description: The running primary instance after the window exists: owns the status
        notes, routes forwarded URLs and starts the background jobs (never in the GUI
        thread).

    Attributes:
        oneclick_handler (Callable[[Any], None] | None): Receives a validated 1-Click
            request (T-019 sets it); None shows a hint to the user.
    """

    def __init__(
        self,
        engine: QQmlApplicationEngine,
        ctx: UiContext,
        started_at: float,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: Session.__init__
        Description: Creates the session for an engine whose window is already shown.

        Args:
            engine (QQmlApplicationEngine): Engine with the loaded main window.
            ctx (UiContext): Core objects (configuration, paths, pool).
            started_at (float): Epoch seconds of the process start.
            parent (QObject | None): Qt parent.

        Returns:
            None
        """
        super().__init__(parent)
        self._engine = engine
        self._ctx = ctx
        self._started_at = started_at
        self._notes: list[str] = []
        self.oneclick_handler: Callable[[Any], None] | None = None

    def raise_window(self) -> None:
        """
        Function: Session.raise_window
        Description: Brings the main window to the front.

        Args:
            None

        Returns:
            None
        """
        from PySide6.QtGui import QWindow

        roots = self._engine.rootObjects()
        if roots and isinstance(roots[0], QWindow):
            window = roots[0]
            window.show()
            window.raise_()
            window.requestActivate()

    def on_message(self, url: str) -> None:
        """
        Function: Session.on_message
        Description: Handles a message from the single-instance channel: an empty text
            raises the window, anything else is a URL for the 1-Click flow.

        Args:
            url (str): Raw URL, or "" for "raise the window".

        Returns:
            None
        """
        self.raise_window()
        if url:
            self.handle_url(url)

    def handle_url(self, url: str) -> None:
        """
        Function: Session.handle_url
        Description: Validates a crosspatch: URL with parse_oneclick_url and passes the
            request on. Invalid URLs only produce a message; no network access happens.

        Args:
            url (str): Raw URL.

        Returns:
            None
        """
        from boostpit.errors import OneClickUrlError
        from boostpit.gamebanana.oneclick import parse_oneclick_url

        dialogs = self._engine.cp_dialogs  # type: ignore[attr-defined]
        try:
            request = parse_oneclick_url(url)
        except OneClickUrlError as exc:
            _LOG.warning("Rejected 1-Click URL: %s", exc)
            dialogs.show_message(
                "warning",
                APP_NAME,
                exc.user_hint or _tr("This link is not a valid 1-Click install link."),
            )
            return
        if self.oneclick_handler is None:
            _LOG.info("1-Click request received but no handler is installed yet")
            dialogs.show_message(
                "info", APP_NAME, _tr("1-Click install is not available in this version yet.")
            )
            return
        self.oneclick_handler(request)

    def add_status_note(self, text: str) -> None:
        """
        Function: Session.add_status_note
        Description: Adds a note to the status line (shown next to the other notes).

        Args:
            text (str): The note.

        Returns:
            None
        """
        if text and text not in self._notes:
            self._notes.append(text)
            self._engine.cp_app.set_status(STATUS_SEPARATOR.join(self._notes))  # type: ignore[attr-defined]

    def _on_parser_missing(self, missing: object) -> None:
        """
        Function: Session._on_parser_missing
        Description: Shows the conflict detection hint if no parser exists.

        Args:
            missing (object): Result of parser_missing_job.

        Returns:
            None
        """
        if missing is True:
            self.add_status_note(_tr(PARSER_HINT))

    def _on_update(self, release: object) -> None:
        """
        Function: Session._on_update
        Description: Shows a note when a newer release exists.

        Args:
            release (object): ReleaseInfo or None.

        Returns:
            None
        """
        version = getattr(release, "version", None)
        if isinstance(version, str):
            self.add_status_note(_tr("Update available: {version}").format(version=version))

    def _on_job_error(self, exc: BaseException) -> None:
        """
        Function: Session._on_job_error
        Description: Logs a failed start-up job; the application stays usable.

        Args:
            exc (BaseException): The error raised in the worker.

        Returns:
            None
        """
        _LOG.warning("Start-up job failed: %s", exc)

    def start_background(self, url: str | None = None) -> None:
        """
        Function: Session.start_background
        Description: Starts the jobs of ARCHITEKTUR 8.1 after the window is shown: URL
            handler registration, staging cleanup (once), parser check and, if allowed,
            the update check; then forwards the URL from argv. All blocking work runs in
            the thread pool.

        Args:
            url (str | None): Raw URL from argv, or None.

        Returns:
            None
        """
        from boostpit.platform.url_handler import register_url_handler
        from boostpit.ui.workers import run_in_background

        pool = self._ctx.pool
        paths = self._ctx.paths
        config = self._ctx.config
        started_at = self._started_at
        run_in_background(register_url_handler, paths, pool=pool, on_error=self._on_job_error)
        run_in_background(cleanup_job, config, started_at, pool=pool, on_error=self._on_job_error)
        run_in_background(
            parser_missing_job,
            pool=pool,
            on_result=self._on_parser_missing,
            on_error=self._on_job_error,
        )
        run_in_background(
            update_job, config, pool=pool, on_result=self._on_update, on_error=self._on_job_error
        )
        if url:
            QTimer.singleShot(0, self, lambda: self.handle_url(url))


def _run_primary(
    app: QApplication,
    instance: Any,
    url: str | None,
    paths: AppPaths,
    started_at: float,
) -> int:
    """
    Function: _run_primary
    Description: Runs the primary instance: configuration, window, first-run setup,
        background jobs and the event loop.

    Args:
        app (QApplication): The running application.
        instance (Any): The SingleInstance that listens as the primary.
        url (str | None): Raw URL from argv, or None.
        paths (AppPaths): Application directories.
        started_at (float): Epoch seconds of the process start.

    Returns:
        int: Process exit code.
    """
    from boostpit.config import LoadStatus, apply_defaults, load_config
    from boostpit.core.game import launch_game
    from boostpit.errors import UiLoadError
    from boostpit.gamebanana.cache import DiskCache
    from boostpit.gamebanana.client import GameBananaClient
    from boostpit.ui.bridge.installed import legacy_deployer
    from boostpit.ui.first_run import run_first_run
    from boostpit.ui.qml_app import UiContext, configure_application, create_engine, shutdown_engine

    configure_application(app)
    result = load_config(paths.config_file)
    perf.mark("config_loaded")
    if result.status in (LoadStatus.CORRUPT_BACKED_UP, LoadStatus.CORRUPT_NOT_BACKED_UP):
        notify_corrupt_config(result)
    config = apply_defaults(dict(result.config))
    client = GameBananaClient(DiskCache(paths.cache_dir / "http"))
    ctx = UiContext(
        config=config,
        paths=paths,
        client=client,
        launch_game=lambda: launch_game(None),
        deployer=legacy_deployer,
    )
    try:
        engine = create_engine(app, ctx)
    except UiLoadError as exc:
        _LOG.error("%s", exc)
        QMessageBox.critical(
            None, APP_NAME, exc.user_hint or _tr("The user interface could not be loaded.")
        )
        return 1
    session = Session(engine, ctx, started_at, parent=app)
    instance.message_received.connect(session.on_message)
    if not run_first_run(paths, config, controller=engine.cp_first_run):  # type: ignore[attr-defined]
        shutdown_engine(engine)
        return 0
    session.start_background(url)
    code = int(app.exec())
    ctx.pool.clear()
    shutdown_engine(engine)
    return code


def run(argv: list[str], paths: AppPaths, started_at: float) -> int:
    """
    Function: run
    Description: Starts Qt, decides between primary and secondary instance and runs the
        primary one.

    Args:
        argv (list[str]): Full command line.
        paths (AppPaths): Application directories (migration and logging already done).
        started_at (float): Epoch seconds of the process start.

    Returns:
        int: Process exit code.
    """
    from boostpit.platform.single_instance import SingleInstance
    from boostpit.ui.i18n import install_translator

    perf.configure(os.environ, paths.state_dir)
    perf.mark("imports_done")
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(qt_argv(argv))
    perf.mark("qapp_created")
    install_translator(app)
    url = url_from_argv(argv)
    instance = SingleInstance()
    if not instance.start_primary():
        return _forward_to_primary(instance, url)
    try:
        return _run_primary(app, instance, url, paths, started_at)
    finally:
        instance.close()


def qml_requested() -> bool:
    """
    Function: qml_requested
    Description: Tells whether the QML start-up sequence was requested (BOOSTPIT_UI=qml).
        Read here without importing qml_app so the default path stays light; the QML UI is
        not the default until the parity tasks are done (T-057).

    Args:
        None

    Returns:
        bool: True for BOOSTPIT_UI=qml, otherwise False.
    """
    return os.environ.get(UI_ENV, "").strip().lower() == "qml"


def main(argv: list[str] | None = None) -> int:
    """
    Function: main
    Description: Starts the application. The takeover of old data and the exception hook
        are UI independent and always run first. BOOSTPIT_UI=qml starts the new sequence
        of ARCHITEKTUR 8.1 (run); otherwise the legacy Widgets UI starts as before
        (default until T-057).

    Args:
        argv (list[str] | None): Command line; None uses sys.argv.

    Returns:
        int: Process exit code.
    """
    started_at = time.time()
    args = list(sys.argv if argv is None else argv)
    paths = _take_over_old_data()
    install_excepthook()
    if qml_requested():
        return run(args, paths, started_at)
    perf.configure(os.environ, paths.state_dir)
    if QApplication.instance() is None:
        QApplication(qt_argv(args))
    from boostpit.legacy.main_legacy import main as legacy_main

    legacy_main()
    return 0
