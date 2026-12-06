"""InstalledModsModel, InstalledProxy and InstalledController: logic of the Installed page.

The QML page binds to the ``Installed`` singleton (InstalledController) and its list model.
Scanning runs in the worker pool; toggles and the order stay in memory until Apply or
Save & Launch writes them to the profile (FA-07, FA-09, OF-D05). Nothing here shows dialogs
of its own except questions and errors through the Dialogs bridge.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import (
    Property,
    QAbstractListModel,
    QCoreApplication,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    QThreadPool,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QDesktopServices

from boostpit.core import game_cleanup, installed
from boostpit.core.installed import (
    BADGE_CONFLICT,
    BADGE_INVALID,
    BADGE_UNCHECKED,
    BADGE_UPDATE,
    ConflictState,
)
from boostpit.core.modinfo import ModInfo
from boostpit.core.previews import PreviewSource, backfill_source, preview_source
from boostpit.core.updates import UpdateInfo, check_updates
from boostpit.errors import BoostPitError, InstallError, NetworkError
from boostpit.ui import installed_filter as flt
from boostpit.ui.bridge.app import AppBridge
from boostpit.ui.bridge.dialogs import DialogsBridge
from boostpit.ui.images.preview_provider import preview_url
from boostpit.ui.style.categories import category_icon_name
from boostpit.ui.workers import run_in_background

_LOG = logging.getLogger(__name__)
_CTX = "InstalledController"

STATE_LOADING: Final = "loading"
_UPDATE_ACTIVITY: Final = "update-check"
STATE_READY: Final = "ready"
STATE_EMPTY: Final = "empty"
VIEW_GRID: Final = "grid"
VIEW_LIST: Final = "list"
VIEW_MODES: Final = (VIEW_GRID, VIEW_LIST)
ACTIONS: Final = ("edit", "configure", "pak_contents", "update")

Deployer = Callable[[dict[str, Any], list[str], dict[str, bool]], None]


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a user-visible string in the Installed context.

    Args:
        text (str): English source text.

    Returns:
        str: Translated text (source text if no translation is loaded).
    """
    return QCoreApplication.translate(_CTX, text)


@dataclass
class ModRow:
    """
    Class: ModRow
    Description: Everything the QML card needs to know about one installed mod.

    Attributes:
        info (ModInfo): Parsed info.json.
        enabled (bool): Effective ON/OFF state including pending toggles.
        preview (str): image://preview URL, empty if the mod has no image source.
        has_config (bool): True if the mod can be configured.
        badges (list[str]): Status badges (INVALID, UPDATE, CONFLICT, UNCHECKED).
        reason (str): Tooltip text explaining the badges.
    """

    info: ModInfo
    enabled: bool = False
    preview: str = ""
    has_config: bool = False
    badges: list[str] = field(default_factory=list)
    reason: str = ""


def _preview_for(info: ModInfo, mod_dir: Path) -> str:
    """
    Function: _preview_for
    Description: Builds the image://preview URL of a mod: local file, info.json URL, or the
        GameBanana backfill reference.

    Args:
        info (ModInfo): The mod.
        mod_dir (Path): The mod folder.

    Returns:
        str: The URL, or "" if the mod has no image source (placeholder).
    """
    source = preview_source(info, mod_dir)
    if source.kind == "none":
        fallback = backfill_source(info)
        source = fallback if fallback is not None else PreviewSource("none", "", info.folder_name)
    return preview_url(source) if source.kind != "none" else ""


def scan_rows(mods_root: Path) -> list[ModRow]:
    """
    Function: scan_rows
    Description: Reads all mods of the mods folder and prepares the static parts of their
        rows (preview URL, configuration flag). Runs in a worker thread and uses no Qt objects.

    Args:
        mods_root (Path): The mods folder.

    Returns:
        list[ModRow]: Rows in folder-name order.
    """
    rows: list[ModRow] = []
    for info in installed.scan_mods(mods_root):
        mod_dir = mods_root / info.folder_name
        rows.append(
            ModRow(
                info,
                preview=_preview_for(info, mod_dir) if info.valid else "",
                has_config=info.valid and installed.has_configuration(info, mod_dir),
            )
        )
    return rows


class InstalledModsModel(QAbstractListModel):
    """
    Class: InstalledModsModel
    Description: List model of the installed mods in priority order for the QML cards and list.

    Attributes:
        ROLES (dict[int, bytes]): Role id to QML role name.
    """

    _NAMES = (
        "folderName",
        "name",
        "author",
        "version",
        "categoryName",
        "categoryIcon",
        "modType",
        "modEnabled",
        "valid",
        "errorText",
        "previewUrl",
        "placeholderSeed",
        "badgeList",
        "badgeReason",
        "priority",
        "source",
        "hasConfig",
    )
    ROLES: dict[int, bytes] = {  # noqa: RUF012
        int(Qt.ItemDataRole.UserRole) + 1 + i: n.encode() for i, n in enumerate(_NAMES)
    }
    _ROLE_ID = {name: rid for rid, name in ((r, n.decode()) for r, n in ROLES.items())}

    def __init__(self, parent: QObject | None = None) -> None:
        """
        Function: InstalledModsModel.__init__
        Description: Creates an empty model.

        Args:
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._rows: list[ModRow] = []

    def roleNames(self) -> dict[int, Any]:  # noqa: N802 - Qt override
        """
        Function: InstalledModsModel.roleNames
        Description: Returns the role names exposed to QML.

        Args:
            None

        Returns:
            dict[int, Any]: Role id to name mapping.
        """
        return dict(self.ROLES)

    def rowCount(  # noqa: N802 - Qt override
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        """
        Function: InstalledModsModel.rowCount
        Description: Returns the number of mods.

        Args:
            parent (QModelIndex | QPersistentModelIndex): Parent index (flat list).

        Returns:
            int: Row count; 0 for any valid parent.
        """
        return 0 if parent.isValid() else len(self._rows)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> Any:
        """
        Function: InstalledModsModel.data
        Description: Returns the value of one role of one mod.

        Args:
            index (QModelIndex | QPersistentModelIndex): Row index.
            role (int): Role id; DisplayRole returns the name.

        Returns:
            Any: The value, or None for invalid indexes and unknown roles.
        """
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        if role == int(Qt.ItemDataRole.DisplayRole):
            return row.info.name
        name = self.ROLES.get(role)
        if name is None:
            return None
        return self._value(row, index.row(), name.decode())

    @staticmethod
    def _value(row: ModRow, position: int, name: str) -> Any:
        """
        Function: InstalledModsModel._value
        Description: Maps a role name to the value of a row.

        Args:
            row (ModRow): The row.
            position (int): Row number (priority is position + 1).
            name (str): Role name.

        Returns:
            Any: The role value.
        """
        info = row.info
        category = flt.category_name(info)
        values: dict[str, Any] = {
            "folderName": info.folder_name,
            "name": info.name,
            "author": info.author,
            "version": info.version,
            "categoryName": category or "",
            "categoryIcon": category_icon_name(category, info.category.item_type)
            if category and info.category
            else "cat-other",
            "modType": info.mod_type,
            "modEnabled": row.enabled,
            "valid": info.valid,
            "errorText": info.error or "",
            "previewUrl": row.preview,
            "placeholderSeed": info.folder_name,
            "badgeList": list(row.badges),
            "badgeReason": row.reason,
            "priority": position + 1,
            "source": info.source,
            "hasConfig": row.has_config,
        }
        return values.get(name)

    def set_rows(self, rows: list[ModRow]) -> None:
        """
        Function: InstalledModsModel.set_rows
        Description: Replaces all rows.

        Args:
            rows (list[ModRow]): New rows in display order.

        Returns:
            None
        """
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def rows(self) -> list[ModRow]:
        """
        Function: InstalledModsModel.rows
        Description: Returns the rows (shared, not copied; do not mutate from outside).

        Args:
            None

        Returns:
            list[ModRow]: Rows in display order.
        """
        return self._rows

    def row_of(self, folder: str) -> int:
        """
        Function: InstalledModsModel.row_of
        Description: Finds the row of a mod folder.

        Args:
            folder (str): Mod folder name.

        Returns:
            int: Row number, or -1 if unknown.
        """
        for i, row in enumerate(self._rows):
            if row.info.folder_name == folder:
                return i
        return -1

    def info_at(self, row: int) -> ModInfo | None:
        """
        Function: InstalledModsModel.info_at
        Description: Returns the info of a row.

        Args:
            row (int): Row number.

        Returns:
            ModInfo | None: The info, or None if the row does not exist.
        """
        return self._rows[row].info if 0 <= row < len(self._rows) else None

    def notify_rows(self, rows: Sequence[int], names: Sequence[str]) -> None:
        """
        Function: InstalledModsModel.notify_rows
        Description: Emits dataChanged for single rows and roles after the controller changed them.

        Args:
            rows (Sequence[int]): Changed row numbers.
            names (Sequence[str]): Changed role names.

        Returns:
            None
        """
        roles = [self._ROLE_ID[n] for n in names if n in self._ROLE_ID]
        for r in rows:
            idx = self.index(r)
            self.dataChanged.emit(idx, idx, roles)

    def move_row(self, source: int, target: int) -> bool:
        """
        Function: InstalledModsModel.move_row
        Description: Moves one row; the priority role of all rows is refreshed.

        Args:
            source (int): Current row.
            target (int): Row the mod should end up at.

        Returns:
            bool: True if the model changed.
        """
        count = len(self._rows)
        if not (0 <= source < count and 0 <= target < count) or source == target:
            return False
        dest = target + 1 if target > source else target
        if not self.beginMoveRows(QModelIndex(), source, source, QModelIndex(), dest):
            return False
        self._rows.insert(target, self._rows.pop(source))
        self.endMoveRows()
        self.notify_rows(range(count), ["priority"])
        return True


class InstalledProxy(QSortFilterProxyModel):
    """
    Class: InstalledProxy
    Description: Filters the installed mods by category and type with
        ``installed_filter.filter_mods`` (T-020); the order of the source is kept.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        """
        Function: InstalledProxy.__init__
        Description: Creates the proxy without a filter.

        Args:
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._category: str | None = None
        self._mod_type: str | None = None

    def set_filter(self, category: str | None, mod_type: str | None) -> None:
        """
        Function: InstalledProxy.set_filter
        Description: Sets the category and type filter and re-evaluates all rows.

        Args:
            category (str | None): Chip key or None for all.
            mod_type (str | None): Type filter or None for all.

        Returns:
            None
        """
        self._category = category
        self._mod_type = mod_type
        self.beginFilterChange()
        self.endFilterChange()

    def filterAcceptsRow(  # noqa: N802 - Qt override
        self,
        source_row: int,
        source_parent: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        """
        Function: InstalledProxy.filterAcceptsRow
        Description: Accepts a row if installed_filter.filter_mods keeps its mod.

        Args:
            source_row (int): Row in the source model.
            source_parent (QModelIndex | QPersistentModelIndex): Parent index (flat list).

        Returns:
            bool: True if the row is visible.
        """
        model = self.sourceModel()
        info = model.info_at(source_row) if isinstance(model, InstalledModsModel) else None
        if info is None:
            return False
        return bool(flt.filter_mods([info], self._category, self._mod_type))


class InstalledController(QObject):
    """
    Class: InstalledController
    Description: Controller of the Installed page (QML singleton "Installed"): loading, chips,
        filter, view mode, toggles, order, Apply and the per-mod actions.

    Attributes:
        modelChanged, chipsChanged, currentChipChanged, typeFilterChanged, viewModeChanged,
            reorderEnabledChanged, pendingChangesChanged, stateChanged, busyChanged,
            countChanged (Signal): Change notifications of the properties of the same name.
        loaded (Signal): A scan finished and the model was replaced.
        actionRequested (Signal): A dialog action (edit, configure, pak_contents, update) was
            requested for a mod folder and no Python handler is bound.
    """

    chipsChanged = Signal()  # noqa: N815
    currentChipChanged = Signal()  # noqa: N815
    typeFilterChanged = Signal()  # noqa: N815
    viewModeChanged = Signal()  # noqa: N815
    reorderEnabledChanged = Signal()  # noqa: N815
    pendingChangesChanged = Signal()  # noqa: N815
    stateChanged = Signal()  # noqa: N815
    busyChanged = Signal()  # noqa: N815
    countChanged = Signal()  # noqa: N815
    loaded = Signal()
    actionRequested = Signal(str, str)  # noqa: N815

    def __init__(
        self,
        config: dict[str, Any],
        mods_root: Callable[[], Path | None],
        save: Callable[[], None],
        *,
        dialogs: DialogsBridge | None = None,
        app: AppBridge | None = None,
        api: Any = None,
        pool: QThreadPool | None = None,
        deployer: Deployer | None = None,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: InstalledController.__init__
        Description: Creates the controller and binds Apply, Save & Launch and profile
            changes of the app bridge to it. Nothing is loaded before refresh() is called.

        Args:
            config (dict[str, Any]): Loaded configuration (modified in place, saved by save).
            mods_root (Callable[[], Path | None]): Returns the current mods folder.
            save (Callable[[], None]): Writes the configuration to disk.
            dialogs (DialogsBridge | None): For questions and errors.
            app (AppBridge | None): Shell bridge (pending count, status, profiles, launch).
            api (Any): GameBanana API for update checks (needs get_update_info); None disables.
            pool (QThreadPool | None): Worker pool; None uses the global pool.
            deployer (Deployer | None): Copies the enabled mods into the game folder on Apply;
                None only saves the profile.
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._config = config
        # Profiles given by the caller (profile_source) stay unless the configuration has its own.
        self._had_profiles = bool(config.get("profiles"))
        self._mods_root = mods_root
        self._save = save
        self._dialogs = dialogs
        self._app = app
        self._api = api
        self._pool = pool
        self._deployer = deployer
        self._model = InstalledModsModel(self)
        self._proxy = InstalledProxy(self)
        self._proxy.setSourceModel(self._model)
        self._view = flt.view_from_config(config.get("installed_view"))
        raw = config.get("installed_view")
        mode = raw.get("mode") if isinstance(raw, dict) else None
        self._mode = mode if mode in VIEW_MODES else VIEW_GRID
        self._state = STATE_LOADING
        self._busy = False
        self._update_running = False
        self._generation = 0
        self._pending: dict[str, bool] = {}
        self._order_dirty = False
        # Order chosen by drag and drop; held in memory until Apply writes it (AK 3).
        self._order_pending: list[str] | None = None
        self._updates: dict[str, UpdateInfo] = {}
        self._conflicts = ConflictState()
        self._chips: list[dict[str, Any]] = []
        self._handlers: dict[str, Callable[[str], None]] = {}
        self._proxy.set_filter(self._view.category, self._view.mod_type)
        if app is not None:
            app.bind_handlers(apply=self._on_apply, save_and_launch=self.save_and_launch)
            app.profileChangeRequested.connect(self._switch_profile)

    # ----- properties -------------------------------------------------

    def _get_model(self) -> QObject:
        """
        Function: InstalledController._get_model
        Description: Getter of model.

        Args:
            None

        Returns:
            QObject: The filtered list model.
        """
        return self._proxy

    model = Property(QObject, _get_model, constant=True)

    def _get_chips(self) -> list[dict[str, Any]]:
        """
        Function: InstalledController._get_chips
        Description: Getter of chips.

        Args:
            None

        Returns:
            list[dict[str, Any]]: Entries with key, label, icon and count.
        """
        return list(self._chips)

    chips = Property("QVariantList", _get_chips, notify=chipsChanged)  # type: ignore[arg-type]

    def _get_current_chip(self) -> str:
        """
        Function: InstalledController._get_current_chip
        Description: Getter of currentChip.

        Args:
            None

        Returns:
            str: Key of the selected chip ("all" without category filter).
        """
        return self._view.category or flt.KEY_ALL

    currentChip = Property(str, _get_current_chip, notify=currentChipChanged)  # noqa: N815

    def _get_type_filter(self) -> str:
        """
        Function: InstalledController._get_type_filter
        Description: Getter of typeFilter.

        Args:
            None

        Returns:
            str: Type filter key, "" for all types.
        """
        return self._view.mod_type or ""

    typeFilter = Property(str, _get_type_filter, notify=typeFilterChanged)  # noqa: N815

    def _get_type_options(self) -> list[dict[str, str]]:
        """
        Function: InstalledController._get_type_options
        Description: Getter of typeOptions.

        Args:
            None

        Returns:
            list[dict[str, str]]: Entries with key and label for the type filter.
        """
        return [
            {"key": "", "label": _tr("All types")},
            {"key": "pak", "label": "PAK"},
            {"key": flt.MOD_TYPE_UE4SS, "label": "UE4SS"},
            {"key": "Mod", "label": _tr("Mods")},
            {"key": "Sound", "label": _tr("Sounds")},
            {"key": "Wip", "label": "WiP"},
        ]

    typeOptions = Property("QVariantList", _get_type_options, constant=True)  # type: ignore[arg-type]  # noqa: N815

    def _get_view_mode(self) -> str:
        """
        Function: InstalledController._get_view_mode
        Description: Getter of viewMode.

        Args:
            None

        Returns:
            str: "grid" or "list".
        """
        return self._mode

    viewMode = Property(str, _get_view_mode, notify=viewModeChanged)  # noqa: N815

    def _get_reorder_enabled(self) -> bool:
        """
        Function: InstalledController._get_reorder_enabled
        Description: Getter of reorderEnabled.

        Args:
            None

        Returns:
            bool: True in list mode without any filter.
        """
        return self._mode == VIEW_LIST and flt.is_reorder_allowed(self._view)

    reorderEnabled = Property(bool, _get_reorder_enabled, notify=reorderEnabledChanged)  # noqa: N815

    def _get_pending(self) -> int:
        """
        Function: InstalledController._get_pending
        Description: Getter of pendingChanges.

        Args:
            None

        Returns:
            int: Number of changes that Apply would write.
        """
        return installed.count_pending(self._pending, self._saved_enabled(), self._order_dirty)

    pendingChanges = Property(int, _get_pending, notify=pendingChangesChanged)  # noqa: N815

    def _get_state(self) -> str:
        """
        Function: InstalledController._get_state
        Description: Getter of state.

        Args:
            None

        Returns:
            str: "loading", "ready" or "empty" (no mods installed at all).
        """
        return self._state

    state = Property(str, _get_state, notify=stateChanged)

    def _get_busy(self) -> bool:
        """
        Function: InstalledController._get_busy
        Description: Getter of busy.

        Args:
            None

        Returns:
            bool: True while Apply runs.
        """
        return self._busy

    busy = Property(bool, _get_busy, notify=busyChanged)

    def _get_count(self) -> int:
        """
        Function: InstalledController._get_count
        Description: Getter of count.

        Args:
            None

        Returns:
            int: Number of installed mods (without filter).
        """
        return self._model.rowCount()

    count = Property(int, _get_count, notify=countChanged)

    # ----- helpers ----------------------------------------------------

    def source_model(self) -> InstalledModsModel:
        """
        Function: InstalledController.source_model
        Description: Returns the unfiltered model (for tests and Python callers).

        Args:
            None

        Returns:
            InstalledModsModel: The source model.
        """
        return self._model

    def _profile(self) -> dict[str, Any]:
        """
        Function: InstalledController._profile
        Description: Returns the (repaired) active profile of the configuration.

        Args:
            None

        Returns:
            dict[str, Any]: Profile data with enabled_mods and mod_priority.
        """
        return installed.active_profile(self._config)

    def _saved_enabled(self) -> dict[str, bool]:
        """
        Function: InstalledController._saved_enabled
        Description: Returns the enabled states stored in the active profile.

        Args:
            None

        Returns:
            dict[str, bool]: Mod folder to enabled state.
        """
        raw = self._profile()["enabled_mods"]
        return {str(k): bool(v) for k, v in raw.items()}

    def _effective_enabled(self) -> dict[str, bool]:
        """
        Function: InstalledController._effective_enabled
        Description: Returns the stored states overlaid with the pending toggles.

        Args:
            None

        Returns:
            dict[str, bool]: Mod folder to effective enabled state.
        """
        state = self._saved_enabled()
        state.update(self._pending)
        return state

    def _order(self) -> list[str]:
        """
        Function: InstalledController._order
        Description: Returns the current mod order of the model.

        Args:
            None

        Returns:
            list[str]: Mod folders in display order.
        """
        return [r.info.folder_name for r in self._model.rows()]

    def _set_state(self, state: str) -> None:
        """
        Function: InstalledController._set_state
        Description: Changes the page state and notifies QML.

        Args:
            state (str): New state.

        Returns:
            None
        """
        if state != self._state:
            self._state = state
            self.stateChanged.emit()

    def _sync_pending_signal(self) -> None:
        """
        Function: InstalledController._sync_pending_signal
        Description: Publishes the pending change count to QML and to the bottom bar.

        Args:
            None

        Returns:
            None
        """
        self.pendingChangesChanged.emit()
        if self._app is not None:
            self._app.set_pending_changes(self._get_pending())

    def _persist_view(self) -> None:
        """
        Function: InstalledController._persist_view
        Description: Writes the filter state and the view mode to cfg["installed_view"].

        Args:
            None

        Returns:
            None
        """
        previous = self._config.get("installed_view")
        value = flt.view_to_config(self._view, previous if isinstance(previous, dict) else None)
        value["mode"] = self._mode
        self._config["installed_view"] = value
        self._safe_save()

    def _safe_save(self) -> bool:
        """
        Function: InstalledController._safe_save
        Description: Saves the configuration; failures are logged and shown, never raised.

        Args:
            None

        Returns:
            bool: True if the configuration was saved.
        """
        try:
            self._save()
        except Exception:
            _LOG.exception("Could not save the configuration")
            self._error(_tr("Saving failed"), _tr("The settings could not be saved."))
            return False
        return True

    def _error(self, title: str, text: str, details: str = "") -> None:
        """
        Function: InstalledController._error
        Description: Shows an error through the Dialogs bridge, if there is one.

        Args:
            title (str): Dialog title.
            text (str): Plain-language message.
            details (str): Technical details.

        Returns:
            None
        """
        if self._dialogs is not None:
            self._dialogs.show_message("error", title, text, details)

    def _status(self, text: str) -> None:
        """
        Function: InstalledController._status
        Description: Writes a message to the status line.

        Args:
            text (str): Status text.

        Returns:
            None
        """
        if self._app is not None:
            self._app.set_status(text)

    # ----- loading ----------------------------------------------------

    @Slot()
    def refresh(self) -> None:
        """
        Function: InstalledController.refresh
        Description: Rescans the mods folder in the worker pool and rebuilds the list.
            Newer calls supersede older ones.

        Args:
            None

        Returns:
            None
        """
        root = self._mods_root()
        self._generation += 1
        if root is None or not root.is_dir():
            self._apply_scan(self._generation, [])
            return
        self._set_state(STATE_LOADING)
        run_in_background(
            scan_rows,
            root,
            on_result=partial(self._apply_scan, self._generation),
            on_error=partial(self._scan_failed, self._generation),
            pool=self._pool,
        )

    def _scan_failed(self, generation: int, exc: BaseException) -> None:
        """
        Function: InstalledController._scan_failed
        Description: Handles a failed scan.

        Args:
            generation (int): Generation of the request.
            exc (BaseException): The error.

        Returns:
            None
        """
        if generation != self._generation:
            return
        _LOG.error("Scanning the mods folder failed: %r", exc)
        self._apply_scan(generation, [])
        self._error(_tr("Mods"), _tr("The mods folder could not be read."), str(exc))

    def _apply_scan(self, generation: int, rows: list[ModRow]) -> None:
        """
        Function: InstalledController._apply_scan
        Description: Takes scan results over: synchronizes the order with the disk, drops
            pending toggles of vanished mods, computes badges, chips and the view.

        Args:
            generation (int): Generation of the request; stale results are dropped.
            rows (list[ModRow]): Scanned rows.

        Returns:
            None
        """
        if generation != self._generation:
            return
        profile = self._profile()
        on_disk = [r.info.folder_name for r in rows]
        stored = list(profile["mod_priority"])
        if self._order_pending is not None:
            order = installed.synchronize_priority(self._order_pending, on_disk)
            self._order_pending = order
        else:
            order = installed.synchronize_priority(stored, on_disk)
            if order != stored:
                profile["mod_priority"] = order
                self._safe_save()
        by_name = {r.info.folder_name: r for r in rows}
        ordered = [by_name[n] for n in order]
        self._pending = {k: v for k, v in self._pending.items() if k in by_name}
        self._view = flt.validate_view(self._view, [r.info for r in ordered])
        self._update_rows(ordered)
        self._model.set_rows(ordered)
        self._rebuild_chips()
        self._proxy.set_filter(self._view.category, self._view.mod_type)
        self.currentChipChanged.emit()
        self.reorderEnabledChanged.emit()
        self.countChanged.emit()
        self._set_state(STATE_READY if ordered else STATE_EMPTY)
        self._sync_pending_signal()
        if self._app is not None and (self._had_profiles or not self._app.profiles):
            self._app.set_profiles(installed.profile_names(self._config), self._profile_name())
        self.loaded.emit()

    def _profile_name(self) -> str:
        """
        Function: InstalledController._profile_name
        Description: Returns the name of the active profile.

        Args:
            None

        Returns:
            str: Profile name.
        """
        return installed.active_profile_name(self._config)

    def _update_rows(self, rows: list[ModRow]) -> None:
        """
        Function: InstalledController._update_rows
        Description: Recomputes enabled state and badges of the given rows in place.

        Args:
            rows (list[ModRow]): Rows to update (not yet or already in the model).

        Returns:
            None
        """
        enabled = self._effective_enabled()
        infos = [r.info for r in rows]
        self._conflicts = installed.detect_conflicts(infos, enabled)
        for row in rows:
            name = row.info.folder_name
            row.enabled = row.info.valid and bool(enabled.get(name, False))
            row.badges, row.reason = self._badges_for(row)

    def _badges_for(self, row: ModRow) -> tuple[list[str], str]:
        """
        Function: InstalledController._badges_for
        Description: Derives the badges and the tooltip text of one mod (DESIGN 6.4).

        Args:
            row (ModRow): The mod row.

        Returns:
            tuple[list[str], str]: Badge names and the explanation text.
        """
        info = row.info
        name = info.folder_name
        if not info.valid:
            return [BADGE_INVALID], info.error or _tr("The mod information is damaged.")
        badges: list[str] = []
        reasons: list[str] = []
        update = self._updates.get(name)
        if update is not None:
            badges.append(BADGE_UPDATE)
            reasons.append(_tr("Update available: %1").replace("%1", update.remote_version or "?"))
        others = self._conflicts.conflicting.get(name)
        if others:
            badges.append(BADGE_CONFLICT)
            reasons.append(_tr("Overlaps with: %1").replace("%1", ", ".join(others)))
        unchecked = self._conflicts.unchecked.get(name)
        if unchecked is not None:
            badges.append(BADGE_UNCHECKED)
            reasons.append(unchecked)
        elif name in self._conflicts.content_unchecked:
            reasons.append(_tr("Content not verifiable (Oodle)"))
        return badges, "\n".join(reasons)

    def _refresh_badges(self) -> None:
        """
        Function: InstalledController._refresh_badges
        Description: Recomputes the badges of all mods and notifies QML about changed ones.

        Args:
            None

        Returns:
            None
        """
        rows = self._model.rows()
        before = [(r.enabled, tuple(r.badges), r.reason) for r in rows]
        self._update_rows(rows)
        changed = [
            i for i, r in enumerate(rows) if (r.enabled, tuple(r.badges), r.reason) != before[i]
        ]
        self._model.notify_rows(changed, ["modEnabled", "badgeList", "badgeReason"])

    def _rebuild_chips(self) -> None:
        """
        Function: InstalledController._rebuild_chips
        Description: Rebuilds the chip entries from the installed mods.

        Args:
            None

        Returns:
            None
        """
        chips: list[dict[str, Any]] = []
        for chip in flt.category_chips(r.info for r in self._model.rows()):
            if chip.key == flt.KEY_ALL:
                chips.append(
                    {"key": chip.key, "label": _tr("All"), "icon": "", "count": chip.count}
                )
            elif chip.key == flt.KEY_UNCATEGORIZED:
                chips.append(
                    {
                        "key": chip.key,
                        "label": _tr("Uncategorized"),
                        "icon": "cat-other",
                        "count": chip.count,
                    }
                )
            else:
                chips.append(
                    {
                        "key": chip.key,
                        "label": chip.label,
                        "icon": category_icon_name(chip.label),
                        "count": chip.count,
                    }
                )
        self._chips = chips
        self.chipsChanged.emit()

    # ----- view -------------------------------------------------------

    @Slot(str)
    def selectChip(self, key: str) -> None:  # noqa: N802
        """
        Function: InstalledController.selectChip
        Description: Selects a category chip; unknown keys are ignored.

        Args:
            key (str): Chip key ("all", "uncategorized" or a category name).

        Returns:
            None
        """
        if key.casefold() != flt.KEY_ALL and key.casefold() not in {
            str(c["key"]).casefold() for c in self._chips
        }:
            return
        category = None if key.casefold() == flt.KEY_ALL else key
        if category == self._view.category:
            return
        self._view = flt.InstalledView(category, self._view.mod_type, self._view.group_by_category)
        self._view_changed()
        self.currentChipChanged.emit()

    @Slot(str)
    def setTypeFilter(self, key: str) -> None:  # noqa: N802
        """
        Function: InstalledController.setTypeFilter
        Description: Sets the type filter; unknown keys are ignored.

        Args:
            key (str): "" for all types, "pak", "ue4ss", "Mod", "Sound" or "Wip".

        Returns:
            None
        """
        if key not in {o["key"] for o in self._get_type_options()}:
            return
        mod_type = key or None
        if mod_type == self._view.mod_type:
            return
        self._view = flt.InstalledView(self._view.category, mod_type, self._view.group_by_category)
        self._view_changed()
        self.typeFilterChanged.emit()

    @Slot(str)
    def setViewMode(self, mode: str) -> None:  # noqa: N802
        """
        Function: InstalledController.setViewMode
        Description: Switches between the card grid and the list.

        Args:
            mode (str): "grid" or "list"; anything else is ignored.

        Returns:
            None
        """
        if mode not in VIEW_MODES or mode == self._mode:
            return
        self._mode = mode
        self._view_changed()
        self.viewModeChanged.emit()

    def _view_changed(self) -> None:
        """
        Function: InstalledController._view_changed
        Description: Applies the new filter state to the proxy, saves it and notifies QML.

        Args:
            None

        Returns:
            None
        """
        self._proxy.set_filter(self._view.category, self._view.mod_type)
        self.reorderEnabledChanged.emit()
        self._persist_view()

    # ----- toggles and order -----------------------------------------

    @Slot(str, bool)
    def setEnabled(self, folder: str, enabled: bool) -> None:  # noqa: N802
        """
        Function: InstalledController.setEnabled
        Description: Toggles a mod in memory; Apply writes it. Invalid mods cannot be enabled.

        Args:
            folder (str): Mod folder name.
            enabled (bool): New state.

        Returns:
            None
        """
        row = self._model.row_of(folder)
        info = self._model.info_at(row)
        if info is None or (enabled and not info.valid):
            return
        saved = bool(self._saved_enabled().get(folder, False))
        if enabled == saved:
            self._pending.pop(folder, None)
        else:
            self._pending[folder] = enabled
        self._refresh_badges()
        self._sync_pending_signal()

    @Slot(str, int)
    def moveMod(self, folder: str, target: int) -> None:  # noqa: N802
        """
        Function: InstalledController.moveMod
        Description: Moves a mod to a new position and stores the order in the profile
            (mod_priority) in memory only; Apply writes it. Only allowed in the list without filter.

        Args:
            folder (str): Mod folder name.
            target (int): New row (0-based) in the unfiltered list.

        Returns:
            None
        """
        if not self._get_reorder_enabled():
            return
        source = self._model.row_of(folder)
        if source < 0 or not self._model.move_row(
            source, max(0, min(target, self._model.rowCount() - 1))
        ):
            return
        order = self._order()
        saved = installed.synchronize_priority(self._profile()["mod_priority"], order)
        self._order_dirty = order != saved
        self._order_pending = order if self._order_dirty else None
        self._sync_pending_signal()

    # ----- apply ------------------------------------------------------

    def bind_deployer(self, deployer: Deployer | None) -> None:
        """
        Function: InstalledController.bind_deployer
        Description: Sets the function that deploys the enabled mods into the game folder.

        Args:
            deployer (Deployer | None): Function(config, order, enabled); None disables it.

        Returns:
            None
        """
        self._deployer = deployer

    def apply(self) -> bool:
        """
        Function: InstalledController.apply
        Description: Writes toggles and order to the profile, saves the configuration and runs
            the deployer. Pending changes are cleared only if saving worked.

        Args:
            None

        Returns:
            bool: True if the changes were applied.
        """
        if self._busy:
            return False
        self._set_busy(True)
        try:
            profile = self._profile()
            backup = (dict(profile["enabled_mods"]), list(profile["mod_priority"]))
            enabled = self._effective_enabled()
            order = self._order()
            profile["enabled_mods"] = {k: enabled[k] for k in sorted(enabled)}
            profile["mod_priority"] = order
            if not self._safe_save():
                profile["enabled_mods"], profile["mod_priority"] = backup
                return False
            if self._deployer is not None:
                try:
                    self._deployer(self._config, order, dict(enabled))
                except BoostPitError as exc:
                    _LOG.error("Applying mods failed: %s", exc)
                    self._error(
                        _tr("Apply failed"),
                        exc.user_hint or _tr("The mods could not be applied."),
                        str(exc),
                    )
                    self._restore_profile(backup)
                    return False
                except Exception:
                    _LOG.exception("Unexpected error while applying mods")
                    self._error(_tr("Apply failed"), _tr("The mods could not be applied."))
                    self._restore_profile(backup)
                    return False
                self._safe_save()
            self._pending.clear()
            self._order_dirty = False
            self._order_pending = None
            self._status(_tr("Changes applied"))
        finally:
            self._set_busy(False)
        self.refresh()
        return True

    def _restore_profile(self, backup: tuple[dict[str, Any], list[str]]) -> None:
        """
        Function: InstalledController._restore_profile
        Description: Puts the profile back to its state before a failed Apply and saves it, so
            that the stored profile always matches what is deployed. The unapplied order and
            toggles stay pending in memory.

        Args:
            backup (tuple[dict[str, Any], list[str]]): enabled_mods and mod_priority to restore.

        Returns:
            None
        """
        profile = self._profile()
        profile["enabled_mods"], profile["mod_priority"] = backup
        self._safe_save()

    def _on_apply(self) -> None:
        """
        Function: InstalledController._on_apply
        Description: Handler of the Apply button (the bridge expects no return value).

        Args:
            None

        Returns:
            None
        """
        self.apply()

    def save_and_launch(self) -> None:
        """
        Function: InstalledController.save_and_launch
        Description: Applies the changes and starts the game only if that worked.

        Args:
            None

        Returns:
            None
        """
        if self.apply() and self._app is not None:
            self._app.launch()

    def _set_busy(self, busy: bool) -> None:
        """
        Function: InstalledController._set_busy
        Description: Sets the busy flag here and in the shell bridge.

        Args:
            busy (bool): True while applying.

        Returns:
            None
        """
        if busy != self._busy:
            self._busy = busy
            self.busyChanged.emit()
        if self._app is not None:
            self._app.set_busy(busy)

    def _switch_profile(self, name: str) -> None:
        """
        Function: InstalledController._switch_profile
        Description: Activates another profile. With unapplied changes the user is asked
            first; the changes are discarded only after confirmation.

        Args:
            name (str): Profile name chosen in the bottom bar.

        Returns:
            None
        """
        if name not in installed.profile_names(self._config) or name == self._profile_name():
            return
        if self._get_pending() > 0 and self._dialogs is not None:
            discard = _tr("Discard")
            self._dialogs.ask(
                _tr("Unapplied changes"),
                _tr("Switching the profile discards the changes that are not applied yet."),
                [discard, _tr("Cancel")],
                lambda answer: self._do_switch(name) if answer == discard else self._keep_profile(),
            )
            return
        self._do_switch(name)

    def _keep_profile(self) -> None:
        """
        Function: InstalledController._keep_profile
        Description: Tells the bottom bar again which profile is active, so that its combo box
            jumps back after the user cancelled a profile switch.

        Args:
            None

        Returns:
            None
        """
        if self._app is not None:
            self._app.profilesChanged.emit()

    def _do_switch(self, name: str) -> None:
        """
        Function: InstalledController._do_switch
        Description: Drops unapplied changes and loads the other profile.

        Args:
            name (str): Profile name.

        Returns:
            None
        """
        self._pending.clear()
        self._order_dirty = False
        self._order_pending = None
        self._config["active_profile"] = name
        self._profile()
        self._safe_save()
        self.refresh()

    # ----- per-mod actions -------------------------------------------

    def bind_action(self, action: str, handler: Callable[[str], None] | None) -> None:
        """
        Function: InstalledController.bind_action
        Description: Registers the function that performs a dialog action (edit, configure,
            pak_contents, update) for a mod folder.

        Args:
            action (str): One of ACTIONS.
            handler (Callable[[str], None] | None): Receives the mod folder; None removes it.

        Returns:
            None

        Raises:
            ValueError: If the action is unknown.
        """
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        if handler is None:
            self._handlers.pop(action, None)
        else:
            self._handlers[action] = handler

    def _dispatch(self, action: str, folder: str) -> None:
        """
        Function: InstalledController._dispatch
        Description: Runs a dialog action through its handler, or reports it by signal and
            status text if no handler is bound yet.

        Args:
            action (str): One of ACTIONS.
            folder (str): Mod folder name.

        Returns:
            None
        """
        if self._model.row_of(folder) < 0:
            return
        handler = self._handlers.get(action)
        if handler is None:
            self.actionRequested.emit(action, folder)
            self._status(_tr("This action is not available yet."))
            return
        try:
            handler(folder)
        except Exception:
            _LOG.exception("Action %s failed", action)
            self._error(_tr("Action failed"), _tr("The action could not be completed."))

    @Slot(str)
    def editMod(self, folder: str) -> None:  # noqa: N802
        """
        Function: InstalledController.editMod
        Description: Requests the Edit mod info dialog.

        Args:
            folder (str): Mod folder name.

        Returns:
            None
        """
        self._dispatch("edit", folder)

    @Slot(str)
    def configureMod(self, folder: str) -> None:  # noqa: N802
        """
        Function: InstalledController.configureMod
        Description: Requests the configuration dialog (only for mods that offer options).

        Args:
            folder (str): Mod folder name.

        Returns:
            None
        """
        row = self._model.row_of(folder)
        if row >= 0 and self._model.rows()[row].has_config:
            self._dispatch("configure", folder)

    @Slot(str)
    def showPakContents(self, folder: str) -> None:  # noqa: N802
        """
        Function: InstalledController.showPakContents
        Description: Requests the pak contents dialog.

        Args:
            folder (str): Mod folder name.

        Returns:
            None
        """
        self._dispatch("pak_contents", folder)

    @Slot(str)
    def updateMod(self, folder: str) -> None:  # noqa: N802
        """
        Function: InstalledController.updateMod
        Description: Requests the update of a mod that has an update available.

        Args:
            folder (str): Mod folder name.

        Returns:
            None
        """
        if folder in self._updates:
            self._dispatch("update", folder)

    @Slot(str)
    def openFolder(self, folder: str) -> None:  # noqa: N802
        """
        Function: InstalledController.openFolder
        Description: Opens the mod folder in the file manager. Works for invalid mods too.

        Args:
            folder (str): Mod folder name.

        Returns:
            None
        """
        root = self._mods_root()
        if root is None or self._model.row_of(folder) < 0 or not game_cleanup.is_plain_name(folder):
            return
        path = root / folder
        if not path.is_dir():
            self._error(_tr("Folder not found"), _tr("The folder of this mod no longer exists."))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            _LOG.warning("Could not open %s", path)

    @Slot(str)
    def deleteMod(self, folder: str) -> None:  # noqa: N802
        """
        Function: InstalledController.deleteMod
        Description: Asks for confirmation and then deletes the mod from the mods folder and
            from the game folder. Invalid mods can be deleted too (NFA-22).

        Args:
            folder (str): Mod folder name.

        Returns:
            None
        """
        row = self._model.row_of(folder)
        info = self._model.info_at(row)
        if info is None or self._dialogs is None:
            return
        delete_label = _tr("Delete")
        self._dialogs.ask(
            _tr("Confirm delete"),
            _tr("Are you sure you want to delete '%1'?").replace("%1", info.name),
            [delete_label, _tr("Cancel")],
            lambda answer: self._delete_confirmed(folder, info.mod_type, answer == delete_label),
        )

    def _delete_confirmed(self, folder: str, mod_type: str, confirmed: bool) -> None:
        """
        Function: InstalledController._delete_confirmed
        Description: Performs the deletion after the user confirmed it. If the cleanup in the game
            folder is refused, asks again (Delete anyway / Cancel) before the mod is deleted.

        Args:
            folder (str): Mod folder name.
            mod_type (str): Mod type (decides which game folder is cleaned).
            confirmed (bool): True if the user pressed Delete.

        Returns:
            None
        """
        root = self._mods_root()
        if not confirmed or root is None:
            return
        game_root = self._config.get("game_root")
        if isinstance(game_root, str) and game_root:
            cleaned = game_cleanup.remove_mod_result(Path(game_root), folder, mod_type)
            if cleaned.failed:
                leftover = ", ".join(cleaned.failed)
                _LOG.error("Cleaning %s in the game folder failed: %s", folder, leftover)
                if self._dialogs is not None:
                    anyway = _tr("Delete anyway")
                    self._dialogs.ask(
                        _tr("Game folder not cleaned"),
                        _tr(
                            "The files of '%1' in the game folder could not be removed. "
                            "Delete the mod anyway?"
                        ).replace("%1", folder),
                        [anyway, _tr("Cancel")],
                        lambda answer: self._delete_mod_folder(root, folder, answer == anyway),
                    )
                    return
        self._delete_mod_folder(root, folder, True)

    def _delete_mod_folder(self, root: Path, folder: str, go: bool) -> None:
        """
        Function: InstalledController._delete_mod_folder
        Description: Deletes the mod from the mods folder and from the profile.

        Args:
            root (Path): The mods folder.
            folder (str): Mod folder name.
            go (bool): False cancels (the user declined after a refused game cleanup).

        Returns:
            None
        """
        if not go:
            return
        try:
            installed.delete_mod_folder(root, folder)
        except BoostPitError as exc:
            _LOG.error("Deleting %s failed: %s", folder, exc)
            self._error(
                _tr("Delete failed"),
                exc.user_hint or _tr("The mod could not be deleted."),
                str(exc),
            )
            return
        except OSError as exc:
            _LOG.error("Deleting %s failed: %s", folder, exc)
            self._error(_tr("Delete failed"), _tr("The mod could not be deleted."), str(exc))
            return
        profile = self._profile()
        profile["enabled_mods"].pop(folder, None)
        profile["mod_priority"] = [n for n in profile["mod_priority"] if n != folder]
        self._pending.pop(folder, None)
        if self._order_pending is not None:
            self._order_pending = [n for n in self._order_pending if n != folder]
        self._updates.pop(folder, None)
        self._safe_save()
        self.refresh()

    # ----- updates ----------------------------------------------------

    @Slot()
    def checkUpdates(self) -> None:  # noqa: N802
        """
        Function: InstalledController.checkUpdates
        Description: Checks all mods with a GameBanana origin for updates in the worker pool
            and marks the ones that have an update. A second call while a check runs only
            reports that one is already running.

        Args:
            None

        Returns:
            None
        """
        if self._api is None:
            self._status(_tr("Update check is not available."))
            return
        infos = [r.info for r in self._model.rows()]
        if self._update_running:
            self._status(_tr("Update check already running."))
            return
        errors: list[Exception] = []
        self._status(_tr("Checking for updates..."))
        self._update_running = True
        if self._app is not None:
            self._app.begin_activity(_UPDATE_ACTIVITY)
        try:
            run_in_background(
                lambda: (
                    check_updates(infos, self._api, on_error=lambda _n, e: errors.append(e)),
                    list(errors),
                ),
                on_result=self._updates_checked,
                on_error=lambda exc: self._updates_failed(exc),
                pool=self._pool,
            )
        except Exception:
            self._end_update_activity()
            raise

    def _updates_checked(self, result: tuple[dict[str, UpdateInfo], list[Exception]]) -> None:
        """
        Function: InstalledController._updates_checked
        Description: Takes the update check result over and refreshes the badges.

        Args:
            result (tuple[dict[str, UpdateInfo], list[Exception]]): Updates by mod folder and
                the errors that occurred.

        Returns:
            None
        """
        self._end_update_activity()
        updates, errors = result
        if errors and not updates:
            offline = all(isinstance(e, NetworkError) for e in errors)
            self._status(
                _tr("Could not check for updates (offline?).")
                if offline
                else _tr("Update check failed.")
            )
            return
        self._updates = dict(updates)
        self._refresh_badges()
        count = len(updates)
        self._status(
            _tr("%1 update(s) available").replace("%1", str(count))
            if count
            else _tr("No updates available")
        )

    def _updates_failed(self, exc: BaseException) -> None:
        """
        Function: InstalledController._updates_failed
        Description: Handles an unexpected failure of the update check.

        Args:
            exc (BaseException): The error.

        Returns:
            None
        """
        _LOG.error("Update check failed: %r", exc)
        self._end_update_activity()
        self._status(_tr("Update check failed."))

    def _end_update_activity(self) -> None:
        """
        Function: InstalledController._end_update_activity
        Description: Tells the shell bridge that the update check is over (idle policy).

        Args:
            None

        Returns:
            None
        """
        self._update_running = False
        if self._app is not None:
            self._app.end_activity(_UPDATE_ACTIVITY)


def legacy_deployer(cfg: dict[str, Any], order: list[str], enabled: dict[str, bool]) -> None:
    """
    Function: legacy_deployer
    Description: Deploys the enabled mods into the game folder with the v1.1.5 code path
        (cleans UE4SS copies, then enables the mods by priority). Deletions inside the game
        folder are guarded by core.game_cleanup.

    Args:
        cfg (dict[str, Any]): The configuration (game_root, mods_folder, profiles).
        order (list[str]): Mod folders in priority order.
        enabled (dict[str, bool]): Enabled state per mod folder.

    Returns:
        None

    Raises:
        InstallError: If the game folder is invalid, the batch was stopped or mods failed.
    """
    from boostpit.legacy import util

    if not str(cfg.get("mods_folder") or "") or not Path(str(cfg["mods_folder"])).is_dir():
        return
    if game_cleanup.checked_game_root(Path(str(cfg.get("game_root") or ""))) is None:
        raise InstallError(
            "Refusing to deploy: game_root is not a valid absolute game folder",
            user_hint="The game folder is not set or not valid. Choose it in the settings.",
        )
    profile = installed.active_profile(cfg)
    util.clean_ue4ss_folders(cfg)  # type: ignore[no-untyped-call]
    result = util.enable_mods_from_priority(order, enabled, cfg, None, profile)  # type: ignore[no-untyped-call]
    if not result:
        return
    if result.get("error"):
        raise InstallError(
            f"Deployment stopped: {result['error']}",
            user_hint="The mods were not applied. See the log for details.",
        )
    failed = result.get("failed") or []
    if failed:
        names = ", ".join(str(f.get("name")) for f in failed[:5])
        details = "; ".join(f"{f.get('name')}: {f.get('error')}" for f in failed)
        raise InstallError(
            f"Deployment failed for: {details}",
            user_hint=f"These mods could not be applied: {names}. See the log for details.",
        )


__all__ = [
    "ModRow",
    "InstalledController",
    "InstalledModsModel",
    "InstalledProxy",
    "legacy_deployer",
    "scan_rows",
]
