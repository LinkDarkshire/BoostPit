import ntpath
import os
import sys
import platform
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
import logging
import zipfile

from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QProgressBar, QMessageBox
from PySide6.QtCore import Signal, QObject, Qt

from ..constants import APP_NAME
from ..legacy.constants_legacy import APP_VERSION
from ..legacy.config_legacy import is_packaged
from . import app_update

_LOG = logging.getLogger(__name__)

MAX_EXTRACT_BYTES = 2 * 1024**3
MAX_EXTRACT_ENTRIES = 20000
MAX_COMPRESSION_RATIO = 1000
_BAT_FORBIDDEN_CHARS = frozenset('%"^&|<>!\r\n\x00')
_SH_FORBIDDEN_CHARS = frozenset("\r\n\x00")


def _check_zip_limits(infos: list[zipfile.ZipInfo]) -> None:
    """
    Function: _check_zip_limits
    Description: Rejects archives with too many entries, too large an unpacked size
        or a suspicious compression ratio (zip bomb) before anything is extracted.

    Args:
        infos (list[zipfile.ZipInfo]): Member list of the archive.

    Returns:
        None

    Raises:
        ValueError: If a limit is exceeded.
    """
    if len(infos) > MAX_EXTRACT_ENTRIES:
        raise ValueError("The update package contains too many files.")
    total = sum(i.file_size for i in infos)
    if total > MAX_EXTRACT_BYTES:
        raise ValueError("The update package is too large when unpacked.")
    for info in infos:
        if info.file_size > 1024 * 1024 and info.file_size > MAX_COMPRESSION_RATIO * max(
            info.compress_size, 1
        ):
            raise ValueError("The update package has a suspicious compression ratio.")


def _bat_encoding() -> str:
    """
    Function: _bat_encoding
    Description: Returns the encoding cmd.exe uses to read batch files: the OEM code
        page on Windows (the "oem" codec exists only there), UTF-8 elsewhere.

    Args:
        None

    Returns:
        str: Codec name.
    """
    return "oem" if os.name == "nt" else "utf-8"


def _check_script_path(path: str, forbidden: frozenset[str], label: str) -> None:
    """
    Function: _check_script_path
    Description: Ensures a path that is embedded into an updater script contains no
        characters that could break out of the quoting.

    Args:
        path (str): Path to embed.
        forbidden (frozenset[str]): Characters that are not allowed.
        label (str): Name of the path used in the error message.

    Returns:
        None

    Raises:
        ValueError: If the path contains a forbidden character.
    """
    if any(c in forbidden for c in path):
        raise ValueError(f"The {label} path contains characters that are not allowed.")


class UpdaterSignals(QObject):
    """Defines signals for communicating from the worker thread to the GUI."""
    progress = Signal(int)
    label_text = Signal(str)
    finished = Signal()
    error = Signal(str)
    request_download = Signal(str, str) # url, file_path

class ProgressDialog(QDialog):
    """A simple dialog to show update progress."""
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(350)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)

        layout = QVBoxLayout(self)
        self.label = QLabel("Initializing...")
        layout.addWidget(self.label)

        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)

    def update_progress(self, value):
        self.progress_bar.setValue(value)

    def update_label(self, text):
        self.label.setText(text)

class Updater:
    def __init__(self, parent, remote_version_info):
        self.parent = parent
        self.remote_version_info = remote_version_info
        self.temp_dir = os.path.join(os.path.dirname(sys.executable) if is_packaged() else os.path.dirname(__file__), 'update_temp')
        self.signals = UpdaterSignals()
        self.progress_dialog = None
        self.expected_sha256 = None

        self.signals.finished.connect(self._on_finish)
        self.signals.error.connect(self._on_error)
        self.signals.request_download.connect(self._start_download)

    def start_update(self):
        """Starts the update process in a new thread."""
        # Show the dialog immediately and start a thread to find the asset URL.
        self.progress_dialog = ProgressDialog(self.parent, f"Updating {APP_NAME}...")
        self.signals.progress.connect(self.progress_dialog.update_progress)
        self.signals.label_text.connect(self.progress_dialog.update_label)
        threading.Thread(target=self._find_asset_and_request_download, daemon=True).start()
        self.progress_dialog.exec()

    def _start_download(self, url, file_path):
        threading.Thread(target=self._download_and_install_thread, args=(url, file_path), daemon=True).start()

    def _on_finish(self):
        if self.progress_dialog:
            self.progress_dialog.accept()
        self.parent.close()

    def _on_error(self, error_message):
        if self.progress_dialog:
            self.progress_dialog.reject()
        QMessageBox.critical(self.parent, "Update Failed", f"An error occurred during the update process:\n\n{error_message}")
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _find_asset_and_request_download(self):
        try:
            self.signals.label_text.emit("Finding release asset...")
            asset = self._find_release_asset()
            if not asset:
                raise ValueError("Could not find a suitable release package for this OS.")

            download_url = asset.get('browser_download_url')
            safe_name = app_update.safe_asset_name(asset.get('name'))
            if safe_name is None:
                raise ValueError("The release package has an unacceptable file name.")
            if not isinstance(download_url, str) or not app_update.is_allowed_download_url(download_url):
                raise ValueError("The release package is not hosted on an allowed server.")
            archive_path = os.path.join(self.temp_dir, safe_name)
            os.makedirs(self.temp_dir, exist_ok=True)
            self.expected_sha256 = self._resolve_checksum(safe_name)

            self.signals.request_download.emit(download_url, archive_path)
        except Exception as e:
            self.signals.error.emit(str(e))

    def _download_and_install_thread(self, url, archive_path):
        try:
            self.signals.label_text.emit(f"Downloading {os.path.basename(archive_path)}...")
            self._download_file_with_progress(url, archive_path)

            extract_path = os.path.join(self.temp_dir, 'extracted')
            self._extract_archive(archive_path, extract_path, self.signals.label_text)

            self.signals.label_text.emit("Finalizing...")
            self._run_updater_script(extract_path)
            self.signals.finished.emit()

        except Exception as e:
            self.signals.error.emit(str(e))

    def _find_release_asset(self):
        """
        Function: Updater._find_release_asset
        Description: Selects the download asset strictly by the application naming
            scheme of the platform and the version of the release tag
            (app_update._platform_asset_re, full match). Any other asset is ignored.

        Args:
            None

        Returns:
            dict | None: The matching asset object, or None if there is none or the
                tag is missing or invalid.
        """
        info = self.remote_version_info
        tag = info.get('tag_name')
        if not isinstance(tag, str) or not app_update._TAG_RE.fullmatch(tag):
            return None
        assets = info.get('assets')
        if not isinstance(assets, list):
            return None
        pattern = app_update._platform_asset_re(tag[1:] if tag[:1] in "vV" else tag)
        for asset in assets:
            if (
                isinstance(asset, dict)
                and isinstance(asset.get('name'), str)
                and pattern.fullmatch(asset['name']) is not None
            ):
                return asset
        return None

    def _resolve_checksum(self, asset_name):
        """Returns the published SHA-256 of the asset or None; aborts if a published one is unusable."""
        assets = self.remote_version_info.get('assets', [])
        sess = app_update.create_session()
        try:
            ok, digest = app_update.fetch_expected_sha256(sess, assets, asset_name)
        finally:
            sess.close()
        if not ok:
            raise ValueError("The published checksum of the release package could not be verified.")
        return digest

    def _download_file_with_progress(self, url, destination_path):
        sess = app_update.create_session()
        sess.headers["Accept"] = "application/octet-stream"
        try:
            ok = app_update.download_asset(
                sess, url, Path(destination_path), self.expected_sha256,
                progress=self.signals.progress.emit,
            )
        finally:
            sess.close()
        if not ok:
            raise ValueError("Downloading the update failed or the package was rejected.")
        self.signals.progress.emit(100)

    def _run_updater_script(self, source_path):
        """
        Function: Updater._run_updater_script
        Description: Writes the platform updater script (UTF-8 on Linux, the OEM code
            page on Windows for cmd.exe) and launches it detached, without a shell.
            Paths that could break the quoting are rejected first.

        Args:
            source_path (str): Directory with the extracted update.

        Returns:
            None

        Raises:
            ValueError: If a path contains characters unsafe for the script or not
                encodable in the Windows OEM code page.
        """
        app_path = os.path.dirname(sys.executable) if is_packaged() else os.path.dirname(os.path.abspath(__file__))
        app_executable = os.path.basename(sys.executable)
        pid = os.getpid()

        if platform.system() == "Windows":
            script_path = os.path.join(self.temp_dir, 'updater.bat')
            for label, value in (("source", source_path), ("application", app_path),
                                 ("temp", self.temp_dir), ("script", script_path)):
                _check_script_path(str(value), _BAT_FORBIDDEN_CHARS, label)
            # Ensure all paths are double-quoted to handle spaces correctly.
            quoted_source_path = f'"{source_path}"'
            quoted_app_path = f'"{app_path}"'
            quoted_temp_dir = f'"{self.temp_dir}"'
            script_content = f"""
@echo off & title {APP_NAME} Updater
echo Waiting for {APP_NAME} (PID: {pid}) to close...
taskkill /F /PID {pid} > nul 2>&1
timeout /t 1 /nobreak > nul
echo.
echo Updating files from {quoted_source_path} to {quoted_app_path}...
xcopy {quoted_source_path} {quoted_app_path} /E /Y /I /Q
echo.
echo Update successful! Cleaning up and exiting...
start /b "" cmd /c "timeout /t 1 /nobreak > nul && rmdir /s /q {quoted_temp_dir}" & exit
"""
            # cmd.exe reads batch files in the OEM code page (e.g. cp850), not UTF-8.
            try:
                data = script_content.replace("\n", "\r\n").encode(_bat_encoding(), errors="strict")
            except UnicodeEncodeError as exc:
                _LOG.error("Updater script aborted: a path is not representable in the OEM code page")
                raise ValueError(
                    "A path contains characters that the Windows console code page cannot represent."
                ) from exc
            Path(script_path).write_bytes(data)
            # No shell and no "start". cmd.exe is started by absolute path with /d (no
            # AutoRun). The command line is one string with doubled quotes, because
            # "cmd /c" strips the outer quotes otherwise and paths with spaces plus
            # ( ) or @ would break; '"' is excluded from all paths beforehand.
            # CREATE_NEW_CONSOLE gives the script its own visible window.
            cmd_exe = ntpath.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
            subprocess.Popen(
                f'"{cmd_exe}" /d /c ""{script_path}""',
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            time.sleep(1)

        else: # Linux
            script_path = os.path.join(self.temp_dir, 'updater.sh')
            for label, value in (("source", source_path), ("application", app_path),
                                 ("temp", self.temp_dir), ("executable", app_executable)):
                _check_script_path(str(value), _SH_FORBIDDEN_CHARS, label)
            target_exe = os.path.join(app_path, app_executable)
            q_source = shlex.quote(str(source_path))
            q_source_exe = shlex.quote(os.path.join(str(source_path), app_executable))
            q_source_glob = shlex.quote(str(source_path) + "/") + "*"
            q_app = shlex.quote(str(app_path) + "/")
            q_target = shlex.quote(target_exe)
            q_temp = shlex.quote(str(self.temp_dir))
            script_content = f"""#!/bin/bash
echo "Waiting for {APP_NAME} (PID: {pid}) to close..."
while kill -0 {pid} 2>/dev/null; do
    sleep 1
done

echo "Updating files..."
if [ $(ls -1 {q_source} | wc -l) -eq 1 ]; then
    echo "Single-file update detected. Replacing binary..."
    mv -f {q_source_exe} {q_target}
else
    echo "Directory update detected. Copying files..."
    cp -rf {q_source_glob} {q_app}
fi

echo "Relaunching {APP_NAME}..."
chmod +x {q_target}
{q_target} &

echo "Cleaning up temporary files..."
rm -rf {q_temp}
"""
            with open(script_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(script_content)
            os.chmod(script_path, 0o700)
            subprocess.Popen([script_path], start_new_session=True)

    def _extract_archive(self, archive_path, dest_path, progress_signal=None, clean_destination=True, finished_signal=None):
        """
        Function: Updater._extract_archive
        Description: Safely extracts a downloaded .zip update package. Entry count,
            total unpacked size and compression ratio are limited before extraction;
            zipfile itself neutralizes traversal in member names.

        Args:
            archive_path (str): Path of the .zip archive.
            dest_path (str): Destination directory.
            progress_signal (Any): Optional signal with an emit(str) method.
            clean_destination (bool): Remove an existing destination first.
            finished_signal (Any): Unused, kept for compatibility.

        Returns:
            None

        Raises:
            NotImplementedError: If the archive is not a .zip file.
            ValueError: If the archive exceeds the extraction limits.
        """
        archive_format = os.path.splitext(archive_path)[1].lower()
        if archive_format != '.zip':
            raise NotImplementedError(f"Unsupported archive format: {archive_format}.")

        with zipfile.ZipFile(archive_path, 'r') as z_ref:
            _check_zip_limits(z_ref.infolist())
            if clean_destination and os.path.isdir(dest_path):
                shutil.rmtree(dest_path)
            os.makedirs(dest_path, exist_ok=True)
            if progress_signal:
                progress_signal.emit("Extracting...")
            _LOG.info("Extracting update package to %s", dest_path)
            z_ref.extractall(dest_path)
