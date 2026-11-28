"""ThemeBridge: exposes design tokens to QML as the ``Theme`` singleton (DESIGN 12.4)."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from crosspatch.ui.style.categories import category_icon_name
from crosspatch.ui.style.fonts import resolve_family
from crosspatch.ui.style.tokens import TOKENS, DesignTokens, card_columns, to_qml_maps


class ThemeBridge(QObject):
    """
    Class: ThemeBridge
    Description: Read-only token source for QML plus the compact-layout flag.

    Attributes:
        compactChanged (Signal): Emitted when the compact flag changes.
    """

    compactChanged = Signal()  # noqa: N815

    def __init__(
        self,
        tokens: DesignTokens = TOKENS,
        *,
        reduced_motion: bool | None = None,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: ThemeBridge.__init__
        Description: Builds the QML maps and resolves font families.

        Args:
            tokens (DesignTokens): Tokens to expose.
            reduced_motion (bool | None): Override; None reads CROSSPATCH_REDUCED_MOTION.
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._tokens = tokens
        maps = to_qml_maps(tokens)
        for style in maps["typeStyles"].values():
            style["family"] = resolve_family(style["family"])
        self._maps: dict[str, dict[str, Any]] = maps
        if reduced_motion is None:
            reduced_motion = os.environ.get("CROSSPATCH_REDUCED_MOTION") == "1"
        self._reduced = reduced_motion
        self._compact = False

    @Property(dict, constant=True)
    def colors(self) -> dict[str, Any]:
        """
        Function: ThemeBridge.colors
        Description: Color tokens in camelCase.

        Args:
            None

        Returns:
            dict[str, Any]: Color map.
        """
        return self._maps["colors"]

    @Property(dict, constant=True)
    def metrics(self) -> dict[str, Any]:
        """
        Function: ThemeBridge.metrics
        Description: Metric, spacing, shape and motion tokens in camelCase.

        Args:
            None

        Returns:
            dict[str, Any]: Metric map.
        """
        return self._maps["metrics"]

    @Property(dict, constant=True)
    def typeStyles(self) -> dict[str, Any]:  # noqa: N802
        """
        Function: ThemeBridge.typeStyles
        Description: Type styles with resolved font families.

        Args:
            None

        Returns:
            dict[str, Any]: Type style map.
        """
        return self._maps["typeStyles"]

    @Property(bool, constant=True)
    def reducedMotion(self) -> bool:  # noqa: N802
        """
        Function: ThemeBridge.reducedMotion
        Description: Whether animations must be disabled.

        Args:
            None

        Returns:
            bool: True if reduced motion is requested.
        """
        return self._reduced

    def _get_compact(self) -> bool:
        """
        Function: ThemeBridge._get_compact
        Description: Getter of the compact property.

        Args:
            None

        Returns:
            bool: Current compact flag.
        """
        return self._compact

    compact = Property(bool, _get_compact, notify=compactChanged)

    @Slot(bool)
    def setCompact(self, value: bool) -> None:  # noqa: N802
        """
        Function: ThemeBridge.setCompact
        Description: Sets the compact layout flag and notifies QML on change.

        Args:
            value (bool): New flag.

        Returns:
            None
        """
        if value != self._compact:
            self._compact = value
            self.compactChanged.emit()

    @Slot(str, result=str)
    def categoryIcon(self, root_category_name: str) -> str:  # noqa: N802
        """
        Function: ThemeBridge.categoryIcon
        Description: Maps a root category name to its icon name.

        Args:
            root_category_name (str): GameBanana root category.

        Returns:
            str: Icon name.
        """
        return category_icon_name(root_category_name)

    @Slot(int, result="QVariantList")
    def cardColumns(self, width: int) -> list[int]:  # noqa: N802
        """
        Function: ThemeBridge.cardColumns
        Description: Computes the card grid for a width.

        Args:
            width (int): Available width in px.

        Returns:
            list[int]: [columns, card width].
        """
        return list(card_columns(width, self._tokens.metrics))
