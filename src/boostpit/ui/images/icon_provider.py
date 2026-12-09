"""Tinted SVG icon provider for QML: ``image://icon/<name>?color=<RRGGBB>`` (DESIGN 8.1, 12.5)."""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from pathlib import Path
from typing import Final
from urllib.parse import parse_qs

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider
from PySide6.QtSvg import QSvgRenderer

from boostpit.ui.style.tokens import TOKENS

_LOG = logging.getLogger(__name__)

DEFAULT_ICON_SIZE: Final = 24
MAX_ICON_SIZE: Final = 256
MAX_CACHE_ENTRIES: Final = 256
MAX_ICON_CACHE_BYTES: Final = 4 * 1024 * 1024
_COLOR_RE: Final = re.compile(r"[0-9A-Fa-f]{6}")
_NAME_RE: Final = re.compile(r"[a-z0-9][a-z0-9-]*")


def icons_dir() -> Path:
    """
    Function: icons_dir
    Description: Returns the directory holding the bundled SVG icons.

    Args:
        None

    Returns:
        Path: ``<package>/assets/icons``.
    """
    return Path(__file__).resolve().parents[2] / "assets" / "icons"


def _discover_icon_names(directory: Path) -> frozenset[str]:
    """
    Function: _discover_icon_names
    Description: Lists the icon names (file stems) available in a directory.

    Args:
        directory (Path): Directory with ``<name>.svg`` files; may be missing.

    Returns:
        frozenset[str]: Valid icon names; empty if the directory does not exist.
    """
    if not directory.is_dir():
        return frozenset()
    return frozenset(p.stem for p in directory.glob("*.svg") if _NAME_RE.fullmatch(p.stem))


ICON_NAMES: Final[frozenset[str]] = _discover_icon_names(icons_dir())


class IconProvider(QQuickImageProvider):
    """
    Class: IconProvider
    Description: Synchronous image provider that renders the bundled single-color SVG icons
        in the requested size and color by replacing ``currentColor``.

    Attributes:
        _directory (Path): Icon directory.
        _svg_cache (dict[str, str]): Raw SVG text per icon name.
        _image_cache (OrderedDict[tuple[str, str, int, int], QImage]): Rendered images in LRU
            order, limited by entry count and by MAX_ICON_CACHE_BYTES.
        _image_bytes (int): Sum of the sizes of the cached images in bytes.
    """

    def __init__(self, directory: Path | None = None) -> None:
        """
        Function: IconProvider.__init__
        Description: Creates the provider for an icon directory.

        Args:
            directory (Path | None): Icon directory; None uses the bundled icons.
        """
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._directory = directory if directory is not None else icons_dir()
        self._names = ICON_NAMES if directory is None else _discover_icon_names(directory)
        self._svg_cache: dict[str, str] = {}
        self._image_cache: OrderedDict[tuple[str, str, int, int], QImage] = OrderedDict()
        self._image_bytes = 0

    def requestImage(  # noqa: N802 - Qt override
        self,
        id: str,
        size: QSize,
        requestedSize: QSize,  # noqa: A002, N803
    ) -> QImage:
        """
        Function: IconProvider.requestImage
        Description: Renders an icon. Unknown names or unreadable files yield a transparent
            1x1 image and a warning instead of an error.

        Args:
            id (str): ``<name>?color=<RRGGBB>``; the color defaults to the primary text color.
            size (QSize): Output size reported to QML (unused in Python bindings).
            requestedSize (QSize): Requested pixel size; invalid sizes fall back to 24x24.

        Returns:
            QImage: The rendered ARGB32 image.
        """
        name, color = self.parse_id(id)
        width, height = self._clamp(requestedSize)
        if name not in self._names:
            _LOG.warning("Unknown icon requested: %r", name)
            return self._empty()
        key = (name, color, width, height)
        cached = self._image_cache.get(key)
        if cached is not None:
            self._image_cache.move_to_end(key)
            return cached
        svg = self._load_svg(name)
        if svg is None:
            return self._empty()
        image = self._render(svg.replace("currentColor", f"#{color}"), width, height, name)
        self._remember(key, image)
        return image

    def _remember(self, key: tuple[str, str, int, int], image: QImage) -> None:
        """
        Function: IconProvider._remember
        Description: Adds a rendered image to the cache and evicts the least recently used
            images while the entry count or the byte limit is exceeded.

        Args:
            key (tuple[str, str, int, int]): Name, color, width and height.
            image (QImage): The rendered image.

        Returns:
            None
        """
        self._image_cache[key] = image
        self._image_bytes += image.sizeInBytes()
        while len(self._image_cache) > 1 and (
            len(self._image_cache) > MAX_CACHE_ENTRIES or self._image_bytes > MAX_ICON_CACHE_BYTES
        ):
            _old_key, old = self._image_cache.popitem(last=False)
            self._image_bytes -= old.sizeInBytes()

    @staticmethod
    def parse_id(image_id: str) -> tuple[str, str]:
        """
        Function: IconProvider.parse_id
        Description: Splits an image id into the icon name and a validated color.

        Args:
            image_id (str): ``<name>?color=<RRGGBB>``.

        Returns:
            tuple[str, str]: Icon name and upper-case "RRGGBB" color; an invalid or missing
                color becomes the primary text color.
        """
        name, _, query = image_id.partition("?")
        values = parse_qs(query).get("color", [])
        color = values[0] if values else ""
        if not _COLOR_RE.fullmatch(color):
            color = TOKENS.color.text_primary[1:]
        return name.strip("/"), color.upper()

    @staticmethod
    def _clamp(requested: QSize) -> tuple[int, int]:
        """
        Function: IconProvider._clamp
        Description: Normalizes the requested size.

        Args:
            requested (QSize): Requested size, possibly invalid.

        Returns:
            tuple[int, int]: Width and height in 1..MAX_ICON_SIZE.
        """
        width = requested.width() if requested.width() > 0 else DEFAULT_ICON_SIZE
        height = requested.height() if requested.height() > 0 else DEFAULT_ICON_SIZE
        return (min(width, MAX_ICON_SIZE), min(height, MAX_ICON_SIZE))

    @staticmethod
    def _empty() -> QImage:
        """
        Function: IconProvider._empty
        Description: Creates the transparent 1x1 fallback image.

        Args:
            None

        Returns:
            QImage: Transparent 1x1 image.
        """
        image = QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        return image

    def _load_svg(self, name: str) -> str | None:
        """
        Function: IconProvider._load_svg
        Description: Reads (and caches) the SVG text of an icon.

        Args:
            name (str): Validated icon name.

        Returns:
            str | None: SVG text, or None if the file cannot be read.
        """
        if name in self._svg_cache:
            return self._svg_cache[name]
        try:
            text = (self._directory / f"{name}.svg").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            _LOG.warning("Icon file unreadable: %s", name)
            return None
        self._svg_cache[name] = text
        return text

    def _render(self, svg: str, width: int, height: int, name: str) -> QImage:
        """
        Function: IconProvider._render
        Description: Rasterizes SVG text into a transparent image.

        Args:
            svg (str): SVG document with a concrete color.
            width (int): Target width in px.
            height (int): Target height in px.
            name (str): Icon name for log messages.

        Returns:
            QImage: Rendered image, or the 1x1 fallback if the SVG is invalid.
        """
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        if not renderer.isValid():
            _LOG.warning("Icon is not valid SVG: %s", name)
            return self._empty()
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            renderer.render(painter)
        finally:
            painter.end()
        return image


def logo_dir() -> Path:
    """
    Function: logo_dir
    Description: Returns the directory holding the bundled logo SVG files.

    Args:
        None

    Returns:
        Path: ``<package>/assets/logo``.
    """
    return Path(__file__).resolve().parents[2] / "assets" / "logo"


class LogoProvider(QQuickImageProvider):
    """
    Class: LogoProvider
    Description: Serves the bundled logo files as ``image://logo/<name>`` (for example
        ``mark``, ``mark-small``, ``wordmark``) in the requested size. The SVGs keep their
        own colors.

    Attributes:
        _directory (Path): Logo directory.
    """

    def __init__(self, directory: Path | None = None) -> None:
        """
        Function: LogoProvider.__init__
        Description: Creates the provider.

        Args:
            directory (Path | None): Logo directory; None uses the bundled logos.
        """
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._directory = directory if directory is not None else logo_dir()

    def requestImage(  # noqa: N802 - Qt override
        self,
        id: str,
        size: QSize,
        requestedSize: QSize,  # noqa: A002, N803
    ) -> QImage:
        """
        Function: LogoProvider.requestImage
        Description: Renders a logo. Unknown names yield a transparent 1x1 image and a warning.

        Args:
            id (str): Logo name without prefix and extension.
            size (QSize): Output size reported to QML (unused in Python bindings).
            requestedSize (QSize): Requested pixel size; invalid sizes fall back to 64x64.

        Returns:
            QImage: The rendered image.
        """
        name = id.partition("?")[0].strip("/")
        width = requestedSize.width() if requestedSize.width() > 0 else 64
        height = requestedSize.height() if requestedSize.height() > 0 else 64
        width, height = min(width, MAX_ICON_SIZE), min(height, MAX_ICON_SIZE)
        path = self._directory / f"boostpit-{name}.svg"
        if not _NAME_RE.fullmatch(name) or not path.is_file():
            _LOG.warning("Unknown logo requested: %r", name)
            return IconProvider._empty()
        renderer = QSvgRenderer(str(path))
        if not renderer.isValid():
            _LOG.warning("Logo is not valid SVG: %s", name)
            return IconProvider._empty()
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            natural = renderer.defaultSize()
            if natural.width() > 0 and natural.height() > 0:
                # Keep the aspect ratio and center the logo in the requested box.
                scale = min(width / natural.width(), height / natural.height())
                w, h = natural.width() * scale, natural.height() * scale
                renderer.render(painter, QRectF((width - w) / 2, (height - h) / 2, w, h))
            else:
                renderer.render(painter)
        finally:
            painter.end()
        return image
