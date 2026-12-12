"""Immutable GameBanana data models and defensive parsers for apiv11 responses.

See docs/ARCHITEKTUR.md section 5.9.2. Missing fields fall back to defaults and
unknown fields are ignored; only a missing item id raises ApiError.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Generic, Literal, TypeVar

from boostpit.constants import GB_ONECLICK_TOOL_ID, ONECLICK_SCHEME
from boostpit.core.text import strip_dangerous_chars
from boostpit.errors import ApiError


class ItemType(StrEnum):
    """
    Class: ItemType
    Description: GameBanana submission types that CrossPatch can browse.

    Attributes:
        MOD (str): Regular mods.
        SOUND (str): Sounds.
        WIP (str): Works in progress.
    """

    MOD = "Mod"
    SOUND = "Sound"
    WIP = "Wip"


BROWSABLE_TYPES: tuple[ItemType, ...] = (ItemType.MOD, ItemType.SOUND, ItemType.WIP)


class SortOrder(StrEnum):
    """
    Class: SortOrder
    Description: Sort orders for item lists. FEATURED is a pseudo value that
        selects the dedicated featured endpoint.

    Attributes:
        NEWEST (str): Newest first.
        UPDATED (str): Most recently updated first.
        MOST_LIKED (str): Most liked first.
        MOST_DOWNLOADED (str): Most downloaded first.
        MOST_VIEWED (str): Most viewed first.
        FEATURED (str): Featured list (not a real _sSort value).
    """

    NEWEST = "Generic_Newest"
    UPDATED = "Generic_LatestUpdated"
    MOST_LIKED = "Generic_MostLiked"
    MOST_DOWNLOADED = "Generic_MostDownloaded"
    MOST_VIEWED = "Generic_MostViewed"
    FEATURED = "featured"


_INT_RE = re.compile(r"-?[0-9]{1,18}")
_CATEGORY_URL_RE = re.compile(r"/cats/([0-9]{1,18})(?:[/?#]|$)")


@dataclass(frozen=True)
class GBImage:
    """
    Class: GBImage
    Description: A preview image with its available sizes.

    Attributes:
        base_url (str): Directory URL of the image files.
        file (str): File name of the original image.
        file_220 (str | None): File name of the 220 px variant.
        file_530 (str | None): File name of the 530 px variant.
        caption (str | None): Image caption.
        file_100 (str | None): File name of the 100 px variant.
    """

    base_url: str
    file: str
    file_220: str | None = None
    file_530: str | None = None
    caption: str | None = None
    file_100: str | None = None

    def url(self, size: Literal[100, 220, 530, 0] = 220) -> str:
        """
        Function: GBImage.url
        Description: Builds the image URL for a size, falling back to the
            original file if the variant does not exist.

        Args:
            size (Literal[100, 220, 530, 0]): Wanted width; 0 means the original.

        Returns:
            str: Absolute image URL.
        """
        variants = {100: self.file_100, 220: self.file_220, 530: self.file_530}
        name = variants.get(size) or self.file
        return f"{self.base_url.rstrip('/')}/{name}"


@dataclass(frozen=True)
class GBCategoryRef:
    """
    Class: GBCategoryRef
    Description: Reference to a category as found in items.

    Attributes:
        id (int | None): Category id, None if unknown.
        name (str): Category name.
    """

    id: int | None
    name: str


@dataclass(frozen=True)
class GBCategory:
    """
    Class: GBCategory
    Description: A category from the category listing.

    Attributes:
        id (int): Category id.
        name (str): Category name.
        item_type (ItemType): Submission type the category belongs to.
        item_count (int): Number of items.
        child_count (int): Number of sub categories.
        icon_url (str | None): Icon URL.
        children (tuple[GBCategory, ...]): Loaded sub categories.
    """

    id: int
    name: str
    item_type: ItemType
    item_count: int
    child_count: int
    icon_url: str | None = None
    children: tuple[GBCategory, ...] = ()


@dataclass(frozen=True)
class GBItemSummary:
    """
    Class: GBItemSummary
    Description: List entry of an item.

    Attributes:
        item_type (str): GameBanana model name, e.g. "Mod".
        item_id (int): Item id.
        name (str): Item name.
        profile_url (str): Public page URL.
        submitter (str): Submitter name.
        date_added (int): Unix timestamp of creation.
        date_modified (int): Unix timestamp of last modification.
        version (str | None): Version string.
        like_count (int): Number of likes.
        view_count (int): Number of views.
        has_files (bool): Whether the item has downloadable files.
        root_category (GBCategoryRef | None): Root category.
        sub_category (GBCategoryRef | None): Sub category.
        thumbnail (GBImage | None): First preview image.
        is_sensitive (bool): Content-rated or hidden by default.
        is_obsolete (bool): Marked obsolete by the submitter.
        game_id (int | None): GameBanana game id.
        content_ratings (tuple[str, ...]): Rating labels in plain text (FA-33), may be empty.
    """

    item_type: str
    item_id: int
    name: str
    profile_url: str
    submitter: str
    date_added: int
    date_modified: int
    version: str | None
    like_count: int
    view_count: int
    has_files: bool
    root_category: GBCategoryRef | None
    sub_category: GBCategoryRef | None
    thumbnail: GBImage | None
    is_sensitive: bool
    is_obsolete: bool
    game_id: int | None
    content_ratings: tuple[str, ...] = ()


@dataclass(frozen=True)
class GBFile:
    """
    Class: GBFile
    Description: A downloadable file of an item.

    Attributes:
        file_id (int): File id.
        file_name (str): File name.
        size (int): Size in bytes.
        download_url (str): Direct download URL.
        md5 (str | None): MD5 checksum.
        date_added (int): Unix timestamp.
        version (str | None): File version.
        description (str | None): File description.
        is_archived (bool): True for outdated (archived) files.
        av_result (str | None): Virus scan result.
        oneclick_url (str | None): CrossPatch 1-Click link, if offered.
    """

    file_id: int
    file_name: str
    size: int
    download_url: str
    md5: str | None
    date_added: int
    version: str | None
    description: str | None
    is_archived: bool
    av_result: str | None
    oneclick_url: str | None


@dataclass(frozen=True)
class RemoteFile:
    """
    Class: RemoteFile
    Description: A current (non-archived) file of an item, as needed for the
        update check.

    Attributes:
        file_id (int): File id (_aFiles[]._idRow).
        date_added (int): Upload time in Unix seconds (_aFiles[]._tsDateAdded).
    """

    file_id: int
    date_added: int


@dataclass(frozen=True)
class RemoteVersion:
    """
    Class: RemoteVersion
    Description: Version data of an item for update checks (ADR-032).

    Attributes:
        version (str | None): _sVersion; None if missing or empty.
        date_updated (int | None): _tsDateUpdated, display only.
        files (tuple[RemoteFile, ...]): Current files (_aFiles) with valid values.
    """

    version: str | None
    date_updated: int | None
    files: tuple[RemoteFile, ...]


MAX_VERSION_LENGTH = 64
MAX_REMOTE_FILES = 500


def _strict_int(value: Any) -> int | None:
    """
    Function: _strict_int
    Description: Returns the value only if it is a real int (no bool, no string).

    Args:
        value (Any): Raw value.

    Returns:
        int | None: The integer, or None.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def parse_remote_version(raw: Mapping[str, Any]) -> RemoteVersion:
    """
    Function: parse_remote_version
    Description: Parses the version response of an item defensively. The version is
        cut to 64 characters and at most 500 file entries are read. The API
        also lists archived files in _aFiles; those (_bIsArchived) are skipped. File entries
        without a positive integer _idRow or a non-negative integer _tsDateAdded
        are skipped.

    Args:
        raw (Mapping[str, Any]): Decoded JSON object.

    Returns:
        RemoteVersion: The parsed version data.
    """
    version = raw.get("_sVersion")
    files: list[RemoteFile] = []
    raw_files = raw.get("_aFiles")
    if isinstance(raw_files, list):
        for entry in raw_files[:MAX_REMOTE_FILES]:
            if not isinstance(entry, Mapping) or entry.get("_bIsArchived") is True:
                continue
            file_id = _strict_int(entry.get("_idRow"))
            added = _strict_int(entry.get("_tsDateAdded"))
            if file_id is None or file_id <= 0 or added is None or added < 0:
                continue
            files.append(RemoteFile(file_id, added))
    return RemoteVersion(
        version=version.strip()[:MAX_VERSION_LENGTH]
        if isinstance(version, str) and version.strip()
        else None,
        date_updated=_strict_int(raw.get("_tsDateUpdated")),
        files=tuple(files),
    )


@dataclass(frozen=True)
class GBItemDetail:
    """
    Class: GBItemDetail
    Description: Full ProfilePage of an item.

    Attributes:
        item_type (str): Model name, e.g. "Sound".
        item_id (int): Item id.
        name (str): Item name.
        profile_url (str): Public page URL.
        submitter (str): Submitter name.
        version (str | None): Version string.
        date_added (int): Unix timestamp of creation.
        date_updated (int | None): Unix timestamp of last update.
        game_id (int | None): GameBanana game id.
        category (GBCategoryRef | None): Category.
        super_category (GBCategoryRef | None): Parent category.
        description_html (str): Untrusted HTML description.
        images (tuple[GBImage, ...]): Preview images.
        files (tuple[GBFile, ...]): Current files.
        archived_files (tuple[GBFile, ...]): Outdated files.
        is_sensitive (bool): Content-rated or hidden by default.
        content_ratings (Mapping[str, str]): Rating code to label.
    """

    item_type: str
    item_id: int
    name: str
    profile_url: str
    submitter: str
    version: str | None
    date_added: int
    date_updated: int | None
    game_id: int | None
    category: GBCategoryRef | None
    super_category: GBCategoryRef | None
    description_html: str
    images: tuple[GBImage, ...]
    files: tuple[GBFile, ...]
    archived_files: tuple[GBFile, ...]
    is_sensitive: bool
    content_ratings: Mapping[str, str]

    def find_file(self, file_id: int) -> GBFile | None:
        """
        Function: GBItemDetail.find_file
        Description: Looks a file up in the current and the archived files.

        Args:
            file_id (int): GameBanana file id.

        Returns:
            GBFile | None: The file, or None if it does not exist.
        """
        for gb_file in (*self.files, *self.archived_files):
            if gb_file.file_id == file_id:
                return gb_file
        return None


@dataclass(frozen=True)
class ListQuery:
    """
    Class: ListQuery
    Description: Parameters of an item list request.

    Attributes:
        item_type (ItemType): Submission type.
        page (int): 1-based page number.
        per_page (int): Items per page (1..50).
        sort (SortOrder): Sort order.
        category_id (int | None): Category filter.
        search (str | None): Name search text.
    """

    item_type: ItemType = ItemType.MOD
    page: int = 1
    per_page: int = 20
    sort: SortOrder = SortOrder.NEWEST
    category_id: int | None = None
    search: str | None = None


T = TypeVar("T")


@dataclass(frozen=True)
class Page(Generic[T]):  # noqa: UP046 - explicit Generic keeps the documented signature
    """
    Class: Page
    Description: One page of a list result.

    Attributes:
        items (tuple[T, ...]): Items after filtering.
        page (int): 1-based page number.
        per_page (int): Page size.
        total (int): Total record count reported by the server.
        is_complete (bool): True if this is the last page.
        hidden_sensitive (int): Number of sensitive records that were removed.
    """

    items: tuple[T, ...]
    page: int
    per_page: int
    total: int
    is_complete: bool
    hidden_sensitive: int = 0

    @property
    def page_count(self) -> int:
        """
        Function: Page.page_count
        Description: Number of pages for the reported total.

        Args:
            None

        Returns:
            int: Page count, 0 if there are no records.
        """
        if self.per_page <= 0 or self.total <= 0:
            return 0
        return math.ceil(self.total / self.per_page)


def _opt_int(value: Any) -> int | None:
    """
    Function: _opt_int
    Description: Coerces an API value to int without accepting booleans.

    Args:
        value (Any): Raw value.

    Returns:
        int | None: The integer, or None if the value is not an integer.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _INT_RE.fullmatch(value.strip()):
        return int(value.strip())
    return None


def _int(value: Any, default: int = 0) -> int:
    """
    Function: _int
    Description: Like _opt_int but with a fallback value.

    Args:
        value (Any): Raw value.
        default (int): Fallback. Defaults to 0.

    Returns:
        int: The integer or the fallback.
    """
    result = _opt_int(value)
    return default if result is None else result


def _str(value: Any) -> str:
    """
    Function: _str
    Description: Returns the value if it is a string, otherwise an empty string.

    Args:
        value (Any): Raw value.

    Returns:
        str: The string or "".
    """
    return value if isinstance(value, str) else ""


def _opt_str(value: Any) -> str | None:
    """
    Function: _opt_str
    Description: Returns the value if it is a non-empty string, otherwise None.

    Args:
        value (Any): Raw value.

    Returns:
        str | None: The string or None.
    """
    return value if isinstance(value, str) and value else None


def _map(value: Any) -> Mapping[str, Any]:
    """
    Function: _map
    Description: Returns the value if it is a mapping, otherwise an empty one.

    Args:
        value (Any): Raw value.

    Returns:
        Mapping[str, Any]: The mapping or an empty dict.
    """
    return value if isinstance(value, Mapping) else {}


def category_id_from_url(url: str) -> int | None:
    """
    Function: category_id_from_url
    Description: Extracts the category id from a category URL such as
        "https://gamebanana.com/mods/cats/39859".

    Args:
        url (str): Category URL.

    Returns:
        int | None: The id, or None if the URL has no category part.
    """
    match = _CATEGORY_URL_RE.search(url) if isinstance(url, str) else None
    return int(match.group(1)) if match else None


def _parse_image(raw: Any) -> GBImage | None:
    """
    Function: _parse_image
    Description: Parses one preview image entry.

    Args:
        raw (Any): Raw image mapping.

    Returns:
        GBImage | None: The image, or None if base URL or file is missing.
    """
    data = _map(raw)
    base = _str(data.get("_sBaseUrl"))
    name = _str(data.get("_sFile"))
    if not base or not name:
        return None
    return GBImage(
        base_url=base,
        file=name,
        file_220=_opt_str(data.get("_sFile220")),
        file_530=_opt_str(data.get("_sFile530")),
        caption=_opt_str(data.get("_sCaption")),
        file_100=_opt_str(data.get("_sFile100")),
    )


def _parse_images(raw: Mapping[str, Any]) -> tuple[GBImage, ...]:
    """
    Function: _parse_images
    Description: Parses all preview images of an item.

    Args:
        raw (Mapping[str, Any]): Raw item.

    Returns:
        tuple[GBImage, ...]: The valid images in order.
    """
    entries = _map(raw.get("_aPreviewMedia")).get("_aImages")
    if not isinstance(entries, list):
        return ()
    images = (_parse_image(entry) for entry in entries)
    return tuple(image for image in images if image is not None)


def _category_ref(raw: Any, *, from_url: bool) -> GBCategoryRef | None:
    """
    Function: _category_ref
    Description: Builds a category reference from a raw category mapping.

    Args:
        raw (Any): Raw category mapping.
        from_url (bool): If True the id is read from _sProfileUrl (list
            records), otherwise from _idRow (ProfilePage).

    Returns:
        GBCategoryRef | None: The reference, or None if no name is present.
    """
    data = _map(raw)
    name = _str(data.get("_sName"))
    if not name:
        return None
    cat_id = (
        category_id_from_url(_str(data.get("_sProfileUrl")))
        if from_url
        else _opt_int(data.get("_idRow"))
    )
    return GBCategoryRef(cat_id, name)


def _require_id(raw: Mapping[str, Any]) -> int:
    """
    Function: _require_id
    Description: Reads the mandatory item id.

    Args:
        raw (Mapping[str, Any]): Raw item.

    Returns:
        int: The item id.

    Raises:
        ApiError: If _idRow is missing, not an integer or smaller than 1.
    """
    item_id = _opt_int(raw.get("_idRow")) if isinstance(raw, Mapping) else None
    if item_id is None or item_id < 1:
        raise ApiError("Item record without valid _idRow")
    return item_id


def _is_sensitive(raw: Mapping[str, Any]) -> bool:
    """
    Function: _is_sensitive
    Description: Decides whether an item is sensitive (content ratings present
        as a non-empty mapping or non-empty list, or initial visibility other
        than "show").

    Args:
        raw (Mapping[str, Any]): Raw item.

    Returns:
        bool: True if the item is sensitive.
    """
    visibility = raw.get("_sInitialVisibility", "show")
    ratings = raw.get("_aContentRatings")
    return (
        raw.get("_bHasContentRatings") is True
        or (isinstance(visibility, str) and visibility != "show")
        or (isinstance(ratings, Mapping | list) and bool(ratings))
    )


def _rating_labels(raw: Mapping[str, Any]) -> tuple[str, ...]:
    """
    Function: _rating_labels
    Description: Reads the content-rating labels of a record (mapping code to label, or a list
        of labels); non-text values are skipped, control and format characters are removed
        before trimming and cutting, empty labels are dropped, the list is limited in count and
        length.

    Args:
        raw (Mapping[str, Any]): Raw item.

    Returns:
        tuple[str, ...]: Plain-text labels, possibly empty.
    """
    ratings = raw.get("_aContentRatings")
    values: list[Any] = []
    if isinstance(ratings, Mapping):
        values = list(ratings.values())
    elif isinstance(ratings, list):
        values = list(ratings)
    cleaned = (strip_dangerous_chars(v).strip()[:60] for v in values if isinstance(v, str))
    return tuple([label for label in cleaned if label][:8])


def parse_summary(raw: Mapping[str, Any]) -> GBItemSummary:
    """
    Function: parse_summary
    Description: Parses a record of an Index/Featured/Subscriptions list.

    Args:
        raw (Mapping[str, Any]): Raw record.

    Returns:
        GBItemSummary: The parsed summary with defaults for missing fields.

    Raises:
        ApiError: If _idRow or _sModelName is missing.
    """
    item_id = _require_id(raw)
    model = _opt_str(raw.get("_sModelName"))
    if model is None:
        raise ApiError("Item record without _sModelName")
    images = _parse_images(raw)
    return GBItemSummary(
        item_type=model,
        item_id=item_id,
        name=_str(raw.get("_sName")),
        profile_url=_str(raw.get("_sProfileUrl")),
        submitter=_str(_map(raw.get("_aSubmitter")).get("_sName")),
        date_added=_int(raw.get("_tsDateAdded")),
        date_modified=_int(raw.get("_tsDateModified")),
        version=_opt_str(raw.get("_sVersion")),
        like_count=_int(raw.get("_nLikeCount")),
        view_count=_int(raw.get("_nViewCount")),
        has_files=raw.get("_bHasFiles") is True,
        root_category=_category_ref(raw.get("_aRootCategory"), from_url=True),
        sub_category=_category_ref(raw.get("_aSubCategory"), from_url=True),
        thumbnail=images[0] if images else None,
        is_sensitive=_is_sensitive(raw),
        is_obsolete=raw.get("_bIsObsolete") is True,
        game_id=_opt_int(_map(raw.get("_aGame")).get("_idRow")),
        content_ratings=_rating_labels(raw),
    )


def _oneclick_url(raw: Mapping[str, Any]) -> str | None:
    """
    Function: _oneclick_url
    Description: Finds the CrossPatch 1-Click link among the mod manager integrations.

    Args:
        raw (Mapping[str, Any]): Raw file mapping.

    Returns:
        str | None: The crosspatch: link, or None if the file has none.
    """
    entries = raw.get("_aModManagerIntegrations")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        data = _map(entry)
        url = data.get("_sDownloadUrl")
        if (
            _opt_int(data.get("_idToolRow")) == GB_ONECLICK_TOOL_ID
            and isinstance(url, str)
            and url.startswith(f"{ONECLICK_SCHEME}:")
        ):
            return url
    return None


def _parse_file(raw: Any, *, archived: bool) -> GBFile | None:
    """
    Function: _parse_file
    Description: Parses one file entry.

    Args:
        raw (Any): Raw file mapping.
        archived (bool): True if the entry comes from _aArchivedFiles.

    Returns:
        GBFile | None: The file, or None if it has no usable id.
    """
    data = _map(raw)
    file_id = _opt_int(data.get("_idRow"))
    if file_id is None:
        return None
    return GBFile(
        file_id=file_id,
        file_name=_str(data.get("_sFile")),
        size=_int(data.get("_nFilesize")),
        download_url=_str(data.get("_sDownloadUrl")),
        md5=_opt_str(data.get("_sMd5Checksum")),
        date_added=_int(data.get("_tsDateAdded")),
        version=_opt_str(data.get("_sVersion")),
        description=_opt_str(data.get("_sDescription")),
        is_archived=archived or data.get("_bIsArchived") is True,
        av_result=_opt_str(data.get("_sAvResult")),
        oneclick_url=_oneclick_url(data),
    )


def _parse_files(raw: Any, *, archived: bool) -> tuple[GBFile, ...]:
    """
    Function: _parse_files
    Description: Parses a list of file entries.

    Args:
        raw (Any): Raw list (may be missing or malformed).
        archived (bool): True for _aArchivedFiles.

    Returns:
        tuple[GBFile, ...]: The usable files.
    """
    if not isinstance(raw, list):
        return ()
    files = (_parse_file(entry, archived=archived) for entry in raw)
    return tuple(f for f in files if f is not None)


def parse_detail(raw: Mapping[str, Any], item_type: str) -> GBItemDetail:
    """
    Function: parse_detail
    Description: Parses a ProfilePage response.

    Args:
        raw (Mapping[str, Any]): Raw ProfilePage mapping.
        item_type (str): Item type of the request (ProfilePages carry no model name).

    Returns:
        GBItemDetail: The parsed detail with defaults for missing fields.

    Raises:
        ApiError: If _idRow is missing.
    """
    item_id = _require_id(raw)
    ratings_raw = raw.get("_aContentRatings")
    ratings = (
        {str(k): v for k, v in ratings_raw.items() if isinstance(v, str)}
        if isinstance(ratings_raw, Mapping)
        else {}
    )
    return GBItemDetail(
        item_type=item_type,
        item_id=item_id,
        name=_str(raw.get("_sName")),
        profile_url=_str(raw.get("_sProfileUrl")),
        submitter=_str(_map(raw.get("_aSubmitter")).get("_sName")),
        version=_opt_str(raw.get("_sVersion")),
        date_added=_int(raw.get("_tsDateAdded")),
        date_updated=_opt_int(raw.get("_tsDateUpdated")),
        game_id=_opt_int(_map(raw.get("_aGame")).get("_idRow")),
        category=_category_ref(raw.get("_aCategory"), from_url=False),
        super_category=_category_ref(raw.get("_aSuperCategory"), from_url=False),
        description_html=_str(raw.get("_sText")),
        images=_parse_images(raw),
        files=_parse_files(raw.get("_aFiles"), archived=False),
        archived_files=_parse_files(raw.get("_aArchivedFiles"), archived=True),
        is_sensitive=_is_sensitive(raw),
        content_ratings=ratings,
    )


def parse_category(raw: Mapping[str, Any], item_type: ItemType) -> GBCategory:
    """
    Function: parse_category
    Description: Parses one entry of a /Categories response.

    Args:
        raw (Mapping[str, Any]): Raw category mapping.
        item_type (ItemType): Type the category list was requested for.

    Returns:
        GBCategory: The parsed category (children are not filled).

    Raises:
        ApiError: If _idRow is missing.
    """
    return GBCategory(
        id=_require_id(raw),
        name=_str(raw.get("_sName")),
        item_type=item_type,
        item_count=_int(raw.get("_nItemCount")),
        child_count=_int(raw.get("_nCategoryCount")),
        icon_url=_opt_str(raw.get("_sIconUrl")),
    )
