"""Atomic mod installation through a staging folder (docs/ARCHITEKTUR.md section 5.8, ADR-016).

Archives are extracted into ``<mods>/.boostpit-staging/<uuid>/content``, the
info.json is written there and the result is moved into place with
``os.replace``. Every error removes the staging folder again. All deletions are
confined to the staging folder (checked with ``resolve()`` and ``is_relative_to``).
``MTIME_TOLERANCE_S`` is the timestamp granularity of FAT file systems; entries this
close to ``older_than`` are kept.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import stat
import threading
import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from boostpit.constants import GB_GAME_ID
from boostpit.core.archive import flatten_single_root, safe_extract
from boostpit.core.modinfo import (
    GBOrigin,
    ModInfo,
    category_from_gb,
    detect_mod_type,
    read_mod_info,
    write_mod_info,
)
from boostpit.core.previews import PREVIEW_KEY, preview_entry_from_gb
from boostpit.errors import DownloadCancelled, InstallError
from boostpit.gamebanana.models import BROWSABLE_TYPES, GBFile, GBItemDetail

logger = logging.getLogger(__name__)

STAGING_DIR_NAME: Final = ".boostpit-staging"
LEGACY_STAGING_DIR_NAMES: Final = (".crosspatch-staging",)
MTIME_TOLERANCE_S: Final = 2.0
MAX_FOLDER_NAME = 80

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_FILE_NAME_WHITELIST = re.compile(r"[^A-Za-z0-9._ \-()\[\]+]")
_GB_URL_RE = re.compile(r"https://(www\.)?gamebanana\.com/", re.IGNORECASE)
_PAGE_RE = re.compile(r"gamebanana\.com/(mods|sounds|wips)/(\d+)", re.IGNORECASE)
_PAGE_TYPES = {"mods": "Mod", "sounds": "Sound", "wips": "Wip"}
_PAGE_PATHS = {"Mod": "mods", "Sound": "sounds", "Wip": "wips"}
_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


@dataclass(frozen=True)
class InstallResult:
    """
    Class: InstallResult
    Description: Outcome of a successful installation.

    Attributes:
        folder_name (str): Name of the mod folder inside the mods folder.
        mod_dir (Path): Full path of the mod folder.
        replaced (bool): True if an existing folder was replaced (update).
    """

    folder_name: str
    mod_dir: Path
    replaced: bool


def make_mod_folder_name(display_name: str, existing: Collection[str]) -> str:
    """
    Function: make_mod_folder_name
    Description: Derives a safe, unique folder name from a display name.

    Args:
        display_name (str): Human readable mod name.
        existing (Collection[str]): Names already present (compared case-insensitively).

    Returns:
        str: Folder name without Windows-invalid characters, spaces replaced by
            "_", never starting with ".", at most 80 characters; a collision
            appends " (2)", " (3)", ...
    """
    name = _INVALID_CHARS.sub("", display_name)
    name = re.sub(r"\s+", "_", name.strip())
    name = name.lstrip(".").rstrip(". ")
    name = name[:MAX_FOLDER_NAME].rstrip(". ")
    if not name:
        name = "mod"
    if name.split(".")[0].lower() in _RESERVED:
        name = "_" + name
    taken = {e.lower() for e in existing}
    if name.lower() not in taken:
        return name
    counter = 2
    while True:
        suffix = f" ({counter})"
        candidate = name[: MAX_FOLDER_NAME - len(suffix)].rstrip(". ") + suffix
        if candidate.lower() not in taken:
            return candidate
        counter += 1


def _safe_file_name(name: str) -> str:
    """
    Function: _safe_file_name
    Description: Reduces an untrusted file name to a harmless base name for
        display purposes (never used as a path component).

    Args:
        name (str): File name as delivered by GameBanana.

    Returns:
        str: Base name restricted to a character whitelist, at most 120 characters.
    """
    base = Path(name.replace("\\", "/")).name
    cleaned = _FILE_NAME_WHITELIST.sub("_", base).lstrip(".")
    return cleaned[:120]


def _check_mods_folder(mods_folder: Path) -> Path:
    """
    Function: _check_mods_folder
    Description: Validates the mods folder before anything is created in it.

    Args:
        mods_folder (Path): Configured mods folder.

    Returns:
        Path: The resolved mods folder.

    Raises:
        InstallError: If it is not a directory, the file system root or the home directory.
    """
    try:
        resolved = mods_folder.resolve()
        home = Path.home().resolve()
    except (OSError, RuntimeError) as exc:
        raise InstallError(f"Cannot resolve mods folder {mods_folder}: {exc}") from exc
    if not resolved.is_dir():
        raise InstallError(
            f"Mods folder does not exist: {mods_folder}",
            user_hint="The mods folder does not exist.",
        )
    if resolved.parent == resolved or resolved == home:
        raise InstallError(
            f"Refusing to use {resolved} as mods folder",
            user_hint="This folder cannot be used as mods folder.",
        )
    return resolved


def _safe_rmtree(path: Path, base: Path) -> None:
    """
    Function: _safe_rmtree
    Description: Removes a directory tree only if it lies strictly inside base.
        Symlinks are unlinked, never followed.

    Args:
        path (Path): Directory to remove.
        base (Path): Directory the path must be located in.

    Returns:
        None

    Raises:
        InstallError: If path is not strictly below base.
    """
    if path.is_symlink():
        path.unlink(missing_ok=True)
        return
    if not path.exists():
        return
    resolved = path.resolve()
    resolved_base = base.resolve()
    if resolved == resolved_base or not resolved.is_relative_to(resolved_base):
        raise InstallError(f"Refusing to delete {resolved} outside of {resolved_base}")
    shutil.rmtree(resolved, ignore_errors=True)


def _is_real_dir_in(mods: Path, path: Path) -> bool:
    """
    Function: _is_real_dir_in
    Description: Tells whether path is a real directory located directly in mods. Symlinks,
        Windows junctions and other reparse points are rejected, and the resolved path
        must equal the expected location (checked right before use to narrow races).

    Args:
        mods (Path): Resolved mods folder.
        path (Path): Candidate directory, expected to be ``mods / <name>``.

    Returns:
        bool: True only for a plain directory that resolves to ``mods / path.name``.
    """
    try:
        st = path.lstat()
        if not stat.S_ISDIR(st.st_mode):
            return False
        if getattr(st, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
        ):
            return False
        return path.resolve(strict=True) == mods / path.name
    except (OSError, RuntimeError):
        return False


def _staging_base(mods: Path) -> Path:
    """
    Function: _staging_base
    Description: Returns the staging directory path and rejects a symlink, junction or file.

    Args:
        mods (Path): Resolved mods folder.

    Returns:
        Path: Path of the staging directory (may not exist yet).

    Raises:
        InstallError: If the staging path is a symlink or a regular file.
    """
    base = mods / STAGING_DIR_NAME
    if base.is_symlink() or (
        (base.exists() or os.path.lexists(base)) and not _is_real_dir_in(mods, base)
    ):
        raise InstallError(f"Unexpected staging path {base}")
    return base


def _check_replace_folder(mods: Path, name: str) -> Path:
    """
    Function: _check_replace_folder
    Description: Validates the folder to be replaced by an update.

    Args:
        mods (Path): Resolved mods folder.
        name (str): Folder name as given by the caller.

    Returns:
        Path: The existing mod folder.

    Raises:
        InstallError: If the name is not a plain child name or is not a real folder.
    """
    if not name or name in {".", ".."} or name.startswith(".") or name != Path(name).name:
        raise InstallError(f"Invalid folder to replace: {name!r}")
    if "\\" in name or ":" in name:
        raise InstallError(f"Invalid folder to replace: {name!r}")
    target = mods / name
    if target.is_symlink() or not target.is_dir() or target.resolve().parent != mods:
        raise InstallError(
            f"Folder to replace does not exist: {name}",
            user_hint="The mod to update was not found.",
        )
    return target


def _info_from_archive(content: Path, fallback_name: str) -> ModInfo:
    """
    Function: _info_from_archive
    Description: Builds the info for a manually imported archive. Display fields of
        an info.json shipped in the archive are kept (mod_page only if it is a
        GameBanana URL, because it is untrusted and an archive could otherwise pose as another
        item; a manual category is kept deliberately because it is
        user-level data without effect on installation), everything else is dropped.

    Args:
        content (Path): Extracted content folder.
        fallback_name (str): Name used if the archive carries no usable name.

    Returns:
        ModInfo: Info with detected mod type and no GameBanana origin.
    """
    shipped = read_mod_info(content)
    has_file = (content / "info.json").is_file() and shipped.valid
    name = _CONTROL_CHARS.sub("", shipped.name if has_file else "").strip() or fallback_name
    info = ModInfo(
        folder_name="",
        name=name,
        mod_type=detect_mod_type(content),
        source="local",
        source_stored=True,
    )
    if has_file:
        info.version = shipped.version
        info.author = shipped.author
        info.mod_page = shipped.mod_page if _GB_URL_RE.match(shipped.mod_page) else ""
        if shipped.category is not None and shipped.category.source == "manual":
            info.category = shipped.category
    return info


def _page_url(detail: GBItemDetail) -> str:
    """
    Function: _page_url
    Description: Returns the public page URL of an item.

    Args:
        detail (GBItemDetail): Item detail.

    Returns:
        str: The profile URL if it points to gamebanana.com, otherwise a built URL.
    """
    url = detail.profile_url
    if _GB_URL_RE.match(url):
        return url
    return f"https://gamebanana.com/{_PAGE_PATHS[detail.item_type]}/{detail.item_id}"


def _info_from_gb(detail: GBItemDetail, file: GBFile) -> ModInfo:
    """
    Function: _info_from_gb
    Description: Builds the info.json content for a GameBanana installation.

    Args:
        detail (GBItemDetail): Item detail.
        file (GBFile): The installed file.

    Returns:
        ModInfo: Info with name, author, version, page, category, origin and preview.
    """
    info = ModInfo(
        folder_name="",
        name=_CONTROL_CHARS.sub("", detail.name).strip()[:200] or "Unknown mod",
        version=file.version or detail.version or "1.0",
        author=_CONTROL_CHARS.sub("", detail.submitter).strip()[:100] or "Unknown",
        mod_page=_page_url(detail),
        category=category_from_gb(detail),
        source="gamebanana",
        source_stored=True,
        gb=GBOrigin(
            item_type=detail.item_type,
            item_id=detail.item_id,
            file_id=file.file_id,
            file_name=_safe_file_name(file.file_name) or None,
            file_date=file.date_added or None,
            installed_at=datetime.now(UTC).isoformat(timespec="seconds"),
        ),
    )
    preview = preview_entry_from_gb(detail)
    if preview is not None:
        info.extra[PREVIEW_KEY] = preview
    return info


def check_gb_item(detail: GBItemDetail, file: GBFile) -> None:
    """
    Function: check_gb_item
    Description: Verifies game, item type and file membership before installing.

    Args:
        detail (GBItemDetail): Item detail.
        file (GBFile): File to install.

    Returns:
        None

    Raises:
        InstallError: If the item belongs to another game or type or the file is foreign.
    """
    if detail.game_id != GB_GAME_ID:
        raise InstallError(
            f"Item {detail.item_type} {detail.item_id} belongs to game {detail.game_id}",
            user_hint="This item is not for Sonic Racing: CrossWorlds.",
        )
    if detail.item_type not in {t.value for t in BROWSABLE_TYPES}:
        raise InstallError(
            f"Unsupported item type {detail.item_type!r}",
            user_hint="This kind of item cannot be installed.",
        )
    if detail.find_file(file.file_id) is None:
        raise InstallError(f"File {file.file_id} does not belong to item {detail.item_id}")


def _install(
    archive: Path,
    mods_folder: Path,
    info: Callable[[Path], ModInfo],
    *,
    replace_folder: str | None,
    progress: Callable[[str], None] | None,
    cancel: threading.Event | None,
) -> InstallResult:
    """
    Function: _install
    Description: Shared staging workflow: extract, write info.json, swap into place.
        Any error removes the staging folder and leaves the mods folder unchanged.

    Args:
        archive (Path): Archive to install.
        mods_folder (Path): Mods folder.
        info (Callable[[Path], ModInfo]): Builds the info from the extracted content folder.
        replace_folder (str | None): Existing folder to update in place, or None.
        progress (Callable[[str], None] | None): Status callback.
        cancel (threading.Event | None): Cancellation event.

    Returns:
        InstallResult: Where the mod now lives.

    Raises:
        InstallError: On invalid input or file system errors.
        DownloadCancelled: If cancelled.
        ArchiveError: Extraction problems (see core.archive).
        ModInfoError: If info.json cannot be written.
    """
    mods = _check_mods_folder(mods_folder)
    base = _staging_base(mods)
    target = _check_replace_folder(mods, replace_folder) if replace_folder else None
    job = base / uuid.uuid4().hex
    content = job / "content"
    keep_job = False
    try:
        job.mkdir(parents=True)
        safe_extract(archive, content, progress=progress, cancel=cancel)
        flatten_single_root(content)
        if not any(content.iterdir()):
            raise InstallError("Archive is empty", user_hint="The archive contains no files.")
        new_info = info(content)
        if target is not None:
            _carry_over(read_mod_info(target), new_info)
            folder_name = target.name
        else:
            existing = [p.name for p in mods.iterdir()]
            folder_name = make_mod_folder_name(new_info.name, existing)
        new_info.folder_name = folder_name
        write_mod_info(content, new_info)
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Installation cancelled")
        dest = mods / folder_name
        if target is not None:
            backup = job / "old"
            target.replace(backup)
            try:
                content.replace(dest)
            except OSError as exc:
                try:
                    backup.replace(target)
                except OSError as rollback_exc:
                    keep_job = True
                    logger.error("Rollback failed, previous version kept at %s", backup)
                    raise InstallError(
                        f"Update failed ({exc}) and rollback failed ({rollback_exc}); "
                        f"previous version is at {backup}",
                        user_hint=f"The update failed. The previous version was saved in {backup}.",
                    ) from exc
                raise
        else:
            content.replace(dest)
    except OSError as exc:
        raise InstallError(
            f"Installation failed: {exc}", user_hint="The mod could not be installed."
        ) from exc
    finally:
        if not keep_job:
            _remove_job(job, base)
    logger.info("Installed %s (replaced=%s)", folder_name, target is not None)
    return InstallResult(folder_name=folder_name, mod_dir=dest, replaced=target is not None)


def _remove_job(job: Path, base: Path) -> None:
    """
    Function: _remove_job
    Description: Deletes a staging job folder and the staging folder if it is empty.

    Args:
        job (Path): Job folder inside the staging folder.
        base (Path): The staging folder.

    Returns:
        None
    """
    try:
        _safe_rmtree(job, base)
        base.rmdir()
    except (OSError, InstallError) as exc:
        logger.debug("Staging cleanup of %s: %s", job, exc)


def _carry_over(old: ModInfo, new: ModInfo) -> None:
    """
    Function: _carry_over
    Description: Copies user-owned settings of the previous version into the new info.

    Args:
        old (ModInfo): Info of the folder being replaced.
        new (ModInfo): Info of the new version (modified in place).

    Returns:
        None
    """
    if old.valid:
        new.mod_type = old.mod_type
        if "configuration" in old.extra:
            new.extra["configuration"] = old.extra["configuration"]
        if old.category is not None and old.category.source == "manual":
            new.category = old.category


def import_archive(
    archive: Path,
    mods_folder: Path,
    *,
    name_hint: str | None = None,
    progress: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
) -> InstallResult:
    """
    Function: import_archive
    Description: Installs a local archive as a new mod (FA-13).

    Args:
        archive (Path): zip, 7z or rar archive.
        mods_folder (Path): Mods folder.
        name_hint (str | None): Display name; defaults to the archive name. Defaults to None.
        progress (Callable[[str], None] | None): Status callback. Defaults to None.
        cancel (threading.Event | None): Cancellation event. Defaults to None.

    Returns:
        InstallResult: The new mod folder.

    Raises:
        InstallError: On invalid input or file system errors.
        DownloadCancelled: If cancelled.
        ArchiveError: If the archive is damaged, unsafe or unsupported.
        ModInfoError: If info.json cannot be written.
    """
    fallback = _CONTROL_CHARS.sub("", name_hint or "").strip() or archive.stem or "Imported mod"

    def build(content: Path) -> ModInfo:
        """
        Function: import_archive.build
        Description: Builds the info for the extracted import.

        Args:
            content (Path): Extracted content folder.

        Returns:
            ModInfo: The info to write.
        """
        info = _info_from_archive(content, fallback)
        if name_hint and name_hint.strip():
            info.name = fallback
        return info

    return _install(
        archive, mods_folder, build, replace_folder=None, progress=progress, cancel=cancel
    )


def install_gb_file(
    detail: GBItemDetail,
    file: GBFile,
    archive: Path,
    mods_folder: Path,
    *,
    replace_folder: str | None = None,
    progress: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
) -> InstallResult:
    """
    Function: install_gb_file
    Description: Installs a downloaded GameBanana file as a new mod or replaces
        an installed one (FA-29, FA-15, FA-31).

    Args:
        detail (GBItemDetail): Item the file belongs to.
        file (GBFile): The downloaded file.
        archive (Path): Local path of the downloaded archive.
        mods_folder (Path): Mods folder.
        replace_folder (str | None): Folder to update in place. Defaults to None.
        progress (Callable[[str], None] | None): Status callback. Defaults to None.
        cancel (threading.Event | None): Cancellation event. Defaults to None.

    Returns:
        InstallResult: The mod folder.

    Raises:
        InstallError: Wrong game or item type, foreign file, invalid folder or I/O error.
        DownloadCancelled: If cancelled.
        ArchiveError: If the archive is damaged, unsafe or unsupported.
        ModInfoError: If info.json cannot be written.
    """
    check_gb_item(detail, file)

    def build(content: Path) -> ModInfo:
        """
        Function: install_gb_file.build
        Description: Builds the GameBanana info for the extracted content.

        Args:
            content (Path): Extracted content folder.

        Returns:
            ModInfo: The info to write.
        """
        info = _info_from_gb(detail, file)
        info.mod_type = detect_mod_type(content)
        return info

    return _install(
        archive, mods_folder, build, replace_folder=replace_folder, progress=progress, cancel=cancel
    )


def find_installed_by_gb(mods_folder: Path, item_type: str, item_id: int) -> str | None:
    """
    Function: find_installed_by_gb
    Description: Finds the installed mod folder of a GameBanana item, via the
        "gb" field or (for v1.1.5 mods) the mod page URL.

    Args:
        mods_folder (Path): Mods folder.
        item_type (str): "Mod", "Sound" or "Wip" (case-insensitive).
        item_id (int): GameBanana item id.

    Returns:
        str | None: Folder name, or None if not installed.
    """
    wanted = item_type.lower()
    page_match: str | None = None
    try:
        children = sorted(mods_folder.iterdir(), key=lambda p: p.name)
    except OSError:
        return None
    for child in children:
        if child.name.startswith(".") or child.is_symlink() or not child.is_dir():
            continue
        info = read_mod_info(child)
        if (
            info.gb is not None
            and info.gb.item_type.lower() == wanted
            and info.gb.item_id == item_id
        ):
            return child.name
        match = _PAGE_RE.search(info.mod_page)
        if (
            page_match is None
            and match
            and _PAGE_TYPES[match.group(1).lower()].lower() == wanted
            and int(match.group(2)) == item_id
        ):
            page_match = child.name
    return page_match


def _cleanup_staging_dir(base: Path, older_than: float | None = None) -> None:
    """
    Function: _cleanup_staging_dir
    Description: Deletes all jobs in a staging folder except those holding a previous
        mod version (old/) and, if older_than is given, those not older than that time
        (minus MTIME_TOLERANCE_S).
        Then removes the folder if it is empty.

    Args:
        base (Path): A real staging directory.
        older_than (float | None): Epoch seconds; only entries whose own (lstat)
            modification time is smaller than older_than minus MTIME_TOLERANCE_S are
            removed. None removes all entries.

    Returns:
        None
    """
    for child in base.iterdir():
        if older_than is not None:
            try:
                if child.lstat().st_mtime >= older_than - MTIME_TOLERANCE_S:
                    continue
            except OSError:
                continue
        if (child / "old").exists() and not child.is_symlink():
            logger.warning("Keeping staging job %s: it holds a previous mod version", child)
        elif child.is_dir() or child.is_symlink():
            _safe_rmtree(child, base)
        else:
            child.unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        base.rmdir()


def _cleanup_legacy_staging(mods: Path) -> None:
    """
    Function: _cleanup_legacy_staging
    Description: Cleans a leftover staging folder of the old product name. Only a real
        directory directly inside the mods folder is touched; symlinks and files are
        ignored. Jobs holding a previous mod version (old/) are kept. The dot prefix keeps
        it out of every mod listing either way.

    Args:
        mods (Path): Resolved mods folder.

    Returns:
        None
    """
    for name in LEGACY_STAGING_DIR_NAMES:
        legacy = mods / name
        try:
            if not os.path.lexists(legacy):
                continue
            if not _is_real_dir_in(mods, legacy):
                logger.warning("Ignoring legacy staging path %s: not a plain directory", legacy)
                continue
            _cleanup_staging_dir(legacy)
        except (OSError, InstallError) as exc:
            logger.warning("Legacy staging cleanup failed for %s: %s", legacy, exc)


def cleanup_staging(mods_folder: Path, *, older_than: float | None = None) -> None:
    """
    Function: cleanup_staging
    Description: Removes leftovers of aborted installations. Never raises. With older_than
        a staging folder created while the application was starting (for example by a
        1-Click install from the command line) is kept, with a tolerance of
        MTIME_TOLERANCE_S seconds for coarse file system timestamps (FAT: 2 s). The old
        product name's folder is not filtered by time; its jobs holding a previous mod
        version (old/) are kept like everywhere else.

    Args:
        mods_folder (Path): Mods folder.
        older_than (float | None): Epoch seconds; only entries of the staging folder whose
            lstat modification time is smaller than older_than minus MTIME_TOLERANCE_S are
            removed. None removes all entries.

    Returns:
        None
    """
    try:
        mods = _check_mods_folder(mods_folder)
        _cleanup_legacy_staging(mods)
        base = mods / STAGING_DIR_NAME
        if base.is_symlink():
            base.unlink()
            return
        if not os.path.lexists(base):
            return
        if not _is_real_dir_in(mods, base):
            logger.warning("Ignoring staging path %s: not a plain directory", base)
            return
        _cleanup_staging_dir(base, older_than)
    except (OSError, InstallError) as exc:
        logger.warning("Staging cleanup failed: %s", exc)
