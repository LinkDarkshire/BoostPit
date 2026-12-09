"""Performance profile model (Qt-free): switches S1-S6, S8, S9, presets, Steam Deck detection.

ARCHITEKTUR 17.2a, ANFORDERUNGEN 3.11 (FA-86 to FA-89). The configuration key is
``performance``::

    {"user_chosen": true, "profile": "balanced", "overrides": {"animations": "reduced"}}

``profile`` is the preset the user started from, ``overrides`` holds only the switches that
differ from it. Without ``user_chosen`` the profile is picked automatically at every start.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal

_LOG = logging.getLogger(__name__)

PERFORMANCE_KEY: Final = "performance"
LEGACY_REDUCE_KEY: Final = "reduce_animations"
DMI_DIR: Final = Path("/sys/devices/virtual/dmi/id")
DECK_VENDOR: Final = "Valve"
DECK_PRODUCTS: Final = frozenset({"Jupiter", "Galileo"})
MAX_PARALLEL_TASKS: Final = 8
MIB: Final = 1024 * 1024

Animations = Literal["reduced", "on"]
Effects = Literal["reduced", "on"]
HomeHighlights = Literal["on_click", "automatic"]
AudioPlayer = Literal["system", "builtin"]


class ProfileName(StrEnum):
    """
    Class: ProfileName
    Description: Name of a performance profile.

    Attributes:
        LIGHT: Low resource use (Steam Deck default).
        BALANCED: Default profile.
        FULL: Everything on.
        CUSTOM: Individual switches differ from every preset.
    """

    LIGHT = "light"
    BALANCED = "balanced"
    FULL = "full"
    CUSTOM = "custom"


@dataclass(frozen=True)
class ProfileSettings:
    """
    Class: ProfileSettings
    Description: Values of all profile switches.

    Attributes:
        animations (Animations): S1, "reduced" or "on".
        preload_screens (int): S2, look-ahead in screen heights (0, 1, 2).
        preload_next_page (bool): S2, preload the next browser page (Full only).
        gallery_neighbours (int): S2, preloaded neighbour images of the gallery (0, 1, 2).
        image_cache_mb (int): S3, in-memory image cache in MiB (icons included).
        auto_mod_update_check (bool): S4, automatic mod update check at start.
        parallel_tasks (int): S5, parallel image, decode and scan tasks.
        visual_effects (Effects): S6, "reduced" or "on".
        home_highlights (HomeHighlights): S8, "on_click" or "automatic".
        audio_player (AudioPlayer): S9, "system" or "builtin".
    """

    animations: Animations
    preload_screens: int
    preload_next_page: bool
    gallery_neighbours: int
    image_cache_mb: int
    auto_mod_update_check: bool
    parallel_tasks: int
    visual_effects: Effects
    home_highlights: HomeHighlights
    audio_player: AudioPlayer


def _full_parallel() -> int:
    """
    Function: _full_parallel
    Description: Computes S5 for the Full profile: number of CPU cores, at most 8.

    Args:
        None

    Returns:
        int: min(cpu count, 8); 4 cores are assumed if the count is unknown.
    """
    return min(os.cpu_count() or 4, MAX_PARALLEL_TASKS)


PRESETS: Final[Mapping[ProfileName, ProfileSettings]] = {
    ProfileName.LIGHT: ProfileSettings(
        animations="reduced",
        preload_screens=0,
        preload_next_page=False,
        gallery_neighbours=0,
        image_cache_mb=32,
        auto_mod_update_check=False,
        parallel_tasks=2,
        visual_effects="reduced",
        home_highlights="on_click",
        audio_player="system",
    ),
    ProfileName.BALANCED: ProfileSettings(
        animations="on",
        preload_screens=1,
        preload_next_page=False,
        gallery_neighbours=1,
        image_cache_mb=64,
        auto_mod_update_check=True,
        parallel_tasks=4,
        visual_effects="on",
        home_highlights="automatic",
        audio_player="builtin",
    ),
    ProfileName.FULL: ProfileSettings(
        animations="on",
        preload_screens=2,
        preload_next_page=True,
        gallery_neighbours=2,
        image_cache_mb=128,
        auto_mod_update_check=True,
        parallel_tasks=_full_parallel(),
        visual_effects="on",
        home_highlights="automatic",
        audio_player="builtin",
    ),
}

_CHOICES: Final[Mapping[str, tuple[str, ...]]] = {
    "animations": ("reduced", "on"),
    "visual_effects": ("reduced", "on"),
    "home_highlights": ("on_click", "automatic"),
    "audio_player": ("system", "builtin"),
}
_INT_RANGES: Final[Mapping[str, tuple[int, int]]] = {
    "preload_screens": (0, 2),
    "gallery_neighbours": (0, 2),
    "image_cache_mb": (8, 1024),
    "parallel_tasks": (1, 32),
}
_BOOLS: Final = frozenset({"preload_next_page", "auto_mod_update_check"})
SWITCH_KEYS: Final = tuple(f.name for f in fields(ProfileSettings))
_PRESET_ORDER: Final = (ProfileName.BALANCED, ProfileName.LIGHT, ProfileName.FULL)


@dataclass(frozen=True)
class ResolvedProfile:
    """
    Class: ResolvedProfile
    Description: The effective profile of a configuration.

    Attributes:
        name (ProfileName): CUSTOM if the values differ from every preset.
        settings (ProfileSettings): The effective switch values.
        auto_selected (bool): True if the app picked the profile (FA-88).
        base (ProfileName): Preset the values were derived from (never CUSTOM).
    """

    name: ProfileName
    settings: ProfileSettings
    auto_selected: bool
    base: ProfileName = ProfileName.BALANCED


def is_steam_deck(*, dmi_dir: Path = DMI_DIR, environ: Mapping[str, str] | None = None) -> bool:
    """
    Function: is_steam_deck
    Description: Detects a Steam Deck (LCD or OLED) from the DMI board data, or from the
        environment variable SteamDeck=1.

    Args:
        dmi_dir (Path): Folder with board_vendor and product_name (a fixture in tests).
        environ (Mapping[str, str] | None): Environment; None uses os.environ.

    Returns:
        bool: True on a Steam Deck. Read errors yield False; never raises.
    """
    try:
        env = os.environ if environ is None else environ
        if env.get("SteamDeck") == "1":
            return True
        vendor = (dmi_dir / "board_vendor").read_text(encoding="utf-8", errors="replace").strip()
        product = (dmi_dir / "product_name").read_text(encoding="utf-8", errors="replace").strip()
        return vendor == DECK_VENDOR and product in DECK_PRODUCTS
    except Exception:  # noqa: BLE001 - contract: never raises
        _LOG.debug("Steam Deck detection failed", exc_info=True)
        return False


def _valid(key: str, value: object) -> bool:
    """
    Function: _valid
    Description: Checks a switch value against the allowed values of its key.

    Args:
        key (str): Switch name (a ProfileSettings field).
        value (object): Candidate value.

    Returns:
        bool: True if the value is allowed. Booleans never count as integers.
    """
    if key in _CHOICES:
        return isinstance(value, str) and value in _CHOICES[key]
    if key in _BOOLS:
        return isinstance(value, bool)
    if key in _INT_RANGES:
        low, high = _INT_RANGES[key]
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    return False


def _apply_overrides(base: ProfileSettings, overrides: object) -> ProfileSettings:
    """
    Function: _apply_overrides
    Description: Overlays stored switch values on a preset; unknown keys and invalid values
        are ignored with a warning (the preset value stays).

    Args:
        base (ProfileSettings): The preset.
        overrides (object): Stored mapping of switch name to value (anything else is ignored).

    Returns:
        ProfileSettings: The merged settings.
    """
    if not isinstance(overrides, Mapping):
        if overrides:
            _LOG.warning("Ignoring invalid performance overrides")
        return base
    valid: dict[str, Any] = {}
    for key, value in overrides.items():
        if key in SWITCH_KEYS and _valid(key, value):
            valid[key] = value
        else:
            _LOG.warning("Ignoring invalid performance switch %r", key)
    return replace(base, **valid)


def _name_for(settings: ProfileSettings, preferred: ProfileName) -> ProfileName:
    """
    Function: _name_for
    Description: Finds the preset that equals the settings.

    Args:
        settings (ProfileSettings): Effective settings.
        preferred (ProfileName): Preset checked first (the base).

    Returns:
        ProfileName: The matching preset, or CUSTOM.
    """
    for name in (preferred, *_PRESET_ORDER):
        if name in PRESETS and PRESETS[name] == settings:
            return name
    return ProfileName.CUSTOM


def _perf_section(cfg: Mapping[str, Any]) -> Mapping[str, Any]:
    """
    Function: _perf_section
    Description: Returns the "performance" section of a configuration, or an empty mapping if
        it is missing or not a mapping.

    Args:
        cfg (Mapping[str, Any]): Configuration.

    Returns:
        Mapping[str, Any]: The section.
    """
    section = cfg.get(PERFORMANCE_KEY)
    return section if isinstance(section, Mapping) else {}


def _default_name(steam_deck: bool) -> ProfileName:
    """
    Function: _default_name
    Description: Returns the automatic profile (FA-88).

    Args:
        steam_deck (bool): Whether a Steam Deck was detected.

    Returns:
        ProfileName: LIGHT on a Steam Deck, otherwise BALANCED.
    """
    return ProfileName.LIGHT if steam_deck else ProfileName.BALANCED


def resolve(cfg: Mapping[str, Any], *, steam_deck: bool) -> ResolvedProfile:
    """
    Function: resolve
    Description: Computes the effective profile of a configuration. Without a user choice the
        default profile applies (Light on a Steam Deck, otherwise Balanced); an old
        reduce_animations=true setting becomes S1 "reduced" (FA-87). Never mutates cfg.

    Args:
        cfg (Mapping[str, Any]): Configuration with the optional "performance" section.
        steam_deck (bool): Result of the Steam Deck detection.

    Returns:
        ResolvedProfile: The effective profile. Invalid stored values fall back to the preset
            value with a warning; never raises.
    """
    section = _perf_section(cfg)
    if section.get("user_chosen") is True:
        try:
            base = ProfileName(str(section.get("profile")))
        except ValueError:
            base = ProfileName.CUSTOM
        if base not in PRESETS:
            _LOG.warning("Unknown performance profile %r", section.get("profile"))
            base = _default_name(steam_deck)
        settings = _apply_overrides(PRESETS[base], section.get("overrides"))
        return ResolvedProfile(_name_for(settings, base), settings, False, base)
    base = _default_name(steam_deck)
    settings = PRESETS[base]
    if cfg.get(LEGACY_REDUCE_KEY) is True:
        settings = replace(settings, animations="reduced")
        name = _name_for(settings, base)
        return ResolvedProfile(name, settings, name != ProfileName.CUSTOM, base)
    return ResolvedProfile(base, settings, True, base)


def _store(cfg: dict[str, Any], base: ProfileName, settings: ProfileSettings) -> ResolvedProfile:
    """
    Function: _store
    Description: Writes a user choice into the configuration and drops the legacy key.

    Args:
        cfg (dict[str, Any]): Configuration to change.
        base (ProfileName): Preset the settings derive from.
        settings (ProfileSettings): The effective settings.

    Returns:
        ResolvedProfile: The stored profile (user chosen).
    """
    reference = asdict(PRESETS[base])
    overrides = {k: v for k, v in asdict(settings).items() if v != reference[k]}
    cfg[PERFORMANCE_KEY] = {"user_chosen": True, "profile": base.value, "overrides": overrides}
    cfg.pop(LEGACY_REDUCE_KEY, None)
    return ResolvedProfile(_name_for(settings, base), settings, False, base)


def choose_profile(cfg: dict[str, Any], name: ProfileName) -> ResolvedProfile:
    """
    Function: choose_profile
    Description: Applies a preset: sets all switches and marks the profile as chosen by the
        user.

    Args:
        cfg (dict[str, Any]): Configuration to change.
        name (ProfileName): LIGHT, BALANCED or FULL.

    Returns:
        ResolvedProfile: The new profile.

    Raises:
        ValueError: If name is CUSTOM (custom only arises from single switches).
    """
    if name not in PRESETS:
        raise ValueError(f"Cannot choose profile {name!s}")
    return _store(cfg, name, PRESETS[name])


def set_switch(
    cfg: dict[str, Any], key: str, value: object, *, steam_deck: bool | None = None
) -> ResolvedProfile:
    """
    Function: set_switch
    Description: Changes one switch; the profile becomes "custom" if the value differs from
        the preset. The choice is marked as made by the user.

    Args:
        cfg (dict[str, Any]): Configuration to change.
        key (str): Switch name (a ProfileSettings field).
        value (object): New value.
        steam_deck (bool | None): Detection result for the automatic base profile; None runs
            the detection.

    Returns:
        ResolvedProfile: The new profile.

    Raises:
        ValueError: If the key is unknown or the value is not allowed for it.
    """
    if key not in SWITCH_KEYS:
        raise ValueError(f"Unknown performance switch {key!r}")
    if not _valid(key, value):
        raise ValueError(f"Invalid value {value!r} for performance switch {key!r}")
    current = resolve(cfg, steam_deck=is_steam_deck() if steam_deck is None else steam_deck)
    changes: dict[str, Any] = {key: value}
    return _store(cfg, current.base, replace(current.settings, **changes))


def to_qml_map(profile: ResolvedProfile) -> dict[str, Any]:
    """
    Function: to_qml_map
    Description: Converts a profile into the camelCase map that QML reads as App.Profile.

    Args:
        profile (ResolvedProfile): The effective profile.

    Returns:
        dict[str, Any]: Map with name, autoSelected, all switches in camelCase, and the
            derived flags reducedMotion and reducedEffects.
    """
    s = profile.settings
    return {
        "name": profile.name.value,
        "autoSelected": profile.auto_selected,
        "animations": s.animations,
        "reducedMotion": s.animations == "reduced",
        "preloadScreens": s.preload_screens,
        "preloadNextPage": s.preload_next_page,
        "galleryNeighbours": s.gallery_neighbours,
        "imageCacheMb": s.image_cache_mb,
        "autoModUpdateCheck": s.auto_mod_update_check,
        "parallelTasks": s.parallel_tasks,
        "visualEffects": s.visual_effects,
        "reducedEffects": s.visual_effects == "reduced",
        "homeHighlights": s.home_highlights,
        "audioPlayer": s.audio_player,
    }
