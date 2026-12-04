"""Module for batch processing pak files with progress reporting."""

from typing import List, Dict, Tuple, Optional
import os 
import shutil
import re
import threading 
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QProgressBar
from PySide6.QtCore import Qt, Signal, QObject, Slot
from ..core import pak_inspector as PakInspector
from ..ui.dialogs.conflict import ConflictDialog

class BatchProcessSignals(QObject):
    """Signals for batch processing operations."""
    progress = Signal(int)  # percentage progress
    progress_text = Signal(str)  # status message
    finished = Signal(dict)  # results dictionary
    error = Signal(str)  # error message
    conflicts_found = Signal(dict) # conflicts dictionary

class _ErrorRelay(QObject):
    """Shows worker errors in the GUI thread (a real QObject receiver makes the queued hop safe)."""

    def __init__(self, show):
        super().__init__()
        self._show = show

    @Slot(str)
    def on_error(self, message: str) -> None:
        self._show(message)


class BatchProgressDialog(QDialog):
    """Dialog to show batch processing progress."""
    def __init__(self, parent, title: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(400)
        self.setModal(True)
        layout = QVBoxLayout(self)
        
        self.status_label = QLabel("Starting...")
        layout.addWidget(self.status_label)
        
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximum(100)
        layout.addWidget(self.progress_bar)
        
        # Prevent closing with X button
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowCloseButtonHint)
        self._done = False

    def accept(self) -> None:
        """Close the dialog when the worker has finished (the only way to close it)."""
        self._done = True
        super().accept()

    def reject(self) -> None:
        """Ignore Esc and other close requests while the worker is still running."""
        if self._done:
            super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        """Refuse window-manager close requests while the worker is still running."""
        if self._done:
            super().closeEvent(event)
        else:
            event.ignore()
    
    def update_progress(self, value: int):
        """Update progress bar value."""
        self.progress_bar.setValue(value)
    
    def update_text(self, text: str):
        """Update status text."""
        self.status_label.setText(text)

class PakBatchProcessor:
    """Handles batch processing of pak files with progress reporting."""
    def __init__(self, cfg: dict, profile_data: dict):
        self.cfg = cfg
        self.profile_data = profile_data
        self._cancel_flag = False
        self.signals = BatchProcessSignals()

    def cancel(self):
        """Cancel the current batch operation."""
        self._cancel_flag = True

    def process_mods_batch(self, parent_window, mod_list: List[Dict]) -> Dict:
        """
        Process a batch of mods asynchronously with progress updates.

        Args:
            parent_window: Parent window for the progress dialog. If it is None (QML UI) no
                message box is shown; the caller reports the returned error itself.
            mod_list: List of dictionaries containing mod info with format:
                     [{"name": str, "enabled": bool, "priority": int}, ...]

        Returns:
            dict: {"successful": [names], "failed": [{"name", "error"}], "error": str | None}.
                "error" is set if the batch was stopped or could not start; "failed" lists mods
                that could not be deployed.
        """
        from pathlib import Path
        from ..core import game_cleanup
        if game_cleanup.checked_game_root(Path(self.cfg.get("game_root") or "")) is None:
            message = "The game folder is not valid; nothing was changed."
            if parent_window is not None:
                self._show_error(parent_window, message)
            return {"successful": [], "failed": [], "error": message}
        outcome: Dict = {"successful": [], "failed": [], "error": None}
        dialog = BatchProgressDialog(parent_window, "Processing Mods")

        def worker():
            try:
                total_mods = len(mod_list)
                results = {"successful": [], "failed": []}
                all_conflicts = {}
                pak_dst = self._get_pak_dst()

                # --- Absolute Cleanup: Remove all managed pak mod folders before processing ---
                self._prepare(pak_dst)

                for i, mod in enumerate(mod_list):
                    if self._cancel_flag:
                        break

                    mod_name = mod["name"]
                    is_enabled = mod["enabled"]
                    priority = mod.get("priority", 0)
                    
                    try:
                        progress = int((i / total_mods) * 100)
                        status = f"{'Enabling' if is_enabled else 'Disabling'} {mod_name}..."
                        self.signals.progress.emit(progress)
                        self.signals.progress_text.emit(status)

                        if is_enabled:
                            # Perform conflict check before enabling
                            mod_conflicts = self._check_conflicts_for_mod(mod_name, mod_list)
                            if mod_conflicts:
                                for file, providers in mod_conflicts.items():
                                    all_conflicts.setdefault(file, set()).update(providers)

                            self._enable_mod(mod_name, priority, pak_dst)
                        results["successful"].append(mod_name)

                    except Exception as e:
                        results["failed"].append({"name": mod_name, "error": str(e)})

                # After processing, if there are any conflicts, show the dialog
                if all_conflicts:
                    self.signals.conflicts_found.emit({k: list(v) for k, v in all_conflicts.items()})
                self.signals.progress.emit(100)
                self.signals.progress_text.emit("Operation complete")
                outcome["successful"] = results["successful"]
                outcome["failed"] = results["failed"]
                self.signals.finished.emit(results)

            except Exception as e:
                outcome["error"] = str(e) or e.__class__.__name__
                self.signals.error.emit(outcome["error"])

        # Connect signals
        self.signals.progress.connect(dialog.update_progress)
        self.signals.progress_text.connect(dialog.update_text)
        self.signals.finished.connect(dialog.accept)
        
        # Connect the new conflicts signal to a handler that can show the dialog
        def show_conflict_dialog(conflicts):
            ConflictDialog(parent_window, "Multiple Mods", conflicts).exec()
        self.signals.conflicts_found.connect(show_conflict_dialog)
        self.signals.error.connect(dialog.accept)
        if parent_window is not None:
            self._relay = _ErrorRelay(lambda msg: self._show_error(parent_window, msg))
            self.signals.error.connect(self._relay.on_error, Qt.QueuedConnection)

        # Start worker thread
        self._cancel_flag = False
        thread = threading.Thread(target=worker, daemon=True)
        self._thread = thread
        thread.start()

        # Show dialog and wait
        dialog.exec()
        thread.join(timeout=5)
        if thread.is_alive() and outcome["error"] is None:
            # Never report success while the worker still writes into ~mods.
            self._cancel_flag = True
            outcome["error"] = "Processing did not finish; the mods folder of the game may be incomplete."
            if parent_window is not None:
                self._show_error(parent_window, outcome["error"])
        outcome = dict(outcome)
        if parent_window is not None and outcome["failed"]:
            names = ", ".join(str(f["name"]) for f in outcome["failed"][:5])
            self._show_error(parent_window, f"Some mods could not be applied: {names}")
        return outcome

    def _get_pak_dst(self) -> str:
        """Get the destination path for pak files."""
        return os.path.join(
            self.cfg["game_root"],
            "UNION",
            "Content",
            "Paks",
            "~mods"
        )

    def _enable_mod(self, mod_name: str, priority: int, pak_dst: str) -> None:
        """Enable a mod by copying its pak files to the destination."""
        # First, ensure any old versions of this mod's folder are removed to guarantee a clean install.
        self._remove_mod_folders(pak_dst, mod_name)

        # --- Generate pak_data manifest if it doesn't exist ---
        # This ensures that conflict detection has the data it needs without
        # having to manually view the contents first.
        source_path = os.path.join(self.cfg["mods_folder"], mod_name)
        try:
            # This function is smart: it reads from info.json if data exists,
            # otherwise it generates and saves it.
            PakInspector.generate_mod_pak_manifest(source_path)
        except Exception as e:
            print(f"Warning: Could not generate pak manifest for {mod_name}: {e}")
        
        priority_prefix = str(priority).zfill(3)
        target_folder = f"{priority_prefix}.{mod_name}"
        target_path = os.path.join(pak_dst, target_folder)

        # Failsafe: Clean target directory if it exists to prevent orphaned files
        # from previous versions or failed cleanups.
        # (already removed by _remove_mod_folders above; nothing is deleted here any more)
        if os.path.lexists(target_path):
            raise RuntimeError(f"Target folder still exists: {target_path}")

        # Create target directory
        os.makedirs(target_path, exist_ok=True)

        # Copy pak files from mod to target
        self._copy_mod_files(source_path, target_path, mod_name)

    def _get_p_suffixed_path(self, file_path: str) -> str:
        """
        Adds a '_P' suffix to the filename if it's a pak, utoc, or ucas file.
        Example: 'MyMod.pak' -> 'MyMod_P.pak'
        """
        name, ext = os.path.splitext(file_path)
        if ext.lower() in ['.pak', '.ucas', '.utoc']:
            return f"{name}_P{ext}"
        return file_path


    def _copy_mod_files(self, source_path: str, target_path: str, mod_name: str) -> None:
        """Copy mod files from source to target, respecting file-based configurations."""
        from . import util as Util # Local import to avoid circular dependency issues

        file_config = Util.discover_mod_configuration(source_path)

        if file_config:
            # --- Logic for Configurable Mods ---
            # First, copy all base files/folders that are NOT part of the configuration structure.
            for item in os.listdir(source_path):
                s_item = os.path.join(source_path, item)
                # Ignore info.json and any directory that is a configuration category.
                if item.lower() == "info.json" or item in file_config:
                    continue
                
                d_item = os.path.join(target_path, self._get_p_suffixed_path(item))
                if os.path.isdir(s_item):
                    shutil.copytree(s_item, d_item, dirs_exist_ok=True)
                elif os.path.isfile(s_item):
                    shutil.copy2(s_item, d_item)

            # Second, copy files from the selected configuration options.
            mod_configs = self.profile_data.get("mod_configurations", {}).get(mod_name, {})
            for category, options in file_config.items():
                selected_option_folder = mod_configs.get(category, next(iter(options.keys()), None))
                if selected_option_folder:
                    option_path = os.path.join(source_path, category, selected_option_folder)
                    if os.path.isdir(option_path):
                        # We need to copy files individually to rename them
                        for root, _, files in os.walk(option_path):
                            for file in files:
                                src_file = os.path.join(root, file)
                                dst_file = os.path.join(target_path, self._get_p_suffixed_path(file))
                                shutil.copy2(src_file, dst_file)
        else:
            # --- Logic for Simple/Non-Configurable Mods ---
            # Copy all files and subdirectories, except for info.json.
            for item in os.listdir(source_path):
                if item.lower() == 'info.json':
                    continue
                s_item = os.path.join(source_path, item)
                d_item = os.path.join(target_path, self._get_p_suffixed_path(item))
                if os.path.isdir(s_item):
                    shutil.copytree(s_item, d_item, dirs_exist_ok=True)
                elif os.path.isfile(s_item):
                    shutil.copy2(s_item, d_item)

    def _prepare(self, pak_dst: str) -> None:
        """Clean the managed folders; raise (before anything is copied) if that is refused."""
        cleaned = self._clean_all_managed_folders(pak_dst)
        if cleaned.failed:
            # Never copy on top of folders that could not be removed (duplicates).
            raise RuntimeError(
                "Old mod folders could not be removed from the game folder "
                f"({', '.join(cleaned.failed[:5])}). Nothing was installed."
            )

    def _show_error(self, parent_window, message: str) -> None:
        """Tell the user that the batch was stopped (Widgets UI) and log it."""
        import logging
        from PySide6.QtWidgets import QMessageBox
        logging.getLogger(__name__).error("Mod processing stopped: %s", message)
        QMessageBox.warning(parent_window, "Mods not applied", message)

    def _remove_mod_folders(self, pak_dst: str, mod_name: str):
        """Remove all priority folders for a given mod (guarded by core.game_cleanup)."""
        from pathlib import Path
        from ..core import game_cleanup
        result = game_cleanup.remove_managed_pak_folders(Path(self.cfg.get("game_root") or ""), mod_name)
        if result.failed:
            raise RuntimeError(f"Old folders of {mod_name} could not be removed: {', '.join(result.failed)}")
        return result

    def _clean_all_managed_folders(self, pak_dst: str):
        """
        Removes all app-managed mod folders from the game's mod directory (guarded by
        core.game_cleanup: valid absolute game root, folders only inside ~mods).
        """
        from pathlib import Path
        from ..core import game_cleanup
        self.signals.progress_text.emit("Cleaning game's mod directory...")
        return game_cleanup.remove_managed_pak_folders(Path(self.cfg.get("game_root") or ""))

    def _check_conflicts_for_mod(self, mod_name_to_check: str, all_mods_list: List[Dict]) -> Dict:
        """
        Checks a single mod for conflicts against all other enabled mods in the list.
        This is a simplified version of Util.check_mod_conflicts, adapted for the batch processor.
        """
        from . import util as Util  # Local import
        conflicts = {}
        mods_folder = self.cfg["mods_folder"]

        # Get info for the mod we are checking
        mod_path_to_check = os.path.join(mods_folder, mod_name_to_check)
        mod_info_to_check = Util.read_mod_info(mod_path_to_check)

        # Get active paks for the mod being checked
        active_paks = Util.get_active_pak_files(mod_path_to_check, mod_info_to_check, self.profile_data)

        # Use the precise conflict check logic from Util
        other_conflicts = Util.check_mod_conflicts(
            mod_name_to_check, mod_info_to_check, self.cfg, self.profile_data, active_paks
        )

        return other_conflicts