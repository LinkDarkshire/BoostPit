import os
import shutil
import tempfile
import threading
from pathlib import Path

import requests

from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QProgressBar, QMessageBox
from PySide6.QtCore import Signal, QObject, Qt, QTimer

from . import util as Util
from ..core import pak_inspector as PakInspector
from ..core.gb_install_flow import (
    ARCHIVE_NAME,
    download_and_install,
    file_id_from_url,
    resolve_item_ref,
)
from ..core.installer import InstallError
from ..core.modinfo import read_mod_info as read_core_mod_info
from ..errors import CrossPatchError, DownloadCancelled
from ..gamebanana.api import GameBananaApi
from ..gamebanana.client import GameBananaClient
from ..gamebanana.downloader import download_file

# --- Handle optional archive dependencies ---
try:
    import py7zr

    PY7ZR_SUPPORT = True
except ImportError:
    PY7ZR_SUPPORT = False

try:
    import rarfile

    RARFILE_SUPPORT = True
except ImportError:
    RARFILE_SUPPORT = False


class DownloadSignals(QObject):
    """Defines signals for communicating from the worker thread to the GUI."""

    progress = Signal(int)
    progress_text = Signal(str)
    label_text = Signal(str)
    finished = Signal()
    error = Signal(str)
    request_progress_dialog = Signal(str, str)


class ProgressDialog(QDialog):
    """A simple dialog to show download and extraction progress."""

    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(350)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)  # No close button

        layout = QVBoxLayout(self)
        self.label = QLabel("Initializing...")
        layout.addWidget(self.label)

        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)

        self.progress_text_label = QLabel("0.00 MB / 0.00 MB")
        layout.addWidget(self.progress_text_label)

    def update_progress(self, value):
        self.progress_bar.setValue(value)

    def update_progress_text(self, text):
        self.progress_text_label.setText(text)

    def update_label(self, text):
        self.label.setText(text)


class DownloadManager:
    def __init__(self, parent, mods_folder, on_complete=None):
        self.parent = parent
        self.mods_folder = mods_folder
        self.on_complete = on_complete
        self.progress_dialog = None
        self.signals = DownloadSignals()

        # Connect signals to slots
        self.signals.finished.connect(self._on_finish)
        self.signals.error.connect(self._on_error)

    def _setup_and_start_thread(self, thread_target, thread_args, dialog_title, dialog_file_name):
        """Creates dialog, connects signals, and starts the worker thread."""
        self.progress_dialog = ProgressDialog(self.parent, dialog_title)
        self.progress_dialog.update_label(f"Downloading {dialog_file_name}...")
        self.signals.progress.connect(self.progress_dialog.update_progress)
        self.signals.progress_text.connect(self.progress_dialog.update_progress_text)
        self.signals.label_text.connect(self.progress_dialog.update_label)
        self.progress_dialog.show()

        threading.Thread(target=thread_target, args=thread_args, daemon=True).start()

    def _on_finish(self):
        if hasattr(self, "progress_dialog") and self.progress_dialog:
            self.progress_dialog.accept()
        # Schedule the on_complete callback to run after the dialog has had a chance to close,
        # preventing the UI from freezing before the window disappears.
        if hasattr(self, "on_complete") and self.on_complete:
            QTimer.singleShot(100, self.on_complete)
        # Also refresh the browse tab if it exists on the parent, to reflect any changes.
        if hasattr(self.parent, "fetch_browse_mods"):
            print("[DEBUG] Download finished. Triggering browse tab refresh.")
            QTimer.singleShot(
                100, lambda: self.parent.fetch_browse_mods(page=self.parent.browse_current_page)
            )

    def _on_error(self, error_message):
        if hasattr(self, "progress_dialog") and self.progress_dialog:
            self.progress_dialog.reject()
        QMessageBox.critical(self.parent, "Download Failed", error_message)
        if hasattr(self, "on_complete") and self.on_complete:  # Refresh UI even on failure
            QTimer.singleShot(100, self.on_complete)

    def download_specific_file(self, file_info, full_item_data, extract_path_override=None):
        dialog_title = f"Downloading {full_item_data.get('_sName', 'Mod')}..."
        dialog_file_name = file_info.get("_sFile", "download.zip")
        thread_args = (file_info, full_item_data, None, None, extract_path_override)
        self._setup_and_start_thread(
            self._download_and_extract_thread, thread_args, dialog_title, dialog_file_name
        )

    def update_specific_file(
        self, file_info, full_item_data, mod_folder_name, active_profile, page_url=None
    ):
        dialog_title = f"Updating {full_item_data.get('_sName', 'Mod')}..."
        dialog_file_name = file_info.get("_sFile", "download.zip")
        thread_args = (file_info, full_item_data, mod_folder_name, active_profile, None, page_url)
        self._setup_and_start_thread(
            self._download_and_extract_thread, thread_args, dialog_title, dialog_file_name
        )

    def download_from_schema(self, download_url, item_type, item_id, file_ext, page_url=None):
        # We don't know the name yet, so we'll pass a placeholder and update it in the thread
        dialog_title = "Downloading..."
        dialog_file_name = "..."
        thread_args = (download_url, item_type, item_id, file_ext, page_url)
        self._setup_and_start_thread(
            self._schema_download_thread, thread_args, dialog_title, dialog_file_name
        )

    def _start_progress_dialog(self, title, file_name):
        """DEPRECATED: This is now handled by _setup_and_start_thread."""
        pass

    def _on_progress(self, progress):
        """Forwards a DownloadProgress snapshot to the dialog signals."""
        if progress.total:
            self.signals.progress.emit(int(progress.received * 100 / progress.total))
            self.signals.progress_text.emit(
                f"{progress.received / 1024 / 1024:.2f} MB / {progress.total / 1024 / 1024:.2f} MB"
            )

    def _existing_page_url(self, mod_folder_name):
        """Returns the GameBanana page URL recorded for an installed mod folder, or None."""
        if not mod_folder_name:
            return None
        try:
            info = read_core_mod_info(Path(self.mods_folder) / mod_folder_name)
        except Exception:
            return None
        if info.gb is not None:
            return f"https://gamebanana.com/{info.gb.item_type.lower()}s/{info.gb.item_id}"
        return info.mod_page or None

    def _write_pak_manifest(self, mod_dir):
        """Adds pak_data to info.json; failures are not fatal."""
        try:
            PakInspector.generate_mod_pak_manifest(mod_dir)
        except Exception as e:
            print(f"Warning: PakInspector failed for {Path(mod_dir).name}: {e}")

    def _finish_with_error(self, e):
        """Maps an exception from a worker thread to the dialog signals."""
        if isinstance(e, (InterruptedError, DownloadCancelled)):
            self.signals.finished.emit()  # User cancelled, just close dialog
        elif isinstance(e, CrossPatchError) and e.user_hint:
            self.signals.error.emit(f"An error occurred: {e.user_hint}")
        else:
            self.signals.error.emit(f"An error occurred: {e}")

    def _install_and_report(self, item_type, item_id, file_id, replace_folder=None):
        """Downloads and installs a file through core.installer, then signals completion."""
        api = GameBananaApi(GameBananaClient())  # public client: no cookies, no credentials
        result = download_and_install(
            item_type,
            int(item_id),
            file_id,
            Path(self.mods_folder),
            api=api,
            replace_folder=replace_folder,
            on_status=self.signals.label_text.emit,
            on_progress=self._on_progress,
        )
        self._write_pak_manifest(result.mod_dir)
        self.signals.finished.emit()

    def _download_and_extract_thread(
        self,
        file_info,
        full_item_data,
        mod_folder_name=None,
        active_profile=None,
        extract_path_override=None,
        page_url=None,
    ):
        try:
            if extract_path_override:
                self._extract_tool_archive(file_info, extract_path_override)
                return
            file_id = file_info.get("_idRow")
            if not isinstance(file_id, int):
                raise InstallError(
                    "Selected file has no id", user_hint="The selected file is invalid."
                )
            hints = (page_url, self._existing_page_url(mod_folder_name))
            item_type, item_id = resolve_item_ref(full_item_data, *hints)
            self._install_and_report(item_type, item_id, file_id, replace_folder=mod_folder_name)
        except Exception as e:
            self._finish_with_error(e)
        finally:
            # A UE4SS download uses a dedicated temp folder as mods_folder: remove it again.
            if os.path.basename(os.path.normpath(self.mods_folder)) == "temp_downloads":
                shutil.rmtree(self.mods_folder, ignore_errors=True)

    def _extract_tool_archive(self, file_info, extract_path):
        """Downloads a tool archive (UE4SS) and extracts it safely into the given folder."""
        url = file_info.get("_sDownloadUrl")
        if not url:
            raise ValueError("Could not find a download URL for the selected file.")
        tmp = Path(tempfile.mkdtemp(prefix="crosspatch-dl-"))
        try:
            with requests.Session() as session:
                archive = download_file(
                    session, url, tmp / ARCHIVE_NAME, progress=self._on_progress
                )
            self.signals.label_text.emit("Extracting...")
            Util.extract_archive(
                str(archive),
                extract_path,
                self.signals.label_text,
                clean_destination=False,
                finished_signal=self.signals.finished,
            )
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _schema_download_thread(self, download_url, item_type, item_id, file_ext, page_url=None):
        try:
            names = {"mod": "Mod", "sound": "Sound", "wip": "Wip"}
            api_type = names.get(str(item_type).lower())
            if api_type is None:
                raise InstallError(
                    f"Unsupported item type {item_type!r}",
                    user_hint="This kind of item cannot be installed.",
                )
            if not str(item_id).isdigit():
                raise InstallError("Invalid item id", user_hint="The link is invalid.")
            file_id = file_id_from_url(str(download_url))
            if file_id is None:
                raise InstallError("Download URL has no file id", user_hint="The link is invalid.")
            self._install_and_report(api_type, int(item_id), file_id)
        except Exception as e:
            self._finish_with_error(e)
