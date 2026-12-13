"""Locates and runs the external BoostPitParser and evaluates its v2 report (ADR-029).

``GC_HEAP_LIMIT`` is passed as DOTNET_GCHeapHardLimit, which is parsed as hex (1 GiB).
"""

from __future__ import annotations

import json
import logging
import os
import platform
import subprocess  # noqa: S404 - the parser is started with an argument list only
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Literal, cast

from ..errors import ParserError
from ..platform.procenv import clean_subprocess_env

logger = logging.getLogger(__name__)

ParserKind = Literal["pak", "iostore"]
ArchiveStatus = Literal[
    "ok", "empty", "encrypted", "unsupported_compression", "iostore_incomplete", "error"
]

ENV_PARSER = "BOOSTPIT_PARSER"
PARSER_NAME = "BoostPitParser"
SCHEMA_VERSION = 2
MAX_STDOUT_BYTES = 64 * 1024 * 1024
MAX_STDERR_BYTES = 64 * 1024
DEFAULT_TIMEOUT_S = 120.0
GC_HEAP_LIMIT = "0x40000000"
REASON_TOO_OLD = "parser too old"
_STATUSES = frozenset(
    {"ok", "empty", "encrypted", "unsupported_compression", "iostore_incomplete", "error"}
)
_READABLE = frozenset({"ok", "empty"})
UE_ASSET_SUFFIXES = frozenset({".uasset", ".uexp", ".ubulk", ".uptnl"})
_TARGET_FRAMEWORKS = ("net8.0", "net7.0")


@dataclass(frozen=True)
class ArchiveReport:
    """
    Class: ArchiveReport
    Description: Result of the parser for one archive.

    Attributes:
        name (str): Archive file name.
        kind (ParserKind): 'pak' or 'iostore'.
        status (ArchiveStatus): Readability status of the archive.
        files (tuple[str, ...]): Game file paths inside this archive only.
        reason (str | None): Explanation for a non-ok status.
        rel_path (str): Path of the archive relative to the mod folder.
    """

    name: str
    kind: ParserKind
    status: ArchiveStatus
    files: tuple[str, ...]
    reason: str | None
    rel_path: str = ""

    @property
    def names_known(self) -> bool:
        """
        Function: ArchiveReport.names_known
        Description: Tells whether the file name list of this archive is usable for the
            conflict check (ok/empty, or unsupported compression with a filled list).

        Args:
            None

        Returns:
            bool: True if the file names are known.
        """
        return self.status in _READABLE or (
            self.status == "unsupported_compression" and len(self.files) > 0
        )


@dataclass(frozen=True)
class ParseReport:
    """
    Class: ParseReport
    Description: Parser result for a whole mod folder.

    Attributes:
        schema_version (int): Version of the parser output contract.
        archives (tuple[ArchiveReport, ...]): One entry per archive.
    """

    schema_version: int
    archives: tuple[ArchiveReport, ...]

    @property
    def readable(self) -> bool:
        """
        Function: ParseReport.readable
        Description: Tells whether the file names of every archive are known (see names_known).

        Args:
            None

        Returns:
            bool: True if no archive is unreadable.
        """
        return not self.unreadable

    @property
    def unreadable(self) -> tuple[ArchiveReport, ...]:
        """
        Function: ParseReport.unreadable
        Description: Lists the archives whose content could not be determined.

        Args:
            None

        Returns:
            tuple[ArchiveReport, ...]: Archives whose file names are not known.
        """
        return tuple(a for a in self.archives if not a.names_known)

    @property
    def content_unverifiable(self) -> tuple[ArchiveReport, ...]:
        """
        Function: ParseReport.content_unverifiable
        Description: Lists archives whose names are known but whose content is compressed
            with an unsupported method (e.g. Oodle); names suffice for conflicts.

        Args:
            None

        Returns:
            tuple[ArchiveReport, ...]: Archives with status unsupported_compression and names.
        """
        return tuple(
            a for a in self.archives if a.status == "unsupported_compression" and a.names_known
        )


@dataclass(frozen=True)
class ConflictResult:
    """
    Class: ConflictResult
    Description: Outcome of a conflict check between mods.

    Attributes:
        conflicts (dict[str, tuple[str, ...]]): conflict_key to the sorted mod names.
        unchecked (dict[str, tuple[str, ...]]): Mod name to reasons why it could not be
            checked; such mods are never reported as conflict-free.
        content_unchecked (dict[str, tuple[str, ...]]): Mod name to archive names whose
            names were checked but whose content is unverifiable (unsupported compression).
        conflict_files (dict[str, tuple[str, ...]]): conflict_key to the original paths
            (for display).
    """

    conflicts: dict[str, tuple[str, ...]]
    unchecked: dict[str, tuple[str, ...]]
    content_unchecked: dict[str, tuple[str, ...]] = field(default_factory=dict)
    conflict_files: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _is_usable(path: Path, system: str) -> bool:
    """
    Function: _is_usable
    Description: Checks that a candidate is an existing file the platform can execute.

    Args:
        path (Path): Candidate parser path.
        system (str): Platform name as returned by platform.system().

    Returns:
        bool: True if the file exists and (on POSIX) has the execute bit.
    """
    try:
        if not path.is_file():
            return False
    except OSError:
        return False
    if system == "Windows":
        return path.suffix.lower() == ".exe"
    if path.suffix.lower() in (".exe", ".dll"):
        return False
    return os.access(path, os.X_OK)


def _candidates(system: str, appdir: Path, repo_root: Path) -> list[Path]:
    """
    Function: _candidates
    Description: Lists the bundled and development parser locations in priority order.

    Args:
        system (str): Platform name as returned by platform.system().
        appdir (Path): Root of the installation (AppDir or filesystem root).
        repo_root (Path): Repository root used for the development publish paths.

    Returns:
        list[Path]: Candidate paths; .exe only on Windows.
    """
    exe = f"{PARSER_NAME}.exe" if system == "Windows" else PARSER_NAME
    result = [
        appdir / "usr" / "lib" / "boostpit" / exe,
        appdir / "usr" / "lib" / "boostpit" / "parser" / exe,
    ]
    for tfm in _TARGET_FRAMEWORKS:
        base = repo_root / "tools" / PARSER_NAME / "bin" / "Release" / tfm
        result.extend([base / "publish" / exe, base / exe])
    return result


def find_parser(
    env: Mapping[str, str] | None = None,
    system: str | None = None,
    appdir: Path | None = None,
    *,
    repo_root: Path | None = None,
) -> Path | None:
    """
    Function: find_parser
    Description: Finds a runnable BoostPitParser: BOOSTPIT_PARSER override, then the
        bundled parser, then the development publish directory. Files that are missing
        or not executable are skipped (non-executable ones with a warning).

    Args:
        env (Mapping[str, str] | None): Environment to read overrides from. Defaults to
            os.environ. BOOSTPIT_PARSER is trusted as is: on Linux any executable file
            is accepted, including a .exe with the execute bit set.
        system (str | None): Platform name (platform.system()). Defaults to the current one.
        appdir (Path | None): Installation root. Defaults to $APPDIR or the filesystem root.
        repo_root (Path | None): Repository root for development paths. Defaults to this checkout.

    Returns:
        Path | None: Path of the parser, or None if none is usable.
    """
    environ = os.environ if env is None else env
    plat = platform.system() if system is None else system
    root = appdir if appdir is not None else Path(environ.get("APPDIR") or "/")
    repo = repo_root if repo_root is not None else Path(__file__).resolve().parents[3]
    override = environ.get(ENV_PARSER)
    if override:
        path = Path(override)
        if path.is_file() and (plat == "Windows" or os.access(path, os.X_OK)):
            return path
        logger.warning("%s=%s is missing or not executable, ignoring it", ENV_PARSER, override)
    for cand in _candidates(plat, root, repo):
        if _is_usable(cand, plat):
            return cand
        if plat != "Windows" and cand.is_file():
            logger.warning("Parser candidate %s is not executable, skipping it", cand)
    return None


def self_contained_parser_available() -> bool:
    """
    Function: self_contained_parser_available
    Description: Tells whether a runnable parser exists (kept for the legacy UI).

    Args:
        None

    Returns:
        bool: True if find_parser finds a parser.
    """
    return find_parser() is not None


ANALYSIS_OFF_HINT = "Conflict analysis is off: no pak parser found."


def conflict_analysis_hint() -> str | None:
    """
    Function: conflict_analysis_hint
    Description: Gives the UI a status-line text when the conflict analysis is disabled
        because no runnable parser exists (the app keeps working, NFA-02).

    Args:
        None

    Returns:
        str | None: The hint, or None if a parser is available.
    """
    return None if find_parser() is not None else ANALYSIS_OFF_HINT


def _drain(stream: IO[bytes], limit: int, sink: list[bytes], overflow: threading.Event) -> None:
    """
    Function: _drain
    Description: Reads a pipe to its end, keeping at most `limit` bytes and flagging overflow.

    Args:
        stream (IO[bytes]): Pipe to read.
        limit (int): Maximum number of bytes to keep.
        sink (list[bytes]): Receives the kept chunks.
        overflow (threading.Event): Set when more than `limit` bytes arrived.

    Returns:
        None
    """
    kept = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            return
        if kept + len(chunk) > limit:
            overflow.set()
            chunk = chunk[: max(0, limit - kept)]
        kept += len(chunk)
        sink.append(chunk)


def _parser_env() -> dict[str, str]:
    """
    Function: _parser_env
    Description: Builds the child environment: cleaned of AppImage variables and with a
        .NET heap limit unless the caller already set one.

    Args:
        None

    Returns:
        dict[str, str]: Environment for the parser process.
    """
    env = clean_subprocess_env()
    env.setdefault("DOTNET_GCHeapHardLimit", GC_HEAP_LIMIT)
    env.setdefault("DOTNET_CLI_TELEMETRY_OPTOUT", "1")
    return env


def _execute(cmd: list[str], timeout_s: float) -> tuple[int, bytes, str]:
    """
    Function: _execute
    Description: Runs the parser with bounded output and a timeout; kills it on overrun.

    Args:
        cmd (list[str]): Argument list (no shell).
        timeout_s (float): Maximum run time in seconds.

    Returns:
        tuple[int, bytes, str]: Exit code, stdout bytes and decoded stderr text.

    Raises:
        ParserError: If the process cannot start, times out or prints too much.
    """
    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed argument list, no shell
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_parser_env(),
        )
    except OSError as exc:
        raise ParserError(
            f"Cannot start parser {cmd[0]}: {exc}",
            user_hint="The conflict analysis tool could not be started.",
        ) from exc
    out: list[bytes] = []
    err: list[bytes] = []
    overflow = threading.Event()
    threads = [
        threading.Thread(
            target=_drain,
            args=(cast("IO[bytes]", proc.stdout), MAX_STDOUT_BYTES, out, overflow),
            daemon=True,
        ),
        threading.Thread(
            target=_drain,
            args=(cast("IO[bytes]", proc.stderr), MAX_STDERR_BYTES, err, threading.Event()),
            daemon=True,
        ),
    ]
    for t in threads:
        t.start()
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise ParserError(
            f"Parser timed out after {timeout_s:g} s",
            user_hint="The conflict analysis took too long and was cancelled.",
        ) from exc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for t in threads:
            t.join(timeout=5)
    if overflow.is_set():
        raise ParserError(
            f"Parser output exceeds {MAX_STDOUT_BYTES} bytes",
            user_hint="The conflict analysis returned too much data.",
        )
    return proc.returncode, b"".join(out), b"".join(err).decode("utf-8", errors="replace")


def _archive_from_json(item: object) -> ArchiveReport:
    """
    Function: _archive_from_json
    Description: Converts one archive entry of the v2 report; malformed data becomes an
        'error' archive instead of being trusted.

    Args:
        item (object): Decoded JSON value of one archive.

    Returns:
        ArchiveReport: The validated archive report.
    """
    if not isinstance(item, dict):
        return ArchiveReport("<unknown>", "pak", "error", (), "malformed archive entry")
    name = str(item.get("name") or "<unknown>")
    kind: ParserKind = "iostore" if item.get("kind") == "iostore" else "pak"
    reason_raw = item.get("reason")
    reason = str(reason_raw) if reason_raw else None
    raw_status = item.get("status")
    files_raw = item.get("files")
    rel = str(item.get("rel_path") or name)
    if raw_status not in _STATUSES:
        return ArchiveReport(name, kind, "error", (), f"unknown status {raw_status!r}", rel)
    files: list[str] = []
    if isinstance(files_raw, list) and all(isinstance(f, str) for f in files_raw):
        files = list(files_raw)
    elif raw_status in _READABLE:
        return ArchiveReport(name, kind, "error", (), "malformed file list", rel)
    return ArchiveReport(name, kind, cast("ArchiveStatus", raw_status), tuple(files), reason, rel)


def _legacy_report(data: dict[str, Any]) -> ParseReport:
    """
    Function: _legacy_report
    Description: Converts v1 output (no per-archive status) into a report in which every
        archive is an error, so nothing is ever treated as checked.

    Args:
        data (dict[str, Any]): Decoded v1 JSON object.

    Returns:
        ParseReport: Report with schema_version 1 and only 'error' archives.
    """
    names: list[str] = []
    pak_data = data.get("pak_data")
    if isinstance(pak_data, dict) and isinstance(pak_data.get("pak_files"), list):
        names = [
            str(p.get("file_name") or "<unknown>")
            for p in pak_data["pak_files"]
            if isinstance(p, dict)
        ]
    if not names:
        names = ["<unknown>"]
    archives = tuple(ArchiveReport(n, "pak", "error", (), REASON_TOO_OLD) for n in names)
    return ParseReport(1, archives)


def parse_report(data: object) -> ParseReport:
    """
    Function: parse_report
    Description: Validates decoded parser JSON and turns it into a ParseReport.

    Args:
        data (object): Decoded JSON document.

    Returns:
        ParseReport: The report; v1 documents yield only 'error' archives.

    Raises:
        ParserError: If the document is not a JSON object or has an unknown format.
    """
    if not isinstance(data, dict):
        raise ParserError(
            "Parser output is not a JSON object",
            user_hint="The conflict analysis returned an unknown format.",
        )
    version = data.get("schema_version")
    if version is None or version == 1:
        return _legacy_report(data)
    if version != SCHEMA_VERSION or not isinstance(data.get("archives"), list):
        raise ParserError(
            f"Unsupported parser report (schema_version={version!r})",
            user_hint="The conflict analysis returned an unknown format.",
        )
    return ParseReport(SCHEMA_VERSION, tuple(_archive_from_json(a) for a in data["archives"]))


def run_parser(mod_dir: Path, *, parser: Path, timeout_s: float = DEFAULT_TIMEOUT_S) -> ParseReport:
    """
    Function: run_parser
    Description: Runs the parser on a mod folder and evaluates the report. Exit code 2
        (some archives unreadable) is a normal result, not an error.

    Args:
        mod_dir (Path): Mod folder; always passed as an absolute path.
        parser (Path): Parser executable.
        timeout_s (float): Maximum run time in seconds. Defaults to 120.

    Returns:
        ParseReport: Per-archive report.

    Raises:
        ParserError: On start failure, exit code other than 0/2, timeout, oversized
            output or invalid JSON.
    """
    target = mod_dir.resolve()
    if not target.is_dir():
        raise ParserError(f"Mod folder does not exist: {target}")
    code, stdout, stderr = _execute([str(parser), "--path", str(target)], timeout_s)
    if code not in (0, 2):
        raise ParserError(
            f"Parser exited with code {code}: {stderr.strip()[:500]}",
            user_hint="The conflict analysis failed for this mod.",
        )
    try:
        data = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ParserError(
            f"Parser printed invalid JSON: {exc}",
            user_hint="The conflict analysis returned unreadable data.",
        ) from exc
    return parse_report(data)


def report_to_pak_data(report: ParseReport) -> dict[str, Any]:
    """
    Function: report_to_pak_data
    Description: Builds the `pak_data` structure stored in info.json, including the
        per-archive status (legacy keys pak_files/files_index/total_files are kept).

    Args:
        report (ParseReport): Parser report.

    Returns:
        dict[str, Any]: JSON-serialisable pak_data.
    """
    pak_files = [
        {
            "file_name": a.name,
            "file_path": a.rel_path or a.name,
            "kind": a.kind,
            "status": a.status,
            "reason": a.reason,
            "files": list(a.files),
        }
        for a in report.archives
    ]
    index = [{"path": f, "archive": a.name} for a in report.archives for f in a.files]
    return {
        "schema_version": report.schema_version,
        "pak_files": pak_files,
        "files_index": index,
        "total_files": len(index),
        "total_size": 0,
    }


def pak_data_to_report(pak_data: object) -> ParseReport | None:
    """
    Function: pak_data_to_report
    Description: Reads a stored pak_data back into a report. Old entries without a
        per-archive status are unknown and yield None so that they get re-checked.

    Args:
        pak_data (object): Value of info.json key `pak_data`.

    Returns:
        ParseReport | None: The report, or None if the entry is old or malformed.
    """
    if not isinstance(pak_data, dict) or pak_data.get("schema_version") != SCHEMA_VERSION:
        return None
    entries = pak_data.get("pak_files")
    if not isinstance(entries, list):
        return None
    archives = []
    for e in entries:
        if not isinstance(e, dict) or e.get("status") not in _STATUSES:
            return None
        archives.append(
            _archive_from_json({**e, "name": e.get("file_name"), "rel_path": e.get("file_path")})
        )
    return ParseReport(SCHEMA_VERSION, tuple(archives))


def conflict_key(path: str) -> str:
    """
    Function: conflict_key
    Description: Normalises a game file path for comparison between mods: forward slashes,
        no leading slash, casefolded, and without an Unreal asset suffix (.uasset, .uexp,
        .ubulk, .uptnl). Other suffixes (.acb, .awb, ...) stay part of the key.

    Args:
        path (str): Game file path as listed by the parser.

    Returns:
        str: The comparison key.
    """
    key = path.replace("\\", "/").lstrip("/").casefold()
    slash = key.rfind("/")
    dot = key.rfind(".")
    if dot > slash + 1 and key[dot:] in UE_ASSET_SUFFIXES:
        key = key[:dot]
    return key


def check_conflicts(
    mods: Mapping[str, ParseReport | None],
    *,
    active_archives: Mapping[str, frozenset[str]] | None = None,
) -> ConflictResult:
    """
    Function: check_conflicts
    Description: Finds game files provided by more than one mod. Files are compared per mod
        over its active archives (variants of one mod never conflict) via conflict_key.
        A mod with archives of unknown names (or without any report) is listed as
        unchecked, never as conflict-free.

    Args:
        mods (Mapping[str, ParseReport | None]): Mod name to its report; None = not analysed.
        active_archives (Mapping[str, frozenset[str]] | None): Mod name to the rel_path
            values of its active archives; a missing entry or None means all are active.

    Returns:
        ConflictResult: Conflicts between mods plus unchecked and content-unverifiable mods.
    """
    unchecked: dict[str, tuple[str, ...]] = {}
    content_unchecked: dict[str, tuple[str, ...]] = {}
    providers: dict[str, list[str]] = {}
    originals: dict[str, set[str]] = {}
    for mod, report in mods.items():
        if report is None:
            unchecked[mod] = ("not analysed",)
            continue
        active = active_archives.get(mod) if active_archives is not None else None
        archives = tuple(a for a in report.archives if active is None or a.rel_path in active)
        bad = tuple(a for a in archives if not a.names_known)
        if bad:
            unchecked[mod] = tuple(
                f"{a.name}: {a.status}" + (f" ({a.reason})" if a.reason else "") for a in bad
            )
        unverifiable = tuple(
            a.name for a in archives if a.status == "unsupported_compression" and a.names_known
        )
        if unverifiable:
            content_unchecked[mod] = unverifiable
        keys: dict[str, str] = {}
        for a in archives:
            if a.names_known:
                for f in a.files:
                    keys.setdefault(conflict_key(f), f)
        for key, original in keys.items():
            providers.setdefault(key, []).append(mod)
            originals.setdefault(key, set()).add(original)
    conflicts = {k: tuple(sorted(m)) for k, m in providers.items() if len(m) > 1}
    conflict_files = {k: tuple(sorted(originals[k])) for k in conflicts}
    return ConflictResult(conflicts, unchecked, content_unchecked, conflict_files)


def _read_info(info_path: Path) -> dict[str, Any]:
    """
    Function: _read_info
    Description: Reads info.json, tolerating a missing or broken file.

    Args:
        info_path (Path): Path of info.json.

    Returns:
        dict[str, Any]: Decoded object, or an empty dict.
    """
    try:
        data = json.loads(info_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cast("dict[str, Any]", data) if isinstance(data, dict) else {}


def generate_mod_pak_manifest(mod_path: str | Path, *, force: bool = False) -> dict[str, Any]:
    """
    Function: generate_mod_pak_manifest
    Description: Returns the pak_data of a mod, reusing the stored one when it carries
        per-archive status (also with 'error' archives; re-parse only on force or an older
        schema); otherwise runs the parser and stores a v2 result in info.json (results of a
        too-old parser are returned but never stored). Never raises; {} means "not analysed".

    Args:
        mod_path (str | Path): Mod folder.
        force (bool): Ignore stored data. Defaults to False.

    Returns:
        dict[str, Any]: pak_data, or {} when no parser is available or it failed.
    """
    folder = Path(mod_path)
    info_path = folder / "info.json"
    info = _read_info(info_path)
    if not force:
        stored = pak_data_to_report(info.get("pak_data"))
        if stored is not None:
            return cast("dict[str, Any]", info["pak_data"])
    parser = find_parser()
    if parser is None:
        logger.info("No pak parser available, conflict analysis is off")
        return {}
    try:
        report = run_parser(folder, parser=parser)
    except ParserError as exc:
        logger.warning("Pak analysis failed for %s: %s", folder, exc)
        return {}
    pak_data = report_to_pak_data(report)
    if report.schema_version == SCHEMA_VERSION and info_path.exists():
        info["pak_data"] = pak_data
        try:
            info_path.write_text(json.dumps(info, indent=2), encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not store pak_data in %s: %s", info_path, exc)
    return pak_data
