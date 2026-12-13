"""Reading and writing of a mod's info.json including category and GameBanana origin."""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from boostpit.errors import ModInfoError
from boostpit.gamebanana.models import GBItemDetail

logger = logging.getLogger(__name__)

ModType = Literal["pak", "ue4ss-script", "ue4ss-logic"]
ModSource = Literal["gamebanana", "nexus", "local"]
UNCATEGORIZED = "Uncategorized"
INFO_FILE_NAME = "info.json"
MAX_INFO_SIZE = 1024 * 1024

_MOD_TYPES: tuple[str, ...] = ("pak", "ue4ss-script", "ue4ss-logic")
_MOD_SOURCES: tuple[str, ...] = ("gamebanana", "nexus", "local")
_GB_HOSTS = frozenset({"gamebanana.com", "www.gamebanana.com"})
_KNOWN_KEYS = frozenset(
    {"name", "version", "author", "mod_page", "mod_type", "category", "gb", "source", "nexus"}
)


@dataclass
class ModCategory:
    """
    Class: ModCategory
    Description: Category of a mod, either taken from GameBanana or set manually.

    Attributes:
        id (int | None): GameBanana category id, None for manual categories.
        name (str): Category name.
        root_id (int | None): Id of the root (super) category.
        root_name (str | None): Name of the root (super) category.
        item_type (str): GameBanana item type, e.g. "Mod" or "Sound".
        source (str): "gamebanana", "nexus" or "manual".
    """

    id: int | None
    name: str
    root_id: int | None = None
    root_name: str | None = None
    item_type: str = "Mod"
    source: Literal["gamebanana", "nexus", "manual"] = "manual"

    @property
    def group_name(self) -> str:
        """
        Function: ModCategory.group_name
        Description: Name used for filtering and grouping (root category if known).

        Args:
            None

        Returns:
            str: root_name if set, otherwise name.
        """
        return self.root_name or self.name


@dataclass
class GBOrigin:
    """
    Class: GBOrigin
    Description: Records which GameBanana item and file a mod was installed from.

    Attributes:
        item_type (str): GameBanana item type.
        item_id (int): GameBanana item id.
        file_id (int | None): Id of the installed file.
        file_name (str | None): Name of the installed file.
        file_date (int | None): Upload timestamp of the file (Unix seconds).
        installed_at (str | None): ISO 8601 installation time.
    """

    item_type: str
    item_id: int
    file_id: int | None = None
    file_name: str | None = None
    file_date: int | None = None
    installed_at: str | None = None


@dataclass
class NexusOrigin:
    """
    Class: NexusOrigin
    Description: Records which Nexus Mods item and file a mod was installed from
        (data model only, prepared for v1.3).

    Attributes:
        game_domain (str): Nexus game domain.
        mod_id (int): Nexus mod id.
        file_id (int | None): Id of the installed file.
        file_name (str | None): Name of the installed file.
        version (str | None): Version of the installed file.
        file_date (int | None): Upload timestamp of the file (Unix seconds).
        installed_at (str | None): ISO 8601 installation time.
    """

    game_domain: str
    mod_id: int
    file_id: int | None = None
    file_name: str | None = None
    version: str | None = None
    file_date: int | None = None
    installed_at: str | None = None


@dataclass
class ModInfo:
    """
    Class: ModInfo
    Description: Content of a mod's info.json.

    Attributes:
        folder_name (str): Name of the mod folder.
        name (str): Display name.
        version (str): Mod version.
        author (str): Mod author.
        mod_page (str): URL of the mod page.
        mod_type (ModType): "pak", "ue4ss-script" or "ue4ss-logic".
        category (ModCategory | None): Category, None if uncategorized.
        gb (GBOrigin | None): GameBanana origin, None for manual installs.
        source (ModSource): Origin of the mod; derived for old files without "source".
        source_stored (bool): True if "source" is written to info.json (set by the
            installer or already present in the file); old files stay untouched.
        nexus (NexusOrigin | None): Nexus origin, None if absent or malformed.
        valid (bool): False if info.json is damaged.
        error (str | None): Reason when valid is False.
        extra (dict[str, Any]): All other keys, passed through unchanged.
    """

    folder_name: str
    name: str
    version: str = "1.0"
    author: str = "Unknown"
    mod_page: str = ""
    mod_type: ModType = "pak"
    category: ModCategory | None = None
    gb: GBOrigin | None = None
    source: ModSource = "local"
    source_stored: bool = False
    nexus: NexusOrigin | None = None
    valid: bool = True
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def detect_mod_type(mod_dir: Path) -> ModType:
    """
    Function: detect_mod_type
    Description: Detects the mod type from the folder layout.

    Args:
        mod_dir (Path): The mod folder.

    Returns:
        ModType: "ue4ss-logic" if LogicMods/ exists, "ue4ss-script" if Scripts/
            exists, otherwise "pak".
    """
    if (mod_dir / "LogicMods").is_dir():
        return "ue4ss-logic"
    if (mod_dir / "Scripts").is_dir():
        return "ue4ss-script"
    return "pak"


def _opt_int(value: Any) -> int | None:
    """
    Function: _opt_int
    Description: Converts a JSON value to int if it is a real integer.

    Args:
        value (Any): Raw JSON value.

    Returns:
        int | None: The integer, or None for anything else (bool included).
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _opt_str(value: Any) -> str | None:
    """
    Function: _opt_str
    Description: Returns the value if it is a string.

    Args:
        value (Any): Raw JSON value.

    Returns:
        str | None: The string, or None for anything else.
    """
    return value if isinstance(value, str) else None


def _str_or(value: Any, default: str) -> str:
    """
    Function: _str_or
    Description: Returns the value if it is a string, otherwise the default.

    Args:
        value (Any): Raw JSON value.
        default (str): Fallback.

    Returns:
        str: The string or the default.
    """
    return value if isinstance(value, str) else default


def _parse_category(raw: Any) -> ModCategory | None:
    """
    Function: _parse_category
    Description: Builds a ModCategory from the info.json "category" object.

    Args:
        raw (Any): Raw JSON value.

    Returns:
        ModCategory | None: The category, or None if raw is malformed.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
        return None
    source = raw.get("source")
    return ModCategory(
        id=_opt_int(raw.get("id")),
        name=raw["name"],
        root_id=_opt_int(raw.get("root_id")),
        root_name=_opt_str(raw.get("root_name")),
        item_type=_opt_str(raw.get("item_type")) or "Mod",
        source=cast(Literal["gamebanana", "nexus"], source)
        if source in ("gamebanana", "nexus")
        else "manual",
    )


def _parse_gb(raw: Any) -> GBOrigin | None:
    """
    Function: _parse_gb
    Description: Builds a GBOrigin from the info.json "gb" object.

    Args:
        raw (Any): Raw JSON value.

    Returns:
        GBOrigin | None: The origin, or None if raw is malformed.
    """
    if not isinstance(raw, dict):
        return None
    item_id = _opt_int(raw.get("item_id"))
    if item_id is None:
        return None
    return GBOrigin(
        item_type=_opt_str(raw.get("item_type")) or "Mod",
        item_id=item_id,
        file_id=_opt_int(raw.get("file_id")),
        file_name=_opt_str(raw.get("file_name")),
        file_date=_opt_int(raw.get("file_date")),
        installed_at=_opt_str(raw.get("installed_at")),
    )


def _parse_nexus(raw: Any) -> NexusOrigin | None:
    """
    Function: _parse_nexus
    Description: Builds a NexusOrigin from the info.json "nexus" object.

    Args:
        raw (Any): Raw JSON value.

    Returns:
        NexusOrigin | None: The origin, or None if raw is malformed (wrong types,
            missing game_domain or mod_id).
    """
    if not isinstance(raw, dict):
        return None
    game_domain = raw.get("game_domain")
    mod_id = _opt_int(raw.get("mod_id"))
    if not isinstance(game_domain, str) or not game_domain or mod_id is None:
        return None
    return NexusOrigin(
        game_domain=game_domain,
        mod_id=mod_id,
        file_id=_opt_int(raw.get("file_id")),
        file_name=_opt_str(raw.get("file_name")),
        version=_opt_str(raw.get("version")),
        file_date=_opt_int(raw.get("file_date")),
        installed_at=_opt_str(raw.get("installed_at")),
    )


def _is_gb_page(url: Any) -> bool:
    """
    Function: _is_gb_page
    Description: Checks whether a mod page URL has a GameBanana host.

    Args:
        url (Any): Raw mod_page value.

    Returns:
        bool: True only for http(s) URLs whose host is gamebanana.com or
            www.gamebanana.com, without "@" or backslash in the authority and
            with no port or port 80/443. Never raises.
    """
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        port = parts.port
    except ValueError:
        return False
    if "@" in parts.netloc or "\\" in parts.netloc:
        return False
    return parts.scheme in ("http", "https") and host in _GB_HOSTS and port in (None, 80, 443)


def resolve_source(raw: Mapping[str, Any]) -> ModSource:
    """
    Function: resolve_source
    Description: Determines the origin of a mod from raw info.json data (FA-62).
        Order: valid explicit "source", "gb" block, GameBanana host in "mod_page",
        "nexus" block, otherwise local.

    Args:
        raw (Mapping[str, Any]): Raw info.json content.

    Returns:
        ModSource: The resolved source; unknown values yield "local". Never raises.
    """
    try:
        explicit = raw.get("source")
        if isinstance(explicit, str) and explicit in _MOD_SOURCES:
            return cast(ModSource, explicit)
        if isinstance(raw.get("gb"), Mapping):
            return "gamebanana"
        if _is_gb_page(raw.get("mod_page")):
            return "gamebanana"
        if isinstance(raw.get("nexus"), Mapping):
            return "nexus"
    except Exception:  # pragma: no cover - defensive, a foreign Mapping may misbehave
        logger.debug("resolve_source failed", exc_info=True)
    return "local"


def _default_info(mod_dir: Path) -> ModInfo:
    """
    Function: _default_info
    Description: Creates default metadata for a folder without usable info.json.

    Args:
        mod_dir (Path): The mod folder.

    Returns:
        ModInfo: Defaults with the detected mod type.
    """
    return ModInfo(folder_name=mod_dir.name, name=mod_dir.name, mod_type=detect_mod_type(mod_dir))


def read_mod_info(mod_dir: Path) -> ModInfo:
    """
    Function: read_mod_info
    Description: Reads info.json of a mod folder. Never raises to the caller; damage is
        reported through the returned info. Malformed category/gb/nexus/source values are kept
        in extra so a later write does not lose them.

    Args:
        mod_dir (Path): The mod folder.

    Returns:
        ModInfo: Parsed info; defaults (valid=True) if the file is missing;
            valid=False with error set if it is damaged.

    Raises:
        None: Internal errors are caught and reported via ModInfo.valid.
    """
    info = _default_info(mod_dir)
    info_file = mod_dir / INFO_FILE_NAME
    if not info_file.is_symlink() and not info_file.exists():
        return info
    try:
        if info_file.is_symlink() or not info_file.is_file():
            raise ValueError("info.json is not a regular file")
        size = info_file.stat().st_size
        if size > MAX_INFO_SIZE:
            raise ValueError(f"info.json too large ({size} bytes)")
        data = json.loads(info_file.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        logger.warning("Damaged %s: %s", info_file, exc)
        info.valid = False
        info.error = f"{type(exc).__name__}: {exc}"
        return info
    if not isinstance(data, dict):
        logger.warning("Unexpected JSON root in %s", info_file)
        info.valid = False
        info.error = "info.json root is not an object"
        return info

    info.name = _str_or(data.get("name"), info.name)
    info.version = _str_or(data.get("version"), info.version)
    info.author = _str_or(data.get("author"), info.author)
    info.mod_page = _str_or(data.get("mod_page"), info.mod_page)
    mod_type = data.get("mod_type")
    if mod_type in _MOD_TYPES:
        info.mod_type = cast(ModType, mod_type)
    info.category = _parse_category(data.get("category"))
    info.gb = _parse_gb(data.get("gb"))
    info.nexus = _parse_nexus(data.get("nexus"))
    info.source = resolve_source(data)
    info.source_stored = data.get("source") in _MOD_SOURCES
    info.extra = {k: v for k, v in data.items() if k not in _KNOWN_KEYS}
    if "category" in data and info.category is None:
        info.extra["category"] = data["category"]
    if "gb" in data and info.gb is None:
        info.extra["gb"] = data["gb"]
    if "nexus" in data and info.nexus is None:
        logger.warning("Malformed nexus block in %s, ignored but kept", info_file)
        info.extra["nexus"] = data["nexus"]
    if "source" in data and not info.source_stored:
        info.extra["source"] = data["source"]
    return info


def _to_dict(info: ModInfo) -> dict[str, Any]:
    """
    Function: _to_dict
    Description: Serializes a ModInfo into the info.json structure. Parsed source and nexus
        blocks are set after the extra keys, so they win over stale extra copies.

    Args:
        info (ModInfo): The info to serialize.

    Returns:
        dict[str, Any]: JSON-compatible dict; extra keys are included.
    """
    data: dict[str, Any] = {
        "name": info.name,
        "version": info.version,
        "author": info.author,
        "mod_page": info.mod_page,
        "mod_type": info.mod_type,
    }
    data.update(info.extra)
    if info.source_stored:
        data["source"] = info.source
    if info.category is not None:
        cat = info.category
        data["category"] = {
            "id": cat.id,
            "name": cat.name,
            "root_id": cat.root_id,
            "root_name": cat.root_name,
            "item_type": cat.item_type,
            "source": cat.source,
        }
    if info.gb is not None:
        gb = info.gb
        data["gb"] = {
            "item_type": gb.item_type,
            "item_id": gb.item_id,
            "file_id": gb.file_id,
            "file_name": gb.file_name,
            "file_date": gb.file_date,
            "installed_at": gb.installed_at,
        }
    if info.nexus is not None:
        nx = info.nexus
        data["nexus"] = {
            "game_domain": nx.game_domain,
            "mod_id": nx.mod_id,
            "file_id": nx.file_id,
            "file_name": nx.file_name,
            "version": nx.version,
            "file_date": nx.file_date,
            "installed_at": nx.installed_at,
        }
    return data


def write_mod_info(mod_dir: Path, info: ModInfo) -> None:
    """
    Function: write_mod_info
    Description: Writes info.json atomically (temporary file + atomic replace, i.e. os.replace).

    Args:
        mod_dir (Path): The mod folder.
        info (ModInfo): The info to write.

    Returns:
        None

    Raises:
        ModInfoError: If the file cannot be written.
    """
    target = mod_dir / INFO_FILE_NAME
    tmp = mod_dir / f".{INFO_FILE_NAME}.{uuid.uuid4().hex}.tmp"
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(_to_dict(info), handle, indent=4, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(target)
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        tmp.unlink(missing_ok=True)
        raise ModInfoError(
            f"Cannot write {target}: {exc}",
            user_hint="The mod information could not be saved.",
        ) from exc


def to_legacy_dict(info: ModInfo) -> dict[str, Any]:
    """
    Function: to_legacy_dict
    Description: Converts a ModInfo into the dict format used by v1.1.5 code.

    Args:
        info (ModInfo): The info to convert.

    Returns:
        dict[str, Any]: Dict with name, version, author, mod_type, the remaining
            stored keys (pak_data, configuration, ...), category/gb/nexus if set
            and "source" if it is stored in the file (not for old files).
            mod_page is only included if it is not empty.
    """
    data = _to_dict(info)
    if not info.mod_page:
        data.pop("mod_page")
    return data


def _model_to_item_type(model_name: Any) -> str | None:
    """
    Function: _model_to_item_type
    Description: Derives the item type from a GameBanana model name.

    Args:
        model_name (Any): E.g. "SoundCategory" or "Sound".

    Returns:
        str | None: E.g. "Sound", or None if not derivable.
    """
    if not isinstance(model_name, str) or not model_name:
        return None
    return model_name.removesuffix("Category")


def category_from_gb(item: GBItemDetail | Mapping[str, Any]) -> ModCategory | None:
    """
    Function: category_from_gb
    Description: Builds a category from a parsed GameBanana item detail or,
        for compatibility, from a raw API mapping.

    Args:
        item (GBItemDetail | Mapping[str, Any]): Parsed detail, or a raw item
            with _aCategory/_aSuperCategory and optionally _sModelName.

    Returns:
        ModCategory | None: The category, or None if the item has none.
    """
    if isinstance(item, GBItemDetail):
        if item.category is None:
            return None
        sup = item.super_category
        return ModCategory(
            id=item.category.id,
            name=item.category.name,
            root_id=sup.id if sup else None,
            root_name=sup.name if sup else None,
            item_type=item.item_type or "Mod",
            source="gamebanana",
        )
    cat = item.get("_aCategory")
    if not isinstance(cat, Mapping):
        return None
    name = cat.get("_sName")
    if not isinstance(name, str) or not name:
        return None
    sup = item.get("_aSuperCategory")
    root_id: int | None = None
    root_name: str | None = None
    if isinstance(sup, Mapping) and isinstance(sup.get("_sName"), str):
        root_id = _opt_int(sup.get("_idRow"))
        root_name = sup["_sName"]
    item_type = (
        _model_to_item_type(item.get("_sModelName"))
        or _model_to_item_type(cat.get("_sModelName"))
        or "Mod"
    )
    return ModCategory(
        id=_opt_int(cat.get("_idRow")),
        name=name,
        root_id=root_id,
        root_name=root_name,
        item_type=item_type,
        source="gamebanana",
    )
