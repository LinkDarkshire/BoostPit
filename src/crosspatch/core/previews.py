"""Preview image sources (Qt-free), see docs/DESIGN.md sections 9 and 12.6."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal
from urllib.parse import urlsplit

from crosspatch.core.modinfo import ModInfo
from crosspatch.gamebanana.client import IMAGE_HOST
from crosspatch.gamebanana.models import GBItemDetail
from crosspatch.gamebanana.oneclick import parse_gb_page_url

_LOG = logging.getLogger(__name__)

PREVIEW_KEY: Final = "preview"
PREVIEW_SIZE: Final = 530
LOCAL_PREVIEW_NAMES: Final = ("preview.webp", "preview.png", "preview.jpg", "preview.jpeg")
MAX_PREVIEW_BYTES: Final = 5 * 1024 * 1024
BACKFILL_ITEM_TYPES: Final = frozenset({"Mod", "Sound", "Wip"})

PreviewKind = Literal["local", "remote", "gb", "none"]


@dataclass(frozen=True)
class PreviewSource:
    """
    Class: PreviewSource
    Description: Where the preview image of an installed mod comes from.

    Attributes:
        kind (PreviewKind): "local" (file path), "remote" (image URL), "gb" (item
            reference "<Type>:<id>" whose image URL must still be looked up) or "none".
        location (str): Absolute path, https URL or item reference; "" for "none".
        seed (str): Seed for the placeholder (folder name).
    """

    kind: PreviewKind
    location: str
    seed: str


def is_allowed_image_url(url: str) -> bool:
    """
    Function: is_allowed_image_url
    Description: Tells whether a URL may be loaded as a preview image: https on
        images.gamebanana.com only, without credentials or foreign ports.

    Args:
        url (str): URL to check.

    Returns:
        bool: True if the URL is allowed. Never raises.
    """
    try:
        if not isinstance(url, str) or any(ch.isspace() or ord(ch) < 32 for ch in url):
            return False
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == IMAGE_HOST
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
        and "\\" not in url
        and bool(parts.path)
    )


def _local_preview(mod_dir: Path) -> Path | None:
    """
    Function: _local_preview
    Description: Finds a preview.* file directly inside a mod folder.

    Args:
        mod_dir (Path): The mod folder.

    Returns:
        Path | None: Path of the first regular, non-symlink file within the size
            limit, or None.
    """
    for name in LOCAL_PREVIEW_NAMES:
        candidate = mod_dir / name
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if candidate.stat().st_size > MAX_PREVIEW_BYTES:
                continue
        except OSError:
            continue
        return candidate
    return None


def preview_source(info: ModInfo, mod_dir: Path) -> PreviewSource:
    """
    Function: preview_source
    Description: Determines the preview source of an installed mod: local file,
        then the info.json "preview" URL, then none.

    Args:
        info (ModInfo): Parsed info.json of the mod.
        mod_dir (Path): The mod folder.

    Returns:
        PreviewSource: The source. Never raises; any problem yields kind "none".
    """
    seed = str(getattr(info, "folder_name", "") or "")
    try:
        local = _local_preview(mod_dir)
        if local is not None:
            return PreviewSource("local", str(local), seed)
        entry: Any = info.extra.get(PREVIEW_KEY)
        if isinstance(entry, dict):
            url = entry.get("url")
            if isinstance(url, str) and is_allowed_image_url(url):
                return PreviewSource("remote", url, seed)
    except Exception:  # noqa: BLE001 - contract: never raises
        _LOG.debug("preview_source failed", exc_info=True)
    return PreviewSource("none", "", seed)


def backfill_source(info: ModInfo) -> PreviewSource | None:
    """
    Function: backfill_source
    Description: Builds a "gb" source for a mod that has a GameBanana origin or
        mod page but no usable preview entry, so the image URL can be looked up
        later (and cached, info.json stays untouched).

    Args:
        info (ModInfo): Parsed info.json of the mod.

    Returns:
        PreviewSource | None: Source of kind "gb", or None if the mod has no
            GameBanana reference. Never raises.
    """
    try:
        ref: tuple[str, int] | None = None
        if info.gb is not None and info.gb.item_type in BACKFILL_ITEM_TYPES and info.gb.item_id > 0:
            ref = (info.gb.item_type, info.gb.item_id)
        elif info.mod_page:
            ref = parse_gb_page_url(info.mod_page)
        if ref is None or ref[0] not in BACKFILL_ITEM_TYPES or ref[1] <= 0:
            return None
        return PreviewSource("gb", f"{ref[0]}:{ref[1]}", info.folder_name)
    except Exception:  # noqa: BLE001 - contract: never raises
        _LOG.debug("backfill_source failed", exc_info=True)
        return None


def preview_entry_from_gb(detail: GBItemDetail) -> dict[str, str] | None:
    """
    Function: preview_entry_from_gb
    Description: Builds the info.json "preview" entry from the first preview
        image of a GameBanana item (530 px variant).

    Args:
        detail (GBItemDetail): Parsed item detail.

    Returns:
        dict[str, str] | None: {"url": ..., "source": "gamebanana"}, or None if
            the item has no preview image.
    """
    if not detail.images:
        return None
    return {"url": detail.images[0].url(PREVIEW_SIZE), "source": "gamebanana"}
