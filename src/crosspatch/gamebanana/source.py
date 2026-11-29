"""GameBanana implementation of the BrowseSource protocol."""

from __future__ import annotations

import re
from typing import Final, Literal
from urllib.parse import urlsplit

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
from crosspatch.core.previews import is_allowed_image_url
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


PROFILE_HOSTS: Final = frozenset({"gamebanana.com", "www.gamebanana.com"})
MAX_PROFILE_URL_LENGTH: Final = 2048
_PCT_CONTROL: Final = re.compile(r"%(?:[01][0-9a-fA-F]|7[fF])")


def is_allowed_profile_url(url: str) -> bool:
    """
    Function: is_allowed_profile_url
    Description: Tells whether a URL may be opened as an item profile link: https
        on gamebanana.com or www.gamebanana.com (both exact matches, no
        normalisation), no credentials, port 443 only, ASCII only, no backslash,
        whitespace or control characters (also percent-encoded, %00-%1F and %7F),
        at most 2048 characters.

    Args:
        url (str): URL to check.

    Returns:
        bool: True if the URL is allowed. Never raises.
    """
    try:
        if (
            not isinstance(url, str)
            or not url
            or len(url) > MAX_PROFILE_URL_LENGTH
            or not url.isascii()
            or _PCT_CONTROL.search(url) is not None
            or "\\" in url
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url)
        ):
            return False
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname in PROFILE_HOSTS
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
        and bool(parts.path)
    )


def _safe_thumbnail(item: GBItemSummary) -> str:
    """
    Function: _safe_thumbnail
    Description: Returns the thumbnail URL of an item if it passes the image URL
        allow-list, otherwise an empty string.

    Args:
        item (GBItemSummary): GameBanana summary.

    Returns:
        str: Allowed https image URL or "".
    """
    url = item.thumbnail.url(THUMBNAIL_SIZE) if item.thumbnail else ""
    return url if is_allowed_image_url(url) else ""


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
        thumbnail_url=_safe_thumbnail(item),
        category_name=cat.name if cat else "",
        profile_url=item.profile_url if is_allowed_profile_url(item.profile_url) else "",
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
