"""SettingsController: logic behind the Settings page (T-029, FA-33, FA-42, FA-06, FA-86 to FA-89).

The performance profile itself lives in AppBridge (``App.profile``, ``chooseProfile``,
``setProfileSwitch``, T-125); this controller only adds what the page needs on top: the
folders, the content and update options, the S2 level mapping, the one-time restart hint
for the built-in audio player (ADR-057) and small actions such as opening the log folder.
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import Property, QCoreApplication, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from boostpit.config import save_config
from boostpit.core.perf_profile import PRESETS, ProfileName
from boostpit.errors import BoostPitError
from boostpit.paths import AppPaths
from boostpit.ui.bridge.app import AppBridge
from boostpit.ui.first_run import FirstRunController

_LOG = logging.getLogger(__name__)

KEY_HIDE_SENSITIVE: Final = "hide_sensitive_content"
KEY_BLUR_SENSITIVE: Final = "blur_sensitive_previews"
KEY_APP_UPDATES: Final = "check_app_updates"
# S2 levels: (preload_screens, gallery_neighbours, preload_next_page), index = level. Derived
# from the presets Light, Balanced and Full so the values exist only once.
PRELOAD_LEVELS: Final = tuple(
    (
        PRESETS[name].preload_screens,
        PRESETS[name].gallery_neighbours,
        PRESETS[name].preload_next_page,
    )
    for name in (ProfileName.LIGHT, ProfileName.BALANCED, ProfileName.FULL)
)
# Image cache sizes (MB) of the presets, ascending.
CACHE_SIZES_MB: Final = tuple(
    sorted(
        {
            PRESETS[n].image_cache_mb
            for n in (ProfileName.LIGHT, ProfileName.BALANCED, ProfileName.FULL)
        }
    )
)
MAX_PARALLEL_CHOICE: Final = 8


def safe_display_path(text: str) -> str:
    """
    Function: safe_display_path
    Description: Makes a path safe to show: format, line and paragraph separator characters
        (Unicode categories Cf, Zl, Zp, for example the right-to-left override U+202E) and
        other control characters are replaced by a visible U+FFFD, so they cannot reorder or
        hide parts of the displayed text. The stored path is not changed.

    Args:
        text (str): The path as stored.

    Returns:
        str: The path with dangerous characters replaced.
    """
    return "".join(
        "\ufffd" if unicodedata.category(c) in ("Cf", "Cc", "Zl", "Zp") else c for c in text
    )


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a user-visible string in the Settings context.

    Args:
        text (str): English source text.

    Returns:
        str: Translated text.
    """
    return QCoreApplication.translate("Settings", text)


class SettingsController(QObject):
    """
    Class: SettingsController
    Description: Settings singleton for QML. Reads and writes the options of the page in the
        live configuration and saves them at once; a failed save is reverted and reported in
        ``notice``. Folder changes and "Detect again" run through the first-run controller
        (same checks and dialog as the first run).

    Attributes:
        foldersChanged (Signal): The mod or game folder changed.
        contentChanged (Signal): The blur or hide option changed.
        updatesChanged (Signal): The app update option changed.
        noticeChanged (Signal): The hint text changed.
        restartHintChanged (Signal): The restart hint of the audio player changed.
        sensitiveVisibilityChanged (Signal): Hide sensitive content was switched; the browser
            reloads its page.
        restartRequested (Signal): The user pressed "Restart now".
        audioPlayerLoadedChanged (Signal): The built-in audio player was loaded.
    """

    foldersChanged = Signal()  # noqa: N815
    contentChanged = Signal()  # noqa: N815
    updatesChanged = Signal()  # noqa: N815
    noticeChanged = Signal()  # noqa: N815
    restartHintChanged = Signal()  # noqa: N815
    sensitiveVisibilityChanged = Signal()  # noqa: N815
    restartRequested = Signal()  # noqa: N815
    audioPlayerLoadedChanged = Signal()  # noqa: N815

    def __init__(
        self,
        cfg: dict[str, Any],
        paths: AppPaths,
        app: AppBridge,
        first_run: FirstRunController,
        *,
        save: Callable[[], None] | None = None,
        open_folder: Callable[[Path], bool] | None = None,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: SettingsController.__init__
        Description: Creates the controller and connects it to the profile and first-run
            signals.

        Args:
            cfg (dict[str, Any]): Live configuration, changed in place.
            paths (AppPaths): Application directories (log folder).
            app (AppBridge): Holds the performance profile (profileChanged).
            first_run (FirstRunController): Runs the folder and detection dialogs.
            save (Callable[[], None] | None): Persists the configuration; None writes
                config.json in the config directory. May raise OSError or BoostPitError.
            open_folder (Callable[[Path], bool] | None): Opens a folder in the file manager;
                None uses QDesktopServices.
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._cfg = cfg
        self._paths = paths
        self._app = app
        self._first_run = first_run
        self._save = save if save is not None else lambda: save_config(paths.config_file, cfg)
        self._open_folder = open_folder if open_folder is not None else _open_in_file_manager
        self._notice = ""
        self._audio_loaded = False
        self._restart_hint = False
        self._restart_hint_shown = False
        self._last_audio = app.performance.settings.audio_player
        self._game_before = ""
        self._detect_pending = False
        app.profileChanged.connect(self._on_profile_changed)
        first_run.stageChanged.connect(self._on_first_run_stage)

    # ----- properties -------------------------------------------------------------------

    def _get_mods_folder(self) -> str:
        """
        Function: SettingsController._get_mods_folder
        Description: Getter of modsFolder.

        Args:
            None

        Returns:
            str: Configured mod folder ("" if not set).
        """
        return safe_display_path(self._text("mods_folder"))

    modsFolder = Property(str, _get_mods_folder, notify=foldersChanged)  # noqa: N815

    def _get_cache_sizes(self) -> list[int]:
        """
        Function: SettingsController._get_cache_sizes
        Description: Getter of cacheSizePresets.

        Args:
            None

        Returns:
            list[int]: Image cache sizes (MB) of the presets, ascending.
        """
        return list(CACHE_SIZES_MB)

    cacheSizePresets = Property("QVariantList", _get_cache_sizes, constant=True)  # type: ignore[arg-type]  # noqa: N815

    def _get_game_folder(self) -> str:
        """
        Function: SettingsController._get_game_folder
        Description: Getter of gameFolder.

        Args:
            None

        Returns:
            str: Configured game folder ("" if not set).
        """
        return safe_display_path(self._text("game_root"))

    gameFolder = Property(str, _get_game_folder, notify=foldersChanged)  # noqa: N815

    def _get_hide_sensitive(self) -> bool:
        """
        Function: SettingsController._get_hide_sensitive
        Description: Getter of hideSensitive (FA-33, default off).

        Args:
            None

        Returns:
            bool: True if sensitive entries are removed from the browser.
        """
        return self._cfg.get(KEY_HIDE_SENSITIVE) is True

    hideSensitive = Property(bool, _get_hide_sensitive, notify=contentChanged)  # noqa: N815

    def _get_blur_sensitive(self) -> bool:
        """
        Function: SettingsController._get_blur_sensitive
        Description: Getter of blurSensitive (FA-33, default on).

        Args:
            None

        Returns:
            bool: True if previews of sensitive entries are hidden.
        """
        return self._cfg.get(KEY_BLUR_SENSITIVE) is not False

    blurSensitive = Property(bool, _get_blur_sensitive, notify=contentChanged)  # noqa: N815

    def _get_check_updates(self) -> bool:
        """
        Function: SettingsController._get_check_updates
        Description: Getter of checkAppUpdates (FA-42, default on).

        Args:
            None

        Returns:
            bool: True if the app looks for a newer release at start.
        """
        return self._cfg.get(KEY_APP_UPDATES) is not False

    checkAppUpdates = Property(bool, _get_check_updates, notify=updatesChanged)  # noqa: N815

    def _get_notice(self) -> str:
        """
        Function: SettingsController._get_notice
        Description: Getter of notice.

        Args:
            None

        Returns:
            str: Result or error text of the last action ("" if none).
        """
        return self._notice

    notice = Property(str, _get_notice, notify=noticeChanged)

    def _get_restart_hint(self) -> bool:
        """
        Function: SettingsController._get_restart_hint
        Description: Getter of restartHint (ADR-057).

        Args:
            None

        Returns:
            bool: True while the restart hint of the audio player is shown.
        """
        return self._restart_hint

    restartHint = Property(bool, _get_restart_hint, notify=restartHintChanged)  # noqa: N815

    def _get_audio_loaded(self) -> bool:
        """
        Function: SettingsController._get_audio_loaded
        Description: Getter of audioPlayerLoaded.

        Args:
            None

        Returns:
            bool: True once the built-in audio player has been loaded in this run.
        """
        return self._audio_loaded

    audioPlayerLoaded = Property(  # noqa: N815
        bool, _get_audio_loaded, notify=audioPlayerLoadedChanged
    )

    # ----- helpers ----------------------------------------------------------------------

    def _text(self, key: str) -> str:
        """
        Function: SettingsController._text
        Description: Reads a string option from the configuration.

        Args:
            key (str): Configuration key.

        Returns:
            str: The value, or "" if it is missing or not a string.
        """
        value = self._cfg.get(key)
        return value if isinstance(value, str) else ""

    def _set_notice(self, text: str) -> None:
        """
        Function: SettingsController._set_notice
        Description: Sets the hint text and notifies QML on a change.

        Args:
            text (str): New text.

        Returns:
            None
        """
        if text != self._notice:
            self._notice = text
            self.noticeChanged.emit()

    def _store_flag(self, key: str, value: bool) -> bool:
        """
        Function: SettingsController._store_flag
        Description: Writes one boolean option and saves the configuration. A failed save
            restores the previous value and sets an error notice.

        Args:
            key (str): Configuration key.
            value (bool): New value.

        Returns:
            bool: True if the option was saved.
        """
        missing = key not in self._cfg
        previous = self._cfg.get(key)
        self._cfg[key] = bool(value)
        try:
            self._save()
        except (OSError, BoostPitError):
            _LOG.warning("Could not save the setting %s", key, exc_info=True)
            if missing:
                self._cfg.pop(key, None)
            else:
                self._cfg[key] = previous
            self._set_notice(_tr("The settings could not be saved. Please check the folder."))
            return False
        self._set_notice("")
        return True

    # ----- slots: content and updates ---------------------------------------------------

    @Slot(bool)
    def setHideSensitive(self, value: bool) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.setHideSensitive
        Description: Switches "Hide sensitive content" (FA-33); the browser reloads without a
            restart.

        Args:
            value (bool): True removes sensitive entries from the browser.

        Returns:
            None
        """
        if bool(value) == self._get_hide_sensitive():
            return
        if self._store_flag(KEY_HIDE_SENSITIVE, value):
            self.contentChanged.emit()
            self.sensitiveVisibilityChanged.emit()
        else:
            self.contentChanged.emit()  # the switch snaps back to the stored value

    @Slot(bool)
    def setBlurSensitive(self, value: bool) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.setBlurSensitive
        Description: Switches "Blur sensitive previews" (FA-33); takes effect at once.

        Args:
            value (bool): True hides the previews of sensitive entries.

        Returns:
            None
        """
        if bool(value) == self._get_blur_sensitive():
            return
        self._store_flag(KEY_BLUR_SENSITIVE, value)
        self.contentChanged.emit()

    @Slot(bool)
    def setCheckAppUpdates(self, value: bool) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.setCheckAppUpdates
        Description: Switches "Check for app updates" (FA-42); read at the next start.

        Args:
            value (bool): True allows the update check.

        Returns:
            None
        """
        if bool(value) == self._get_check_updates():
            return
        self._store_flag(KEY_APP_UPDATES, value)
        self.updatesChanged.emit()

    # ----- slots: folders ---------------------------------------------------------------

    @Slot()
    def changeModsFolder(self) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.changeModsFolder
        Description: Opens the mod folder step of the first-run dialog for the saved folder.

        Args:
            None

        Returns:
            None
        """
        self._set_notice("")
        self._first_run.startModsChange()

    @Slot()
    def detectGame(self) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.detectGame
        Description: "Detect again": starts the game detection of the first run (T-017) and
            shows its result or selection in the same dialog.

        Args:
            None

        Returns:
            None
        """
        self._set_notice("")
        if self._first_run.is_active():
            return
        self._game_before = self._get_game_folder()
        self._detect_pending = True
        self._first_run.startGameDetection()

    def _on_first_run_stage(self) -> None:
        """
        Function: SettingsController._on_first_run_stage
        Description: Refreshes the folder properties when the first-run controller moves on
            and reports the outcome of a finished game detection.

        Args:
            None

        Returns:
            None
        """
        self.foldersChanged.emit()
        if not self._first_run.is_finished() or not self._detect_pending:
            return
        before = self._game_before
        self._detect_pending = False
        now = self._get_game_folder()
        if now and now != before:
            self._set_notice(_tr("Game folder updated."))
        elif now:
            self._set_notice(_tr("The game folder is unchanged."))

    # ----- slots: logs, restart ---------------------------------------------------------

    @Slot()
    def openLogFolder(self) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.openLogFolder
        Description: Opens the folder with the log file in the file manager.

        Args:
            None

        Returns:
            None
        """
        folder = self._paths.log_file.parent
        if not folder.is_dir() or not self._open_folder(folder):
            self._set_notice(_tr("The log folder could not be opened."))

    @Slot()
    def restartNow(self) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.restartNow
        Description: "Restart now" of the audio player hint: hides the hint and reports the
            request; the application decides how it restarts.

        Args:
            None

        Returns:
            None
        """
        self.dismissRestartHint()
        self.restartRequested.emit()

    @Slot()
    def dismissRestartHint(self) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.dismissRestartHint
        Description: Hides the restart hint (it is shown once per run).

        Args:
            None

        Returns:
            None
        """
        if self._restart_hint:
            self._restart_hint = False
            self.restartHintChanged.emit()

    # ----- slots: performance profile helpers -------------------------------------------

    @Slot(int)
    def setPreloadLevel(self, level: int) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.setPreloadLevel
        Description: Sets switch S2 (Off, Normal, Extended) through the profile bridge: look-
            ahead, gallery neighbours and next-page preloading together.

        Args:
            level (int): 0 (off), 1 (normal) or 2 (extended); other values are ignored.

        Returns:
            None
        """
        if not 0 <= level < len(PRELOAD_LEVELS):
            return
        screens, neighbours, next_page = PRELOAD_LEVELS[level]
        self._app.set_profile_switches(
            {
                "preload_screens": screens,
                "gallery_neighbours": neighbours,
                "preload_next_page": next_page,
            }
        )

    @Slot(int)
    def setParallelTasks(self, count: int) -> None:  # noqa: N802 - QML slot
        """
        Function: SettingsController.setParallelTasks
        Description: Sets switch S5, limited to 1..MAX_PARALLEL_CHOICE.

        Args:
            count (int): Number of parallel tasks.

        Returns:
            None
        """
        self._app.setProfileSwitch("parallel_tasks", max(1, min(int(count), MAX_PARALLEL_CHOICE)))

    # ----- Python API -------------------------------------------------------------------

    def set_audio_player_loaded(self, loaded: bool) -> None:
        """
        Function: SettingsController.set_audio_player_loaded
        Description: The audio player module reports that the built-in player (QtMultimedia)
            was loaded; switching S9 to the system player then shows the restart hint once.

        Args:
            loaded (bool): True once the built-in player is in memory.

        Returns:
            None
        """
        if loaded != self._audio_loaded:
            self._audio_loaded = loaded
            self.audioPlayerLoadedChanged.emit()

    def _on_profile_changed(self) -> None:
        """
        Function: SettingsController._on_profile_changed
        Description: Shows the restart hint once per run when S9 goes from the built-in to the
            system player while the built-in player is loaded (ADR-057).

        Args:
            None

        Returns:
            None
        """
        current = self._app.performance.settings.audio_player
        previous, self._last_audio = self._last_audio, current
        if (
            previous == "builtin"
            and current == "system"
            and self._audio_loaded
            and not self._restart_hint_shown
        ):
            self._restart_hint_shown = True
            self._restart_hint = True
            self.restartHintChanged.emit()


def _open_in_file_manager(folder: Path) -> bool:
    """
    Function: _open_in_file_manager
    Description: Opens a local folder with the desktop's file manager.

    Args:
        folder (Path): Existing folder.

    Returns:
        bool: True if the desktop accepted the request.
    """
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
