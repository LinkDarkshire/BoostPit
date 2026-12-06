import threading
import sys
import os

from PySide6.QtWidgets import QApplication
from boostpit.platform.qt_args import qt_argv
from ..constants import APP_NAME
from ..ui.main_window import BoostPitWindow
from . import util as Util
from . import config_legacy as Config # This will now set up config paths on import
from ..core import pak_inspector as PakInspector
from ..platform.single_instance import SingleInstance
import webbrowser
import subprocess
import platform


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

    # --- Ensure .NET 8 runtime is available for the pak parser ---
    def _has_dotnet_8():
        """Return True if a .NET runtime 8.x is present (checked via `dotnet --list-runtimes`)."""
        try:
            proc = subprocess.run(["dotnet", "--list-runtimes"], capture_output=True, text=True, check=True, timeout=5)
            out = proc.stdout + proc.stderr
            # Look for Microsoft.NETCore.App 8.* or similar runtime entries
            for line in out.splitlines():
                if "Microsoft.NETCore.App" in line or "Microsoft.AspNetCore.App" in line:
                    # line format: Name Version [path]
                    parts = line.strip().split()
                    if len(parts) >= 2:
                        ver = parts[1]
                        if ver.startswith("8.") or ver.startswith("8"):
                            return True
            return False
        except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
            return False

    # If we have a self-contained parser executable for this platform, the
    # .NET runtime is not required. Only prompt for dotnet if no native parser
    # is present.
    if not _has_dotnet_8() and not getattr(PakInspector, 'self_contained_parser_available', lambda: False)():
        # Prompt the user to install .NET 8 before proceeding. We show this
        # dialog before creating the main window so the user must choose.
        from PySide6.QtWidgets import QMessageBox

        reply = QMessageBox.question(
            None,
            "Missing .NET Runtime",
            f"{APP_NAME} requires the .NET 8 runtime to analyze pak files.\n\nWould you like to open the .NET 8 download page now?\n\n(If you choose No, the application will exit.)",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes
        )

        if reply == QMessageBox.Yes:
            # Open the .NET 8 runtime download page (runtime-specific) to reduce confusion.
            runtime_url = "https://dotnet.microsoft.com/en-us/download/dotnet/8.0/runtime"
            try:
                # Prefer OS-targeted pages where helpful
                if platform.system() == "Windows":
                    runtime_url = "https://dotnet.microsoft.com/en-us/download/dotnet/thank-you/runtime-desktop-8.0.21-windows-x64-installer"
                elif platform.system() == "Linux":
                    runtime_url = "https://dotnet.microsoft.com/en-us/download/dotnet/8.0/runtime"
                elif platform.system() == "Darwin":
                    runtime_url = "https://dotnet.microsoft.com/en-us/download/dotnet/8.0/runtime"
            except Exception:
                pass
            webbrowser.open(runtime_url)
        print(".NET 8 runtime not detected; exiting.")
        sys.exit(1)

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
    _log_legacy_ui_ready(window)
    sys.exit(app.exec())
