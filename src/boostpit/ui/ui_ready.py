"""The "UI ready" mark of the QML UI (ARCHITEKTUR 16.1.2) and the optional measurement hooks.

The watcher only connects signals; it creates no timer. The measurement module
``boostpit.ui.perf_hooks`` is imported only when the measurement mode is on.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer, Slot
from PySide6.QtQuick import QQuickWindow

from boostpit import perf

if TYPE_CHECKING:
    from PySide6.QtQml import QQmlApplicationEngine

_LOG = logging.getLogger(__name__)
_LOADING = "loading"


class UiReadyWatcher(QObject):
    """
    Class: UiReadyWatcher
    Description: Logs "UI ready" at the first frame that is swapped after the mod scan
        finished and the model was filled (A-19: first complete frame of the list).

    Attributes:
        mods (int): Number of mods when the scan finished (-1 before that).
    """

    def __init__(
        self,
        window: QQuickWindow | None,
        installed: Any,
        on_ready: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: UiReadyWatcher.__init__
        Description: Connects to the Installed controller; if the scan already finished the
            wait for the frame starts at once.

        Args:
            window (QQuickWindow | None): Main window; None logs on the next event loop pass.
            installed (Any): The InstalledController (state, stateChanged, source_model()).
            on_ready (Callable[[], None] | None): Called after the mark was written.
            parent (QObject | None): Qt parent.
        """
        super().__init__(parent)
        self._window = window
        self._installed = installed
        self._on_ready = on_ready
        self._armed = False
        self._done = False
        self.mods = -1
        installed.stateChanged.connect(self._check)
        self._check()

    def _check(self) -> None:
        """
        Function: UiReadyWatcher._check
        Description: Starts the wait for the next frame once the page state is no longer
            "loading" (ready or empty); the model is complete at that moment.

        Args:
            None

        Returns:
            None
        """
        if self._armed or self._installed.state == _LOADING:
            return
        self._armed = True
        self.mods = int(self._installed.source_model().rowCount())
        perf.mark("mods_scanned", mods=self.mods)
        if self._window is not None:
            self._window.frameSwapped.connect(self._on_frame)
            self._window.update()
        else:
            QTimer.singleShot(0, self, self._on_frame)

    @Slot()
    def _on_frame(self) -> None:
        """
        Function: UiReadyWatcher._on_frame
        Description: Writes the "UI ready" mark at the first frame after the scan and
            disconnects; later frames do nothing.

        Args:
            None

        Returns:
            None
        """
        if self._done:
            return
        self._done = True
        if self._window is not None:
            try:
                self._window.frameSwapped.disconnect(self._on_frame)
            except (RuntimeError, TypeError):
                _LOG.debug("frameSwapped was already disconnected")
        perf.log_ui_ready(ui="qml", mods=self.mods)
        if self._on_ready is not None:
            self._on_ready()


def attach_measurement(engine: QQmlApplicationEngine) -> None:
    """
    Function: attach_measurement
    Description: Installs the "UI ready" watcher on a loaded engine and, only if the
        measurement mode is on, the measurement hooks (frame recorder, watchdog, scenarios).
        Marks "qml_loaded" in measurement mode.

    Args:
        engine (QQmlApplicationEngine): Engine with a loaded main window and cp_installed.

    Returns:
        None
    """
    perf.mark("qml_loaded")
    roots = engine.rootObjects()
    window = roots[0] if roots and isinstance(roots[0], QQuickWindow) else None
    hooks = None
    settings = perf.active_settings()
    if settings.enabled:
        from boostpit.ui.perf_hooks import install_perf_hooks

        hooks = install_perf_hooks(window, settings, engine)
    engine.cp_perf = hooks  # type: ignore[attr-defined]
    engine.cp_ready = UiReadyWatcher(  # type: ignore[attr-defined]
        window,
        engine.cp_installed,  # type: ignore[attr-defined]
        hooks.on_ui_ready if hooks is not None else None,
        parent=engine,
    )
