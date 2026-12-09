"""Download-and-install flow for GameBanana files (used by the legacy DownloadManager).

Everything that decides what is installed comes from the authoritative
ProfilePage fetched here, never from dicts handed in by the UI or from a
file name delivered by GameBanana.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import requests

from boostpit.core.installer import InstallResult, check_gb_item, install_gb_file
from boostpit.errors import InstallError
from boostpit.gamebanana.models import BROWSABLE_TYPES, GBItemDetail
from boostpit.gamebanana.oneclick import parse_gb_page_url

if TYPE_CHECKING:
    from boostpit.gamebanana.downloader import DownloadProgress

ARCHIVE_NAME = "download.bin"
_FILE_URL_RE = re.compile(r"/(?:mmdl|dl)/(\d+)(?:[,/?#]|$)")
_MD5_RE = re.compile(r"[0-9a-fA-F]{32}")


class ItemApi(Protocol):
    """
    Class: ItemApi
    Description: The part of GameBananaApi that the flow needs.

    Attributes:
        None
    """

    def get_item(self, item_type: str, item_id: int) -> GBItemDetail:
        """
        Function: ItemApi.get_item
        Description: Loads an item ProfilePage.

        Args:
            item_type (str): "Mod", "Sound" or "Wip".
            item_id (int): Item id.

        Returns:
            GBItemDetail: The parsed detail.
        """
        ...


def download_file(
    session: requests.Session,
    url: str,
    dest: Path,
    *,
    progress: Callable[[DownloadProgress], None] | None = None,
    cancel: threading.Event | None = None,
    expected_md5: str | None = None,
) -> Path:
    """
    Function: download_file
    Description: Lazy forwarder to ``boostpit.gamebanana.downloader.download_file``.
        The downloader module is imported on the first download only, so it stays
        out of the start path (ARCHITEKTUR 16.9).

    Args:
        session (requests.Session): HTTP session to use.
        url (str): Download URL (https, GameBanana host).
        dest (Path): Final file path; parent folders are created.
        progress (Callable[[DownloadProgress], None] | None): Progress callback.
        cancel (threading.Event | None): Set to abort the download.
        expected_md5 (str | None): MD5 hex digest to verify, or None.

    Returns:
        Path: The downloaded file (dest).

    Raises:
        DownloadError: On any download failure (see the downloader).
        DownloadCancelled: If cancellation was requested.
    """
    from boostpit.gamebanana import downloader

    return downloader.download_file(
        session, url, dest, progress=progress, cancel=cancel, expected_md5=expected_md5
    )


def resolve_item_ref(item_data: Mapping[str, Any], *hint_urls: str | None) -> tuple[str, int]:
    """
    Function: resolve_item_ref
    Description: Determines item type and id from legacy item data, falling back
        to GameBanana page URLs.

    Args:
        item_data (Mapping[str, Any]): Legacy raw item dict (may be incomplete).
        *hint_urls (str | None): Page URLs to try in order (e.g. an existing mod_page).

    Returns:
        tuple[str, int]: (item type such as "Mod", item id).

    Raises:
        InstallError: If the item cannot be identified or its type is not installable.
    """
    allowed = {t.value for t in BROWSABLE_TYPES}
    model = item_data.get("_sModelName")
    row = item_data.get("_idRow")
    if isinstance(model, str) and model in allowed and isinstance(row, int) and row > 0:
        return model, row
    for url in (item_data.get("_sProfileUrl"), *hint_urls):
        parsed = parse_gb_page_url(url) if isinstance(url, str) else None
        if parsed is not None and parsed[0] in allowed:
            return parsed
    raise InstallError(
        "Cannot identify the GameBanana item",
        user_hint="The mod could not be identified on GameBanana.",
    )


def file_id_from_url(url: str) -> int | None:
    """
    Function: file_id_from_url
    Description: Extracts the file id from a GameBanana download or 1-Click URL.

    Args:
        url (str): URL like https://gamebanana.com/mmdl/123 or .../dl/123.

    Returns:
        int | None: The file id, or None if the URL has no such part.
    """
    match = _FILE_URL_RE.search(url)
    return int(match.group(1)) if match else None


def download_and_install(
    item_type: str,
    item_id: int,
    file_id: int,
    mods_folder: Path,
    *,
    api: ItemApi,
    replace_folder: str | None = None,
    session: requests.Session | None = None,
    on_status: Callable[[str], None] | None = None,
    on_progress: Callable[[DownloadProgress], None] | None = None,
    cancel: threading.Event | None = None,
) -> InstallResult:
    """
    Function: download_and_install
    Description: Fetches the authoritative item detail, validates game and type,
        downloads the file into a private temporary directory under a fixed name
        with a public cookie-less session and installs it atomically.

    Args:
        item_type (str): "Mod", "Sound" or "Wip".
        item_id (int): GameBanana item id.
        file_id (int): Id of the file to install.
        mods_folder (Path): Mods folder.
        api (ItemApi): Source of the ProfilePage (public client, no credentials).
        replace_folder (str | None): Existing folder to update. Defaults to None.
        session (requests.Session | None): Public session for the download; a
            new plain one if None. Must not carry cookies or Authorization.
        on_status (Callable[[str], None] | None): Text status callback.
        on_progress (Callable[[DownloadProgress], None] | None): Byte progress callback.
        cancel (threading.Event | None): Cancellation event.

    Returns:
        InstallResult: The installed mod folder.

    Raises:
        InstallError: Wrong game/type, unknown file or install problem.
        DownloadError: If the download fails.
        DownloadCancelled: If cancelled.
        ArchiveError: If the archive is damaged, unsafe or unsupported.
        GameBananaError: If the item cannot be loaded.
    """
    detail = api.get_item(item_type, item_id)
    gb_file = detail.find_file(file_id)
    if gb_file is None:
        raise InstallError(f"File {file_id} not found in item {item_id}")
    check_gb_item(detail, gb_file)
    url = gb_file.download_url or f"https://gamebanana.com/dl/{gb_file.file_id}"
    md5 = gb_file.md5 if gb_file.md5 and _MD5_RE.fullmatch(gb_file.md5) else None
    own_session = session is None
    http = session if session is not None else requests.Session()
    tmp = Path(tempfile.mkdtemp(prefix="boostpit-dl-"))
    try:
        if on_status:
            on_status(f"Downloading {detail.name}...")
        archive = download_file(
            http, url, tmp / ARCHIVE_NAME, progress=on_progress, cancel=cancel, expected_md5=md5
        )
        if on_status:
            on_status("Installing...")
        return install_gb_file(
            detail,
            gb_file,
            archive,
            mods_folder,
            replace_folder=replace_folder,
            progress=on_status,
            cancel=cancel,
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if own_session:
            http.close()
