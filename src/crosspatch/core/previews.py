"""Preview image helpers (Qt-free). Only the GameBanana entry builder exists so far.

The remaining functions of docs/DESIGN.md section 12.6 belong to T-050.
"""

from __future__ import annotations

from typing import Final

from crosspatch.gamebanana.models import GBItemDetail

PREVIEW_KEY: Final = "preview"
PREVIEW_SIZE: Final = 530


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
