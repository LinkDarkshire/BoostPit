"""AppBridge: shell state of the QML window (tabs, status, profiles, apply/launch)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final
from urllib.parse import urlsplit

from PySide6.QtCore import Property, QCoreApplication, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from boostpit.constants import (
    APP_NAME,
    APP_SUBTITLE,
    APP_VERSION,
    LICENSE_NAME,
    RENAME_DATE,
    SOURCE_URL,
    UPSTREAM_NAME,
    UPSTREAM_URL,
)
from boostpit.core.perf_profile import (
    ProfileName,
    ResolvedProfile,
    choose_profile,
    resolve,
    set_switch,
    to_qml_map,
)
from boostpit.core.previews import PreviewSource
from boostpit.errors import BoostPitError, LaunchError
from boostpit.ui.bridge.dialogs import DialogsBridge
from boostpit.ui.images.preview_provider import preview_url

_LOG = logging.getLogger(__name__)

TAB_COUNT: Final = 3
# Hosts the app may open in the system browser (exact match or subdomain).
ALLOWED_EXTERNAL_HOSTS: Final[tuple[str, ...]] = ("github.com", "gamebanana.com", "nexusmods.com")
MAX_STATUS_CHARS: Final = 300
MAX_PROFILES: Final = 200
MAX_PROFILE_NAME_CHARS: Final = 80
MAX_CHANGES: Final = 1_000_000


def _tr(text: str) -> str:
    """
    Function: _tr
    Description: Translates a user-visible string in the AppBridge context.

    Args:
        text (str): English source text.

    Returns:
        str: Translated text.
    """
    return QCoreApplication.translate("AppBridge", text)


def is_https_url(url: str) -> bool:
    """
    Function: is_https_url
    Description: Tells whether a URL may be opened in the system browser: https with a host,
        no credentials and no control characters.

    Args:
        url (str): URL to check.

    Returns:
        bool: True if the URL is acceptable.
    """
    if not url or len(url) > 2048 or any(ord(c) < 0x21 or ord(c) == 0x7F for c in url):
        return False
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc


def is_allowed_external_url(url: str) -> bool:
    """
    Function: is_allowed_external_url
    Description: Tells whether a link may be opened by openExternal: https (see is_https_url)
        and a host from ALLOWED_EXTERNAL_HOSTS or one of their subdomains. The host is taken
        from Qt's strict URL parser and must equal urllib's; backslashes and percent escapes in
        the authority and ports other than 443 are refused.

    Args:
        url (str): URL to check.

    Returns:
        bool: True if the link may be opened.
    """
    if not is_https_url(url):
        return False
    parts = urlsplit(url)
    # Parser differences are a classic bypass: refuse backslashes and percent escapes in the
    # authority and require that Qt's strict parser agrees with urllib on the host.
    if "\\" in parts.netloc or "%" in parts.netloc:
        return False
    qurl = QUrl(url, QUrl.ParsingMode.StrictMode)
    if not qurl.isValid() or qurl.port(443) != 443:
        return False
    host = qurl.host().lower().rstrip(".")
    if host != (parts.hostname or "").lower().rstrip("."):
        return False
    return any(host == h or host.endswith("." + h) for h in ALLOWED_EXTERNAL_HOSTS)


def _constant_text(value: str) -> Property:
    """
    Function: _constant_text
    Description: Builds a constant read-only string property for QML.

    Args:
        value (str): The fixed value.

    Returns:
        Property: A constant QML property returning the value.
    """

    def getter(self: QObject) -> str:
        """
        Function: _constant_text.getter
        Description: Returns the fixed value of the property.

        Args:
            self (QObject): The bridge instance (unused).

        Returns:
            str: The fixed value.
        """
        return value

    return Property(str, getter, constant=True)


class AppBridge(QObject):
    """
    Class: AppBridge
    Description: Shell state for QML (App singleton): current tab, status line, profile list,
        number of unapplied changes, busy flag. Apply and Save & Launch are reported by
        signals (and optional handlers); the Installed controller does the real work.

    Attributes:
        appName, appSubtitle, appVersion, sourceUrl, upstreamName, upstreamUrl, licenseName,
            renameDate (Property): Constant product identity for QML.
        currentTabChanged (Signal): The tab changed.
        statusTextChanged (Signal): The status line changed.
        pendingChangesChanged (Signal): The unapplied change count changed.
        profilesChanged (Signal): The profile list or the active profile changed.
        busyChanged (Signal): The busy flag changed.
        activityRunningChanged (Signal): The activityRunning flag changed.
        applyRequested (Signal): The user pressed Apply.
        saveAndLaunchRequested (Signal): The user pressed Save & Launch.
        profileChangeRequested (Signal): The user chose another profile (name).
        profileChanged (Signal): The performance profile (Profile map) changed.
    """

    currentTabChanged = Signal()  # noqa: N815
    statusTextChanged = Signal()  # noqa: N815
    pendingChangesChanged = Signal()  # noqa: N815
    profilesChanged = Signal()  # noqa: N815
    busyChanged = Signal()  # noqa: N815
    activityRunningChanged = Signal()  # noqa: N815
    applyRequested = Signal()  # noqa: N815
    saveAndLaunchRequested = Signal()  # noqa: N815
    profileChangeRequested = Signal(str)  # noqa: N815
    profileChanged = Signal()  # noqa: N815

    def __init__(
        self,
        dialogs: DialogsBridge | None = None,
        launch_game: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: AppBridge.__init__
        Description: Creates the bridge.

        Args:
            dialogs (DialogsBridge | None): Used to report launch errors.
            launch_game (Callable[[], None] | None): Starts the game; may raise LaunchError.
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._dialogs = dialogs
        self._launch_game = launch_game
        self._tab = 0
        self._status = ""
        self._pending = 0
        self._profiles: list[str] = []
        self._active = ""
        self._busy = False
        self._activities: dict[str, int] = {}
        self._activity_running = False
        self._handle_apply: Callable[[], None] | None = None
        self._handle_save_launch: Callable[[], None] | None = None
        self._perf_cfg: dict[str, Any] | None = None
        self._perf_save: Callable[[], None] | None = None
        self._perf_deck = False
        self._perf: ResolvedProfile = resolve({}, steam_deck=False)
        self._perf_map: dict[str, Any] = to_qml_map(self._perf)

    # ----- properties -------------------------------------------------

    # Constant product identity (docs/ARCHITEKTUR.md section 15.3); QML never hard-codes it.
    appName = _constant_text(APP_NAME)  # noqa: N815
    appSubtitle = _constant_text(APP_SUBTITLE)  # noqa: N815
    appVersion = _constant_text(APP_VERSION)  # noqa: N815
    sourceUrl = _constant_text(SOURCE_URL)  # noqa: N815
    upstreamName = _constant_text(UPSTREAM_NAME)  # noqa: N815
    upstreamUrl = _constant_text(UPSTREAM_URL)  # noqa: N815
    licenseName = _constant_text(LICENSE_NAME)  # noqa: N815
    renameDate = _constant_text(RENAME_DATE)  # noqa: N815

    def _get_tab(self) -> int:
        """
        Function: AppBridge._get_tab
        Description: Getter of currentTab.

        Args:
            None

        Returns:
            int: Index 0 (Installed), 1 (Browse) or 2 (Settings).
        """
        return self._tab

    currentTab = Property(int, _get_tab, notify=currentTabChanged)  # noqa: N815

    def _get_status(self) -> str:
        """
        Function: AppBridge._get_status
        Description: Getter of statusText.

        Args:
            None

        Returns:
            str: Text of the status line.
        """
        return self._status

    statusText = Property(str, _get_status, notify=statusTextChanged)  # noqa: N815

    def _get_pending(self) -> int:
        """
        Function: AppBridge._get_pending
        Description: Getter of pendingChanges.

        Args:
            None

        Returns:
            int: Number of changes that are not applied yet.
        """
        return self._pending

    pendingChanges = Property(int, _get_pending, notify=pendingChangesChanged)  # noqa: N815

    def _get_profiles(self) -> list[str]:
        """
        Function: AppBridge._get_profiles
        Description: Getter of profiles.

        Args:
            None

        Returns:
            list[str]: Profile names.
        """
        return list(self._profiles)

    profiles = Property("QVariantList", _get_profiles, notify=profilesChanged)  # type: ignore[arg-type]

    def _get_active(self) -> str:
        """
        Function: AppBridge._get_active
        Description: Getter of activeProfile.

        Args:
            None

        Returns:
            str: Name of the active profile ("" if none).
        """
        return self._active

    activeProfile = Property(str, _get_active, notify=profilesChanged)  # noqa: N815

    def _get_busy(self) -> bool:
        """
        Function: AppBridge._get_busy
        Description: Getter of busy.

        Args:
            None

        Returns:
            bool: True while apply or launch runs; the bottom bar disables its buttons.
        """
        return self._busy

    busy = Property(bool, _get_busy, notify=busyChanged)

    def _get_activity_running(self) -> bool:
        """
        Function: AppBridge._get_activity_running
        Description: Getter of activityRunning.

        Args:
            None

        Returns:
            bool: True while a registered background activity (update check, download,
            installation) runs; it drives the header animation, not the button lock.
        """
        return self._activity_running

    activityRunning = Property(  # noqa: N815
        bool, _get_activity_running, notify=activityRunningChanged
    )

    def _get_perf_map(self) -> dict[str, Any]:
        """
        Function: AppBridge._get_perf_map
        Description: Getter of profile (QML: App.profile; lowercase because QML
            property names may not start with an upper case letter).

        Args:
            None

        Returns:
            dict[str, Any]: The performance profile as camelCase map (name, autoSelected,
            animations, reducedMotion, preloadScreens, imageCacheMb, ...).
        """
        return self._perf_map

    profile = Property("QVariantMap", _get_perf_map, notify=profileChanged)  # type: ignore[arg-type]

    @property
    def performance(self) -> ResolvedProfile:
        """
        Function: AppBridge.performance
        Description: Returns the effective performance profile for Python consumers.

        Args:
            None

        Returns:
            ResolvedProfile: The current profile.
        """
        return self._perf

    # ----- slots ------------------------------------------------------

    @Slot(int)
    def setCurrentTab(self, index: int) -> None:  # noqa: N802
        """
        Function: AppBridge.setCurrentTab
        Description: Selects a tab; out-of-range indexes are ignored.

        Args:
            index (int): 0 (Installed), 1 (Browse) or 2 (Settings).

        Returns:
            None
        """
        if 0 <= index < TAB_COUNT and index != self._tab:
            self._tab = index
            self.currentTabChanged.emit()

    @Slot()
    def nextTab(self) -> None:  # noqa: N802
        """
        Function: AppBridge.nextTab
        Description: Selects the next tab, wrapping around.

        Args:
            None

        Returns:
            None
        """
        self.setCurrentTab((self._tab + 1) % TAB_COUNT)

    @Slot()
    def previousTab(self) -> None:  # noqa: N802
        """
        Function: AppBridge.previousTab
        Description: Selects the previous tab, wrapping around.

        Args:
            None

        Returns:
            None
        """
        self.setCurrentTab((self._tab - 1) % TAB_COUNT)

    @Slot(str)
    def setProfile(self, name: str) -> None:  # noqa: N802
        """
        Function: AppBridge.setProfile
        Description: Requests a profile change; only known, different names are forwarded.

        Args:
            name (str): Profile name chosen in the bottom bar.

        Returns:
            None
        """
        if name in self._profiles and name != self._active:
            self.profileChangeRequested.emit(name)

    @Slot()
    def apply(self) -> None:
        """
        Function: AppBridge.apply
        Description: Reports a click on Apply (ignored while busy).

        Args:
            None

        Returns:
            None
        """
        if self._busy:
            return
        if self._handle_apply is not None:
            self._handle_apply()
        self.applyRequested.emit()

    @Slot()
    def saveAndLaunch(self) -> None:  # noqa: N802
        """
        Function: AppBridge.saveAndLaunch
        Description: Reports a click on Save & Launch (ignored while busy) and calls the bound
            handler, which must save first and then start the game. Without a bound handler
            nothing is started (the safe choice: never launch with unsaved changes); a
            warning is logged.

        Args:
            None

        Returns:
            None
        """
        if self._busy:
            return
        self.saveAndLaunchRequested.emit()
        if self._handle_save_launch is not None:
            self._handle_save_launch()
        else:
            _LOG.warning("Save & Launch pressed but no handler is bound; nothing was started")

    @Slot()
    def launch(self) -> None:
        """
        Function: AppBridge.launch
        Description: Starts the game; errors are shown through the Dialogs bridge.

        Args:
            None

        Returns:
            None
        """
        if self._launch_game is None:
            return
        try:
            self._launch_game()
        except BoostPitError as exc:
            _LOG.error("Launch failed: %s", exc)
            hint = exc.user_hint if isinstance(exc, LaunchError) and exc.user_hint else None
            self._report(
                _tr("Launch failed"), hint or _tr("The game could not be started."), str(exc)
            )
        except Exception:
            _LOG.exception("Unexpected launch error")
            self._report(_tr("Launch failed"), _tr("The game could not be started."), "")

    @Slot(str)
    def openExternal(self, url: str) -> None:  # noqa: N802
        """
        Function: AppBridge.openExternal
        Description: Opens an https link in the system browser, but only for the hosts in
            ALLOWED_EXTERNAL_HOSTS; anything else is ignored.

        Args:
            url (str): URL coming from QML.

        Returns:
            None
        """
        if not is_allowed_external_url(url):
            _LOG.warning("Refusing to open a link that is not on the allowlist")
            return
        if not QDesktopServices.openUrl(QUrl(url)):
            _LOG.warning("Could not open link")

    @Slot(str, result=str)
    def previewUrl(self, remote_url: str) -> str:  # noqa: N802
        """
        Function: AppBridge.previewUrl
        Description: Turns a remote thumbnail URL into an image://preview URL for QML; the
            provider performs the host check again. Empty input yields an empty string.

        Args:
            remote_url (str): Thumbnail URL from the API.

        Returns:
            str: ``image://preview/remote/...`` or "".
        """
        if not remote_url:
            return ""
        return preview_url(PreviewSource("remote", remote_url, ""))

    # ----- Python API -------------------------------------------------

    def bind_handlers(
        self,
        apply: Callable[[], None] | None = None,
        save_and_launch: Callable[[], None] | None = None,
    ) -> None:
        """
        Function: AppBridge.bind_handlers
        Description: Registers the functions that perform Apply and Save & Launch.

        Args:
            apply (Callable[[], None] | None): Called on Apply.
            save_and_launch (Callable[[], None] | None): Called on Save & Launch instead of
                the plain launch.

        Returns:
            None
        """
        self._handle_apply = apply
        self._handle_save_launch = save_and_launch

    def attach_performance(
        self, cfg: dict[str, Any], save: Callable[[], None], *, steam_deck: bool
    ) -> ResolvedProfile:
        """
        Function: AppBridge.attach_performance
        Description: Connects the bridge to the configuration and resolves the profile
            (FA-88 detection result is passed in). Emits profileChanged.

        Args:
            cfg (dict[str, Any]): Live configuration (changed on user choices).
            save (Callable[[], None]): Persists the configuration.
            steam_deck (bool): Whether a Steam Deck was detected.

        Returns:
            ResolvedProfile: The effective profile.
        """
        self._perf_cfg = cfg
        self._perf_save = save
        self._perf_deck = steam_deck
        return self._publish(resolve(cfg, steam_deck=steam_deck))

    def _publish(self, profile: ResolvedProfile) -> ResolvedProfile:
        """
        Function: AppBridge._publish
        Description: Stores a profile, refreshes the QML map and notifies listeners.

        Args:
            profile (ResolvedProfile): The new effective profile.

        Returns:
            ResolvedProfile: The same profile.
        """
        self._perf = profile
        self._perf_map = to_qml_map(profile)
        self.profileChanged.emit()
        return profile

    def _persist_perf(self) -> None:
        """
        Function: AppBridge._persist_perf
        Description: Saves the configuration after a user choice; failures are logged only
            (the new profile stays active for this session).

        Args:
            None

        Returns:
            None
        """
        if self._perf_save is None:
            return
        try:
            self._perf_save()
        except (OSError, BoostPitError):
            _LOG.warning("Could not save the performance profile", exc_info=True)

    @Slot(str)
    def chooseProfile(self, name: str) -> None:  # noqa: N802
        """
        Function: AppBridge.chooseProfile
        Description: Applies a preset (light, balanced, full), saves it and switches every
            consumer live (FA-86, FA-89).

        Args:
            name (str): Profile name; other values (including custom) are ignored.

        Returns:
            None
        """
        if self._perf_cfg is None:
            return
        try:
            profile = choose_profile(self._perf_cfg, ProfileName(name))
        except ValueError:
            _LOG.warning("Ignoring invalid performance profile %r", name[:40])
            return
        self._publish(profile)
        self._persist_perf()

    @Slot(str, "QVariant")
    def setProfileSwitch(self, key: str, value: Any) -> None:  # noqa: N802
        """
        Function: AppBridge.setProfileSwitch
        Description: Changes one profile switch (the profile becomes custom if it then differs
            from every preset), saves it and applies it live (FA-87, FA-89).

        Args:
            key (str): Switch name in snake_case, for example "animations".
            value (Any): New value.

        Returns:
            None
        """
        if self._perf_cfg is None:
            return
        if isinstance(value, float) and value.is_integer():
            value = int(value)  # QML numbers arrive as double
        try:
            profile = set_switch(self._perf_cfg, key, value, steam_deck=self._perf_deck)
        except ValueError:
            _LOG.warning("Ignoring invalid performance switch %r", key[:40])
            return
        self._publish(profile)
        self._persist_perf()

    def set_profile_switches(self, changes: Mapping[str, Any]) -> None:
        """
        Function: AppBridge.set_profile_switches
        Description: Changes several profile switches at once and saves only one time.
            Invalid keys or values are skipped.

        Args:
            changes (Mapping[str, Any]): Switch name in snake_case to new value.

        Returns:
            None
        """
        if self._perf_cfg is None:
            return
        profile = None
        for key, value in changes.items():
            try:
                profile = set_switch(self._perf_cfg, key, value, steam_deck=self._perf_deck)
            except ValueError:
                _LOG.warning("Ignoring invalid performance switch %r", key[:40])
        if profile is None:
            return
        self._publish(profile)
        self._persist_perf()

    def set_status(self, text: str) -> None:
        """
        Function: AppBridge.set_status
        Description: Sets the status line text (shortened, control characters replaced).

        Args:
            text (str): New text.

        Returns:
            None
        """
        clean = "".join(" " if ord(c) < 0x20 or ord(c) == 0x7F else c for c in text)
        clean = clean[:MAX_STATUS_CHARS]
        if clean != self._status:
            self._status = clean
            self.statusTextChanged.emit()

    def set_pending_changes(self, count: int) -> None:
        """
        Function: AppBridge.set_pending_changes
        Description: Sets the number of unapplied changes (clamped to 0..MAX_CHANGES).

        Args:
            count (int): Number of changes.

        Returns:
            None
        """
        value = max(0, min(int(count), MAX_CHANGES))
        if value != self._pending:
            self._pending = value
            self.pendingChangesChanged.emit()

    def set_profiles(self, names: Sequence[str], active: str) -> None:
        """
        Function: AppBridge.set_profiles
        Description: Sets the profile list and the active profile. Names are shortened and
            limited in number; the active name is added if missing.

        Args:
            names (Sequence[str]): Profile names.
            active (str): Name of the active profile.

        Returns:
            None
        """
        cleaned = [n[:MAX_PROFILE_NAME_CHARS] for n in names[:MAX_PROFILES]]
        active = active[:MAX_PROFILE_NAME_CHARS]
        if active and active not in cleaned:
            cleaned.append(active)
        if cleaned != self._profiles or active != self._active:
            self._profiles = cleaned
            self._active = active
            self.profilesChanged.emit()

    def set_busy(self, busy: bool) -> None:
        """
        Function: AppBridge.set_busy
        Description: Sets the busy flag (apply or launch runs).

        Args:
            busy (bool): True while apply or launch runs.

        Returns:
            None
        """
        if busy != self._busy:
            self._busy = busy
            self.busyChanged.emit()

    def begin_activity(self, name: str) -> None:
        """
        Function: AppBridge.begin_activity
        Description: Registers a running background activity (update check, download,
            installation). Activities are counted per name; activityRunning stays true
            until every registration has ended. The button lock is not affected.

        Args:
            name (str): Name of the activity.

        Returns:
            None
        """
        self._activities[name] = self._activities.get(name, 0) + 1
        self._update_activity()

    def end_activity(self, name: str) -> None:
        """
        Function: AppBridge.end_activity
        Description: Ends one registration of a background activity; unknown names are
            ignored.

        Args:
            name (str): Name given to begin_activity.

        Returns:
            None
        """
        count = self._activities.get(name, 0) - 1
        if count > 0:
            self._activities[name] = count
        else:
            self._activities.pop(name, None)
        self._update_activity()

    def is_activity_running(self, name: str) -> bool:
        """
        Function: AppBridge.is_activity_running
        Description: Tells whether an activity of that name is registered.

        Args:
            name (str): Name of the activity.

        Returns:
            bool: True if at least one registration is open.
        """
        return name in self._activities

    def _update_activity(self) -> None:
        """
        Function: AppBridge._update_activity
        Description: Derives activityRunning from the registrations and notifies QML on a
            change.

        Args:
            None

        Returns:
            None
        """
        running = bool(self._activities)
        if running != self._activity_running:
            self._activity_running = running
            self.activityRunningChanged.emit()

    def _report(self, title: str, text: str, details: str) -> None:
        """
        Function: AppBridge._report
        Description: Shows an error through the Dialogs bridge, if there is one.

        Args:
            title (str): Dialog title.
            text (str): Plain-language message.
            details (str): Technical details.

        Returns:
            None
        """
        if self._dialogs is not None:
            self._dialogs.show_message("error", title, text, details)
