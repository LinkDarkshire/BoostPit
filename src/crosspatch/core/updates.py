"""Update check for installed mods against GameBanana (FA-15)."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import requests

from ..errors import GameBananaError, NetworkError
from ..gamebanana.models import BROWSABLE_TYPES
from ..gamebanana.oneclick import parse_gb_page_url
from .gb_install_flow import ItemApi, download_and_install
from .installer import InstallResult
from .modinfo import ModInfo

logger = logging.getLogger(__name__)

MAX_CONSECUTIVE_NETWORK_ERRORS = 3
_ALLOWED_TYPES = {t.value for t in BROWSABLE_TYPES}
_NON_VERSION_CHARS = re.compile(r"[^0-9.]")


@dataclass(frozen=True)
class UpdateInfo:
    """
    Class: UpdateInfo
    Description: An available update of one installed mod.

    Attributes:
        folder_name (str): Name of the installed mod folder.
        item_type (str): GameBanana item type ("Mod", "Sound" or "Wip").
        item_id (int): GameBanana item id.
        local_version (str): Installed version.
        remote_version (str | None): Version on GameBanana, None if not given.
        remote_date (int | None): Last update time on GameBanana (Unix seconds).
        name (str): Display name of the mod.
        page_url (str): Public page URL of the item.
    """

    folder_name: str
    item_type: str
    item_id: int
    local_version: str
    remote_version: str | None
    remote_date: int | None
    name: str = ""
    page_url: str = ""

    def to_legacy_dict(self) -> dict[str, str]:
        """
        Function: UpdateInfo.to_legacy_dict
        Description: Converts the update to the dict shape used by the legacy
            main window (name, current, new, url, folder_name).

        Args:
            None

        Returns:
            dict[str, str]: Legacy update entry.
        """
        return {
            "name": self.name or self.folder_name,
            "current": self.local_version,
            "new": self.remote_version or self.local_version,
            "url": self.page_url,
            "folder_name": self.folder_name,
        }


class _Api(ItemApi, Protocol):
    """
    Class: _Api
    Description: Typing helper: the API part needed for update checks.

    Attributes:
        None
    """

    def get_version_info(self, item_type: str, item_id: int) -> tuple[str | None, int | None]:
        """
        Function: _Api.get_version_info
        Description: Returns version and update time of an item.

        Args:
            item_type (str): Item type.
            item_id (int): Item id.

        Returns:
            tuple[str | None, int | None]: (_sVersion, _tsDateUpdated).
        """
        raise NotImplementedError


def _version_numbers(version: str | None) -> list[int]:
    """
    Function: _version_numbers
    Description: Extracts the numeric parts of a version string ("v1.2-beta" -> [1, 2]).

    Args:
        version (str | None): Version string.

    Returns:
        list[int]: Numeric parts without trailing zeros.
    """
    cleaned = _NON_VERSION_CHARS.sub("", version or "")
    nums = [int(p) for p in cleaned.split(".") if p.isdigit()]
    while nums and nums[-1] == 0:
        nums.pop()
    return nums


def is_newer_version(local: str | None, remote: str | None) -> bool:
    """
    Function: is_newer_version
    Description: Tells whether the remote version is strictly newer than the local one.

    Args:
        local (str | None): Installed version.
        remote (str | None): Version on GameBanana.

    Returns:
        bool: True if remote is newer; False if equal, older or not comparable.
    """
    return _version_numbers(remote) > _version_numbers(local)


def _same_version(local: str | None, remote: str | None) -> bool:
    """
    Function: _same_version
    Description: Tells whether two versions are equal (numerically or as text).

    Args:
        local (str | None): Installed version.
        remote (str | None): Version on GameBanana.

    Returns:
        bool: True if equal or the remote gives no version.
    """
    if not remote:
        return True
    if (local or "").strip() == remote.strip():
        return True
    return _version_numbers(local) == _version_numbers(remote)


def resolve_item(info: ModInfo) -> tuple[str, int] | None:
    """
    Function: resolve_item
    Description: Finds the GameBanana item of an installed mod, from the "gb"
        origin or (legacy mods) from the mod page URL.

    Args:
        info (ModInfo): Installed mod.

    Returns:
        tuple[str, int] | None: (item type, item id), or None if the mod has
            no GameBanana origin.
    """
    if info.gb is not None and info.gb.item_id > 0:
        for allowed in _ALLOWED_TYPES:
            if allowed.lower() == info.gb.item_type.lower():
                return allowed, info.gb.item_id
    parsed = parse_gb_page_url(info.mod_page) if info.mod_page else None
    if parsed is not None and parsed[0] in _ALLOWED_TYPES:
        return parsed
    return None


def check_updates(
    mods: Iterable[ModInfo],
    api: _Api,
    *,
    cancel: threading.Event | None = None,
    on_error: Callable[[str, Exception], None] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, UpdateInfo]:
    """
    Function: check_updates
    Description: Compares installed mods with GameBanana. A mod has an update if
        the remote version is newer, or if the version is equal but the remote
        update time is later than the installed file's date. Mods without a
        GameBanana origin are skipped. An error on one mod does not stop the
        others; after several network errors in a row the check stops (offline).
        The API client enforces the request rate limit.

    Args:
        mods (Iterable[ModInfo]): Installed mods.
        api (_Api): GameBanana API (needs get_version_info).
        cancel (threading.Event | None): Set to stop the check early.
        on_error (Callable[[str, Exception], None] | None): Called with
            (folder name, exception) for each failed mod.
        progress (Callable[[int, int], None] | None): Called with (done, total).

    Returns:
        dict[str, UpdateInfo]: Available updates by folder name.
    """
    candidates = [(m, ref) for m in mods if m.valid and (ref := resolve_item(m)) is not None]
    result: dict[str, UpdateInfo] = {}
    network_failures = 0
    for done, (mod, (item_type, item_id)) in enumerate(candidates, start=1):
        if cancel is not None and cancel.is_set():
            break
        try:
            version, updated = api.get_version_info(item_type, item_id)
            network_failures = 0
        except (GameBananaError, ValueError, requests.RequestException) as exc:
            logger.warning("Update check failed for %s: %s", mod.folder_name, exc)
            if on_error is not None:
                on_error(mod.folder_name, exc)
            network_failures = network_failures + 1 if isinstance(exc, NetworkError) else 0
            if network_failures >= MAX_CONSECUTIVE_NETWORK_ERRORS:
                logger.warning("Update check stopped: GameBanana is not reachable")
                break
            continue
        finally:
            if progress is not None:
                progress(done, len(candidates))
        if _has_update(mod, version, updated):
            result[mod.folder_name] = UpdateInfo(
                folder_name=mod.folder_name,
                item_type=item_type,
                item_id=item_id,
                local_version=mod.version,
                remote_version=version,
                remote_date=updated,
                name=mod.name,
                page_url=f"https://gamebanana.com/{item_type.lower()}s/{item_id}",
            )
    return result


def _has_update(mod: ModInfo, version: str | None, updated: int | None) -> bool:
    """
    Function: _has_update
    Description: Decides whether the remote data means an update for the mod.

    Args:
        mod (ModInfo): Installed mod.
        version (str | None): Remote version.
        updated (int | None): Remote update time (Unix seconds).

    Returns:
        bool: True if an update is available.
    """
    if is_newer_version(mod.version, version):
        return True
    if not _same_version(mod.version, version):
        return False
    file_date = mod.gb.file_date if mod.gb is not None else None
    return file_date is not None and updated is not None and updated > file_date


def apply_update(
    update: UpdateInfo,
    mods_folder: Path,
    api: ItemApi,
    file_id: int,
    *,
    session: requests.Session | None = None,
    on_status: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
) -> InstallResult:
    """
    Function: apply_update
    Description: Installs the new version of a mod over its existing folder
        (replace_folder), so configuration, type and manual category are kept.
        Activation, variant and priority live in the profile, keyed by the
        unchanged folder name.

    Args:
        update (UpdateInfo): The update to apply.
        mods_folder (Path): Mods folder.
        api (ItemApi): Source of the item detail.
        file_id (int): GameBanana file to install.
        session (requests.Session | None): Public session for the download.
        on_status (Callable[[str], None] | None): Status callback.
        cancel (threading.Event | None): Cancellation event.

    Returns:
        InstallResult: The updated mod folder (same folder name).

    Raises:
        InstallError: On install problems (see download_and_install).
        GameBananaError: If the item cannot be loaded.
    """
    return download_and_install(
        update.item_type,
        update.item_id,
        file_id,
        mods_folder,
        api=api,
        replace_folder=update.folder_name,
        session=session,
        on_status=on_status,
        cancel=cancel,
    )
