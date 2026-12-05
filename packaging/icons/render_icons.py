"""
Renders the BoostPit app icons (PNG set and Windows ICO) from the logo SVGs.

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

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageWriter, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))  # APP_ID without installing the package

from boostpit.constants import APP_ID  # noqa: E402

ASSETS = ROOT / "src" / "boostpit" / "assets"
LOGO_DIR = ASSETS / "logo"
MARK_SVG = LOGO_DIR / "boostpit-mark.svg"
MARK_SMALL_SVG = LOGO_DIR / "boostpit-mark-small.svg"
WORDMARK_SVG = LOGO_DIR / "boostpit-wordmark.svg"
LOGO_SVG = LOGO_DIR / "boostpit-logo.svg"
WORDMARK_HEIGHTS = (64, 96, 128)  # roughly 100 %, 150 % and 200 % of a 64 px header logo
# Generated rasters are build outputs: written to build/, never committed (ADR-030).
ICON_DIR = ROOT / "build" / "icons" / "hicolor"
UI_ICON_DIR = ASSETS / "icons"
SHEET_PATH = ROOT / "build" / "icons" / "icons-contact-sheet.png"
SHEET_FG = "#EEF2FF"  # text_primary
SHEET_BG = "#111827"  # bg_surface
SHEET_COLUMNS = 8
SHEET_ICON = 24
PNG_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
SMALL_MAX = 24  # sizes up to this use the simplified mark (6 gear teeth, no speed chevrons)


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


def render_wordmarks(out_dir: Path = ROOT / "build" / "icons") -> list[Path]:
    """
    Function: render_wordmarks
    Description: Renders the BoostPit wordmark and the combined logo as PNG previews
        at three heights (100/150/200 percent) into the build directory.

    Args:
        out_dir (Path): Directory receiving boostpit-<name>-<height>.png files.

    Returns:
        list[Path]: All written files.

    Raises:
        ValueError: If one of the SVGs is invalid.
        OSError: If a PNG cannot be encoded or written.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, svg in (("wordmark", WORDMARK_SVG), ("logo", LOGO_SVG)):
        probe = QSvgRenderer(str(svg))
        if not probe.isValid():
            raise ValueError(f"invalid SVG: {svg}")
        ratio = probe.defaultSize().width() / probe.defaultSize().height()
        for height in WORDMARK_HEIGHTS:
            target = out_dir / f"boostpit-{name}-{height}.png"
            target.write_bytes(image_to_png_bytes(render_svg(svg, round(height * ratio), height)))
            written.append(target)
    return written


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
    ok = QImageWriter(buffer, QByteArray(b"PNG")).write(image)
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
        assets_dir (Path): Directory receiving boostpit.ico.
        logo_dir (Path): Directory receiving boostpit-256.png.

    Returns:
        list[Path]: All written files.
    """
    written: list[Path] = []
    pngs: dict[int, bytes] = {}
    for size in sorted(set(PNG_SIZES) | set(ICO_SIZES)):
        pngs[size] = image_to_png_bytes(render_mark(size))
    for size in PNG_SIZES:
        target = icon_dir / f"{size}x{size}" / "apps" / f"{APP_ID}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(pngs[size])
        written.append(target)
    window_icon = logo_dir / "boostpit-256.png"
    window_icon.parent.mkdir(parents=True, exist_ok=True)
    window_icon.write_bytes(pngs[256])
    written.append(window_icon)
    ico = assets_dir / "boostpit.ico"
    ico.parent.mkdir(parents=True, exist_ok=True)
    ico.write_bytes(build_ico({s: pngs[s] for s in ICO_SIZES}))
    written.append(ico)
    return written


def render_contact_sheet(icon_dir: Path = UI_ICON_DIR, target: Path = SHEET_PATH) -> Path:
    """
    Function: render_contact_sheet
    Description: Renders all UI icons at 24 px (text_primary on bg_surface) with
        their names into one PNG for visual review.

    Args:
        icon_dir (Path): Directory containing the icon SVGs.
        target (Path): Output PNG path.

    Returns:
        Path: The written PNG path.

    Raises:
        ValueError: If the directory holds no SVG or an SVG is invalid.
        OSError: If the PNG cannot be encoded or written.
    """
    svgs = sorted(icon_dir.glob("*.svg"))
    if not svgs:
        raise ValueError(f"no icons in {icon_dir}")
    cell_w, cell_h = 132, 52
    rows = -(-len(svgs) // SHEET_COLUMNS)
    sheet = QImage(cell_w * SHEET_COLUMNS, cell_h * rows, QImage.Format.Format_ARGB32)
    sheet.fill(QColor(SHEET_BG))
    painter = QPainter(sheet)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(SHEET_FG))
    for index, svg in enumerate(svgs):
        x = (index % SHEET_COLUMNS) * cell_w
        y = (index // SHEET_COLUMNS) * cell_h
        recolored = svg.read_text(encoding="utf-8").replace("currentColor", SHEET_FG)
        renderer = QSvgRenderer(recolored.encode("utf-8"))
        if not renderer.isValid():
            raise ValueError(f"invalid SVG: {svg}")
        renderer.render(
            painter,
            QRectF(x + (cell_w - SHEET_ICON) / 2, y + 6, SHEET_ICON, SHEET_ICON),
        )
        painter.drawText(QRectF(x, y + 32, cell_w, 16), int(Qt.AlignmentFlag.AlignCenter), svg.stem)
    painter.end()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(image_to_png_bytes(sheet))
    return target


def main(argv: list[str] | None = None) -> int:
    """
    Function: main
    Description: Command line entry point; renders all icon files.

    Args:
        argv (list[str] | None): Arguments without the program name.

    Returns:
        int: Process exit code (0 on success).
    """
    parser = argparse.ArgumentParser(description="Render BoostPit icons from SVG.")
    parser.add_argument(
        "--contact-sheet",
        type=Path,
        default=None,
        help="only write the UI icon contact sheet to this PNG path",
    )
    args = parser.parse_args(argv)
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    if args.contact_sheet is not None:
        print(render_contact_sheet(target=args.contact_sheet))
        return 0
    for path in [*render_all(), *render_wordmarks()]:
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
