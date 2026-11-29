"""GameBanana implementation of the BrowseSource protocol."""

from __future__ import annotations

from typing import Literal

from crosspatch.core.browse import (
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
)
from crosspatch.gamebanana.api import GameBananaApi
from crosspatch.gamebanana.models import (
    BROWSABLE_TYPES,
    GBCategory,
    GBItemSummary,
    ItemType,
    ListQuery,
    SortOrder,
)

THUMBNAIL_SIZE: Literal[530] = 530
_SORTS: dict[str, SortOrder] = {
    SORT_NEWEST: SortOrder.NEWEST,
    SORT_UPDATED: SortOrder.UPDATED,
    SORT_LIKED: SortOrder.MOST_LIKED,
    SORT_DOWNLOADED: SortOrder.MOST_DOWNLOADED,
    SORT_VIEWED: SortOrder.MOST_VIEWED,
    SORT_FEATURED: SortOrder.FEATURED,
}


def _to_item(item: GBItemSummary) -> BrowseItem:
    """
    Function: _to_item
    Description: Converts a GameBanana summary to a source-independent item.

    Args:
        item (GBItemSummary): GameBanana summary.

    Returns:
        BrowseItem: The generic item.
    """
    cat = item.sub_category or item.root_category
    return BrowseItem(
        source="gamebanana",
        item_type=item.item_type,
        item_id=item.item_id,
        name=item.name,
        submitter=item.submitter,
        version=item.version,
        like_count=item.like_count,
        view_count=item.view_count,
        has_files=item.has_files,
        sensitive=item.is_sensitive,
        obsolete=item.is_obsolete,
        thumbnail_url=item.thumbnail.url(THUMBNAIL_SIZE) if item.thumbnail else "",
        category_name=cat.name if cat else "",
        profile_url=item.profile_url,
    )


def _to_category(cat: GBCategory) -> BrowseCategory:
    """
    Function: _to_category
    Description: Converts a GameBanana category tree node.

    Args:
        cat (GBCategory): GameBanana category.

    Returns:
        BrowseCategory: The generic category.
    """
    return BrowseCategory(
        cat.id, cat.name, cat.item_count, tuple(_to_category(c) for c in cat.children)
    )


class GameBananaSource:
    """
    Class: GameBananaSource
    Description: Adapts GameBananaApi to the BrowseSource protocol.

    Attributes:
        id (str): Always "gamebanana".
        label (str): Display name.
    """

    id = "gamebanana"
    label = "GameBanana"

    def __init__(self, api: GameBananaApi) -> None:
        """
        Function: GameBananaSource.__init__
        Description: Stores the API facade.

        Args:
            api (GameBananaApi): API facade to wrap.
        """
        self._api = api

    def sections(self) -> tuple[str, ...]:
        """
        Function: GameBananaSource.sections
        Description: Returns Mod, Sound and Wip.

        Args:
            None

        Returns:
            tuple[str, ...]: Section keys.
        """
        return tuple(t.value for t in BROWSABLE_TYPES)

    def sort_keys(self, section: str) -> tuple[str, ...]:
        """
        Function: GameBananaSource.sort_keys
        Description: Returns the sort keys; Featured only for mods (FA-27).

        Args:
            section (str): Section key.

        Returns:
            tuple[str, ...]: Sort keys.
        """
        keys = (SORT_NEWEST, SORT_UPDATED, SORT_LIKED, SORT_DOWNLOADED, SORT_VIEWED)
        return (*keys, SORT_FEATURED) if section == ItemType.MOD.value else keys

    def categories(self, section: str) -> tuple[BrowseCategory, ...]:
        """
        Function: GameBananaSource.categories
        Description: Loads the category tree of a section from the API.

        Args:
            section (str): Section key.

        Returns:
            tuple[BrowseCategory, ...]: Root categories with children.
        """
        return tuple(_to_category(c) for c in self._api.category_tree(ItemType(section)))

    def list_items(self, query: BrowseQuery, *, include_sensitive: bool) -> BrowsePage:
        """
        Function: GameBananaSource.list_items
        Description: Loads one page through GameBananaApi.list_items.

        Args:
            query (BrowseQuery): Generic query.
            include_sensitive (bool): Keep sensitive items if True.

        Returns:
            BrowsePage: The converted page.

        Raises:
            ValueError: If the section or sort key is unknown.
        """
        sort = _SORTS.get(query.sort)
        if sort is None:
            raise ValueError(f"unknown sort key: {query.sort!r}")
        page = self._api.list_items(
            ListQuery(
                ItemType(query.section),
                query.page,
                query.per_page,
                sort,
                query.category_id,
                query.search,
            ),
            include_sensitive=include_sensitive,
        )
        return BrowsePage(
            items=tuple(_to_item(i) for i in page.items),
            page=page.page,
            page_count=page.page_count,
            total=page.total,
            hidden_sensitive=page.hidden_sensitive,
        )
