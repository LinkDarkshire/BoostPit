"""Optional font loading with system fallback (docs/DESIGN.md, sections 3 and 12.3).

The font files (Exo 2, Inter, SIL OFL 1.1) are not part of the repository. They are
fetched by the build script into ``assets/fonts`` and are therefore optional at runtime.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

from PySide6.QtGui import QFontDatabase, QGuiApplication

from crosspatch.ui.style.tokens import FALLBACK_FAMILIES

_LOG = logging.getLogger(__name__)

FONT_FILES: Final[tuple[str, ...]] = (
    "Exo2-SemiBold.ttf",
    "Exo2-SemiBoldItalic.ttf",
    "Exo2-Bold.ttf",
    "Exo2-BoldItalic.ttf",
    "Inter-Regular.ttf",
    "Inter-Medium.ttf",
    "Inter-SemiBold.ttf",
)


def fonts_dir() -> Path:
    """
    Function: fonts_dir
    Description: Returns the directory in which bundled font files are expected.

    Args:
        None

    Returns:
        Path: ``<package>/assets/fonts`` (may not exist).
    """
    return Path(__file__).resolve().parents[2] / "assets" / "fonts"


def load_fonts(directory: Path | None = None) -> tuple[str, ...]:
    """
    Function: load_fonts
    Description: Registers all available font files with Qt. Missing or broken files are
        logged as warnings; this function never raises.

    Args:
        directory (Path | None): Directory with the font files. Defaults to fonts_dir().

    Returns:
        tuple[str, ...]: Sorted, unique font families that were actually loaded.
    """
    if QGuiApplication.instance() is None:
        _LOG.warning("No QGuiApplication yet, fonts not loaded")
        return ()
    base = directory if directory is not None else fonts_dir()
    families: set[str] = set()
    for name in FONT_FILES:
        path = base / name
        try:
            if not path.is_file():
                _LOG.warning("Font file missing, using fallback: %s", path)
                continue
            font_id = QFontDatabase.addApplicationFont(str(path))
        except OSError as exc:
            _LOG.warning("Font file unreadable (%s): %s", exc, path)
            continue
        if font_id < 0:
            _LOG.warning("Qt rejected font file: %s", path)
            continue
        families.update(QFontDatabase.applicationFontFamilies(font_id))
    return tuple(sorted(families))


def resolve_family(preferred: str) -> str:
    """
    Function: resolve_family
    Description: Returns the preferred family if it is available, otherwise the first
        available entry of FALLBACK_FAMILIES (or the last entry as generic default).

    Args:
        preferred (str): Wanted font family.

    Returns:
        str: A family name usable in a font specification.
    """
    if QGuiApplication.instance() is None:
        return FALLBACK_FAMILIES[-1]
    available = set(QFontDatabase.families())
    if preferred in available:
        return preferred
    for family in FALLBACK_FAMILIES:
        if family in available:
            return family
    return FALLBACK_FAMILIES[-1]
