"""Fixed application constants (see docs/ARCHITEKTUR.md section 5.1)."""

from crosspatch import __version__

APP_NAME = "CrossPatch"
APP_VERSION = __version__  # never repeat the version as a literal
STEAM_APP_ID = 2486820
GB_GAME_ID = 21640
GB_CROSSPATCH_TOOL_ID = 20804
GB_API_BASE = "https://gamebanana.com/apiv11"
GITHUB_REPO = "LinkDarkshire/CrossPatch"
UPDATE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
USER_AGENT = f"CrossPatch/{APP_VERSION} (+https://github.com/{GITHUB_REPO})"
UE4SS_GB_URL = "https://gamebanana.com/tools/20876"
UE4SS_PROTON_LAUNCH_OPTION = 'WINEDLLOVERRIDES="dwmapi=n,b" %command%'
KEYRING_SERVICE = "CrossPatch-GameBanana"
KEYRING_ACCOUNT = "session"
