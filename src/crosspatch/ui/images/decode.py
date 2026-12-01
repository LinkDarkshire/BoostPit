"""Safe decoding and scaling of preview images (docs/DESIGN.md section 9.3)."""

from __future__ import annotations

from typing import Final, Literal

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader

from crosspatch.errors import ImageDecodeError

ALLOWED_FORMATS: Final = frozenset({"jpeg", "png", "webp", "gif"})
MAX_PIXELS: Final = 100_000_000


def detect_format(data: bytes) -> str | None:
    """
    Function: detect_format
    Description: Determines the image format from magic bytes in Python so no
        Qt plugin is consulted for unknown or unwanted formats.

    Args:
        data (bytes): Raw image file content.

    Returns:
        str | None: "png", "jpeg", "webp" or "gif", or None if unrecognised.
    """
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    return None


def decode_scaled(
    data: bytes,
    target: QSize,
    *,
    mode: Literal["cover", "contain"] = "cover",
    allocation_limit_mb: int = 64,
) -> QImage:
    """
    Function: decode_scaled
    Description: Decodes an image from memory and scales it without distortion.
        "cover" fills the target and crops the centre (result has exactly the
        target size), "contain" fits the image into the target. Only jpeg, png,
        webp and gif (first frame) are accepted; the format is decided from
        magic bytes in Python and handed fixed to the Qt reader. Safe to call in worker threads.

    Args:
        data (bytes): Raw image file content.
        target (QSize): Wanted size in pixels, both dimensions positive.
        mode (Literal["cover", "contain"]): Scaling mode. Defaults to "cover".
        allocation_limit_mb (int): Qt allocation limit in MiB against
            decompression bombs. Defaults to 64.

    Returns:
        QImage: The decoded and scaled image.

    Raises:
        ImageDecodeError: If the target is invalid, the format is not allowed,
            the data is damaged or the image exceeds the size limits.
    """
    if target.width() <= 0 or target.height() <= 0:
        raise ImageDecodeError("Invalid target size")
    if mode not in ("cover", "contain"):
        raise ImageDecodeError("Invalid scaling mode")
    if not data:
        raise ImageDecodeError("Empty image data")
    fmt = detect_format(data)
    if fmt is None or fmt not in ALLOWED_FORMATS:
        raise ImageDecodeError("Unsupported image format")
    array = QByteArray(data)
    buffer = QBuffer(array)
    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ImageDecodeError("Cannot open image buffer")
    try:
        reader = QImageReader(buffer, QByteArray(fmt.encode("ascii")))
        reader.setDecideFormatFromContent(False)
        reader.setAutoDetectImageFormat(False)
        reader.setAllocationLimit(allocation_limit_mb)
        source = reader.size()
        if source.width() <= 0 or source.height() <= 0:
            raise ImageDecodeError("Image size unknown")
        if source.width() * source.height() > MAX_PIXELS:
            raise ImageDecodeError("Image has too many pixels")
        expand = (
            Qt.AspectRatioMode.KeepAspectRatioByExpanding
            if mode == "cover"
            else Qt.AspectRatioMode.KeepAspectRatio
        )
        scaled_size = source.scaled(target, expand)
        if scaled_size.width() < source.width() and scaled_size.height() < source.height():
            reader.setScaledSize(scaled_size)
        image = reader.read()
        if image.isNull():
            raise ImageDecodeError("Image could not be decoded")
        if image.size() != scaled_size:
            image = image.scaled(
                scaled_size,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        if mode == "cover":
            x = max(0, (image.width() - target.width()) // 2)
            y = max(0, (image.height() - target.height()) // 2)
            image = image.copy(QRect(x, y, target.width(), target.height()))
    finally:
        # Never parented and never connected: no signal/slot lock is taken in worker threads.
        buffer.close()
    return image


def preload_image_plugins() -> None:
    """
    Function: preload_image_plugins
    Description: Writes and reads one 1x1 image per allowed format so that Qt creates its image
        plugin objects in the calling (GUI) thread instead of in a worker thread.

    Args:
        None

    Returns:
        None
    """
    image = QImage(1, 1, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    for fmt in ("png", "jpeg", "gif", "webp"):
        array = QByteArray()
        buffer = QBuffer(array)
        try:
            if buffer.open(QIODevice.OpenModeFlag.WriteOnly):
                image.save(buffer, fmt.upper())  # type: ignore[call-overload]
            buffer.close()
            if array.isEmpty():
                continue  # plugin not installed
            reader_buffer = QBuffer(array)
            try:
                if reader_buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                    QImageReader(reader_buffer, QByteArray(fmt.encode("ascii"))).read()
            finally:
                reader_buffer.close()
        finally:
            buffer.close()
