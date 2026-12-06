import threading
import sys
import os

from PySide6.QtWidgets import QApplication
from boostpit.platform.qt_args import qt_argv
from ..constants import APP_NAME
from ..ui.main_window import BoostPitWindow
from . import util as Util
from . import config_legacy as Config # This will now set up config paths on import
from .parser_notice import install_parser_notice
from ..platform.single_instance import SingleInstance


def _log_legacy_ui_ready(window) -> None:
    """Log the "UI ready" mark on the next event loop pass after show() (ARCHITEKTUR 16.1.2)."""
    from pathlib import Path

    from PySide6.QtCore import QTimer

    from boostpit import perf

    def _mark() -> None:
        """Count the mod folders and write the mark."""
        mods = 0
        try:
            folder = str(window.cfg.get("mods_folder", "") or "")
            if folder:
                mods = sum(1 for p in Path(folder).iterdir() if p.is_dir())
        except (OSError, AttributeError):
            mods = 0
        perf.log_ui_ready(ui="legacy", mods=mods)

    QTimer.singleShot(0, _mark)


def main() -> None:
    """Start the legacy v1.1.5 application (single-instance check, window, event loop)."""
    # Single instance via a per-user local socket (ADR-010); no TCP port is opened.
    app = QApplication.instance() or QApplication(qt_argv(sys.argv))
    instance = SingleInstance()
    if not instance.start_primary():
        # Another instance is running: forward the URL (or ask it to raise its window).
        url_arg = sys.argv[1] if len(sys.argv) > 1 else ""
        if not instance.send_to_primary(f"OPEN {url_arg}" if url_arg else ""):
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(
                None,
                APP_NAME,
                f"{APP_NAME} is already running but could not be reached.\n"
                "The link was not forwarded. Please close the other instance and try again.",
            )
        sys.exit(0)

    # This is the primary instance.
    Config.register_url_protocol()
    # qdarktheme was removed (ADR-005); the default Qt style is used until ui/theme.py exists.

    window = BoostPitWindow()

    def _on_instance_message(url: str) -> None:
        """Handle a forwarded URL, or raise the window when the message is empty."""
        if url:
            window.protocol_url_received.emit(url)
        else:
            window.showNormal()
            window.raise_()
            window.activateWindow()

    instance.message_received.connect(_on_instance_message)

    # Handle initial command-line argument if app was launched with one
    if len(sys.argv) > 1:
        url = sys.argv[1]
        window.handle_protocol_url(url)

    # Start the thread that checks for app updates, unless disabled by an environment variable.
    from ..updater.app_update import updates_enabled
    if updates_enabled(Config.load_config()):
        threading.Thread(target=lambda: Util.check_for_updates_pyside(window), daemon=True).start()
    else:
        print("Auto-updater is disabled (check_app_updates setting or BOOSTPIT_DISABLE_UPDATES).")

    window.show()
    # A missing parser only disables conflict detection (T-122): hint, no dialog, no exit.
    install_parser_notice(window, APP_NAME)
    _log_legacy_ui_ready(window)
    sys.exit(app.exec())
