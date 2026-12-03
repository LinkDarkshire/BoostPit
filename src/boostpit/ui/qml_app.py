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
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtQml import (
    QQmlApplicationEngine,
    QQmlEngine,
    QQmlError,
    QQmlNetworkAccessManagerFactory,
    qmlRegisterSingletonType,
)
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from boostpit.config import save_config
from boostpit.constants import APP_ID, APP_NAME
from boostpit.errors import UiLoadError
from boostpit.gamebanana.api import GameBananaApi
from boostpit.gamebanana.client import GameBananaClient
from boostpit.gamebanana.source import GameBananaSource
from boostpit.paths import AppPaths
from boostpit.ui.bridge.app import AppBridge
from boostpit.ui.bridge.browser import BrowserController
from boostpit.ui.bridge.dialogs import DialogsBridge
from boostpit.ui.bridge.installed import Deployer, InstalledController, legacy_deployer
from boostpit.ui.bridge.theme import ThemeBridge
from boostpit.ui.first_run import FirstRunController, run_first_run
from boostpit.ui.images.icon_provider import IconProvider, LogoProvider, logo_dir
from boostpit.ui.images.preview_provider import PreviewProvider, PreviewStore
from boostpit.ui.style.fonts import load_fonts

_LOG = logging.getLogger(__name__)

MODULE_URI: Final = "BoostPit.Bridge"
ORGANIZATION_NAME: Final = "LinkDarkshire"
COMPACT_MAX_W: Final = 1280
COMPACT_MAX_H: Final = 800
UI_ENV: Final = "BOOSTPIT_UI"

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


class _BlockedAccessManager(QNetworkAccessManager):
    """
    Class: _BlockedAccessManager
    Description: Network access manager of the QML engine that fails every request; all
        network traffic runs through the Python client (rate limit, host check, cache).
    """

    def createRequest(  # type: ignore[no-untyped-def]  # noqa: N802 - Qt override
        self,
        op,
        request,
        outgoingData=None,  # noqa: ANN001, N803
    ) -> QNetworkReply:
        """
        Function: _BlockedAccessManager.createRequest
        Description: Replaces the request by one with an unknown scheme so that it ends with
            a protocol error and no socket is opened.

        Args:
            op (QNetworkAccessManager.Operation): Requested operation.
            request (QNetworkRequest): Original request (only logged).
            outgoingData (QIODevice | None): Ignored.

        Returns:
            QNetworkReply: A reply that fails immediately.
        """
        _LOG.warning("Blocked QML network request to %s", request.url().host())
        return super().createRequest(op, QNetworkRequest(QUrl("blocked://engine-network")), None)


class _BlockedFactory(QQmlNetworkAccessManagerFactory):
    """
    Class: _BlockedFactory
    Description: Factory that hands out _BlockedAccessManager instances.
    """

    def create(self, parent: QObject) -> QNetworkAccessManager:
        """
        Function: _BlockedFactory.create
        Description: Creates the blocking manager.

        Args:
            parent (QObject): Qt parent.

        Returns:
            QNetworkAccessManager: A manager that rejects all requests.
        """
        return _BlockedAccessManager(parent)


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
    browser = ctx.browser or BrowserController([GameBananaSource(api)], pool=ctx.pool)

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
    first_run = FirstRunController(
        ctx.paths, ctx.config, pool=ctx.pool, on_mods_folder_changed=preview_store.clear_local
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
    _INSTANCES[pointer] = {
        "Theme": theme,
        "App": app_bridge,
        "Dialogs": dialogs,
        "Browser": browser,
        "Previews": preview_store,
        "FirstRun": first_run,
        "Installed": installed_ctl,
    }
    factory = _BlockedFactory()
    engine.setNetworkAccessManagerFactory(factory)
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
        factory,
        icon_provider,
        logo_provider,
        preview_store,
        preview_provider,
    )
    engine.cp_owns_browser = owns_browser  # type: ignore[attr-defined]
    engine.cp_first_run = first_run  # type: ignore[attr-defined]
    engine.cp_installed = installed_ctl  # type: ignore[attr-defined]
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
    Description: Starts the QML user interface with the real configuration and runs the
        event loop. Used when BOOSTPIT_UI=qml is set (the Widgets UI stays the default
        until T-057).

    Args:
        argv (list[str] | None): Command line; None uses sys.argv.

    Returns:
        int: Process exit code.
    """
    from boostpit.config import apply_defaults, load_config
    from boostpit.core.game import launch_game
    from boostpit.gamebanana.cache import DiskCache
    from boostpit.logging_setup import setup_logging
    from boostpit.paths import ensure_dirs, resolve_app_paths
    from boostpit.ui.i18n import install_translator

    existing = QApplication.instance()
    app = (
        existing
        if isinstance(existing, QApplication)
        else QApplication(argv if argv is not None else sys.argv)
    )
    configure_application(app)
    paths = resolve_app_paths()
    ensure_dirs(paths)
    setup_logging(paths)
    install_translator(app)
    result = load_config(paths.config_file)
    config = apply_defaults(dict(result.config))
    client = GameBananaClient(DiskCache(paths.cache_dir / "http"))
    ctx = UiContext(
        config=config,
        paths=paths,
        client=client,
        launch_game=lambda: launch_game(None),
        deployer=legacy_deployer,
    )
    try:
        engine = create_engine(app, ctx)
    except UiLoadError as exc:
        _LOG.error("%s", exc)
        return 1
    if not run_first_run(paths, config, controller=engine.cp_first_run):  # type: ignore[attr-defined]
        shutdown_engine(engine)
        return 0
    code = int(app.exec())
    shutdown_engine(engine)
    return code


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
