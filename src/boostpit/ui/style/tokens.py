"""Design tokens of the "Racing-Neon" design system (docs/DESIGN.md, section 12.1). Qt-free."""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from typing import Any, Final

FONT_DISPLAY: Final = "Exo 2"
FONT_TEXT: Final = "Inter"
FALLBACK_FAMILIES: Final[tuple[str, ...]] = ("Noto Sans", "DejaVu Sans", "Segoe UI", "sans-serif")

_HEX_RE: Final = re.compile(r"^#[0-9A-Fa-f]{6}$")


@dataclass(frozen=True)
class ColorTokens:
    """
    Class: ColorTokens
    Description: All colors of the design system (DESIGN section 2).

    Attributes:
        bg_base .. danger_600 (str): Colors as "#RRGGBB".
        image_scrim (str): Color of the scrim on preview images.
        image_scrim_alpha (float): Opacity of the scrim.
    """

    bg_base: str = "#0A0E1A"
    bg_surface: str = "#111827"
    bg_card: str = "#172036"
    bg_card_hover: str = "#1D2945"
    bg_overlay: str = "#1A2238"
    bg_input: str = "#0E1424"
    bg_selected: str = "#24345C"
    border_subtle: str = "#26314D"
    border_strong: str = "#6676A0"
    text_primary: str = "#EEF2FF"
    text_secondary: str = "#A7B2CF"
    text_muted: str = "#8591B0"
    text_disabled: str = "#5C6784"
    blue_400: str = "#5A9BFF"
    blue_500: str = "#2F7BFF"
    blue_600: str = "#1E5FE0"
    cyan_400: str = "#38D1FF"
    gold_400: str = "#FFC72C"
    gold_600: str = "#E0A800"
    on_gold: str = "#1A1300"
    success_400: str = "#33D17A"
    warning_400: str = "#FF9F43"
    danger_400: str = "#FF5C6C"
    danger_600: str = "#C4283A"
    image_scrim: str = "#0A0E1A"
    image_scrim_alpha: float = 0.85


@dataclass(frozen=True)
class TypeStyle:
    """
    Class: TypeStyle
    Description: One typography style.

    Attributes:
        family (str): Preferred font family.
        size_px (int): Pixel size.
        weight (int): CSS-like font weight.
        italic (bool): Italic flag.
        letter_spacing_px (float): Additional letter spacing in px.
        uppercase (bool): Whether text is rendered in capitals.
    """

    family: str
    size_px: int
    weight: int
    italic: bool = False
    letter_spacing_px: float = 0.0
    uppercase: bool = False


@dataclass(frozen=True)
class Typography:
    """
    Class: Typography
    Description: The set of named type styles (DESIGN section 3).

    Attributes:
        display .. caption (TypeStyle): The named styles.
    """

    display: TypeStyle = TypeStyle(FONT_DISPLAY, 26, 700, True)
    h1: TypeStyle = TypeStyle(FONT_DISPLAY, 20, 700, True)
    h2: TypeStyle = TypeStyle(FONT_DISPLAY, 16, 600, True)
    card_title: TypeStyle = TypeStyle(FONT_DISPLAY, 15, 600)
    button: TypeStyle = TypeStyle(FONT_DISPLAY, 14, 600)
    body: TypeStyle = TypeStyle(FONT_TEXT, 14, 400)
    body_strong: TypeStyle = TypeStyle(FONT_TEXT, 14, 600)
    small: TypeStyle = TypeStyle(FONT_TEXT, 12, 400)
    caption: TypeStyle = TypeStyle(FONT_DISPLAY, 11, 700, False, 0.5, True)


@dataclass(frozen=True)
class Spacing:
    """
    Class: Spacing
    Description: 4 px spacing grid.

    Attributes:
        xs .. xxl (int): Spacing values in px.
    """

    xs: int = 4
    s: int = 8
    m: int = 12
    l: int = 16  # noqa: E741
    xl: int = 24
    xxl: int = 32


@dataclass(frozen=True)
class Shape:
    """
    Class: Shape
    Description: Shape constants (slant, cuts, radii, borders).

    Attributes:
        slant_deg (float): Slant angle in degrees.
        card_cut_px (int): Size of the card corner cut.
        radius_s (int): Small radius.
        radius_m (int): Medium radius.
        border_px (int): Border width.
        focus_px (int): Focus ring width.
        accent_line_px (int): Accent line height.
    """

    slant_deg: float = 12.0
    card_cut_px: int = 14
    radius_s: int = 4
    radius_m: int = 8
    border_px: int = 1
    focus_px: int = 2
    accent_line_px: int = 3


@dataclass(frozen=True)
class Motion:
    """
    Class: Motion
    Description: Animation durations in milliseconds.

    Attributes:
        fast_ms (int): Hover and switch duration.
        medium_ms (int): Tab underline duration.
        slow_ms (int): CTA speed line duration.
        ambient_ms (int): Header speed line cycle.
    """

    fast_ms: int = 120
    medium_ms: int = 160
    slow_ms: int = 300
    ambient_ms: int = 8000


@dataclass(frozen=True)
class Metrics:
    """
    Class: Metrics
    Description: Fixed component sizes (DESIGN sections 5 and 6).

    Attributes:
        header_h .. min_window_h (int): Sizes in px.
    """

    header_h: int = 56
    toolbar_h: int = 48
    bottom_h: int = 64
    status_h: int = 24
    toolbar_h_compact: int = 44
    bottom_h_compact: int = 56
    control_h: int = 36
    cta_h: int = 44
    chip_h: int = 32
    tab_h: int = 40
    tab_min_w: int = 120
    row_h: int = 36
    card_min_w: int = 216
    card_max_w: int = 300
    card_h: int = 264
    browser_card_h: int = 284
    toggle_w: int = 60
    toggle_h: int = 28
    dialog_max_w: int = 1100
    dialog_max_h: int = 720
    min_window_w: int = 960
    min_window_h: int = 600


@dataclass(frozen=True)
class DesignTokens:
    """
    Class: DesignTokens
    Description: Root container of all design tokens.

    Attributes:
        color (ColorTokens): Colors.
        type (Typography): Type styles.
        space (Spacing): Spacing grid.
        shape (Shape): Shape constants.
        motion (Motion): Animation durations.
        metrics (Metrics): Component sizes.
    """

    color: ColorTokens = ColorTokens()
    type: Typography = Typography()
    space: Spacing = Spacing()
    shape: Shape = Shape()
    motion: Motion = Motion()
    metrics: Metrics = Metrics()


TOKENS: Final = DesignTokens()


@dataclass(frozen=True)
class ContrastRequirement:
    """
    Class: ContrastRequirement
    Description: One required foreground/background contrast pair (DESIGN 2.1).

    Attributes:
        fg (str): ColorTokens field name of the foreground.
        bg (str): ColorTokens field name of the background.
        minimum (float): Required contrast ratio.
        usage (str): Purpose of the pair.
        over (str | None): If set, the background is first composited with its alpha over
            this "#RRGGBB" color (worst case for translucent scrims).
    """

    fg: str
    bg: str
    minimum: float
    usage: str
    over: str | None = None


def _pairs(
    fg: str, backgrounds: tuple[str, ...], minimum: float, usage: str
) -> tuple[ContrastRequirement, ...]:
    """
    Function: _pairs
    Description: Expands one foreground against several backgrounds.

    Args:
        fg (str): Foreground field name.
        backgrounds (tuple[str, ...]): Background field names.
        minimum (float): Required ratio.
        usage (str): Purpose text.

    Returns:
        tuple[ContrastRequirement, ...]: One requirement per background.
    """
    return tuple(ContrastRequirement(fg, bg, minimum, usage) for bg in backgrounds)


_ALL_BG = (
    "bg_base",
    "bg_surface",
    "bg_card",
    "bg_card_hover",
    "bg_overlay",
    "bg_input",
    "bg_selected",
)
_LIGHT_BG = ("bg_surface", "bg_card", "bg_card_hover", "bg_overlay")

CONTRAST_REQUIREMENTS: Final[tuple[ContrastRequirement, ...]] = (
    *_pairs("text_primary", _ALL_BG, 4.5, "text"),
    ContrastRequirement("text_primary", "blue_600", 4.5, "primary button, ON label, selection"),
    ContrastRequirement("text_primary", "danger_600", 4.5, "danger button, INVALID badge"),
    ContrastRequirement(
        "text_primary", "image_scrim", 4.5, "chip on preview image (white worst case)", "#FFFFFF"
    ),
    *_pairs("text_secondary", _ALL_BG, 4.5, "metadata"),
    *_pairs(
        "text_muted",
        ("bg_surface", "bg_card", "bg_card_hover", "bg_overlay", "bg_input"),
        4.5,
        "placeholder, hints",
    ),
    *_pairs("blue_400", _LIGHT_BG, 4.5, "links"),
    *_pairs("gold_400", _LIGHT_BG, 4.5, "gold text, outline button"),
    *_pairs(
        "cyan_400",
        ("bg_base", "bg_surface", "bg_card", "bg_card_hover", "bg_overlay"),
        3.0,
        "focus ring",
    ),
    *_pairs("success_400", _LIGHT_BG, 4.5, "success text"),
    *_pairs("warning_400", _LIGHT_BG, 4.5, "warning text"),
    *_pairs("danger_400", _LIGHT_BG, 4.5, "error text"),
    *_pairs(
        "on_gold",
        ("gold_400", "gold_600", "warning_400", "success_400", "cyan_400"),
        4.5,
        "text on accent surfaces",
    ),
    *_pairs(
        "border_strong",
        ("bg_surface", "bg_card", "bg_input", "bg_overlay"),
        3.0,
        "input, chip and switch borders",
    ),
    *_pairs("blue_500", ("bg_surface", "bg_card"), 3.0, "active card border, progress"),
    *_pairs("blue_400", ("bg_card", "bg_card_hover"), 3.0, "ON switch border"),
    ContrastRequirement("gold_400", "blue_600", 3.0, "gold underline over blue (graphic only)"),
)


def _parse_hex(hex_color: str) -> tuple[int, int, int]:
    """
    Function: _parse_hex
    Description: Parses "#RRGGBB" into integer channels.

    Args:
        hex_color (str): Color string.

    Returns:
        tuple[int, int, int]: Red, green and blue in 0..255.

    Raises:
        ValueError: If the string is not a valid "#RRGGBB" color.
    """
    if not isinstance(hex_color, str) or not _HEX_RE.match(hex_color):
        raise ValueError(f"invalid color {hex_color!r}, expected '#RRGGBB'")
    return (int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16))


def relative_luminance(hex_color: str) -> float:
    """
    Function: relative_luminance
    Description: Computes the WCAG 2.x relative luminance of a color.

    Args:
        hex_color (str): Color as "#RRGGBB".

    Returns:
        float: Luminance in 0.0 .. 1.0.

    Raises:
        ValueError: If the color is invalid.
    """

    def lin(channel: int) -> float:
        """
        Function: relative_luminance.lin
        Description: Linearizes one sRGB channel.

        Args:
            channel (int): Channel value 0..255.

        Returns:
            float: Linear channel value.
        """
        c = channel / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = _parse_hex(hex_color)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(fg: str, bg: str) -> float:
    """
    Function: contrast_ratio
    Description: Computes the symmetric WCAG contrast ratio of two colors.

    Args:
        fg (str): First color as "#RRGGBB".
        bg (str): Second color as "#RRGGBB".

    Returns:
        float: Ratio in 1.0 .. 21.0.

    Raises:
        ValueError: If a color is invalid.
    """
    l1, l2 = relative_luminance(fg), relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def composite(fg: str, alpha: float, bg: str) -> str:
    """
    Function: composite
    Description: Blends a translucent foreground color over an opaque background.

    Args:
        fg (str): Foreground color as "#RRGGBB".
        alpha (float): Foreground opacity, 0.0 .. 1.0.
        bg (str): Background color as "#RRGGBB".

    Returns:
        str: Resulting opaque color as "#RRGGBB".

    Raises:
        ValueError: If a color or the alpha value is invalid.
    """
    if not 0.0 <= alpha <= 1.0:
        raise ValueError(f"alpha out of range: {alpha}")
    f, b = _parse_hex(fg), _parse_hex(bg)
    mixed = (round(fc * alpha + bc * (1 - alpha)) for fc, bc in zip(f, b, strict=True))
    return "#{:02X}{:02X}{:02X}".format(*mixed)


def check_contrasts(tokens: DesignTokens = TOKENS) -> list[str]:
    """
    Function: check_contrasts
    Description: Verifies every pair of CONTRAST_REQUIREMENTS against the given tokens.

    Args:
        tokens (DesignTokens): Tokens to check. Defaults to TOKENS.

    Returns:
        list[str]: One message per violated requirement; empty if all are met.
    """
    problems: list[str] = []
    for req in CONTRAST_REQUIREMENTS:
        fg = getattr(tokens.color, req.fg)
        bg = getattr(tokens.color, req.bg)
        if req.over is not None:
            bg = composite(bg, tokens.color.image_scrim_alpha, req.over)
        ratio = contrast_ratio(fg, bg)
        if ratio < req.minimum:
            problems.append(f"{req.fg} on {req.bg}: {ratio:.2f} < {req.minimum} ({req.usage})")
    return problems


def card_columns(
    width: int, metrics: Metrics = TOKENS.metrics, gap: int = 12, margin: int = 16
) -> tuple[int, int]:
    """
    Function: card_columns
    Description: Computes the card grid for a given content width (DESIGN section 5).

    Args:
        width (int): Available width in px.
        metrics (Metrics): Metrics providing card_min_w and card_max_w.
        gap (int): Gap between cards in px.
        margin (int): Side margin in px.

    Returns:
        tuple[int, int]: Number of columns and card width in px.
    """
    if width < metrics.card_min_w:
        return (1, max(width - 2 * margin, 0))
    inner = width - 2 * margin
    columns = max(1, (inner + gap) // (metrics.card_min_w + gap))
    card_w = min(metrics.card_max_w, (inner - (columns - 1) * gap) // columns)
    return (columns, card_w)


def _camel(name: str) -> str:
    """
    Function: _camel
    Description: Converts snake_case to camelCase, keeping digit groups ("blue_400" -> "blue400").

    Args:
        name (str): snake_case name.

    Returns:
        str: camelCase name.
    """
    head, *rest = name.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def _argb(color: str, alpha: float) -> str:
    """
    Function: _argb
    Description: Builds a QML "#AARRGGBB" color string.

    Args:
        color (str): Color as "#RRGGBB".
        alpha (float): Opacity 0.0 .. 1.0.

    Returns:
        str: Color as "#AARRGGBB".
    """
    return f"#{round(alpha * 255):02X}{color[1:]}"


def to_qml_maps(tokens: DesignTokens = TOKENS) -> dict[str, dict[str, Any]]:
    """
    Function: to_qml_maps
    Description: Converts the tokens into plain camelCase dictionaries for QML.

    Args:
        tokens (DesignTokens): Tokens to convert. Defaults to TOKENS.

    Returns:
        dict[str, dict[str, Any]]: Maps "colors", "metrics" and "typeStyles".
    """
    colors: dict[str, Any] = {}
    for f in fields(tokens.color):
        if f.name == "image_scrim_alpha":
            continue
        value = getattr(tokens.color, f.name)
        if f.name == "image_scrim":
            value = _argb(value, tokens.color.image_scrim_alpha)
        colors[_camel(f.name)] = value
    metrics: dict[str, Any] = {}
    for group in (tokens.metrics, tokens.shape, tokens.motion):
        for f in fields(group):
            metrics[_camel(f.name)] = getattr(group, f.name)
    for f in fields(tokens.space):
        metrics[_camel("space_" + f.name)] = getattr(tokens.space, f.name)
    type_styles: dict[str, Any] = {}
    for f in fields(tokens.type):
        style: TypeStyle = getattr(tokens.type, f.name)
        type_styles[_camel(f.name)] = {
            "family": style.family,
            "pixelSize": style.size_px,
            "weight": style.weight,
            "italic": style.italic,
            "letterSpacing": style.letter_spacing_px,
            "uppercase": style.uppercase,
        }
    return {"colors": colors, "metrics": metrics, "typeStyles": type_styles}
