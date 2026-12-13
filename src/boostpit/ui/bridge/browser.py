"""BrowserController and BrowserModel: UI-independent logic of the Browse page.

The QML page (BrowsePage.qml) binds to the properties, slots and the list model
of this module. All network access runs in the worker pool (NFA-09); results of
superseded requests are discarded using request generations (FA-25, AK 8).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from functools import partial
from typing import Any

from PySide6.QtCore import (
    Property,
    QAbstractListModel,
    QCoreApplication,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
    SignalInstance,
    Slot,
)
from PySide6.QtGui import QDesktopServices

from boostpit.core.browse import (
    SORT_DOWNLOADED,
    SORT_FEATURED,
    SORT_LIKED,
    SORT_NEWEST,
    SORT_UPDATED,
    SORT_VIEWED,
    BrowseCategory,
    BrowseItem,
    BrowsePage,
    BrowseQuery,
    BrowseSource,
)
from boostpit.core.previews import is_allowed_image_url
from boostpit.errors import NetworkError
from boostpit.gamebanana.source import is_allowed_profile_url
from boostpit.ui.workers import Worker, run_in_background

_LOG = logging.getLogger(__name__)

SEARCH_DEBOUNCE_MS = 400
NAV_THROTTLE_MS = 250
PAGE_SIZE = 20
MIN_SEARCH_LENGTH = 2
MAX_SEARCH_LENGTH = 100
_CTX = "BrowserController"

STATE_IDLE = "idle"
STATE_LOADING = "loading"
STATE_READY = "ready"
STATE_EMPTY = "empty"
STATE_ERROR = "error"
STATE_OFFLINE = "offline"


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a user-visible string in the browser context.

    Args:
        text (str): English source text.

    Returns:
        str: Translated text (source text if no translation is loaded).
    """
    return QCoreApplication.translate(_CTX, text)


class BrowserModel(QAbstractListModel):
    """
    Class: BrowserModel
    Description: List model of the current result page for the QML cards.

    Attributes:
        ROLES (dict[int, bytes]): Role id to QML role name.
    """

    _NAMES = (
        "itemType",
        "itemId",
        "name",
        "submitter",
        "version",
        "likeCount",
        "viewCount",
        "hasFiles",
        "canInstall",
        "sensitive",
        "obsolete",
        "thumbnailUrl",
        "categoryName",
        "profileUrl",
        "contentRatings",
        "source",
    )
    ROLES: dict[int, bytes] = {  # noqa: RUF012
        int(Qt.ItemDataRole.UserRole) + 1 + i: n.encode() for i, n in enumerate(_NAMES)
    }

    def __init__(self, parent: QObject | None = None) -> None:
        """
        Function: BrowserModel.__init__
        Description: Creates an empty model.

        Args:
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._items: tuple[BrowseItem, ...] = ()

    def roleNames(self) -> dict[int, Any]:  # noqa: N802 - Qt override
        """
        Function: BrowserModel.roleNames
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
        Function: BrowserModel.rowCount
        Description: Returns the number of items on the current page.

        Args:
            parent (QModelIndex | QPersistentModelIndex): Parent index (flat list).

        Returns:
            int: Row count.
        """
        return 0 if parent.isValid() else len(self._items)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        """
        Function: BrowserModel.data
        Description: Returns the value of one role for one row.

        Args:
            index (QModelIndex | QPersistentModelIndex): Row index.
            role (int): Role id.

        Returns:
            Any: The value, or None for invalid index/role.
        """
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        item = self._items[index.row()]
        name = self.ROLES.get(int(role))
        if name is None:
            return None
        key = name.decode()
        if key == "itemType":
            return item.item_type
        if key == "itemId":
            return item.item_id
        if key == "name":
            return item.name
        if key == "submitter":
            return item.submitter
        if key == "version":
            return item.version or ""
        if key == "likeCount":
            return item.like_count
        if key == "viewCount":
            return item.view_count
        if key == "hasFiles":
            return item.has_files
        if key == "canInstall":
            # FA-24a: WiPs without files stay visible but offer no install action.
            return item.has_files
        if key == "sensitive":
            return item.sensitive
        if key == "obsolete":
            return item.obsolete
        if key == "thumbnailUrl":
            return item.thumbnail_url if is_allowed_image_url(item.thumbnail_url) else ""
        if key == "categoryName":
            return item.category_name
        if key == "contentRatings":
            return list(item.content_ratings)
        if key == "source":
            return item.source
        return item.profile_url if is_allowed_profile_url(item.profile_url) else ""

    def set_items(self, items: tuple[BrowseItem, ...]) -> None:
        """
        Function: BrowserModel.set_items
        Description: Replaces all rows.

        Args:
            items (tuple[BrowseItem, ...]): New page content.

        Returns:
            None
        """
        self.beginResetModel()
        self._items = items
        self.endResetModel()

    def items(self) -> tuple[BrowseItem, ...]:
        """
        Function: BrowserModel.items
        Description: Returns the current rows.

        Args:
            None

        Returns:
            tuple[BrowseItem, ...]: Current items.
        """
        return self._items


def _category_dict(cat: BrowseCategory) -> dict[str, Any]:
    """
    Function: _category_dict
    Description: Converts a category tree node to a QML-friendly map.

    Args:
        cat (BrowseCategory): Category node.

    Returns:
        dict[str, Any]: Map with id, name, itemCount and children.
    """
    return {
        "id": cat.id,
        "name": cat.name,
        "itemCount": cat.item_count,
        "children": [_category_dict(c) for c in cat.children],
    }


class BrowserController(QObject):
    """
    Class: BrowserController
    Description: State machine of the Browse page: section, search, category,
        sort, paging, error/retry and discarding of stale responses.

    Attributes:
        stateChanged (Signal): Emitted when the load state changes.
        pageChanged (Signal): Emitted when page, page count or total change.
        queryChanged (Signal): Emitted when section, sort, search or category change.
        categoriesChanged (Signal): Emitted when the category tree changes.
        hiddenChanged (Signal): Emitted when the hidden-sensitive count changes.
        sourceChanged (Signal): Emitted when the active source changes.
        loaded (Signal): Emitted after a page was applied to the model.
    """

    stateChanged = Signal()  # noqa: N815
    pageChanged = Signal()  # noqa: N815
    queryChanged = Signal()  # noqa: N815
    categoriesChanged = Signal()  # noqa: N815
    hiddenChanged = Signal()  # noqa: N815
    sourceChanged = Signal()  # noqa: N815
    loaded = Signal()

    def __init__(
        self,
        sources: Sequence[BrowseSource],
        show_sensitive: Callable[[], bool] = lambda: False,
        *,
        pool: QThreadPool | None = None,
        debounce_ms: int = SEARCH_DEBOUNCE_MS,
        throttle_ms: int = NAV_THROTTLE_MS,
        per_page: int = PAGE_SIZE,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: BrowserController.__init__
        Description: Creates the controller; nothing is loaded until start().

        Args:
            sources (Sequence[BrowseSource]): Available sources (at least one); the first
                one is active initially. Source calls run in worker threads.
            show_sensitive (Callable[[], bool]): Returns True if sensitive items are included
                (the negation of hide_sensitive_content).
            pool (QThreadPool | None): Worker pool; None uses the global pool.
            debounce_ms (int): Search debounce in milliseconds.
            throttle_ms (int): Minimum spacing of page and category requests in
                milliseconds; the first request runs at once, requests arriving
                during the interval are merged into one trailing request.
            per_page (int): Page size for non-featured lists.
            parent (QObject | None): Qt parent.

        Raises:
            ValueError: If sources is empty.
        """
        super().__init__(parent)
        if not sources:
            raise ValueError("at least one browse source is required")
        self._sources = {src.id: src for src in sources}
        self._source_id = sources[0].id
        self._show_sensitive = show_sensitive
        self._pool = pool
        self._per_page = per_page
        self._model = BrowserModel(self)
        self._section = self._source.sections()[0]
        self._sort = SORT_NEWEST
        self._search = ""
        self._category_id: int | None = None
        self._page = 1
        self._page_count = 0
        self._total = 0
        self._hidden = 0
        self._state = STATE_IDLE
        self._error = ""
        self._categories: list[dict[str, Any]] = []
        self._gen = 0
        self._cat_gen = 0
        self._worker: Worker | None = None
        self._cat_worker: Worker | None = None
        self._closed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(debounce_ms)
        self._timer.timeout.connect(self._apply_search)
        self._pending_search = ""
        self._nav_timer = QTimer(self)
        self._nav_timer.setSingleShot(True)
        self._nav_timer.setInterval(throttle_ms)
        self._nav_timer.timeout.connect(self._on_nav_timer)
        self._pending_page: int | None = None

    # ----- properties -------------------------------------------------

    @Property(QObject, constant=True)
    def model(self) -> QObject:
        """
        Function: BrowserController.model
        Description: The result list model.

        Args:
            None

        Returns:
            QObject: The BrowserModel.
        """
        return self._model

    @Property(str, notify=queryChanged)
    def section(self) -> str:
        """
        Function: BrowserController.section
        Description: Current section ("Mod", "Sound" or "Wip").

        Args:
            None

        Returns:
            str: Section name.
        """
        return self._section

    @Property(str, notify=queryChanged)
    def sort(self) -> str:
        """
        Function: BrowserController.sort
        Description: Current sort key (a SORT_* value, e.g. "newest").

        Args:
            None

        Returns:
            str: Sort key.
        """
        return self._sort

    @Property(str, notify=queryChanged)
    def search(self) -> str:
        """
        Function: BrowserController.search
        Description: Applied search text (after debounce).

        Args:
            None

        Returns:
            str: Search text.
        """
        return self._search

    @Property(int, notify=queryChanged)
    def categoryId(self) -> int:  # noqa: N802
        """
        Function: BrowserController.categoryId
        Description: Selected category id, -1 for none.

        Args:
            None

        Returns:
            int: Category id or -1.
        """
        return -1 if self._category_id is None else self._category_id

    @Property(bool, notify=queryChanged)
    def filtersEnabled(self) -> bool:  # noqa: N802
        """
        Function: BrowserController.filtersEnabled
        Description: False while Featured is selected (search/category disabled, FA-27).

        Args:
            None

        Returns:
            bool: Whether search and category can be used.
        """
        return self._sort != SORT_FEATURED

    @Property(str, notify=stateChanged)
    def state(self) -> str:
        """
        Function: BrowserController.state
        Description: Load state: idle, loading, ready, empty, error or offline.

        Args:
            None

        Returns:
            str: State name.
        """
        return self._state

    @Property(str, notify=stateChanged)
    def errorText(self) -> str:  # noqa: N802
        """
        Function: BrowserController.errorText
        Description: User-facing text of the last error, empty otherwise.

        Args:
            None

        Returns:
            str: Error text.
        """
        return self._error

    @Property(bool, notify=stateChanged)
    def canRetry(self) -> bool:  # noqa: N802
        """
        Function: BrowserController.canRetry
        Description: True in the error/offline state.

        Args:
            None

        Returns:
            bool: Whether the retry action is available.
        """
        return self._state in (STATE_ERROR, STATE_OFFLINE)

    @Property(int, notify=pageChanged)
    def page(self) -> int:
        """
        Function: BrowserController.page
        Description: Current 1-based page number.

        Args:
            None

        Returns:
            int: Page number.
        """
        return self._page

    @Property(int, notify=pageChanged)
    def pageCount(self) -> int:  # noqa: N802
        """
        Function: BrowserController.pageCount
        Description: Number of pages of the current result (0 if unknown/empty).

        Args:
            None

        Returns:
            int: Page count.
        """
        return self._page_count

    @Property(int, notify=pageChanged)
    def totalCount(self) -> int:  # noqa: N802
        """
        Function: BrowserController.totalCount
        Description: Server-reported record count.

        Args:
            None

        Returns:
            int: Total records.
        """
        return self._total

    @Property(str, notify=pageChanged)
    def pageLabel(self) -> str:  # noqa: N802
        """
        Function: BrowserController.pageLabel
        Description: Translated "Page x / y" label (FA-24).

        Args:
            None

        Returns:
            str: Label text.
        """
        return (
            _tr("Page %1 / %2")
            .replace("%1", str(self._page))
            .replace("%2", str(max(self._page_count, 1)))
        )

    @Property(int, notify=hiddenChanged)
    def hiddenCount(self) -> int:  # noqa: N802
        """
        Function: BrowserController.hiddenCount
        Description: Sensitive items hidden on the current page.

        Args:
            None

        Returns:
            int: Hidden count.
        """
        return self._hidden

    @Property(str, notify=hiddenChanged)
    def hiddenNote(self) -> str:  # noqa: N802
        """
        Function: BrowserController.hiddenNote
        Description: Translated "N hidden (sensitive)" hint, empty if nothing is hidden (FA-33).

        Args:
            None

        Returns:
            str: Hint text.
        """
        if self._hidden <= 0:
            return ""
        return _tr("%1 hidden (sensitive)").replace("%1", str(self._hidden))

    @Property("QVariantList", notify=categoriesChanged)  # type: ignore[arg-type]
    def categories(self) -> list[dict[str, Any]]:
        """
        Function: BrowserController.categories
        Description: Category tree of the current section (loaded from the API).

        Args:
            None

        Returns:
            list[dict[str, Any]]: Maps with id, name, itemCount, children.
        """
        return self._categories

    @Property("QVariantList", notify=sourceChanged)  # type: ignore[arg-type]
    def sections(self) -> list[dict[str, str]]:
        """
        Function: BrowserController.sections
        Description: Sections of the active source with translated labels.

        Args:
            None

        Returns:
            list[dict[str, str]]: Maps with key and label.
        """
        labels = {"Mod": _tr("Mods"), "Sound": _tr("Sounds"), "Wip": _tr("WiPs")}
        return [{"key": k, "label": labels.get(k, k)} for k in self._source.sections()]

    @Property("QVariantList", notify=queryChanged)  # type: ignore[arg-type]
    def sortOptions(self) -> list[dict[str, Any]]:  # noqa: N802
        """
        Function: BrowserController.sortOptions
        Description: Sort choices of the current section with translated labels
            (Featured only where the source offers it, FA-27).

        Args:
            None

        Returns:
            list[dict[str, Any]]: Maps with key and label.
        """
        labels = {
            SORT_NEWEST: _tr("Newest"),
            SORT_UPDATED: _tr("Recently updated"),
            SORT_LIKED: _tr("Most liked"),
            SORT_DOWNLOADED: _tr("Most downloaded"),
            SORT_VIEWED: _tr("Most viewed"),
            SORT_FEATURED: _tr("Featured"),
        }
        keys = self._source.sort_keys(self._section)
        return [{"key": k, "label": labels.get(k, k)} for k in keys]

    @Property(str, notify=sourceChanged)
    def source(self) -> str:
        """
        Function: BrowserController.source
        Description: Id of the active source.

        Args:
            None

        Returns:
            str: Source id.
        """
        return self._source_id

    @Property("QVariantList", constant=True)  # type: ignore[arg-type]
    def sources(self) -> list[dict[str, str]]:
        """
        Function: BrowserController.sources
        Description: Registered sources for a source filter (QML hides it with one source).

        Args:
            None

        Returns:
            list[dict[str, str]]: Maps with id and label.
        """
        return [{"id": s.id, "label": s.label} for s in self._sources.values()]

    # ----- slots ------------------------------------------------------

    @Slot()
    def start(self) -> None:
        """
        Function: BrowserController.start
        Description: Loads the category tree and the first page of the current section.

        Args:
            None

        Returns:
            None
        """
        self._load_categories()
        self._load_page(1)

    @Slot(str)
    def setSection(self, key: str) -> None:  # noqa: N802
        """
        Function: BrowserController.setSection
        Description: Switches the section; resets category/page, reloads index and categories.
            An unsupported sort (Featured) falls back to Newest.

        Args:
            key (str): Section key of the active source; unknown values are ignored.

        Returns:
            None
        """
        if key not in self._source.sections():
            _LOG.warning("Ignoring unknown browser section %r", key)
            return
        if key == self._section:
            return
        self._section = key
        self._category_id = None
        self._categories = []
        if self._sort not in self._source.sort_keys(key):
            self._sort = SORT_NEWEST
        self.queryChanged.emit()
        self.categoriesChanged.emit()
        self._load_categories()
        self._load_page(1)

    @Slot(str)
    def setSort(self, key: str) -> None:  # noqa: N802
        """
        Function: BrowserController.setSort
        Description: Changes the sort order and reloads page 1. Featured is accepted
            for mods only.

        Args:
            key (str): SORT_* key offered by the source for this section.

        Returns:
            None
        """
        if key == self._sort or key not in self._source.sort_keys(self._section):
            return
        self._sort = key
        if key == SORT_FEATURED:
            self._timer.stop()  # a pending search must not fire while Featured is active
        self.queryChanged.emit()
        self._load_page(1)

    @Slot(str)
    def setSearch(self, text: str) -> None:  # noqa: N802
        """
        Function: BrowserController.setSearch
        Description: Schedules a search after the debounce interval (400 ms); every call
            restarts the timer. Ignored while Featured is active.

        Args:
            text (str): Search text typed by the user.

        Returns:
            None
        """
        if self._sort == SORT_FEATURED:
            return
        self._pending_search = text.strip()[:MAX_SEARCH_LENGTH]
        self._timer.start()

    @Slot(int)
    def setCategory(self, category_id: int) -> None:  # noqa: N802
        """
        Function: BrowserController.setCategory
        Description: Filters by a category (combined with the search); -1 clears it.
            The reload is throttled (250 ms), the selection itself applies at once.

        Args:
            category_id (int): Category id or -1 for all.

        Returns:
            None
        """
        if self._sort == SORT_FEATURED:
            return
        new = category_id if category_id >= 0 else None
        if new == self._category_id:
            return
        self._category_id = new
        self.queryChanged.emit()
        self._throttled_load(1)

    @Slot(int)
    def goToPage(self, page: int) -> None:  # noqa: N802
        """
        Function: BrowserController.goToPage
        Description: Loads another page, clamped to 1..pageCount. Rapid calls are
            throttled: the first runs at once, later ones within 250 ms are merged
            into a single trailing request for the last wanted page.

        Args:
            page (int): Wanted 1-based page.

        Returns:
            None
        """
        upper = max(self._page_count, 1)
        target = min(max(page, 1), upper)
        if target == self._page:
            self._pending_page = None
            return
        self._throttled_load(target)

    @Slot()
    def nextPage(self) -> None:  # noqa: N802
        """
        Function: BrowserController.nextPage
        Description: Loads the following page if there is one.

        Args:
            None

        Returns:
            None
        """
        base = self._pending_page if self._pending_page is not None else self._page
        self.goToPage(base + 1)

    @Slot()
    def previousPage(self) -> None:  # noqa: N802
        """
        Function: BrowserController.previousPage
        Description: Loads the preceding page if there is one.

        Args:
            None

        Returns:
            None
        """
        base = self._pending_page if self._pending_page is not None else self._page
        self.goToPage(base - 1)

    @Slot()
    def retry(self) -> None:
        """
        Function: BrowserController.retry
        Description: Repeats the failed request (page and categories).

        Args:
            None

        Returns:
            None
        """
        if not self._categories:
            self._load_categories()
        self._load_page(self._page)

    @Slot()
    def refresh(self) -> None:
        """
        Function: BrowserController.refresh
        Description: Reloads page 1, e.g. after hide_sensitive_content changed.

        Args:
            None

        Returns:
            None
        """
        self._load_page(1)

    def bind_sensitive_setting(self, changed: SignalInstance) -> None:
        """
        Function: BrowserController.bind_sensitive_setting
        Description: Connects a "hide_sensitive_content changed" signal to refresh().

        Args:
            changed (SignalInstance): Signal emitted when the setting changes.

        Returns:
            None
        """
        changed.connect(self.refresh)

    def close(self) -> None:
        """
        Function: BrowserController.close
        Description: Stops the debounce and throttle timers and discards all pending results.

        Args:
            None

        Returns:
            None
        """
        self._closed = True
        self._timer.stop()
        self._nav_timer.stop()
        self._pending_page = None
        self._gen += 1
        self._cat_gen += 1

    @Slot(str)
    def setSource(self, source_id: str) -> None:  # noqa: N802
        """
        Function: BrowserController.setSource
        Description: Switches the active source (source filter); resets section, sort,
            category and page and reloads. Unknown ids are ignored.

        Args:
            source_id (str): Id of a registered source.

        Returns:
            None
        """
        if source_id not in self._sources or source_id == self._source_id:
            return
        self._source_id = source_id
        self._section = self._source.sections()[0]
        self._sort = SORT_NEWEST
        self._category_id = None
        self._categories = []
        self.sourceChanged.emit()
        self.queryChanged.emit()
        self.categoriesChanged.emit()
        self.start()

    @Slot(str)
    def openProfile(self, url: str) -> None:  # noqa: N802
        """
        Function: BrowserController.openProfile
        Description: Opens an item profile page in the system browser, but only if
            the URL passes is_allowed_profile_url; anything else is ignored.

        Args:
            url (str): Profile URL coming from QML.

        Returns:
            None
        """
        if not is_allowed_profile_url(url):
            _LOG.warning("Refusing to open disallowed profile URL")
            return
        if not QDesktopServices.openUrl(QUrl(url)):
            _LOG.warning("Could not open profile URL %r", url)

    # ----- internals --------------------------------------------------

    @property
    def _source(self) -> BrowseSource:
        """
        Function: BrowserController._source
        Description: The active source.

        Args:
            None

        Returns:
            BrowseSource: Active source object.
        """
        return self._sources[self._source_id]

    def _throttled_load(self, page: int) -> None:
        """
        Function: BrowserController._throttled_load
        Description: Loads a page immediately unless another navigation request
            started less than the throttle interval ago and is still loading; in
            that case only the last wanted page is remembered and loaded when
            the interval ends.

        Args:
            page (int): 1-based page.

        Returns:
            None
        """
        if self._closed:
            return
        if self._nav_timer.isActive() and self._state == STATE_LOADING:
            self._pending_page = page
            return
        self._load_page(page)
        self._nav_timer.start()

    def _on_nav_timer(self) -> None:
        """
        Function: BrowserController._on_nav_timer
        Description: Runs the merged trailing page request, if any, and restarts
            the throttle interval.

        Args:
            None

        Returns:
            None
        """
        page = self._pending_page
        if page is None or self._closed:
            return
        self._load_page(page)
        self._nav_timer.start()

    def _apply_search(self) -> None:
        """
        Function: BrowserController._apply_search
        Description: Applies the debounced search text and reloads page 1.

        Args:
            None

        Returns:
            None
        """
        wanted = self._pending_search
        if len(wanted) < MIN_SEARCH_LENGTH:
            wanted = ""  # too short to be sent; do not show it as applied
        if wanted == self._search:
            return
        self._search = wanted
        self.queryChanged.emit()
        self._load_page(1)

    def _build_query(self, page: int) -> BrowseQuery:
        """
        Function: BrowserController._build_query
        Description: Builds the API query; search and category are omitted for Featured.

        Args:
            page (int): 1-based page.

        Returns:
            BrowseQuery: The query.
        """
        featured = self._sort == SORT_FEATURED
        return BrowseQuery(
            section=self._section,
            page=page,
            per_page=self._per_page,
            sort=self._sort,
            category_id=None if featured else self._category_id,
            search=None if featured or not self._search else self._search,
        )

    def _set_state(self, state: str, error: str = "") -> None:
        """
        Function: BrowserController._set_state
        Description: Updates state and error text and notifies QML.

        Args:
            state (str): New state name.
            error (str): User-facing error text.

        Returns:
            None
        """
        self._state = state
        self._error = error
        self.stateChanged.emit()

    def _load_page(self, page: int) -> None:
        """
        Function: BrowserController._load_page
        Description: Starts a page request in the pool; any earlier request is
            cancelled and its result will be discarded.

        Args:
            page (int): 1-based page.

        Returns:
            None
        """
        if self._closed:
            return
        self._pending_page = None
        self._gen += 1
        gen = self._gen
        if self._worker is not None:
            self._worker.cancel()
        query = self._build_query(page)
        include = bool(self._show_sensitive())
        self._page = page
        self.pageChanged.emit()
        self._set_state(STATE_LOADING)
        self._worker = run_in_background(
            self._source.list_items,
            query,
            include_sensitive=include,
            on_result=partial(self._on_page, gen),
            on_error=partial(self._on_page_error, gen),
            pool=self._pool,
        )

    def _on_page(self, gen: int, result: BrowsePage) -> None:
        """
        Function: BrowserController._on_page
        Description: Applies a page result unless it belongs to a superseded request.

        Args:
            gen (int): Generation the request was started with.
            result (BrowsePage): The loaded page.

        Returns:
            None
        """
        if gen != self._gen or self._closed:
            _LOG.debug("Discarding stale browse result (gen %d)", gen)
            return
        self._model.set_items(result.items)
        self._page = result.page
        self._page_count = result.page_count
        self._total = result.total
        self._hidden = result.hidden_sensitive
        self.pageChanged.emit()
        self.hiddenChanged.emit()
        empty = not result.items
        self._set_state(STATE_EMPTY if empty else STATE_READY)
        self.loaded.emit()

    def _on_page_error(self, gen: int, exc: BaseException) -> None:
        """
        Function: BrowserController._on_page_error
        Description: Switches to the error/offline state (FA-41) unless the request is stale.

        Args:
            gen (int): Generation the request was started with.
            exc (BaseException): The raised exception.

        Returns:
            None
        """
        if gen != self._gen or self._closed:
            return
        _LOG.warning("Browse request failed: %s", exc)
        if isinstance(exc, NetworkError):
            self._set_state(
                STATE_OFFLINE,
                _tr("%1 cannot be reached. Check your connection and try again.").replace(
                    "%1", self._source.label
                ),
            )
        else:
            self._set_state(
                STATE_ERROR,
                _tr("%1 returned an error. Please try again later.").replace(
                    "%1", self._source.label
                ),
            )

    def _load_categories(self) -> None:
        """
        Function: BrowserController._load_categories
        Description: Loads the category tree of the current section in the pool.

        Args:
            None

        Returns:
            None
        """
        if self._closed:
            return
        self._cat_gen += 1
        gen = self._cat_gen
        if self._cat_worker is not None:
            self._cat_worker.cancel()
        self._cat_worker = run_in_background(
            self._source.categories,
            self._section,
            on_result=partial(self._on_categories, gen),
            on_error=partial(self._on_categories_error, gen),
            pool=self._pool,
        )

    def _on_categories(self, gen: int, tree: tuple[BrowseCategory, ...]) -> None:
        """
        Function: BrowserController._on_categories
        Description: Stores the category tree unless the request is stale.

        Args:
            gen (int): Generation the request was started with.
            tree (tuple[BrowseCategory, ...]): Loaded root categories.

        Returns:
            None
        """
        if gen != self._cat_gen or self._closed:
            return
        self._categories = [_category_dict(c) for c in tree]
        self.categoriesChanged.emit()

    def _on_categories_error(self, gen: int, exc: BaseException) -> None:
        """
        Function: BrowserController._on_categories_error
        Description: Logs a category failure; the list stays usable without a category filter.

        Args:
            gen (int): Generation the request was started with.
            exc (BaseException): The raised exception.

        Returns:
            None
        """
        if gen != self._cat_gen or self._closed:
            return
        _LOG.warning("Category tree failed to load: %s", exc)
        self._categories = []
        self.categoriesChanged.emit()
