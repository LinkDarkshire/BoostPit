"""Source-independent browse types and the BrowseSource protocol.

The browser state layer (ui/bridge/browser.py) only knows these types, so a
second mod source can be added without touching it. GameBanana is the first
implementation (boostpit/gamebanana/source.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

SORT_NEWEST = "newest"
SORT_UPDATED = "updated"
SORT_LIKED = "liked"
SORT_DOWNLOADED = "downloaded"
SORT_VIEWED = "viewed"
SORT_FEATURED = "featured"


@dataclass(frozen=True)
class BrowseItem:
    """
    Class: BrowseItem
    Description: One card in the browser, independent of the source.

    Attributes:
        source (str): Id of the source the item comes from.
        item_type (str): Source-defined section key of the item.
        item_id (int): Id within the source.
        name (str): Display name.
        submitter (str): Author name.
        version (str | None): Version string.
        like_count (int): Likes.
        view_count (int): Views.
        has_files (bool): True if installable files exist.
        sensitive (bool): True if flagged as sensitive content.
        obsolete (bool): True if marked obsolete.
        thumbnail_url (str): Preview image URL, empty if none.
        category_name (str): Category display name, empty if none.
        profile_url (str): Web page of the item.
        content_ratings (tuple[str, ...]): Plain-text content-rating labels (FA-33), may be
            empty even if the item is sensitive.
    """

    source: str
    item_type: str
    item_id: int
    name: str
    submitter: str
    version: str | None
    like_count: int
    view_count: int
    has_files: bool
    sensitive: bool
    obsolete: bool
    thumbnail_url: str
    category_name: str
    profile_url: str
    content_ratings: tuple[str, ...] = ()


@dataclass(frozen=True)
class BrowseCategory:
    """
    Class: BrowseCategory
    Description: Category tree node.

    Attributes:
        id (int): Category id within the source.
        name (str): Display name.
        item_count (int): Number of items.
        children (tuple[BrowseCategory, ...]): Sub categories.
    """

    id: int
    name: str
    item_count: int
    children: tuple[BrowseCategory, ...] = ()


@dataclass(frozen=True)
class BrowseQuery:
    """
    Class: BrowseQuery
    Description: Source-independent list request.

    Attributes:
        section (str): Section key offered by the source.
        page (int): 1-based page.
        per_page (int): Page size wish.
        sort (str): One of the SORT_* keys.
        category_id (int | None): Category filter.
        search (str | None): Name search text.
    """

    section: str
    page: int = 1
    per_page: int = 20
    sort: str = SORT_NEWEST
    category_id: int | None = None
    search: str | None = None


@dataclass(frozen=True)
class BrowsePage:
    """
    Class: BrowsePage
    Description: One page of results.

    Attributes:
        items (tuple[BrowseItem, ...]): Items after filtering.
        page (int): 1-based page.
        page_count (int): Number of pages (0 if empty).
        total (int): Total records reported by the source.
        hidden_sensitive (int): Sensitive items removed from this page.
    """

    items: tuple[BrowseItem, ...]
    page: int
    page_count: int
    total: int
    hidden_sensitive: int = 0


class BrowseSource(Protocol):
    """
    Class: BrowseSource
    Description: Narrow interface a mod source implements for the browser.
        Methods block and are called from worker threads only.

    Attributes:
        id (str): Stable source id, e.g. "gamebanana".
        label (str): Display name of the source.
    """

    id: str
    label: str

    def sections(self) -> tuple[str, ...]:
        """
        Function: BrowseSource.sections
        Description: Returns the section keys (e.g. Mod, Sound, Wip).

        Args:
            None

        Returns:
            tuple[str, ...]: Section keys.
        """
        ...

    def sort_keys(self, section: str) -> tuple[str, ...]:
        """
        Function: BrowseSource.sort_keys
        Description: Returns the SORT_* keys available in a section.

        Args:
            section (str): Section key.

        Returns:
            tuple[str, ...]: Sort keys.
        """
        ...

    def categories(self, section: str) -> tuple[BrowseCategory, ...]:
        """
        Function: BrowseSource.categories
        Description: Loads the category tree of a section.

        Args:
            section (str): Section key.

        Returns:
            tuple[BrowseCategory, ...]: Root categories with children.
        """
        ...

    def list_items(self, query: BrowseQuery, *, include_sensitive: bool) -> BrowsePage:
        """
        Function: BrowseSource.list_items
        Description: Loads one page of items.

        Args:
            query (BrowseQuery): Section, paging, sort, category and search.
            include_sensitive (bool): Keep sensitive items if True.

        Returns:
            BrowsePage: The page.
        """
        ...
