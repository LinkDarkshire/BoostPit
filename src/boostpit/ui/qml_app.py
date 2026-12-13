"""QML application setup: engine, singletons, image providers, network lock (DESIGN 7.3)."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Final

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSize, Qt, QThreadPool, QUrl
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap, QWindow
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtQml import (
    QQmlApplicationEngine,
    QQmlEngine,
    QQmlError,
    qmlRegisterSingletonType,
)
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from boostpit.config import save_config
from boostpit.constants import APP_ID, APP_NAME
from boostpit.core.perf_profile import MIB, is_steam_deck
from boostpit.errors import UiLoadError
from boostpit.gamebanana.api import GameBananaApi
from boostpit.gamebanana.client import GameBananaClient
from boostpit.gamebanana.source import GameBananaSource
from boostpit.paths import AppPaths
from boostpit.ui.bridge.app import AppBridge
from boostpit.ui.bridge.browser import BrowserController
from boostpit.ui.bridge.dialogs import DialogsBridge
from boostpit.ui.bridge.installed import Deployer, InstalledController
from boostpit.ui.bridge.settings import SettingsController
from boostpit.ui.bridge.theme import ThemeBridge
from boostpit.ui.first_run import FirstRunController
from boostpit.ui.images.icon_provider import (
    MAX_ICON_CACHE_BYTES,
    IconProvider,
    LogoProvider,
    logo_dir,
)
from boostpit.ui.images.preview_provider import PreviewProvider, PreviewStore
from boostpit.ui.style.fonts import load_fonts
from boostpit.ui.ui_ready import attach_measurement

_LOG = logging.getLogger(__name__)

MODULE_URI: Final = "BoostPit.Bridge"
ORGANIZATION_NAME: Final = "LinkDarkshire"
COMPACT_MAX_W: Final = 1280
COMPACT_MAX_H: Final = 800
UI_ENV: Final = "BOOSTPIT_UI"
_BLOCK_PROXY_HOST: Final = "127.0.0.1"
_BLOCK_PROXY_PORT: Final = 1

_REGISTERED = False
_FONTS_LOADED = False
_LEAKED: list[Any] = []
_INSTANCES: dict[int, dict[str, QObject]] = {}


@dataclass
class UiContext:
    """
    Class: UiContext
    Description: Everything the QML shell needs from the application core.

    Attributes:
        config (dict[str, Any]): Loaded configuration.
        paths (AppPaths): Application directories.
        client (GameBananaClient): Shared GameBanana HTTP client.
        pool (QThreadPool): Worker pool for background jobs.
        browser (BrowserController | None): Browse controller; None builds the default one
            for GameBanana.
        launch_game (Callable[[], None] | None): Starts the game (may raise LaunchError).
        profile_source (Callable[[], tuple[list[str], str]] | None): Returns profile names and
            the active profile.
        deployer (Deployer | None): Copies the enabled mods into the game folder on Apply;
            None only saves the profile (tests never touch a game folder).
    """

    config: dict[str, Any]
    paths: AppPaths
    client: GameBananaClient
    pool: QThreadPool = field(default_factory=QThreadPool.globalInstance)
    browser: BrowserController | None = None
    launch_game: Callable[[], None] | None = None
    profile_source: Callable[[], tuple[list[str], str]] | None = None
    deployer: Deployer | None = None


def qml_dir() -> Path:
    """
    Function: qml_dir
    Description: Returns the package directory with the QML files.

    Args:
        None

    Returns:
        Path: ``<package>/qml``.
    """
    return Path(__file__).resolve().parents[1] / "qml"


def _block_engine_network() -> None:
    """
    Function: _block_engine_network
    Description: Makes the Qt network stack of the QML engine unusable for remote hosts
        without running any Python code in Qt-owned threads. A Python
        QQmlNetworkAccessManagerFactory or createRequest override runs in the
        QQuickPixmapReader thread (T-108, same error class as T-101) and must not be used.
        Instead a process-wide proxy to a closed local port makes every Qt request to a
        non-loopback host fail with "Connection to proxy refused". Loopback targets are
        exempt from proxies in Qt; for them the QML sources themselves are the guard
        (only image:// sources, plain text only; enforced by the QML rule tests).
        The proxy applies process-wide and permanently. Future Qt network paths
        (QNetworkAccessManager, QWebSocket, QTcpSocket) must explicitly call
        setProxy(QNetworkProxy.NoProxy) on their own object, otherwise they would fail
        here with "Connection to proxy refused".

    Args:
        None

    Returns:
        None
    """
    QNetworkProxy.setApplicationProxy(
        QNetworkProxy(QNetworkProxy.ProxyType.Socks5Proxy, _BLOCK_PROXY_HOST, _BLOCK_PROXY_PORT)
    )


def _singleton_for(name: str) -> Callable[[QQmlEngine], QObject]:
    """
    Function: _singleton_for
    Description: Builds the factory callback of one singleton; it returns the instance that
        create_engine stored for the asking engine.

    Args:
        name (str): Singleton name in the QML bridge module (MODULE_URI).

    Returns:
        Callable[[QQmlEngine], QObject]: Callback for qmlRegisterSingletonType.
    """

    def factory(engine: QQmlEngine) -> QObject:
        """
        Function: _singleton_for.factory
        Description: Looks up the instance for the engine and keeps it under C++ ownership:
            the Python owner (UiContext / create_engine) decides when it dies, never the
            engine's garbage collector.

        Args:
            engine (QQmlEngine): The engine that instantiates the singleton.

        Returns:
            QObject: The bridge object.
        """
        obj = _INSTANCES[shiboken6.getCppPointer(engine)[0]][name]
        QQmlEngine.setObjectOwnership(obj, QQmlEngine.ObjectOwnership.CppOwnership)
        return obj

    return factory


def _register_types() -> None:
    """
    Function: _register_types
    Description: Registers the singleton types once per process; the instances are chosen
        per engine.

    Args:
        None

    Returns:
        None
    """
    global _REGISTERED  # noqa: PLW0603
    if _REGISTERED:
        return
    for name, cls in (
        ("Theme", ThemeBridge),
        ("App", AppBridge),
        ("Dialogs", DialogsBridge),
        ("Browser", BrowserController),
        ("Previews", PreviewStore),
        ("Installed", InstalledController),
        ("FirstRun", FirstRunController),
        ("Settings", SettingsController),
    ):
        qmlRegisterSingletonType(cls, MODULE_URI, 1, 0, name, _singleton_for(name))  # type: ignore[call-overload]
    _REGISTERED = True


def _log_qml_warnings(warnings: list[QQmlError]) -> None:
    """
    Function: _log_qml_warnings
    Description: Writes QML warnings to the log (tests treat them as errors).

    Args:
        warnings (list[QQmlError]): Warnings reported by the engine.

    Returns:
        None
    """
    for warning in warnings:
        _LOG.warning("QML: %s", warning.toString())


def window_icon() -> QIcon:
    """
    Function: window_icon
    Description: Builds the window icon from the bundled logo mark.

    Args:
        None

    Returns:
        QIcon: Icon with 16, 32, 64 and 128 px renderings of the logo mark.
    """
    icon = QIcon()
    path = logo_dir() / "boostpit-mark.svg"
    if not path.is_file():
        _LOG.warning("Logo file missing: %s", path)
        return icon
    renderer = QSvgRenderer(str(path))
    for edge in (16, 32, 64, 128):
        pixmap = QPixmap(QSize(edge, edge))
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        try:
            renderer.render(painter)
        finally:
            painter.end()
        icon.addPixmap(pixmap)
    return icon


def should_maximize(width: int, height: int) -> bool:
    """
    Function: should_maximize
    Description: Decides whether the window starts maximized (small screens such as the
        Steam Deck).

    Args:
        width (int): Available screen width in px.
        height (int): Available screen height in px.

    Returns:
        bool: True if the screen is not larger than 1280 x 800.
    """
    return width <= COMPACT_MAX_W and height <= COMPACT_MAX_H


def set_dark_title_bar(window: QWindow) -> None:
    """
    Function: set_dark_title_bar
    Description: Asks Windows (DWM) for a dark title bar. Does nothing on other systems.

    Args:
        window (QWindow): The top-level window.

    Returns:
        None
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(  # type: ignore[attr-defined,unused-ignore]
            int(window.winId()), 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        _LOG.warning("Could not set the dark title bar", exc_info=True)


def configure_window(window: QWindow) -> None:
    """
    Function: configure_window
    Description: Applies icon, dark title bar (Windows) and the maximize rule to the main window.

    Args:
        window (QWindow): The top-level window created by Main.qml.

    Returns:
        None
    """
    window.setIcon(window_icon())
    set_dark_title_bar(window)
    screen = window.screen()
    if screen is not None:
        area = screen.availableGeometry()
        if should_maximize(area.width(), area.height()):
            window.showMaximized()


def shutdown_engine(engine: QQmlApplicationEngine) -> None:
    """
    Function: shutdown_engine
    Description: Stops background work and releases an engine in a safe order: the browse
        controller that create_engine built itself is closed (a controller passed in by the
        caller stays open and reusable), the worker pool is drained, then the engine is
        deleted synchronously. Python owners of providers and bridges are released only
        after the C++ engine is gone, so no loader thread calls into a freed wrapper.

    Args:
        engine (QQmlApplicationEngine): Engine returned by create_engine.

    Returns:
        None
    """
    refs = getattr(engine, "cp_refs", None)
    pointer = shiboken6.getCppPointer(engine)[0]
    if refs is not None:
        if getattr(engine, "cp_owns_browser", False):
            refs[3].close()
        pool = getattr(engine, "cp_pool", None)
        if pool is not None:
            pool.waitForDone(3000)
    _INSTANCES.pop(pointer, None)
    for root_obj in engine.rootObjects():
        if isinstance(root_obj, QWindow):
            root_obj.close()
        root_obj.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    drained = True
    if refs is not None:
        drained = refs[7].drain()
        if not drained:
            _LOG.warning("Image requests still running at shutdown; keeping providers alive")
    if shiboken6.isValid(engine):
        shiboken6.delete(engine)
    if not drained and refs is not None:
        # Loader threads may still use the providers: leak them on purpose instead of freeing.
        _LEAKED.append(refs)
    # Otherwise refs (providers, bridges) are released when this function returns.


def _bind_performance(
    app_bridge: AppBridge, theme: ThemeBridge, store: PreviewStore, ctx: UiContext
) -> None:
    """
    Function: _bind_performance
    Description: Resolves the performance profile and connects its consumers so that a
        profile change takes effect without restart (FA-89): image budget (S3, minus the icon
        cache), loader threads (S5) and reduced motion (S1). The QML bindings (cacheBuffer,
        effects) read App.Profile themselves.

    Args:
        app_bridge (AppBridge): Holds the profile and emits profileChanged.
        theme (ThemeBridge): Receives reduced motion.
        store (PreviewStore): Receives budget and thread limit.
        ctx (UiContext): Provides the configuration and its path.

    Returns:
        None
    """

    def apply() -> None:
        """
        Function: _bind_performance.apply
        Description: Pushes the current profile into the consumers.

        Args:
            None

        Returns:
            None
        """
        settings = app_bridge.performance.settings
        store.set_budget(max(0, settings.image_cache_mb * MIB - MAX_ICON_CACHE_BYTES))
        store.set_workers(settings.parallel_tasks)
        theme.set_reduced_motion(settings.animations == "reduced")

    app_bridge.profileChanged.connect(apply)
    app_bridge.attach_performance(
        ctx.config,
        lambda: save_config(ctx.paths.config_file, ctx.config),
        steam_deck=is_steam_deck(),
    )


def create_engine(
    app: QApplication | QGuiApplication,
    ctx: UiContext,
    *,
    qml_root: Path | None = None,
) -> QQmlApplicationEngine:
    """
    Function: create_engine
    Description: Builds the QML engine: Basic style, fonts, singletons (Theme, App, Dialogs,
        Browser), image providers (icon, logo, preview), blocked engine network, warnings
        into the log; then loads Main.qml.

    Args:
        app (QApplication | QGuiApplication): The running application (gets the window icon).
        ctx (UiContext): Core objects for the bridges.
        qml_root (Path | None): QML directory; None uses the package directory.

    Returns:
        QQmlApplicationEngine: The engine with the loaded main window.

    Raises:
        UiLoadError: If Main.qml is missing or fails to load.
    """
    root = qml_root if qml_root is not None else qml_dir()
    main_qml = root / "Main.qml"
    if not main_qml.is_file():
        raise UiLoadError(
            f"Main.qml not found in {root}", user_hint="The user interface is missing."
        )
    if QQuickStyle.name() != "Basic":
        QQuickStyle.setStyle("Basic")
    global _FONTS_LOADED  # noqa: PLW0603
    if not _FONTS_LOADED:  # addApplicationFont would register the files again
        load_fonts()
        _FONTS_LOADED = True
    app.setWindowIcon(window_icon())

    theme = ThemeBridge()
    dialogs = DialogsBridge()
    app_bridge = AppBridge(dialogs, ctx.launch_game)
    if ctx.launch_game is not None:
        # The caller explicitly provides the launch function; until the Installed page
        # brings its own Save & Launch handler (T-051) the button just starts the game.
        app_bridge.bind_handlers(save_and_launch=app_bridge.launch)
    if ctx.profile_source is not None:
        names, active = ctx.profile_source()
        app_bridge.set_profiles(names, active)
    api = GameBananaApi(ctx.client)
    owns_browser = ctx.browser is None
    browser = ctx.browser or BrowserController(
        [GameBananaSource(api)],
        # FA-33: sensitive entries are shown unless the user chose to hide them.
        lambda: ctx.config.get("hide_sensitive_content") is not True,
        pool=ctx.pool,
    )

    _register_types()
    engine = QQmlApplicationEngine()
    pointer = shiboken6.getCppPointer(engine)[0]

    def mods_dir() -> Path | None:
        """
        Function: create_engine.mods_dir
        Description: Reads the mod folder from the live configuration (the first-run dialog
            may set it after the engine was created). An empty setting must not become the
            current directory (Path("") resolves to it).

        Args:
            None

        Returns:
            Path | None: The mod folder, or None if not configured.
        """
        value = str(ctx.config.get("mods_folder", "") or "")
        return Path(value) if value else None

    preview_store = PreviewStore(ctx.client, mods_dir, api=api)
    _bind_performance(app_bridge, theme, preview_store, ctx)
    installed_holder: list[InstalledController] = []

    def mods_folder_changed() -> None:
        """
        Function: create_engine.mods_folder_changed
        Description: Called after a different mod folder was saved: drops the local preview
            cache and, for a change made in Settings, rescans the installed mods.

        Args:
            None

        Returns:
            None
        """
        preview_store.clear_local()
        if installed_holder and first_run.in_settings_run():
            installed_holder[0].refresh()

    first_run = FirstRunController(
        ctx.paths, ctx.config, pool=ctx.pool, on_mods_folder_changed=mods_folder_changed
    )
    installed_ctl = InstalledController(
        ctx.config,
        mods_dir,
        lambda: save_config(ctx.paths.config_file, ctx.config),
        dialogs=dialogs,
        app=app_bridge,
        api=api,
        pool=ctx.pool,
        deployer=ctx.deployer,
    )
    installed_holder.append(installed_ctl)
    settings_ctl = SettingsController(
        ctx.config,
        ctx.paths,
        app_bridge,
        first_run,
        save=lambda: save_config(ctx.paths.config_file, ctx.config),
    )
    browser.bind_sensitive_setting(settings_ctl.sensitiveVisibilityChanged)
    _INSTANCES[pointer] = {
        "Theme": theme,
        "App": app_bridge,
        "Dialogs": dialogs,
        "Browser": browser,
        "Previews": preview_store,
        "FirstRun": first_run,
        "Installed": installed_ctl,
        "Settings": settings_ctl,
    }
    _block_engine_network()
    engine.addImportPath(str(root))
    icon_provider = IconProvider()
    logo_provider = LogoProvider()
    preview_provider = PreviewProvider(preview_store)
    engine.addImageProvider("icon", icon_provider)
    engine.addImageProvider("logo", logo_provider)
    engine.addImageProvider("preview", preview_provider)
    engine.warnings.connect(_log_qml_warnings)
    # Keep Python owners alive as long as the engine lives.
    engine.cp_refs = (  # type: ignore[attr-defined]
        theme,
        app_bridge,
        dialogs,
        browser,
        None,  # slot 4 (former network factory) kept so the indices of cp_refs stay stable
        icon_provider,
        logo_provider,
        preview_store,
        preview_provider,
    )
    engine.cp_owns_browser = owns_browser  # type: ignore[attr-defined]
    engine.cp_first_run = first_run  # type: ignore[attr-defined]
    engine.cp_app = app_bridge  # type: ignore[attr-defined]
    engine.cp_dialogs = dialogs  # type: ignore[attr-defined]
    engine.cp_installed = installed_ctl  # type: ignore[attr-defined]
    engine.cp_settings = settings_ctl  # type: ignore[attr-defined]
    engine.destroyed.connect(partial(_INSTANCES.pop, pointer, None))
    engine.cp_pool = ctx.pool  # type: ignore[attr-defined]

    load_failed: list[str] = []

    def collect(warns: list[QQmlError]) -> None:
        """
        Function: create_engine.collect
        Description: Remembers load-time warnings for the error message.

        Args:
            warns (list[QQmlError]): Warnings reported by the engine.

        Returns:
            None
        """
        load_failed.extend(w.toString() for w in warns)

    engine.warnings.connect(collect)
    engine.load(QUrl.fromLocalFile(str(main_qml)))
    engine.warnings.disconnect(collect)
    if not engine.rootObjects():
        _INSTANCES.pop(pointer, None)
        shutdown_engine(engine)
        raise UiLoadError(
            f"Main.qml failed to load: {'; '.join(load_failed[:5])}",
            user_hint="The user interface could not be loaded.",
        )
    window = engine.rootObjects()[0]
    if isinstance(window, QWindow):
        configure_window(window)
    attach_measurement(engine)
    return engine


def configure_application(app: QApplication) -> None:
    """
    Function: configure_application
    Description: Sets the application identity (name, display name, desktop file ID and
        organization) from the constants so window managers show the product name.

    Args:
        app (QApplication): The running application object.

    Returns:
        None
    """
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    app.setOrganizationName(ORGANIZATION_NAME)


def run(argv: list[str] | None = None) -> int:
    """
    Function: run
    Description: Starts the QML user interface through the application start-up sequence
        (boostpit.app.run): paths, logging, single instance, first run, background jobs.
        Kept for callers that start the QML shell directly; boostpit.app.main is the
        normal entry point.

    Args:
        argv (list[str] | None): Command line; None uses sys.argv.

    Returns:
        int: Process exit code.
    """
    import time

    from boostpit import app as app_module
    from boostpit.logging_setup import setup_logging
    from boostpit.paths import ensure_dirs, resolve_app_paths

    started_at = time.time()
    paths = resolve_app_paths()
    ensure_dirs(paths)
    setup_logging(paths)
    return app_module.run(list(argv if argv is not None else sys.argv), paths, started_at)


def ui_mode() -> str:
    """
    Function: ui_mode
    Description: Reads which UI to start.

    Args:
        None

    Returns:
        str: "qml" if BOOSTPIT_UI=qml, otherwise "widgets".
    """
    return "qml" if os.environ.get(UI_ENV, "").strip().lower() == "qml" else "widgets"
