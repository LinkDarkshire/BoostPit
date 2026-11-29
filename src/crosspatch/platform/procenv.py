"""Clean process environments for child processes (AppImage / PyInstaller variables)."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

_REMOVED_VARS = (
    "PYTHONHOME",
    "PYTHONPATH",
    "QT_PLUGIN_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "GIO_MODULE_DIR",
)


def _strip_appdir(value: str, appdir: str) -> str:
    """
    Function: _strip_appdir
    Description: Removes AppDir entries plus empty and relative entries from a path list.

    Args:
        value (str): Colon/semicolon separated path list.
        appdir (str): AppDir prefix; if empty no AppDir filtering is done.

    Returns:
        str: The filtered path list (absolute entries only).
    """
    prefix = appdir.rstrip("/")
    kept_all = [i for i in value.split(os.pathsep) if i and os.path.isabs(i)]  # noqa: PTH117
    if not prefix:
        return os.pathsep.join(kept_all)
    kept = [item for item in kept_all if item != prefix and not item.startswith(prefix + "/")]
    return os.pathsep.join(kept)


def clean_subprocess_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """
    Function: clean_subprocess_env
    Description: Builds an environment for child processes without the
        variables injected by AppImage or PyInstaller, which would break
        system tools such as xdg-open, steam or flatpak.

    Args:
        env (Mapping[str, str] | None): Source environment. Defaults to os.environ.

    Returns:
        dict[str, str]: A new dictionary; an unchanged copy when not bundled.
    """
    result = dict(os.environ if env is None else env)
    frozen = bool(getattr(sys, "frozen", False))
    if not (result.get("APPIMAGE") or result.get("APPDIR") or frozen):
        return result
    original = result.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        result["LD_LIBRARY_PATH"] = original
    else:
        result.pop("LD_LIBRARY_PATH", None)
    for name in _REMOVED_VARS:
        result.pop(name, None)
    appdir = result.pop("APPDIR", "")
    for name in ("APPIMAGE", "ARGV0", "OWD"):
        result.pop(name, None)
    for name in ("PATH", "XDG_DATA_DIRS"):
        if name in result:
            result[name] = _strip_appdir(result[name], appdir)
    return result
