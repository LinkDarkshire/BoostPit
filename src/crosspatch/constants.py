"""Fixed application constants (see docs/ARCHITEKTUR.md sections 5.1 and 15.2)."""

from typing import Final

from crosspatch import __version__

# Product name and Nexus "Application-Name"; never change it after the Nexus application.
APP_NAME: Final = "BoostPit"
APP_SUBTITLE: Final = "Mod Manager for Sonic Racing CrossWorlds"
# Desktop file ID, Wayland app ID and icon name.
APP_ID: Final = "io.github.linkdarkshire.BoostPit"
# Folder name under XDG/APPDATA/LOCALAPPDATA.
APP_DIR_NAME: Final = "BoostPit"
APP_VERSION: Final = __version__  # never repeat the version as a literal
STEAM_APP_ID: Final = 2486820
GB_GAME_ID: Final = 21640
# GameBanana tool entry that delivers the 1-Click links.
GB_ONECLICK_TOOL_ID: Final = 20804
GB_API_BASE: Final = "https://gamebanana.com/apiv11"
GITHUB_REPO: Final = "LinkDarkshire/BoostPit"
SOURCE_URL: Final = f"https://github.com/{GITHUB_REPO}"  # GPL-3.0 section 5d/6, About dialog
UPDATE_URL: Final = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_URL: Final = f"{SOURCE_URL}/releases/latest"
USER_AGENT: Final = f"{APP_NAME}/{APP_VERSION} (+{SOURCE_URL})"
LICENSE_NAME: Final = "GPL-3.0"
RENAME_DATE: Final = "2026-11-29"  # date of the rename for the change notice (GPL-3.0 section 5a)
UPSTREAM_NAME: Final = "CrossPatch"  # origin of the fork
UPSTREAM_URL: Final = "https://github.com/nockcs/CrossPatch"
UPSTREAM_AUTHORS: Final = ("NockCS", "RED1")
ONECLICK_SCHEME: Final = "crosspatch"  # GameBanana delivers only this scheme; never change it
URL_PROTOCOL_DESCRIPTION: Final = "URL:CrossPatch Protocol"  # registry default value, as in v1.1.5
UE4SS_GB_URL: Final = "https://gamebanana.com/tools/20876"
UE4SS_PROTON_LAUNCH_OPTION: Final = 'WINEDLLOVERRIDES="dwmapi=n,b" %command%'
KEYRING_SERVICE: Final = "BoostPit-GameBanana"
KEYRING_ACCOUNT: Final = "session"
LEGACY_KEYRING_SERVICE: Final = "CrossPatch-GameBanana"
# Environment variable that switches to portable mode (value "1").
PORTABLE_ENV: Final = "BOOSTPIT_PORTABLE"
# Only for the data takeover (migration.py, paths.py) and the keyring takeover.
LEGACY_APP_DIR_NAME: Final = "CrossPatch"
LEGACY_PORTABLE_ENV: Final = "CROSSPATCH_PORTABLE"  # accepted alias of PORTABLE_ENV
