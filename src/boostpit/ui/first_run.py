"""First-run setup and game-folder selection logic for the QML dialog (T-017, FA-04..FA-06)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import (
    Property,
    QCoreApplication,
    QEventLoop,
    QObject,
    QThreadPool,
    QUrl,
    Signal,
    Slot,
)

from boostpit.config import needs_first_run, save_config
from boostpit.constants import APP_NAME
from boostpit.core.game import game_targets, is_valid_game_dir, validate_game_dir
from boostpit.core.mods_folder import (
    CODE_ACCESS,
    CODE_CREATE,
    CODE_FOREIGN_OWNER,
    CODE_HOME,
    CODE_NAME,
    CODE_NETWORK,
    CODE_NO_PARENT,
    CODE_NOT_A_FOLDER,
    CODE_NOT_ABSOLUTE,
    CODE_OVERLAP,
    CODE_ROOT,
    CODE_SYSTEM,
    CODE_WORLD_WRITABLE,
    CONFIRM_NO_PERMISSIONS,
    CONFIRM_SHARED,
    ModsFolderError,
    check_mods_folder,
    check_new_folder_name,
    check_overlap,
    create_mods_folder,
    mods_folder_confirmation,
)
from boostpit.core.steam import GameInstall, find_game_installs
from boostpit.errors import BoostPitError, InvalidGameFolderError
from boostpit.paths import AppPaths
from boostpit.ui.workers import run_in_background

_LOG = logging.getLogger(__name__)

STAGE_IDLE: Final = "idle"
STAGE_MODS: Final = "mods"
STAGE_DETECTING: Final = "detecting"
STAGE_CHOOSE: Final = "choose"
STAGE_MANUAL: Final = "manual"
STAGE_MISSING: Final = "missing"
STAGE_QUIT: Final = "quit"
STAGE_DONE: Final = "done"
# Stages in which the dialog is shown.
_ACTIVE_STAGES: Final = frozenset(
    {STAGE_MODS, STAGE_DETECTING, STAGE_CHOOSE, STAGE_MANUAL, STAGE_MISSING, STAGE_QUIT}
)
MAX_PATH_CHARS: Final = 4096

Detector = Callable[[], list[GameInstall]]


def mods_folder_message(error: ModsFolderError) -> str:
    """
    Function: mods_folder_message
    Description: Translated, plain-language text for a refused mod folder. Reusable by the
        settings page (T-029).

    Args:
        error (ModsFolderError): The refusal from core.mods_folder.

    Returns:
        str: Text for the user.
    """
    texts = {
        CODE_NOT_ABSOLUTE: _tr("Please enter a complete folder path."),
        CODE_NETWORK: _tr("Network and device paths cannot be used as mod folder."),
        CODE_ROOT: _tr("A whole drive cannot be the mod folder. Please choose a subfolder."),
        CODE_HOME: _tr(
            "Your home folder itself cannot be the mod folder. Please choose a subfolder."
        ),
        CODE_SYSTEM: _tr("System folders cannot be used as mod folder."),
        CODE_OVERLAP: _tr(
            "The mod folder must be separate from the game folder and its Steam library."
        ),
        CODE_NOT_A_FOLDER: _tr("This is not a folder. Please choose another one."),
        CODE_NO_PARENT: _tr("The parent folder does not exist. Please check the path."),
        CODE_ACCESS: _tr("This folder cannot be accessed. Please check its permissions."),
        CODE_WORLD_WRITABLE: _tr(
            "Every user could change this folder. Please choose one that only you can write to."
        ),
        CODE_FOREIGN_OWNER: _tr("This folder belongs to another user. Please choose your own."),
        CODE_CREATE: _tr("This folder cannot be created. Please choose another one."),
        CODE_NAME: _tr(
            "This name cannot be used. Avoid slashes, special characters and reserved names."
        ),
    }
    return texts.get(error.code, _tr("This folder cannot be used. Please choose another one."))


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a user-visible string in the FirstRun context.

    Args:
        text (str): English source text.

    Returns:
        str: Translated text.
    """
    return QCoreApplication.translate("FirstRun", text)


def parse_folder_input(text: str) -> Path:
    """
    Function: parse_folder_input
    Description: Turns the text of a folder chooser (plain path or file URL) into an absolute
        path. Empty, over-long and relative input is rejected, so an empty configuration value
        can never become the current directory.

    Args:
        text (str): Path or file URL entered or chosen by the user.

    Returns:
        Path: The absolute (not yet resolved) folder path.

    Raises:
        InvalidGameFolderError: If the text is empty, too long, contains control characters
            or is not an absolute path.
    """
    raw = text.strip()
    if raw.lower().startswith("file:"):
        raw = QUrl(raw).toLocalFile()
    if not raw or len(raw) > MAX_PATH_CHARS or any(ord(c) < 0x20 or ord(c) == 0x7F for c in raw):
        raise InvalidGameFolderError(
            "Empty or malformed folder path", user_hint=_tr("Please choose a folder.")
        )
    path = Path(raw)
    if not path.is_absolute():
        raise InvalidGameFolderError(
            f"Relative folder path rejected: {raw!r}",
            user_hint=_tr("Please enter a complete folder path."),
        )
    return path


class FirstRunController(QObject):
    """
    Class: FirstRunController
    Description: State machine behind GameFolderDialog.qml. It asks for the mod folder,
        detects the game in the background and lets the user pick or choose the game folder.
        Only folders that pass core.game.validate_game_dir are saved (resolved, absolute);
        the derived target folders always come from core.game.game_targets. Nothing is ever
        deleted, and cancelling ends the setup without sys.exit.

    Attributes:
        stageChanged (Signal): Emitted when the stage changes.
        messageChanged (Signal): Emitted when the hint text changes.
        candidatesChanged (Signal): Emitted when the detected installations change.
        finished (Signal): Emitted once per run with True (setup complete, continue) or
            False (the user cancelled; the app should close).
        _paths (AppPaths): Application directories (config file, default mod folder).
        _cfg (dict[str, Any]): The live configuration, updated in place after each save.
        _detector (Detector): Finds game installations; runs in a worker.
        _pool (QThreadPool | None): Pool for the detection worker.
        _stage (str): Current stage.
        _message (str): Current hint or error text.
        _candidates (list[GameInstall]): Installations offered for selection.
        _run_id (int): Invalidates the result of an older detection.
    """

    stageChanged = Signal()  # noqa: N815
    messageChanged = Signal()  # noqa: N815
    candidatesChanged = Signal()  # noqa: N815
    confirmChanged = Signal()  # noqa: N815
    finished = Signal(bool)

    def __init__(
        self,
        paths: AppPaths,
        cfg: dict[str, Any],
        *,
        detector: Detector | None = None,
        pool: QThreadPool | None = None,
        on_mods_folder_changed: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: FirstRunController.__init__
        Description: Creates the controller in the idle stage.

        Args:
            paths (AppPaths): Application directories.
            cfg (dict[str, Any]): Live configuration; updated in place.
            detector (Detector | None): Game finder; None uses find_game_installs.
            pool (QThreadPool | None): Worker pool; None uses the global pool.
            on_mods_folder_changed (Callable[[], None] | None): Called after a different mod
                folder was saved (clears the local preview cache).
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._on_mods_changed = on_mods_folder_changed
        self._pending_mods: Path | None = None
        self._from_settings = False
        self._paths = paths
        self._cfg = cfg
        self._detector: Detector = detector if detector is not None else find_game_installs
        self._pool = pool
        self._stage = STAGE_IDLE
        self._message = ""
        self._candidates: list[GameInstall] = []
        self._run_id = 0

    # ----- properties -------------------------------------------------------------------

    def _get_stage(self) -> str:
        """
        Function: FirstRunController._get_stage
        Description: Returns the current stage name.

        Args:
            None

        Returns:
            str: One of the STAGE_* names.
        """
        return self._stage

    stage = Property(str, _get_stage, notify=stageChanged)

    def _get_active(self) -> bool:
        """
        Function: FirstRunController._get_active
        Description: Tells whether the dialog has to be shown.

        Args:
            None

        Returns:
            bool: True while the setup waits for or works on something.
        """
        return self._stage in _ACTIVE_STAGES

    active = Property(bool, _get_active, notify=stageChanged)

    def _get_from_settings(self) -> bool:
        """
        Function: FirstRunController._get_from_settings
        Description: Tells whether the current run was started from the Settings page (the
            dialog then offers Cancel and a cancelled run does not close the application).

        Args:
            None

        Returns:
            bool: True for runs started by startModsChange or startGameDetection.
        """
        return self._from_settings

    fromSettings = Property(bool, _get_from_settings, notify=stageChanged)  # noqa: N815

    def in_settings_run(self) -> bool:
        """
        Function: FirstRunController.in_settings_run
        Description: Python accessor of fromSettings.

        Args:
            None

        Returns:
            bool: True if the current or last run was started from the Settings page.
        """
        return self._from_settings

    def is_active(self) -> bool:
        """
        Function: FirstRunController.is_active
        Description: Python accessor of active.

        Args:
            None

        Returns:
            bool: True while a step is open and the dialog is shown.
        """
        return self._stage in _ACTIVE_STAGES

    def is_finished(self) -> bool:
        """
        Function: FirstRunController.is_finished
        Description: Tells whether the current run has ended.

        Args:
            None

        Returns:
            bool: True in the "done" stage.
        """
        return self._stage == STAGE_DONE

    def _get_message(self) -> str:
        """
        Function: FirstRunController._get_message
        Description: Returns the current hint or error text (empty if none).

        Args:
            None

        Returns:
            str: Plain-language text for the user.
        """
        return self._message

    message = Property(str, _get_message, notify=messageChanged)

    def _get_candidates(self) -> list[dict[str, str]]:
        """
        Function: FirstRunController._get_candidates
        Description: Describes the offered installations for the list in QML.

        Args:
            None

        Returns:
            list[dict[str, str]]: One entry with path and kind per installation.
        """
        return [{"path": str(c.game_root), "kind": c.steam.kind.value} for c in self._candidates]

    candidates = Property("QVariantList", _get_candidates, notify=candidatesChanged)  # type: ignore[arg-type]

    def _get_confirm_pending(self) -> bool:
        """
        Function: FirstRunController._get_confirm_pending
        Description: Tells whether the user must confirm using a non-empty folder.

        Args:
            None

        Returns:
            bool: True while the "use anyway?" question is open.
        """
        return self._pending_mods is not None

    confirmPending = Property(bool, _get_confirm_pending, notify=confirmChanged)  # noqa: N815

    def _get_mods_suggestion(self) -> str:
        """
        Function: FirstRunController._get_mods_suggestion
        Description: Returns the folder shown in the mod-folder dialog: the saved one if there
            is one, otherwise the default below the data directory (OF-08).

        Args:
            None

        Returns:
            str: Suggested mod folder.
        """
        saved = self._cfg.get("mods_folder")
        if isinstance(saved, str) and saved.strip():
            return saved
        return str(self._paths.data_dir / "mods")

    modsSuggestion = Property(str, _get_mods_suggestion, notify=stageChanged)  # noqa: N815

    # ----- helpers ----------------------------------------------------------------------

    def _set_stage(self, stage: str) -> None:
        """
        Function: FirstRunController._set_stage
        Description: Changes the stage and notifies QML.

        Args:
            stage (str): New stage name.

        Returns:
            None
        """
        if stage != self._stage:
            self._stage = stage
            self.stageChanged.emit()

    def _set_message(self, text: str) -> None:
        """
        Function: FirstRunController._set_message
        Description: Changes the hint text and notifies QML.

        Args:
            text (str): New text ("" clears it).

        Returns:
            None
        """
        if text != self._message:
            self._message = text
            self.messageChanged.emit()

    def _set_candidates(self, items: list[GameInstall]) -> None:
        """
        Function: FirstRunController._set_candidates
        Description: Stores the offered installations and notifies QML.

        Args:
            items (list[GameInstall]): Detected installations.

        Returns:
            None
        """
        self._candidates = list(items)
        self.candidatesChanged.emit()

    def _finish(self, ok: bool) -> None:
        """
        Function: FirstRunController._finish
        Description: Ends the run and reports the outcome once.

        Args:
            ok (bool): True if the application may continue.

        Returns:
            None
        """
        if self._stage == STAGE_DONE:
            return
        self._set_stage(STAGE_DONE)
        self.finished.emit(ok)

    def _save(self, updates: dict[str, Any]) -> bool:
        """
        Function: FirstRunController._save
        Description: Writes the configuration with the updates applied. The live dictionary is
            changed only after the file was written successfully.

        Args:
            updates (dict[str, Any]): Keys to set.

        Returns:
            bool: True if saved; False if writing failed (the hint text then explains it).
        """
        candidate = {**self._cfg, **updates}
        try:
            save_config(self._paths.config_file, candidate)
        except (BoostPitError, OSError):
            _LOG.exception("Could not save the configuration")
            self._set_message(_tr("The settings could not be saved. Please check the folder."))
            return False
        self._cfg.update(updates)
        return True

    def _apply_game(self, folder: Path, kind: str | None) -> bool:
        """
        Function: FirstRunController._apply_game
        Description: Validates a game folder and saves it together with the target folders
            derived from it. Invalid folders are refused with a message and not saved.

        Args:
            folder (Path): Absolute game folder candidate.
            kind (str | None): Steam flavour (native, flatpak, ...) or None if unknown.

        Returns:
            bool: True if the folder was valid and saved.
        """
        try:
            resolved = validate_game_dir(folder)
        except InvalidGameFolderError:
            _LOG.warning("Rejected game folder %s", folder)
            self._set_message(
                _tr(
                    "This folder does not contain Sonic Racing CrossWorlds. Please choose "
                    "the game folder that contains the 'UNION' folder."
                )
            )
            return False
        targets = game_targets(resolved)
        saved_mods = self._cfg.get("mods_folder")
        if isinstance(saved_mods, str) and saved_mods.strip():
            try:
                check_overlap(Path(saved_mods).resolve(), resolved, targets)
            except (ModsFolderError, OSError, RuntimeError) as exc:
                _LOG.warning("Game folder %s overlaps the mod folder: %s", resolved, exc)
                self._set_message(
                    _tr("The game folder overlaps your mod folder. Please choose another one.")
                )
                return False
        updates: dict[str, Any] = {
            "game_root": str(resolved),
            "steam_kind": kind,
            "game_mods_folder": str(targets.pak_mods),
            "ue4ss_mods_folder": str(targets.ue4ss_mods),
            "ue4ss_logic_mods_folder": str(targets.ue4ss_logic_mods),
        }
        if not self._save(updates):
            return False
        self._set_message("")
        return True

    # ----- flow -------------------------------------------------------------------------

    @Slot()
    def start(self) -> None:
        """
        Function: FirstRunController.start
        Description: Starts the setup: asks for the mod folder if it is missing, otherwise
            checks the game folder (detect, or the "folder disappeared" notice). Finishes at
            once if nothing is to be done.

        Args:
            None

        Returns:
            None
        """
        self._from_settings = False
        self._set_stage(STAGE_IDLE)
        self._set_message("")
        self._set_candidates([])
        mods = self._cfg.get("mods_folder")
        if not isinstance(mods, str) or not mods.strip():
            self._set_stage(STAGE_MODS)
            return
        self._check_game()

    def _check_game(self) -> None:
        """
        Function: FirstRunController._check_game
        Description: Decides what to do about the game folder after the mod folder is known.

        Args:
            None

        Returns:
            None
        """
        if _saved_game_ok(self._cfg):
            self._finish(True)
        elif isinstance(self._cfg.get("game_root"), str) and self._cfg["game_root"].strip():
            # FA-06: the saved folder disappeared; keep the setting and all mods untouched.
            self._set_message(
                _tr("The saved game folder was not found. It may have been moved or uninstalled.")
            )
            self._set_stage(STAGE_MISSING)
        else:
            self._detect()

    def _detect(self) -> None:
        """
        Function: FirstRunController._detect
        Description: Looks for the game in a worker thread so the UI stays responsive.

        Args:
            None

        Returns:
            None
        """
        self._run_id += 1
        run_id = self._run_id
        self._set_message("")
        self._set_stage(STAGE_DETECTING)
        run_in_background(
            self._detector,
            on_result=lambda found: self._on_detected(run_id, found),
            on_error=lambda exc: self._on_detect_failed(run_id, exc),
            pool=self._pool,
        )

    def _on_detected(self, run_id: int, found: list[GameInstall]) -> None:
        """
        Function: FirstRunController._on_detected
        Description: Handles the detection result: one hit is taken over without asking
            (FA-01), several hits are offered, none leads to manual selection (FA-05).

        Args:
            run_id (int): Detection run that produced the result; stale runs are ignored.
            found (list[GameInstall]): Detected installations.

        Returns:
            None
        """
        if run_id != self._run_id or self._stage != STAGE_DETECTING:
            return
        if len(found) == 1:
            install = found[0]
            if self._apply_game(install.game_root, install.steam.kind.value):
                self._finish(True)
                return
            self._set_stage(STAGE_MANUAL)
            return
        if len(found) > 1:
            self._set_candidates(found)
            self._set_stage(STAGE_CHOOSE)
            return
        self._set_message(
            _tr("The game was not found automatically. Please choose its folder yourself.")
        )
        self._set_stage(STAGE_MANUAL)

    def _on_detect_failed(self, run_id: int, exc: BaseException) -> None:
        """
        Function: FirstRunController._on_detect_failed
        Description: Handles a failed detection like an empty one (manual selection).

        Args:
            run_id (int): Detection run that failed; stale runs are ignored.
            exc (BaseException): The error raised in the worker.

        Returns:
            None
        """
        if run_id != self._run_id or self._stage != STAGE_DETECTING:
            return
        _LOG.warning("Game detection failed: %s", exc)
        self._on_detected(run_id, [])

    @Slot()
    def cancelDetection(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.cancelDetection
        Description: Abandons the running detection (its result is discarded) and goes to
            manual folder selection.

        Args:
            None

        Returns:
            None
        """
        if self._stage != STAGE_DETECTING:
            return
        self._run_id += 1
        self._set_message(_tr("Please choose the game folder yourself."))
        self._set_stage(STAGE_MANUAL)

    @Slot()
    def reportPickerError(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.reportPickerError
        Description: Called by the dialog when the lazily loaded folder chooser could not be
            created. Logs the problem and shows a hint so the user can type the path instead.

        Args:
            None

        Returns:
            None
        """
        _LOG.error("The folder chooser could not be loaded (QtQuick.Dialogs missing?)")
        self._set_message(
            _tr("The folder chooser is not available. Please type the folder path instead.")
        )

    @Slot(str)
    def submitModsFolder(self, text: str) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.submitModsFolder
        Description: Takes over the mod folder (OF-08). The resolved path is checked first
            (core.mods_folder), then only the last folder component is created. A non-empty
            folder that does not look like a mod folder needs confirmation
            (confirmModsFolder); then the folder is saved and the game folder step follows.

        Args:
            text (str): Folder path or file URL from the dialog.

        Returns:
            None
        """
        if self._stage != STAGE_MODS:
            return
        self._clear_pending()
        try:
            folder = parse_folder_input(text)
            resolved = check_mods_folder(folder, self._game_root_resolved())
        except InvalidGameFolderError as exc:
            self._set_message(exc.user_hint or _tr("Please choose a folder."))
            return
        except ModsFolderError as exc:
            _LOG.warning("Mod folder refused: %s", exc)
            self._set_message(mods_folder_message(exc))
            return
        except (OSError, RuntimeError):
            _LOG.warning("Cannot check mod folder %s", text, exc_info=True)
            self._set_message(_tr("This folder cannot be created. Please choose another one."))
            return
        try:
            reason = mods_folder_confirmation(resolved)
        except ModsFolderError as exc:
            self._set_message(mods_folder_message(exc))
            return
        if reason is not None:
            self._pending_mods = resolved
            if reason == CONFIRM_NO_PERMISSIONS:
                self._set_message(
                    _tr(
                        "Drive without access permissions - other users could change your "
                        "mods. Use anyway?"
                    )
                )
            elif reason == CONFIRM_SHARED:
                self._set_message(
                    _tr("Other users may be able to change this folder. Use it anyway?")
                )
            else:
                self._set_message(
                    _tr(
                        "This folder is not empty and does not look like a mod folder. "
                        "Use it anyway?"
                    )
                )
            self.confirmChanged.emit()
            return
        self._take_mods_folder(resolved)

    def _game_root_resolved(self) -> Path | None:
        """
        Function: FirstRunController._game_root_resolved
        Description: Returns the configured game folder as a resolved absolute path, used to
            keep the mods folder out of the game folder; None if none is set or it is relative.

        Args:
            None

        Returns:
            Path | None: The resolved game folder or None.

        Raises:
            OSError: If the path cannot be resolved.
            RuntimeError: If the path cannot be resolved (symlink loop).
        """
        game_text = self._cfg.get("game_root")
        if isinstance(game_text, str) and Path(game_text).is_absolute():
            return Path(game_text).resolve()
        return None

    def _clear_pending(self) -> None:
        """
        Function: FirstRunController._clear_pending
        Description: Drops an open "use anyway?" question.

        Args:
            None

        Returns:
            None
        """
        if self._pending_mods is not None:
            self._pending_mods = None
            self.confirmChanged.emit()

    @Slot()
    def confirmModsFolder(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.confirmModsFolder
        Description: The user accepted the non-empty folder; it is checked again (the folder
            may have changed since the question) and then saved.

        Args:
            None

        Returns:
            None
        """
        pending = self._pending_mods
        if self._stage != STAGE_MODS or pending is None:
            return
        self._clear_pending()
        # The folder may have been swapped (symlink) between the question and the answer.
        try:
            rechecked = check_mods_folder(pending, self._game_root_resolved())
        except ModsFolderError as exc:
            _LOG.warning("Mod folder refused on confirmation: %s", exc)
            self._set_message(mods_folder_message(exc))
            return
        except (OSError, RuntimeError):
            _LOG.warning("Cannot re-check mod folder %s", pending, exc_info=True)
            self._set_message(_tr("This folder cannot be created. Please choose another one."))
            return
        if rechecked != pending:
            _LOG.warning("Mod folder changed between question and confirmation")
            self._set_message(_tr("The folder has changed. Please choose it again."))
            return
        self._take_mods_folder(rechecked)

    @Slot()
    def declineModsFolder(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.declineModsFolder
        Description: The user declined the non-empty folder; back to the folder field.

        Args:
            None

        Returns:
            None
        """
        self._clear_pending()
        self._set_message("")

    def _take_mods_folder(self, resolved: Path) -> None:
        """
        Function: FirstRunController._take_mods_folder
        Description: Creates the folder (last component only), saves it and continues. A
            changed folder clears the local preview cache.

        Args:
            resolved (Path): The checked, resolved mod folder.

        Returns:
            None
        """
        try:
            create_mods_folder(resolved)
        except ModsFolderError as exc:
            _LOG.warning("Cannot create mod folder: %s", exc)
            self._set_message(mods_folder_message(exc))
            return
        previous = self._cfg.get("mods_folder")
        if not self._save({"mods_folder": str(resolved)}):
            return
        changed = previous != str(resolved)
        if changed and self._on_mods_changed is not None:
            self._on_mods_changed()
        self._set_message("")
        if self._from_settings:
            if changed:
                self._cleanup_new_staging(resolved)
            self._finish(True)
            return
        self._check_game()

    def _cleanup_new_staging(self, folder: Path) -> None:
        """
        Function: FirstRunController._cleanup_new_staging
        Description: After a mod folder change removes staging leftovers in the new folder
            that are older than the moment of the change (ARCHITEKTUR 5.8). Runs in a worker;
            the old folder is not touched.

        Args:
            folder (Path): The new, checked mod folder.

        Returns:
            None
        """
        changed_at = time.time()

        def job() -> None:
            """
            Function: FirstRunController._cleanup_new_staging.job
            Description: Worker job calling cleanup_staging (never raises).

            Args:
                None

            Returns:
                None
            """
            from boostpit.core.installer import cleanup_staging

            cleanup_staging(folder, older_than=changed_at)

        run_in_background(job, pool=self._pool)

    @Slot(str, str, result=str)
    def createModsSubfolder(self, parent_text: str, name: str) -> str:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.createModsSubfolder
        Description: "New folder..." of the mod folder step: creates a folder called name
            inside the chosen parent. The parent is the chosen folder if it exists, else its
            parent, else the parent of the suggestion. The name must be one clean component,
            the resulting path passes check_mods_folder before anything is created and only
            the last component is made (0700). A parent that needs a confirmation (shared
            folder) is not touched here: the path is returned and created by OK, after the
            usual question.

        Args:
            parent_text (str): Folder path or file URL currently in the mod folder field.
            name (str): Name of the new folder.

        Returns:
            str: The path of the new folder to show in the field, "" if it was refused (the
                reason is in the message).
        """
        if self._stage != STAGE_MODS:
            return ""
        self._clear_pending()
        try:
            leaf = check_new_folder_name(name)
            parent = self._new_folder_parent(parent_text)
            target = parent / leaf
            if target.exists():
                self._set_message(_tr("A folder with this name already exists."))
                return ""
            resolved = check_mods_folder(target, self._game_root_resolved())
            if mods_folder_confirmation(resolved) is not None:
                self._set_message(_tr("The folder will be created when you press OK."))
                return str(resolved)
            create_mods_folder(resolved)
        except InvalidGameFolderError as exc:
            self._set_message(exc.user_hint or _tr("Please choose a folder."))
            return ""
        except ModsFolderError as exc:
            _LOG.warning("New mod folder refused: %s", exc)
            self._set_message(mods_folder_message(exc))
            return ""
        except (OSError, RuntimeError):
            _LOG.warning("Cannot create new mod folder in %s", parent_text, exc_info=True)
            self._set_message(_tr("This folder cannot be created. Please choose another one."))
            return ""
        self._set_message("")
        return str(resolved)

    def _new_folder_parent(self, text: str) -> Path:
        """
        Function: FirstRunController._new_folder_parent
        Description: Picks the folder in which a new mod folder is created.

        Args:
            text (str): Folder path or file URL from the mod folder field (may be empty).

        Returns:
            Path: An existing absolute folder.

        Raises:
            InvalidGameFolderError: If the text is malformed.
            ModsFolderError: With CODE_NO_PARENT if no existing parent can be found.
        """
        candidates: list[Path] = []
        if text.strip():
            chosen = parse_folder_input(text)
            candidates += [chosen, chosen.parent]
        candidates.append(Path(self._get_mods_suggestion()).parent)
        for candidate in candidates:
            if candidate.is_dir():
                return candidate
        raise ModsFolderError(
            CODE_NO_PARENT, "No existing parent for the new folder", user_hint="Parent missing."
        )

    @Slot()
    def cancelSetup(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.cancelSetup
        Description: The user declined the mod folder: shows a closing notice instead of
            exiting; confirmQuit() ends the run. A run started from Settings is simply
            ended without any change (the application keeps running).

        Args:
            None

        Returns:
            None
        """
        if self._from_settings and self._stage in _ACTIVE_STAGES:
            self._run_id += 1  # discard a running detection
            self._clear_pending()
            self._set_message("")
            self._set_candidates([])
            self._finish(True)
            return
        if self._stage != STAGE_MODS:
            return
        self._set_message(
            _tr("%1 needs a mod folder to work. The application will now close.").replace(
                "%1", APP_NAME
            )
        )
        self._set_stage(STAGE_QUIT)

    @Slot()
    def confirmQuit(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.confirmQuit
        Description: Ends the run after the closing notice (finished(False)).

        Args:
            None

        Returns:
            None
        """
        if self._stage == STAGE_QUIT:
            self._set_stage(STAGE_DONE)
            self.finished.emit(False)

    @Slot(int)
    def selectCandidate(self, index: int) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.selectCandidate
        Description: Saves the installation the user picked from the list (FA-04).

        Args:
            index (int): Position in the candidates list.

        Returns:
            None
        """
        if self._stage != STAGE_CHOOSE or not 0 <= index < len(self._candidates):
            return
        install = self._candidates[index]
        if self._apply_game(install.game_root, install.steam.kind.value):
            self._finish(True)

    @Slot(str)
    def chooseFolder(self, text: str) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.chooseFolder
        Description: Takes over a game folder chosen by hand (FA-05, FA-06). Folders without
            game files are refused with a message and not saved; the dialog stays open.

        Args:
            text (str): Folder path or file URL.

        Returns:
            None
        """
        if self._stage not in (STAGE_CHOOSE, STAGE_MANUAL, STAGE_MISSING):
            return
        try:
            folder = parse_folder_input(text)
        except InvalidGameFolderError as exc:
            self._set_message(exc.user_hint or _tr("Please choose a folder."))
            return
        if self._apply_game(folder, None):
            self._finish(True)

    @Slot()
    def detectAgain(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.detectAgain
        Description: Runs the game detection once more (FA-06).

        Args:
            None

        Returns:
            None
        """
        if self._stage in (STAGE_CHOOSE, STAGE_MANUAL, STAGE_MISSING):
            self._detect()

    @Slot()
    def continueWithoutGame(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.continueWithoutGame
        Description: Continues without a game folder; the saved setting and all mods stay as
            they are (FA-06).

        Args:
            None

        Returns:
            None
        """
        if self._stage in (STAGE_MISSING, STAGE_MANUAL):
            self._set_message("")
            self._finish(True)

    @Slot()
    def startModsChange(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.startModsChange
        Description: Settings page: opens the mod folder step for the saved folder. Uses the
            same checks and questions as the first run; a changed folder is saved, the local
            preview cache is cleared and old staging leftovers in the new folder are removed.
            Ignored while another step is open.

        Args:
            None

        Returns:
            None
        """
        if self._stage in _ACTIVE_STAGES:
            return
        self._from_settings = True
        self._set_message("")
        self._set_candidates([])
        self._set_stage(STAGE_MODS)

    @Slot()
    def startGameDetection(self) -> None:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.startGameDetection
        Description: Settings page, "Detect again": runs the game detection of the first run
            (T-017). One hit is saved, several hits are offered, none leads to manual
            selection; "Continue without game" or Cancel keep the saved setting. Ignored
            while another step is open.

        Args:
            None

        Returns:
            None
        """
        if self._stage in _ACTIVE_STAGES:
            return
        self._from_settings = True
        self._set_candidates([])
        self._detect()

    @Slot(str, result=str)
    def pathFromUrl(self, text: str) -> str:  # noqa: N802 - QML slot
        """
        Function: FirstRunController.pathFromUrl
        Description: Converts the URL of the QML folder chooser into a local path.

        Args:
            text (str): File URL or plain path.

        Returns:
            str: The local path ("" if the input is no local file URL).
        """
        if text.lower().startswith("file:"):
            return QUrl(text).toLocalFile()
        return text


def run_first_run(
    paths: AppPaths,
    cfg: dict[str, Any],
    parent: QObject | None = None,
    *,
    controller: FirstRunController | None = None,
) -> bool:
    """
    Function: run_first_run
    Description: Runs the first-run setup to the end in a local event loop and tells whether
        the application may continue. The dialog (GameFolderDialog.qml) drives the controller;
        without a dialog only the automatic path (nothing to ask, one game found) completes.
        Returns at once if no setup is needed.

    Args:
        paths (AppPaths): Application directories.
        cfg (dict[str, Any]): Live configuration; updated in place.
        parent (QObject | None): Qt parent for a controller created here.
        controller (FirstRunController | None): Controller bound to the dialog; None creates
            a private one.

    Returns:
        bool: True to continue, False if the user cancelled (the app should close).
    """
    if controller is None and not needs_first_run(cfg) and _saved_game_ok(cfg):
        return True
    ctrl = controller if controller is not None else FirstRunController(paths, cfg, parent=parent)
    outcome: list[bool] = []
    loop = QEventLoop()

    def on_finished(ok: bool) -> None:
        """
        Function: run_first_run.on_finished
        Description: Remembers the outcome and leaves the local event loop.

        Args:
            ok (bool): Outcome reported by the controller.

        Returns:
            None
        """
        outcome.append(ok)
        loop.quit()

    ctrl.finished.connect(on_finished)
    try:
        ctrl.start()
        if not outcome:
            loop.exec()
    finally:
        ctrl.finished.disconnect(on_finished)
    return bool(outcome and outcome[0])


def _saved_game_ok(cfg: dict[str, Any]) -> bool:
    """
    Function: _saved_game_ok
    Description: Checks that the saved game folder is an absolute path to a game installation.

    Args:
        cfg (dict[str, Any]): The configuration.

    Returns:
        bool: True if game_root is valid.
    """
    value = cfg.get("game_root")
    if not isinstance(value, str) or not value.strip():
        return False
    path = Path(value)
    return path.is_absolute() and is_valid_game_dir(path)
