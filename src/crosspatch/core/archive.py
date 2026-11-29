"""Safe extraction of zip, 7z and rar archives (see docs/ARCHITEKTUR.md section 5.7).

Every archive is inspected *before* anything is written: member names (zip-slip),
links, device files, entry count and total uncompressed size are validated. After
the extraction the result is verified again. RAR archives are extracted by a free
external backend (unrar, unar, 7-Zip or bsdtar) chosen by ``find_rar_backend``.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

from py7zr.io import Py7zIO, WriterFactory

from crosspatch.errors import (
    ArchiveError,
    DownloadCancelled,
    MissingToolError,
    UnsafeArchiveError,
    UnsupportedArchiveError,
)

logger = logging.getLogger(__name__)

ArchiveFormat = Literal["zip", "7z", "rar"]

MAX_TOTAL_UNCOMPRESSED = 8 * 1024**3  # 8 GiB protection against archive bombs
MAX_ENTRIES = 100_000

RAR_BACKEND_ORDER: tuple[str, ...] = ("unrar", "unar", "7zz", "7z", "bsdtar")
RAR_MISSING_HINT = (
    "RAR archives need one of these tools: unrar, unar, 7-Zip or bsdtar. "
    "Install the package `libarchive-tools` (Ubuntu), `bsdtar` (Fedora) or `unar`. "
    "The AppImage already contains bsdtar."
)

_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
_SEVENZ_MAGIC = b"7z\xbc\xaf\x27\x1c"
_RAR_MAGIC = b"Rar!\x1a\x07"
_EXTENSION_FORMATS: dict[str, ArchiveFormat] = {".zip": "zip", ".7z": "7z", ".rar": "rar"}
_RAR5_UNKNOWN_SIZE = 0x08  # RAR5_FILE_FLAG_UNKNOWN_SIZE
_COPY_CHUNK = 1024 * 1024
MAX_RAR_SECONDS = 3600  # overall time limit for one external RAR extraction
RAR_SIZE_TOLERANCE = 1024 * 1024  # slack on top of the declared total size
_SIZE_POLL_SECONDS = 0.5
_WINDOWS_RESERVED = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"COM{i}" for i in [*range(1, 10), "\u00b9", "\u00b2", "\u00b3"]),
        *(f"LPT{i}" for i in [*range(1, 10), "\u00b9", "\u00b2", "\u00b3"]),
    }
)
_DRIVE_RE = re.compile(r"^[A-Za-z]:")

EntryKind = Literal["file", "dir", "symlink", "other"]


@dataclass(frozen=True)
class RarBackend:
    """
    Class: RarBackend
    Description: An external tool that can extract RAR archives.

    Attributes:
        name (str): Backend name, one of unrar, unar, 7z, 7zz, bsdtar.
        tool (Path): Path of the executable.
    """

    name: Literal["unrar", "unar", "7z", "7zz", "bsdtar"]
    tool: Path


@dataclass(frozen=True)
class _Entry:
    """
    Class: _Entry
    Description: Format independent description of one archive member.

    Attributes:
        name (str): Member name as stored in the archive.
        size (int): Declared uncompressed size in bytes.
        kind (EntryKind): file, dir, symlink or other (device, fifo, socket).
    """

    name: str
    size: int
    kind: EntryKind


def detect_format(path: Path) -> ArchiveFormat:
    """
    Function: detect_format
    Description: Determines the archive format from the magic bytes so a wrong
        file extension does not matter; the extension is only a fallback.

    Args:
        path (Path): Path of the archive file.

    Returns:
        ArchiveFormat: One of "zip", "7z" or "rar".

    Raises:
        UnsupportedArchiveError: If neither magic bytes nor extension are known.
        ArchiveError: If the file cannot be read.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(8)
    except OSError as exc:
        raise ArchiveError(f"Cannot read archive {path}: {exc}") from exc
    if head.startswith(_ZIP_MAGIC):
        return "zip"
    if head.startswith(_SEVENZ_MAGIC):
        return "7z"
    if head.startswith(_RAR_MAGIC):
        return "rar"
    fallback = _EXTENSION_FORMATS.get(path.suffix.lower())
    if fallback is not None:
        return fallback
    raise UnsupportedArchiveError(
        f"Unsupported archive format: {path.name}",
        user_hint="This file is not a zip, 7z or rar archive.",
    )


def _candidate_names(name: str) -> list[str]:
    """
    Function: _candidate_names
    Description: Lists the file names under which a backend executable may exist.

    Args:
        name (str): Backend name such as "unrar".

    Returns:
        list[str]: Candidate file names for the current platform.
    """
    if sys.platform == "win32":
        names = [f"{name}.exe", name]
        if name == "unrar":
            names.insert(0, "UnRAR.exe")
        return names
    return [name]


def _is_executable(path: Path) -> bool:
    """
    Function: _is_executable
    Description: Checks that a path is a regular file the current user may execute.

    Args:
        path (Path): Candidate path.

    Returns:
        bool: True if the path can be executed.
    """
    return path.is_file() and os.access(path, os.X_OK)


_RAR_CAPABILITY_CACHE: dict[tuple[str, int], bool] = {}


def _can_read_rar(name: str, tool: Path) -> bool:
    """
    Function: _can_read_rar
    Description: Checks whether a backend can read RAR archives. 7-Zip builds
        without the RAR codec (for example Fedora's 7zip) are detected by running
        "7z i" once and looking for the Rar/Rar5 formats; the result is cached.
        Other backends are assumed to support RAR.

    Args:
        name (str): Backend name.
        tool (Path): Path of the executable.

    Returns:
        bool: True if the backend is usable for RAR archives.
    """
    if name not in ("7z", "7zz"):
        return True
    try:
        key = (str(tool), tool.stat().st_mtime_ns)
    except OSError:
        return False
    cached = _RAR_CAPABILITY_CACHE.get(key)
    if cached is not None:
        return cached
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL")}
    try:
        result = subprocess.run(  # noqa: S603 - argument list, no shell
            [str(tool), "i"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            env=env,
            check=False,
        )
        text = result.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        text = ""
    supported = any(
        len(parts) >= 3 and parts[2].lower() in ("rar", "rar5")
        for parts in (line.split() for line in text.splitlines())
    )
    logger.debug("%s RAR support: %s", tool, supported)
    _RAR_CAPABILITY_CACHE[key] = supported
    return supported


def find_rar_backend(search_dirs: Sequence[Path] = ()) -> RarBackend | None:
    """
    Function: find_rar_backend
    Description: Finds a free tool for extracting RAR archives. Bundled
        directories are searched first (in backend order), then the PATH.

    Args:
        search_dirs (Sequence[Path]): Directories with bundled tools. Defaults to none.

    Returns:
        RarBackend | None: The first usable backend, or None if there is none.
    """
    for name in RAR_BACKEND_ORDER:
        for directory in search_dirs:
            for candidate in _candidate_names(name):
                path = Path(directory) / candidate
                if _is_executable(path) and _can_read_rar(name, path):
                    return RarBackend(name=name, tool=path)  # type: ignore[arg-type]
    for name in RAR_BACKEND_ORDER:
        found = shutil.which(name)
        # A relative result would come from a relative PATH entry: never run it.
        if found and Path(found).is_absolute() and _can_read_rar(name, Path(found)):
            return RarBackend(name=name, tool=Path(found))  # type: ignore[arg-type]
    return None


def _default_search_dirs() -> list[Path]:
    """
    Function: _default_search_dirs
    Description: Returns the directories that may contain bundled extraction tools
        (AppImage usr/bin and the packaged assets folder).

    Args:
        None

    Returns:
        list[Path]: Existing directories to search before the PATH.
    """
    dirs: list[Path] = []
    appdir = os.environ.get("APPDIR")
    if appdir:
        dirs.append(Path(appdir) / "usr" / "bin")
    dirs.append(Path(__file__).resolve().parent.parent / "assets")
    return [d for d in dirs if d.is_dir()]


def check_member_name(name: str) -> None:
    """
    Function: check_member_name
    Description: Rejects archive member names that could escape the destination
        directory (absolute paths, drive letters, "..", NUL, backslash traversal,
        colons, reserved Windows device names, trailing dots/spaces).

    Args:
        name (str): Member name as stored in the archive.

    Returns:
        None

    Raises:
        UnsafeArchiveError: If the name is unsafe.
    """
    if not name or "\x00" in name:
        raise UnsafeArchiveError(f"Unsafe archive member name: {name!r}")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_RE.match(normalized):
        raise UnsafeArchiveError(f"Absolute path in archive member: {name!r}")
    parts = normalized.split("/")
    if ".." in parts:
        raise UnsafeArchiveError(f"Path traversal in archive member: {name!r}")
    for part in parts:
        if ":" in part:
            raise UnsafeArchiveError(f"Colon (stream/drive syntax) in member name: {name!r}")
        if part not in ("", ".") and part.endswith((".", " ")):
            raise UnsafeArchiveError(f"Trailing dot or space in member name: {name!r}")
        if part.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_RESERVED:
            raise UnsafeArchiveError(f"Reserved Windows device name in member: {name!r}")


def _validate_entries(entries: Sequence[_Entry]) -> None:
    """
    Function: _validate_entries
    Description: Checks the complete member list before anything is written.

    Args:
        entries (Sequence[_Entry]): All members of the archive.

    Returns:
        None

    Raises:
        UnsafeArchiveError: For unsafe names, links, special files, too many
            entries or a too large total size.
    """
    if len(entries) > MAX_ENTRIES:
        raise UnsafeArchiveError(f"Archive has too many entries ({len(entries)})")
    total = 0
    for entry in entries:
        check_member_name(entry.name)
        if entry.kind == "symlink":
            raise UnsafeArchiveError(f"Symbolic link in archive: {entry.name!r}")
        if entry.kind == "other":
            raise UnsafeArchiveError(f"Special file in archive: {entry.name!r}")
        total += max(entry.size, 0)
        if total > MAX_TOTAL_UNCOMPRESSED:
            raise UnsafeArchiveError(
                f"Archive would unpack to more than {MAX_TOTAL_UNCOMPRESSED} bytes"
            )


def _mode_kind(mode: int) -> EntryKind:
    """
    Function: _mode_kind
    Description: Maps a POSIX mode to an entry kind.

    Args:
        mode (int): POSIX st_mode value (0 if unknown).

    Returns:
        EntryKind: "symlink", "other", "dir" or "file".
    """
    if stat.S_ISLNK(mode):
        return "symlink"
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_IFMT(mode) and not stat.S_ISREG(mode):
        return "other"
    return "file"


def _list_zip(archive: Path) -> list[_Entry]:
    """
    Function: _list_zip
    Description: Reads the member list of a zip archive.

    Args:
        archive (Path): Path of the zip file.

    Returns:
        list[_Entry]: The members.

    Raises:
        ArchiveError: If the file is not a readable zip archive.
    """
    try:
        with zipfile.ZipFile(archive) as zf:
            entries = []
            for info in zf.infolist():
                kind = _mode_kind((info.external_attr >> 16) & 0xFFFF)
                if info.filename.endswith("/"):
                    kind = "dir"
                entries.append(_Entry(info.filename, info.file_size, kind))
            return entries
    except (zipfile.BadZipFile, OSError) as exc:
        raise ArchiveError(f"Cannot read zip archive {archive.name}: {exc}") from exc


def _list_7z(archive: Path) -> list[_Entry]:
    """
    Function: _list_7z
    Description: Reads the member list of a 7z archive.

    Args:
        archive (Path): Path of the 7z file.

    Returns:
        list[_Entry]: The members.

    Raises:
        ArchiveError: If the file is not a readable 7z archive.
    """
    import py7zr

    try:
        with py7zr.SevenZipFile(archive, "r") as sz:
            entries = []
            for item in sz.files:
                if item.is_symlink or item.is_junction:
                    kind: EntryKind = "symlink"
                elif item.is_socket:
                    kind = "other"
                elif item.is_directory:
                    kind = "dir"
                else:
                    kind = "file"
                size = item.uncompressed
                if isinstance(size, list | tuple):
                    size = sum(size)
                entries.append(_Entry(item.filename, int(size or 0), kind))
            return entries
    except (py7zr.exceptions.ArchiveError, OSError) as exc:
        raise ArchiveError(f"Cannot read 7z archive {archive.name}: {exc}") from exc


def _list_rar(archive: Path) -> list[_Entry]:
    """
    Function: _list_rar
    Description: Reads the member list of a RAR archive from its headers (pure
        Python, no external tool needed).

    Args:
        archive (Path): Path of the rar file.

    Returns:
        list[_Entry]: The members.

    Raises:
        ArchiveError: If the headers cannot be read (damaged or encrypted archive).
    """
    import rarfile

    try:
        with rarfile.RarFile(str(archive)) as rf:
            if len(rf.volumelist()) > 1:
                raise ArchiveError(
                    f"Multi-part rar archive is not supported: {archive.name}",
                    user_hint="Multi-part RAR archives are not supported; use unrar manually.",
                )
            entries = []
            for info in rf.infolist():
                if info.flags & (rarfile.RAR_FILE_SPLIT_BEFORE | rarfile.RAR_FILE_SPLIT_AFTER):
                    raise ArchiveError(
                        f"Multi-part rar archive is not supported: {archive.name}",
                        user_hint="Multi-part RAR archives are not supported; use unrar manually.",
                    )
                if getattr(info, "file_flags", 0) & _RAR5_UNKNOWN_SIZE:
                    raise UnsafeArchiveError(
                        f"RAR member with unknown size is not allowed: {info.filename!r}"
                    )
                if info.is_symlink():
                    kind: EntryKind = "symlink"
                elif getattr(info, "file_redir", None):
                    # RAR5 hard links and file copies would bypass the size accounting.
                    kind = "other"
                elif info.is_dir():
                    kind = "dir"
                else:
                    kind = "file"
                entries.append(_Entry(info.filename, int(info.file_size), kind))
            return entries
    except (rarfile.Error, OSError) as exc:
        raise ArchiveError(f"Cannot read rar archive {archive.name}: {exc}") from exc


def _check_cancel(cancel: threading.Event | None) -> None:
    """
    Function: _check_cancel
    Description: Raises DownloadCancelled if the cancel event is set.

    Args:
        cancel (threading.Event | None): Cancel event or None.

    Returns:
        None

    Raises:
        DownloadCancelled: If cancellation was requested.
    """
    if cancel is not None and cancel.is_set():
        raise DownloadCancelled("Extraction cancelled")


def _target_path(dest_root: Path, name: str) -> Path:
    """
    Function: _target_path
    Description: Computes the destination of a member and verifies it stays
        inside the destination directory.

    Args:
        dest_root (Path): Resolved destination directory.
        name (str): Member name.

    Returns:
        Path: Destination path of the member.

    Raises:
        UnsafeArchiveError: If the path would leave the destination directory.
    """
    target = dest_root.joinpath(*[p for p in name.replace("\\", "/").split("/") if p])
    resolved = target.resolve()
    if resolved != dest_root and dest_root not in resolved.parents:
        raise UnsafeArchiveError(f"Archive member escapes destination: {name!r}")
    return target


def _extract_zip(
    archive: Path,
    dest: Path,
    progress: Callable[[str], None] | None,
    cancel: threading.Event | None,
) -> None:
    """
    Function: _extract_zip
    Description: Extracts a validated zip archive member by member, counting the
        bytes really written so lying size headers cannot cause a bomb.

    Args:
        archive (Path): Path of the zip file.
        dest (Path): Destination directory (exists).
        progress (Callable[[str], None] | None): Progress callback or None.
        cancel (threading.Event | None): Cancel event or None.

    Returns:
        None

    Raises:
        UnsafeArchiveError: If a member is unsafe or the real size exceeds the limit.
        DownloadCancelled: If cancellation was requested.
        ArchiveError: On read/write errors or encrypted members.
    """
    dest_root = dest.resolve()
    written = 0
    try:
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                _check_cancel(cancel)
                target = _target_path(dest_root, info.filename)
                if info.filename.endswith("/") or info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if progress is not None:
                    progress(info.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, target.open("wb") as out:
                    while True:
                        chunk = src.read(_COPY_CHUNK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > MAX_TOTAL_UNCOMPRESSED:
                            raise UnsafeArchiveError(
                                "Archive unpacks to more than the allowed size"
                            )
                        out.write(chunk)
                        _check_cancel(cancel)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError) as exc:
        raise ArchiveError(f"Cannot extract zip archive {archive.name}: {exc}") from exc


class _SizeLimitedFile(Py7zIO):
    """
    Class: _SizeLimitedFile
    Description: Output stream for one 7z member that counts the bytes really
        written, enforces the global size limit and honours cancellation.

    Attributes:
        counter (list[int]): Shared one-element list holding the total bytes written.
    """

    def __init__(
        self, handle: BinaryIO, counter: list[int], cancel: threading.Event | None
    ) -> None:
        """
        Function: _SizeLimitedFile.__init__
        Description: Wraps an already opened destination file.

        Args:
            handle (BinaryIO): Open destination file (binary, write).
            counter (list[int]): Shared total byte counter (one element).
            cancel (threading.Event | None): Cancel event or None.

        Returns:
            None
        """
        self._handle = handle
        self.counter = counter
        self._cancel = cancel
        self._size = 0

    def write(self, s: bytes | bytearray) -> int:
        """
        Function: _SizeLimitedFile.write
        Description: Writes a block after checking cancellation and the size limit.

        Args:
            s (bytes | bytearray): Data to write.

        Returns:
            int: Number of bytes written.

        Raises:
            DownloadCancelled: If cancellation was requested.
            UnsafeArchiveError: If the total size limit is exceeded.
        """
        _check_cancel(self._cancel)
        self.counter[0] += len(s)
        if self.counter[0] > MAX_TOTAL_UNCOMPRESSED:
            raise UnsafeArchiveError("Archive unpacks to more than the allowed size")
        self._size += len(s)
        return self._handle.write(s)

    def read(self, size: int | None = None) -> bytes:
        """
        Function: _SizeLimitedFile.read
        Description: Reading back is not supported; returns no data.

        Args:
            size (int | None): Ignored.

        Returns:
            bytes: Always empty.
        """
        return b""

    def seek(self, offset: int, whence: int = 0) -> int:
        """
        Function: _SizeLimitedFile.seek
        Description: Ignored; the stream is write-only and sequential.

        Args:
            offset (int): Ignored.
            whence (int): Ignored. Defaults to 0.

        Returns:
            int: Always 0.
        """
        return 0

    def flush(self) -> None:
        """
        Function: _SizeLimitedFile.flush
        Description: Flushes the underlying file.

        Args:
            None

        Returns:
            None
        """
        self._handle.flush()

    def size(self) -> int:
        """
        Function: _SizeLimitedFile.size
        Description: Returns the number of bytes written to this member so far.

        Args:
            None

        Returns:
            int: Bytes written.
        """
        return self._size

    def close(self) -> None:
        """
        Function: _SizeLimitedFile.close
        Description: Closes the underlying file.

        Args:
            None

        Returns:
            None
        """
        self._handle.close()


class _SafeWriterFactory(WriterFactory):
    """
    Class: _SafeWriterFactory
    Description: py7zr writer factory that creates every output file itself, so
        the destination path is validated and size/cancel checks run in our code.

    Attributes:
        dest_root (Path): Resolved destination directory.
    """

    def __init__(
        self,
        dest_root: Path,
        progress: Callable[[str], None] | None,
        cancel: threading.Event | None,
    ) -> None:
        """
        Function: _SafeWriterFactory.__init__
        Description: Stores the destination and callbacks.

        Args:
            dest_root (Path): Resolved destination directory.
            progress (Callable[[str], None] | None): Progress callback or None.
            cancel (threading.Event | None): Cancel event or None.

        Returns:
            None
        """
        self.dest_root = dest_root
        self._progress = progress
        self._cancel = cancel
        self._counter = [0]
        self._files: list[_SizeLimitedFile] = []

    def create(self, filename: str) -> Py7zIO:
        """
        Function: _SafeWriterFactory.create
        Description: Opens the output file for one member after path validation.

        Args:
            filename (str): Output path computed by py7zr.

        Returns:
            Py7zIO: Writable stream for the member.

        Raises:
            UnsafeArchiveError: If the path leaves the destination directory.
            DownloadCancelled: If cancellation was requested.
        """
        _check_cancel(self._cancel)
        path = Path(filename)
        resolved = path.resolve()
        if self.dest_root not in resolved.parents:
            raise UnsafeArchiveError(f"Archive member escapes destination: {filename!r}")
        if self._progress is not None:
            self._progress(resolved.relative_to(self.dest_root).as_posix())
        path.parent.mkdir(parents=True, exist_ok=True)
        writer = _SizeLimitedFile(path.open("wb"), self._counter, self._cancel)
        self._files.append(writer)
        return writer

    def close_all(self) -> None:
        """
        Function: _SafeWriterFactory.close_all
        Description: Closes every output file that is still open (error paths).

        Args:
            None

        Returns:
            None
        """
        for writer in self._files:
            writer.close()
        self._files.clear()


def _extract_7z(
    archive: Path,
    dest: Path,
    progress: Callable[[str], None] | None,
    cancel: threading.Event | None,
) -> None:
    """
    Function: _extract_7z
    Description: Extracts a validated 7z archive with py7zr. Output files are
        created by our own writer factory so the size limit and cancellation are
        enforced while data is written.

    Args:
        archive (Path): Path of the 7z file.
        dest (Path): Destination directory (exists).
        progress (Callable[[str], None] | None): Progress callback or None.
        cancel (threading.Event | None): Cancel event or None.

    Returns:
        None

    Raises:
        UnsafeArchiveError: If the real size exceeds the limit or a path escapes.
        DownloadCancelled: If cancellation was requested.
        ArchiveError: On read/write errors or encrypted archives.
    """
    import py7zr

    dest_root = dest.resolve()
    factory = _SafeWriterFactory(dest_root, progress, cancel)
    try:
        with py7zr.SevenZipFile(archive, "r") as sz:
            for item in sz.files:
                if item.is_directory:
                    _target_path(dest_root, item.filename).mkdir(parents=True, exist_ok=True)
            sz.extractall(path=dest_root, factory=factory)
    except (py7zr.exceptions.ArchiveError, OSError, ValueError) as exc:
        raise ArchiveError(f"Cannot extract 7z archive {archive.name}: {exc}") from exc
    finally:
        factory.close_all()


def _backend_command(backend: RarBackend, archive: Path, dest: Path) -> list[str]:
    """
    Function: _backend_command
    Description: Builds the argument list that extracts an archive with a backend.
        Passwords are never prompted for (the tool gets no stdin).

    Args:
        backend (RarBackend): The chosen backend.
        archive (Path): Absolute path of the archive.
        dest (Path): Absolute destination directory.

    Returns:
        list[str]: Command as an argument list (never a shell string).
    """
    tool = str(backend.tool)
    if backend.name == "unrar":
        return [tool, "x", "-y", "-o+", "-idq", "-p-", "--", str(archive), f"{dest}{os.sep}"]
    if backend.name == "unar":
        return [tool, "-q", "-D", "-f", "-o", str(dest), "--", str(archive)]
    if backend.name in ("7z", "7zz"):
        return [tool, "x", "-y", "-bd", f"-o{dest}", "--", str(archive)]
    return [tool, "-x", "-f", str(archive), "-C", str(dest)]


def _tree_size(root: Path) -> int:
    """
    Function: _tree_size
    Description: Sums the sizes of all regular files below a directory without
        following symbolic links.

    Args:
        root (Path): Directory to measure.

    Returns:
        int: Total size in bytes; files that vanish during the walk are ignored.
    """
    total = 0
    for current, _dirs, files in os.walk(root, followlinks=False):
        for name in files:
            try:
                info = (Path(current) / name).lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def _normalize_permissions(root: Path) -> None:
    """
    Function: _normalize_permissions
    Description: Resets permissions after an external extraction (directories
        0755, files 0644) so setuid bits or unreadable modes cannot survive.
        Must run after _verify_result. Only real directories and regular files
        with a single link are touched, and symlinks are never followed, so
        nothing outside the extracted tree can be changed.

    Args:
        root (Path): Extracted directory.

    Returns:
        None
    """
    if os.name != "posix":
        return
    no_follow = os.chmod in os.supports_follow_symlinks
    for current, dirs, files in os.walk(root, followlinks=False):
        for name, mode in [(n, 0o755) for n in dirs] + [(n, 0o644) for n in files]:
            path = Path(current) / name
            try:
                info = path.lstat()
                is_dir = stat.S_ISDIR(info.st_mode)
                is_file = stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                if not (is_dir or is_file):
                    continue
                if no_follow:
                    os.chmod(path, mode, follow_symlinks=False)  # noqa: PTH101
                else:
                    path.chmod(mode)
            except OSError:
                logger.warning("Could not normalise permissions of %s", name)


def _extract_rar(
    archive: Path,
    dest: Path,
    backend: RarBackend,
    progress: Callable[[str], None] | None,
    cancel: threading.Event | None,
    size_limit: int | None = None,
) -> None:
    """
    Function: _extract_rar
    Description: Runs the RAR backend as an external process and waits for it
        while honouring the cancel event, an overall time limit and a size
        limit that is checked about twice per second on disk; the process is
        killed as soon as one of them is exceeded.

    Args:
        archive (Path): Path of the rar file.
        dest (Path): Destination directory (exists).
        backend (RarBackend): The backend to run.
        progress (Callable[[str], None] | None): Progress callback or None.
        cancel (threading.Event | None): Cancel event or None.
        size_limit (int | None): Maximum number of bytes allowed in dest; None uses
            MAX_TOTAL_UNCOMPRESSED. Defaults to None.

    Returns:
        None

    Raises:
        DownloadCancelled: If cancellation was requested (the process is killed).
        UnsafeArchiveError: If more data than allowed appears on disk.
        ArchiveError: If the tool cannot be started, times out or reports an error.
    """
    command = _backend_command(backend, archive.resolve(), dest.resolve())
    limit = (
        MAX_TOTAL_UNCOMPRESSED if size_limit is None else min(size_limit, MAX_TOTAL_UNCOMPRESSED)
    )
    if progress is not None:
        progress(f"Extracting with {backend.name}")
    logger.info("Extracting RAR archive with %s", backend.name)
    with tempfile.TemporaryFile() as err_file:
        try:
            proc = subprocess.Popen(  # noqa: S603 - argument list, no shell
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=err_file,
            )
        except OSError as exc:
            raise ArchiveError(f"Cannot start {backend.name}: {exc}") from exc
        started = last_check = time.monotonic()
        try:
            while True:
                try:
                    proc.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    _check_cancel(cancel)
                now = time.monotonic()
                if now - started > MAX_RAR_SECONDS:
                    raise ArchiveError(f"{backend.name} exceeded the time limit")
                if now - last_check >= _SIZE_POLL_SECONDS:
                    last_check = now
                    if _tree_size(dest) > limit:
                        raise UnsafeArchiveError(
                            "RAR archive unpacks to more than the allowed size"
                        )
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        if proc.returncode != 0:
            err_file.seek(0)
            detail = err_file.read(2000).decode("utf-8", errors="replace").strip()
            raise ArchiveError(
                f"{backend.name} failed with exit code {proc.returncode}: {detail}",
                user_hint="The RAR archive could not be extracted. It may be damaged, "
                "encrypted or multi-part; try unrar.",
            )
        if _tree_size(dest) > limit:
            raise UnsafeArchiveError("RAR archive unpacks to more than the allowed size")


def _verify_result(dest: Path) -> None:
    """
    Function: _verify_result
    Description: Post-extraction check: no symlinks, hard links or special files exist, the real
        total size is within the limit and every path resolves to a location inside the destination.

    Args:
        dest (Path): Destination directory.

    Returns:
        None

    Raises:
        UnsafeArchiveError: If any extracted item is unsafe.
    """
    root = dest.resolve()
    total = 0
    for current, dirs, files in os.walk(dest, followlinks=False):
        for entry in [*dirs, *files]:
            path = Path(current) / entry
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                raise UnsafeArchiveError(f"Symbolic link after extraction: {path.name!r}")
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise UnsafeArchiveError(f"Special file after extraction: {path.name!r}")
            if stat.S_ISREG(mode):
                if path.lstat().st_nlink > 1:
                    raise UnsafeArchiveError(f"Hard link after extraction: {path.name!r}")
                total += path.lstat().st_size
                if total > MAX_TOTAL_UNCOMPRESSED:
                    raise UnsafeArchiveError("Extracted data exceeds the allowed size")
            resolved = path.resolve()
            if root not in resolved.parents:
                raise UnsafeArchiveError(f"Extracted path escapes destination: {path.name!r}")


def _existing_ancestor(path: Path) -> Path:
    """
    Function: _existing_ancestor
    Description: Returns the closest existing directory above or at a path.

    Args:
        path (Path): Possibly non-existing path.

    Returns:
        Path: The nearest existing ancestor.
    """
    current = path
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def _remove_created(created: Sequence[Path]) -> None:
    """
    Function: _remove_created
    Description: Removes directories this module created, deepest first. Only the
        last (destination) directory is removed recursively; parents are removed
        only while empty so foreign content created meanwhile is never deleted.

    Args:
        created (Sequence[Path]): Created directories, outermost first.

    Returns:
        None
    """
    for index in range(len(created) - 1, -1, -1):
        if index == len(created) - 1:
            shutil.rmtree(created[index], ignore_errors=True)
        else:
            try:
                created[index].rmdir()
            except OSError:
                break


def _make_dirs(path: Path) -> list[Path]:
    """
    Function: _make_dirs
    Description: Creates a directory and its missing parents one component at a
        time and remembers exactly which ones it created.

    Args:
        path (Path): Directory to create.

    Returns:
        list[Path]: The directories created by this call, outermost first.

    Raises:
        ArchiveError: If a component cannot be created (created ones are removed).
    """
    missing: list[Path] = []
    current = path
    while not current.exists() and current.parent != current:
        missing.append(current)
        current = current.parent
    created: list[Path] = []
    try:
        for item in reversed(missing):
            try:
                item.mkdir()
                created.append(item)
            except FileExistsError:
                if not item.is_dir():
                    raise
    except OSError as exc:
        # Only the directories created here (empty so far) are removed.
        for item in reversed(created):
            try:
                item.rmdir()
            except OSError:
                break
        raise ArchiveError(f"Cannot create destination {path}: {exc}") from exc
    return created


def _clear_directory(path: Path) -> None:
    """
    Function: _clear_directory
    Description: Removes all contents of a directory but keeps the directory.

    Args:
        path (Path): Directory to empty.

    Returns:
        None
    """
    for child in path.iterdir():
        if child.is_symlink() or child.is_file():
            child.unlink(missing_ok=True)
        else:
            shutil.rmtree(child, ignore_errors=True)


def safe_extract(
    archive: Path,
    dest: Path,
    *,
    progress: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
    rar_search_dirs: Sequence[Path] | None = None,
) -> None:
    """
    Function: safe_extract
    Description: Extracts a zip, 7z or rar archive into an empty or new directory.
        The member list is validated first; on any error or cancellation the
        destination is removed again (or emptied if it existed before).

    Args:
        archive (Path): Path of the archive.
        dest (Path): Destination directory; must not exist or be empty.
        progress (Callable[[str], None] | None): Receives status/member names. Defaults to None.
        cancel (threading.Event | None): When set, extraction stops. Defaults to None.
        rar_search_dirs (Sequence[Path] | None): Directories with bundled RAR tools;
            None uses the default locations. Defaults to None.

    Returns:
        None

    Raises:
        UnsafeArchiveError: Unsafe names, links, special files, bombs.
        UnsupportedArchiveError: Unknown archive format.
        MissingToolError: RAR archive but no backend (nothing is created then).
        DownloadCancelled: Cancel event was set.
        ArchiveError: Any other extraction problem, or a non-empty destination.
    """
    archive = Path(archive)
    dest = Path(dest)
    fmt = detect_format(archive)

    backend: RarBackend | None = None
    if fmt == "rar":
        dirs = _default_search_dirs() if rar_search_dirs is None else list(rar_search_dirs)
        backend = find_rar_backend(dirs)
        if backend is None:
            raise MissingToolError("No RAR extraction backend found", user_hint=RAR_MISSING_HINT)

    _check_cancel(cancel)
    lister = {"zip": _list_zip, "7z": _list_7z, "rar": _list_rar}[fmt]
    entries = lister(archive)
    _validate_entries(entries)

    existed = dest.exists()
    if existed and (not dest.is_dir() or any(dest.iterdir())):
        raise ArchiveError(f"Destination is not an empty directory: {dest}")
    declared = sum(max(e.size, 0) for e in entries)
    try:
        free = shutil.disk_usage(dest if existed else _existing_ancestor(dest)).free
    except OSError:
        free = None
    if free is not None and declared > free:
        raise ArchiveError(
            f"Not enough free disk space ({declared} bytes needed, {free} available)",
            user_hint="There is not enough free disk space to extract this archive.",
        )
    created = [] if existed else _make_dirs(dest)

    try:
        _check_cancel(cancel)
        if fmt == "zip":
            _extract_zip(archive, dest, progress, cancel)
        elif fmt == "7z":
            _extract_7z(archive, dest, progress, cancel)
        else:
            assert backend is not None  # noqa: S101 - guaranteed by the check above
            _extract_rar(archive, dest, backend, progress, cancel, declared + RAR_SIZE_TOLERANCE)
        _verify_result(dest)
        if fmt == "rar":
            _normalize_permissions(dest)
    except BaseException:
        if existed:
            _clear_directory(dest)
        else:
            _remove_created(created)
        raise


def flatten_single_root(dest: Path) -> None:
    """
    Function: flatten_single_root
    Description: If the directory contains exactly one sub-directory and nothing
        else, moves that directory's content one level up (behaviour of v1.1.5).

    Args:
        dest (Path): Directory to normalise.

    Returns:
        None
    """
    items = list(dest.iterdir())
    if len(items) != 1 or items[0].is_symlink() or not items[0].is_dir():
        return
    nested = items[0]
    # Rename first so a child with the same name as the wrapper cannot collide.
    temp = dest / f".flatten-{uuid.uuid4().hex}"
    nested.rename(temp)
    for child in list(temp.iterdir()):
        shutil.move(str(child), str(dest / child.name))
    temp.rmdir()
