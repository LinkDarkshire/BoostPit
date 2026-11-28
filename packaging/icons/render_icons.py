"""
Renders the CrossPatch app icons (PNG set and Windows ICO) from the logo SVGs.

Uses only PySide6/QtSvg (offscreen, no display needed). Usage:

    python packaging/icons/render_icons.py
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "src" / "crosspatch" / "assets"
LOGO_DIR = ASSETS / "logo"
MARK_SVG = LOGO_DIR / "crosspatch-mark.svg"
MARK_SMALL_SVG = LOGO_DIR / "crosspatch-mark-small.svg"
# Generated rasters are build outputs: written to build/, never committed (ADR-030).
ICON_DIR = ROOT / "build" / "icons" / "hicolor"
PNG_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
SMALL_MAX = 24  # sizes up to this use the simplified mark without speed lines


def render_svg(svg: Path, width: int, height: int) -> QImage:
    """
    Function: render_svg
    Description: Renders an SVG file into a transparent ARGB image.

    Args:
        svg (Path): SVG file to render.
        width (int): Target width in pixels.
        height (int): Target height in pixels.

    Returns:
        QImage: The rendered image (Format_ARGB32).

    Raises:
        ValueError: If the SVG cannot be loaded.
    """
    renderer = QSvgRenderer(str(svg))
    if not renderer.isValid():
        raise ValueError(f"invalid SVG: {svg}")
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    return image


def render_mark(size: int) -> QImage:
    """
    Function: render_mark
    Description: Renders the logo mark at a square size, choosing the
        simplified variant for very small sizes.

    Args:
        size (int): Edge length in pixels.

    Returns:
        QImage: The rendered mark.
    """
    svg = MARK_SMALL_SVG if size <= SMALL_MAX else MARK_SVG
    return render_svg(svg, size, size)


def image_to_png_bytes(image: QImage) -> bytes:
    """
    Function: image_to_png_bytes
    Description: Encodes an image as PNG in memory.

    Args:
        image (QImage): Image to encode.

    Returns:
        bytes: PNG data.

    Raises:
        OSError: If encoding fails.
    """
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    ok = image.save(buffer, "PNG")
    buffer.close()
    if not ok:
        raise OSError("PNG encoding failed")
    return bytes(data.data())


def build_ico(pngs: dict[int, bytes]) -> bytes:
    """
    Function: build_ico
    Description: Builds a multi-size Windows ICO container with PNG-compressed
        entries (Qt's ICO writer stores only one image per file).

    Args:
        pngs (dict[int, bytes]): Mapping of square size (1-256) to PNG data.

    Returns:
        bytes: The ICO file content.

    Raises:
        ValueError: If no image is given or a size is outside 1-256.
    """
    if not pngs:
        raise ValueError("no images for ICO")
    if any(not 1 <= size <= 256 for size in pngs):
        raise ValueError("ICO sizes must be within 1-256")
    sizes = sorted(pngs)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    payload = b""
    for size in sizes:
        data = pngs[size]
        dim = 0 if size == 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        payload += data
        offset += len(data)
    return header + entries + payload


def render_all(
    icon_dir: Path = ICON_DIR,
    assets_dir: Path = ROOT / "build" / "icons",
    logo_dir: Path = ROOT / "build" / "icons",
) -> list[Path]:
    """
    Function: render_all
    Description: Writes the hicolor PNG set, the window-icon PNG and the ICO.

    Args:
        icon_dir (Path): Root of the hicolor tree for the PNG set.
        assets_dir (Path): Directory receiving crosspatch.ico.
        logo_dir (Path): Directory receiving crosspatch-256.png.

    Returns:
        list[Path]: All written files.
    """
    written: list[Path] = []
    pngs: dict[int, bytes] = {}
    for size in sorted(set(PNG_SIZES) | set(ICO_SIZES)):
        pngs[size] = image_to_png_bytes(render_mark(size))
    for size in PNG_SIZES:
        target = icon_dir / f"{size}x{size}" / "apps" / "crosspatch.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(pngs[size])
        written.append(target)
    window_icon = logo_dir / "crosspatch-256.png"
    window_icon.parent.mkdir(parents=True, exist_ok=True)
    window_icon.write_bytes(pngs[256])
    written.append(window_icon)
    ico = assets_dir / "crosspatch.ico"
    ico.parent.mkdir(parents=True, exist_ok=True)
    ico.write_bytes(build_ico({s: pngs[s] for s in ICO_SIZES}))
    written.append(ico)
    return written


def main(argv: list[str] | None = None) -> int:
    """
    Function: main
    Description: Command line entry point; renders all icon files.

    Args:
        argv (list[str] | None): Arguments without the program name.

    Returns:
        int: Process exit code (0 on success).
    """
    argparse.ArgumentParser(description="Render CrossPatch icons from SVG.").parse_args(argv)
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    for path in render_all():
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
