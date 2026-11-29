"""GameBanana apiv11 endpoints for browsing, categories, details and subscriptions.

All endpoint paths live in this module (docs/ARCHITEKTUR.md section 5.9.4, R-02).
Responses are parsed defensively; only whitelisted item types of the configured
game are ever returned.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from crosspatch.constants import GB_GAME_ID
from crosspatch.errors import ApiError
from crosspatch.gamebanana.client import GameBananaClient
from crosspatch.gamebanana.models import (
    BROWSABLE_TYPES,
    GBCategory,
    GBItemDetail,
    GBItemSummary,
    ItemType,
    ListQuery,
    Page,
    RemoteVersion,
    SortOrder,
    parse_category,
    parse_detail,
    parse_remote_version,
    parse_summary,
)

_LOG = logging.getLogger(__name__)

MAX_PER_PAGE = 50
MIN_SEARCH_LENGTH = 2
FEATURED_PER_PAGE = 15
TTL_LIST = 2 * 60
TTL_PROFILE = 10 * 60
TTL_CATEGORIES = 24 * 60 * 60
_ALLOWED_MODELS = frozenset(t.value for t in BROWSABLE_TYPES)


def _version_properties(type_name: str) -> str:
    """
    Function: _version_properties
    Description: Builds the _csvProperties value for the version request. Only
        Mod items know _sVersion; Sound and WiP answer 400 UNKNOWN_PROPERTY
        if it is requested (verified 2026-11-29).

    Args:
        type_name (str): Validated item type.

    Returns:
        str: Comma separated property names.
    """
    props = ["_sName", "_tsDateUpdated", "_tsDateModified", "_aFiles"]
    if type_name == ItemType.MOD.value:
        props.insert(1, "_sVersion")
    return ",".join(props)


class GameBananaApi:
    """
    Class: GameBananaApi
    Description: Typed access to the verified apiv11 endpoints for mods, sounds
        and WiPs of one game.

    Attributes:
        game_id (int): GameBanana game id all results are restricted to.
    """

    def __init__(self, client: GameBananaClient, game_id: int = GB_GAME_ID) -> None:
        """
        Function: GameBananaApi.__init__
        Description: Creates the API facade.

        Args:
            client (GameBananaClient): HTTP client to use.
            game_id (int): Game id to filter by. Defaults to GB_GAME_ID.

        Returns:
            None
        """
        self._client = client
        self.game_id = game_id

    def list_items(
        self, query: ListQuery, *, include_sensitive: bool = False
    ) -> Page[GBItemSummary]:
        """
        Function: GameBananaApi.list_items
        Description: Loads one page of items (list, search, category, sort or
            featured) and removes foreign records. WiPs without files are kept.

        Args:
            query (ListQuery): Page, size, sort, category and search.
            include_sensitive (bool): If False, sensitive records are removed
                and counted in Page.hidden_sensitive. Defaults to False.

        Returns:
            Page[GBItemSummary]: The filtered page.

        Raises:
            ValueError: If page or per_page is out of range.
            NetworkError: If GameBanana cannot be reached.
            ApiError: On HTTP errors or unparsable responses.
        """
        if query.page < 1:
            raise ValueError("page must be >= 1")
        if not 1 <= query.per_page <= MAX_PER_PAGE:
            raise ValueError(f"per_page must be between 1 and {MAX_PER_PAGE}")
        params: dict[str, str | int]
        if query.sort is SortOrder.FEATURED:
            path = "Util/List/Featured"
            params = {"_idGameRow": self.game_id, "_nPage": query.page}
            per_page = FEATURED_PER_PAGE
        else:
            path = f"{ItemType(query.item_type).value}/Index"
            per_page = query.per_page
            params = {
                "_nPage": query.page,
                "_nPerpage": per_page,
                "_aFilters[Generic_Game]": self.game_id,
                "_sSort": SortOrder(query.sort).value,
            }
            if query.category_id is not None:
                params["_aFilters[Generic_Category]"] = query.category_id
            search = (query.search or "").strip()
            if len(search) >= MIN_SEARCH_LENGTH:
                params["_aFilters[Generic_Name]"] = f"contains,{search}"
        data = self._client.get_json(path, params, cache_ttl=TTL_LIST)
        return self._to_page(data, query.page, per_page, include_sensitive, unwrap=False)

    def category_tree(self, item_type: ItemType) -> tuple[GBCategory, ...]:
        """
        Function: GameBananaApi.category_tree
        Description: Loads the root categories and, for roots that have
            children, their sub categories (two levels). Stale cache entries
            are accepted when offline.

        Args:
            item_type (ItemType): Submission type.

        Returns:
            tuple[GBCategory, ...]: Root categories with children filled in.

        Raises:
            NetworkError: If GameBanana cannot be reached and no cache exists.
            ApiError: On HTTP errors or unparsable responses.
        """
        type_name = ItemType(item_type).value
        path = f"{type_name}/Categories"
        base: dict[str, str | int] = {"_sSort": "a_to_z", "_bShowEmpty": "true"}
        roots = self._categories(path, {"_idGameRow": self.game_id, **base}, item_type)
        result: list[GBCategory] = []
        for root in roots:
            if root.child_count > 0:
                kids = self._categories(path, {"_idCategoryRow": root.id, **base}, item_type)
                root = GBCategory(
                    id=root.id,
                    name=root.name,
                    item_type=root.item_type,
                    item_count=root.item_count,
                    child_count=root.child_count,
                    icon_url=root.icon_url,
                    children=kids,
                )
            result.append(root)
        return tuple(result)

    def get_item(self, item_type: str, item_id: int) -> GBItemDetail:
        """
        Function: GameBananaApi.get_item
        Description: Loads the ProfilePage of an item.

        Args:
            item_type (str): "Mod", "Sound" or "Wip".
            item_id (int): Item id.

        Returns:
            GBItemDetail: The parsed detail.

        Raises:
            ValueError: If the type is not browsable or the id is not positive.
            NetworkError: If GameBanana cannot be reached.
            ApiError: On HTTP errors or unparsable responses.
        """
        type_name = _check_type(item_type)
        _check_id(item_id)
        data = self._client.get_json(f"{type_name}/{item_id}/ProfilePage", cache_ttl=TTL_PROFILE)
        if not isinstance(data, Mapping):
            raise ApiError("ProfilePage response is not an object")
        return parse_detail(data, type_name)

    def get_update_info(self, item_type: str, item_id: int) -> RemoteVersion:
        """
        Function: GameBananaApi.get_update_info
        Description: Loads version, update time and current file list of an item
            for update checks (ADR-032) with one request. Never cached.

        Args:
            item_type (str): "Mod", "Sound" or "Wip".
            item_id (int): Item id.

        Returns:
            RemoteVersion: Version data; invalid file entries are skipped.

        Raises:
            ValueError: If the type is not browsable or the id is not positive.
            NetworkError: If GameBanana cannot be reached.
            ApiError: On HTTP errors or unparsable responses.
        """
        type_name = _check_type(item_type)
        _check_id(item_id)
        data = self._client.get_json(
            f"{type_name}/{item_id}",
            {"_csvProperties": _version_properties(type_name)},
        )
        if not isinstance(data, Mapping):
            raise ApiError("Version response is not an object")
        return parse_remote_version(data)

    def get_version_info(self, item_type: str, item_id: int) -> tuple[str | None, int | None]:
        """
        Function: GameBananaApi.get_version_info
        Description: Loads the current version and update time of an item for
            update checks. Never cached.

        Args:
            item_type (str): "Mod", "Sound" or "Wip".
            item_id (int): Item id.

        Returns:
            tuple[str | None, int | None]: (_sVersion, _tsDateUpdated); None for
                missing values.

        Raises:
            ValueError: If the type is not browsable or the id is not positive.
            NetworkError: If GameBanana cannot be reached.
            ApiError: On HTTP errors or unparsable responses.
        """
        type_name = _check_type(item_type)
        _check_id(item_id)
        data = self._client.get_json(
            f"{type_name}/{item_id}",
            {"_csvProperties": "_sName,_sVersion,_tsDateUpdated,_tsDateModified,_aFiles"},
        )
        if not isinstance(data, Mapping):
            raise ApiError("Version response is not an object")
        version = data.get("_sVersion")
        updated = data.get("_tsDateUpdated")
        return (
            version if isinstance(version, str) and version else None,
            updated if isinstance(updated, int) and not isinstance(updated, bool) else None,
        )

    def find_member(self, name: str) -> tuple[int, str] | None:
        """
        Function: GameBananaApi.find_member
        Description: Searches a member by name and returns the exact
            (case-insensitive) match.

        Args:
            name (str): Member name.

        Returns:
            tuple[int, str] | None: (member id, canonical name), or None.

        Raises:
            NetworkError: If GameBanana cannot be reached.
            ApiError: On HTTP errors or unparsable responses.
        """
        wanted = name.strip()
        if not wanted:
            return None
        data = self._client.get_json(
            "Util/Search/Results",
            {"_sModelName": "Member", "_sSearchString": wanted, "_nPage": 1},
        )
        for record in _records(data):
            raw_id = record.get("_idRow")
            member = record.get("_sName")
            if (
                isinstance(member, str)
                and isinstance(raw_id, int)
                and not isinstance(raw_id, bool)
                and member.casefold() == wanted.casefold()
            ):
                return raw_id, member
        return None

    def member_subscriptions(
        self, member_id: int, page: int = 1, *, include_sensitive: bool = False
    ) -> Page[GBItemSummary]:
        """
        Function: GameBananaApi.member_subscriptions
        Description: Loads one page of a member's subscriptions, restricted to
            whitelisted types of the configured game.

        Args:
            member_id (int): Member id.
            page (int): 1-based page number. Defaults to 1.
            include_sensitive (bool): Keep sensitive records. Defaults to False.

        Returns:
            Page[GBItemSummary]: The filtered page.

        Raises:
            ValueError: If member_id or page is not positive.
            NetworkError: If GameBanana cannot be reached.
            ApiError: On HTTP errors or unparsable responses.
        """
        _check_id(member_id)
        if page < 1:
            raise ValueError("page must be >= 1")
        data = self._client.get_json(
            f"Member/{member_id}/Subscriptions", {"_nPage": page}, cache_ttl=TTL_LIST
        )
        return self._to_page(data, page, FEATURED_PER_PAGE, include_sensitive, unwrap=True)

    def _categories(
        self, path: str, params: Mapping[str, str | int], item_type: ItemType
    ) -> tuple[GBCategory, ...]:
        """
        Function: GameBananaApi._categories
        Description: Fetches and parses one category list (cached 24 h, stale allowed).

        Args:
            path (str): Categories endpoint path.
            params (Mapping[str, str | int]): Query parameters.
            item_type (ItemType): Submission type.

        Returns:
            tuple[GBCategory, ...]: Parsed categories without children.

        Raises:
            NetworkError: If GameBanana cannot be reached and no cache exists.
            ApiError: On HTTP errors or unparsable responses.
        """
        data = self._client.get_json(path, params, cache_ttl=TTL_CATEGORIES, allow_stale=True)
        if not isinstance(data, list):
            raise ApiError("Categories response is not a list")
        return tuple(
            parse_category(entry, ItemType(item_type)) for entry in data if isinstance(entry, dict)
        )

    def _to_page(
        self,
        data: Any,
        page: int,
        per_page: int,
        include_sensitive: bool,
        *,
        unwrap: bool,
    ) -> Page[GBItemSummary]:
        """
        Function: GameBananaApi._to_page
        Description: Converts a list response into a filtered Page. Records of
            other models (Request, Question, Thread, Tutorial, ...) or other
            games are dropped; sensitive ones are counted when hidden.

        Args:
            data (Any): Parsed JSON response.
            page (int): Requested page number.
            per_page (int): Requested page size.
            include_sensitive (bool): Keep sensitive records.
            unwrap (bool): If True, items live in each record's _aSubscription.

        Returns:
            Page[GBItemSummary]: The filtered page.

        Raises:
            ApiError: If the response shape is wrong or a whitelisted record has no id.
        """
        records = _records(data)
        meta_raw = data.get("_aMetadata") if isinstance(data, dict) else None
        meta: Mapping[str, Any] = meta_raw if isinstance(meta_raw, dict) else {}
        items: list[GBItemSummary] = []
        hidden = 0
        for record in records:
            raw = record.get("_aSubscription") if unwrap else record
            if not isinstance(raw, dict) or raw.get("_sModelName") not in _ALLOWED_MODELS:
                continue
            item = parse_summary(raw)
            if item.game_id != self.game_id:
                continue
            if item.is_sensitive and not include_sensitive:
                hidden += 1
                continue
            items.append(item)
        total = meta.get("_nRecordCount")
        size = meta.get("_nPerpage")
        return Page(
            items=tuple(items),
            page=page,
            per_page=size if isinstance(size, int) and size > 0 else per_page,
            total=total if isinstance(total, int) and total >= 0 else len(records),
            is_complete=meta.get("_bIsComplete") is True,
            hidden_sensitive=hidden,
        )


def _records(data: Any) -> list[dict[str, Any]]:
    """
    Function: _records
    Description: Extracts the _aRecords list of a list response.

    Args:
        data (Any): Parsed JSON response.

    Returns:
        list[dict[str, Any]]: The record mappings (non-objects are skipped).

    Raises:
        ApiError: If the response is not an object with a _aRecords list.
    """
    if not isinstance(data, dict) or not isinstance(data.get("_aRecords"), list):
        raise ApiError("List response without _aRecords")
    return [r for r in data["_aRecords"] if isinstance(r, dict)]


def _check_type(item_type: str) -> str:
    """
    Function: _check_type
    Description: Validates an item type against the browsable whitelist.

    Args:
        item_type (str): Type name to check.

    Returns:
        str: The validated type name.

    Raises:
        ValueError: If the type is not Mod, Sound or Wip.
    """
    if item_type not in _ALLOWED_MODELS:
        raise ValueError(f"unsupported item type: {item_type!r}")
    return str(item_type)


def _check_id(value: int) -> None:
    """
    Function: _check_id
    Description: Validates a positive integer id.

    Args:
        value (int): Id to check.

    Returns:
        None

    Raises:
        ValueError: If the id is not a positive integer.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("id must be a positive integer")
