"""Qt part of the measurement mode (ARCHITEKTUR 16.1): frames, UI watchdog and scenarios.

Imported only when ``BOOSTPIT_PERF`` is set. The watchdog thread never touches Qt and the
frame signal is received through QObject slots, so no Python code runs in a Qt-owned thread
(ARCHITEKTUR 5.11). _IMAGE_LOADING is QQuickImageBase.Loading.
"""

from __future__ import annotations

import faulthandler
import logging
import os
import signal
import socket
import threading
import time
from array import array
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QCoreApplication, QObject, QSocketNotifier, QTimer, Slot
from PySide6.QtQuick import QQuickItem, QQuickWindow

from boostpit import perf
from boostpit.perf import HEARTBEAT_MS, STALL_THRESHOLD_MS, PerfSettings, open_private

if TYPE_CHECKING:
    from PySide6.QtQml import QQmlApplicationEngine

_LOG = logging.getLogger(__name__)

MAX_STACK_FILES: Final = 20
MAX_SECTION_FRAMES: Final = 200_000
WATCH_PERIOD_S: Final = 0.1
_NS_PER_MS: Final = 1_000_000
_TERMINAL_BROWSE_STATES: Final = frozenset({"ready", "empty", "error", "offline"})
_IMAGE_LOADING: Final = 2
SOAK_REF_S: Final = 5 * 60
SOAK_END_S: Final = 35 * 60

Wait = float | tuple[Callable[[], bool], float]
Steps = Generator[Wait, None, None]


class FrameRecorder(QObject):
    """
    Class: FrameRecorder
    Description: Records one monotonic timestamp per swapped frame of the window.

    Attributes:
        count (int): Number of frames recorded in the running (or last) recording.
    """

    def __init__(
        self, window: QQuickWindow | None, out_dir: Path, parent: QObject | None = None
    ) -> None:
        """
        Function: FrameRecorder.__init__
        Description: Prepares the recorder; nothing is connected before start().

        Args:
            window (QQuickWindow | None): Window whose frameSwapped signal is recorded.
            out_dir (Path): Folder for the frame files.
            parent (QObject | None): Qt parent.

        Returns:
            None
        """
        super().__init__(parent)
        self._window = window
        self._out_dir = out_dir
        self._stamps = array("q")
        self._name: str | None = None
        self.dropped = 0

    @property
    def running(self) -> bool:
        """
        Function: FrameRecorder.running
        Description: Tells whether a section is being recorded.

        Args:
            None

        Returns:
            bool: True between start() and stop().
        """
        return self._name is not None

    @property
    def count(self) -> int:
        """
        Function: FrameRecorder.count
        Description: Returns the number of recorded frames.

        Args:
            None

        Returns:
            int: Frames since the last start().
        """
        return len(self._stamps)

    def start(self, name: str) -> None:
        """
        Function: FrameRecorder.start
        Description: Starts a recording (a running one is stopped and written first).

        Args:
            name (str): Section name used in the file name (letters, digits, dash).

        Returns:
            None
        """
        if self._name is not None:
            self.stop()
        self._name = "".join(c for c in name if c.isalnum() or c == "-") or "frames"
        self._stamps = array("q")
        self.dropped = 0
        if self._window is not None:
            self._window.frameSwapped.connect(self._on_frame)

    @Slot()
    def _on_frame(self) -> None:
        """
        Function: FrameRecorder._on_frame
        Description: Stores the timestamp of one swapped frame (at most
            MAX_SECTION_FRAMES per section; further frames are only counted).

        Args:
            None

        Returns:
            None
        """
        if len(self._stamps) >= MAX_SECTION_FRAMES:
            self.dropped += 1
            return
        self._stamps.append(time.monotonic_ns())

    def stop(self) -> Path:
        """
        Function: FrameRecorder.stop
        Description: Stops the recording and writes ``frames-<pid>-<name>.txt`` with one
            monotonic_ns number per line. Without a running section nothing is written.

        Args:
            None

        Returns:
            Path: The file of the section (not written when no section was running).
        """
        name = self._name or "frames"
        if self._name is None:
            return self._out_dir / f"frames-{os.getpid()}-{name}.txt"
        self._name = None
        if self._window is not None:
            try:
                self._window.frameSwapped.disconnect(self._on_frame)
            except (RuntimeError, TypeError):
                _LOG.debug("frameSwapped was not connected")
        path = self._out_dir / f"frames-{os.getpid()}-{name}.txt"
        text = "".join(f"{value}\n" for value in self._stamps)
        self._stamps = array("q")
        try:
            with open_private(path) as handle:
                handle.write(text)
        except OSError:
            _LOG.warning("Cannot write the frame file", exc_info=True)
        return path


class _WatchState:
    """
    Class: _WatchState
    Description: Plain Python state shared between the GUI-thread heartbeat and the
        watchdog thread (no Qt objects).

    Attributes:
        last_tick_ns (int): Monotonic time of the last heartbeat; 0 until the first one.
        dumped_for (int): last_tick_ns for which a stack was already written.
        stacks (dict[int, str]): Stack file name per blocked heartbeat.
        files (int): Number of stack files written.
        stop (threading.Event): Ends the thread.
    """

    def __init__(self, out_dir: Path) -> None:
        """
        Function: _WatchState.__init__
        Description: Creates empty state.

        Args:
            out_dir (Path): Folder for the stack files.

        Returns:
            None
        """
        self.out_dir = out_dir
        self.last_tick_ns = 0
        self.dumped_for = 0
        self.stacks: dict[int, str] = {}
        self.files = 0
        self.stop = threading.Event()


def _dump_stack(state: _WatchState, last: int) -> None:
    """
    Function: _dump_stack
    Description: Writes the Python stacks of all threads (the GUI thread is the one that
        hangs) to the next ``stall-<pid>-<n>.txt``.

    Args:
        state (_WatchState): Shared watchdog state.
        last (int): Heartbeat time of the blocked GUI thread.

    Returns:
        None
    """
    state.dumped_for = last
    if state.files >= MAX_STACK_FILES:
        return
    name = f"stall-{os.getpid()}-{state.files + 1}.txt"
    try:
        with open_private(state.out_dir / name) as handle:
            faulthandler.dump_traceback(file=handle, all_threads=True)
    except (OSError, ValueError, RuntimeError):
        _LOG.warning("Cannot write the stall stack", exc_info=True)
        return
    state.files += 1
    state.stacks[last] = name


def _watch_loop(state: _WatchState) -> None:
    """
    Function: _watch_loop
    Description: Body of the watchdog thread: every 100 ms it checks the heartbeat and
        dumps the stacks once per blockade longer than the threshold. Uses no Qt.

    Args:
        state (_WatchState): Shared watchdog state.

    Returns:
        None
    """
    while not state.stop.wait(WATCH_PERIOD_S):
        last = state.last_tick_ns
        if last == 0 or last == state.dumped_for:
            continue
        if (time.monotonic_ns() - last) // _NS_PER_MS > STALL_THRESHOLD_MS:
            _dump_stack(state, last)


class UiWatchdog(QObject):
    """
    Class: UiWatchdog
    Description: Detects blockades of the GUI thread: a 50 ms heartbeat timer in the GUI
        thread and a daemon thread that writes the stack of a hanging GUI thread.

    Attributes:
        stalls (int): Number of stall events written.
    """

    def __init__(self, out_dir: Path, parent: QObject | None = None) -> None:
        """
        Function: UiWatchdog.__init__
        Description: Creates the watchdog without starting it.

        Args:
            out_dir (Path): Folder for the stack files.
            parent (QObject | None): Qt parent.

        Returns:
            None
        """
        super().__init__(parent)
        self._state = _WatchState(out_dir)
        self._timer = QTimer(self)
        self._timer.setInterval(HEARTBEAT_MS)
        self._timer.timeout.connect(self._tick)
        self._thread: threading.Thread | None = None
        self.stalls = 0

    def start(self) -> None:
        """
        Function: UiWatchdog.start
        Description: Starts the heartbeat timer and the watchdog thread.

        Args:
            None

        Returns:
            None
        """
        if self._thread is not None:
            return
        self._state.stop.clear()
        self._thread = threading.Thread(
            target=_watch_loop, args=(self._state,), name="perf-watchdog", daemon=True
        )
        self._thread.start()
        self._timer.start()

    def stop(self) -> None:
        """
        Function: UiWatchdog.stop
        Description: Stops timer and thread.

        Args:
            None

        Returns:
            None
        """
        self._timer.stop()
        self._state.stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(1.0)

    @Slot()
    def _tick(self) -> None:
        """
        Function: UiWatchdog._tick
        Description: Heartbeat in the GUI thread: records the time and reports a stall if
            the gap to the previous beat exceeds threshold plus heartbeat.

        Args:
            None

        Returns:
            None
        """
        now = time.monotonic_ns()
        last = self._state.last_tick_ns
        self._state.last_tick_ns = now
        if last == 0:
            return
        gap_ms = (now - last) // _NS_PER_MS
        if gap_ms > STALL_THRESHOLD_MS + HEARTBEAT_MS:
            stack = self._state.stacks.pop(last, None)
            self.stalls += 1
            perf.recorder().event("stall", start_ns=last, dur_ms=gap_ms, stack=stack)


def _find_item(root: Any, name: str) -> Any:
    """
    Function: _find_item
    Description: Finds a QQuickItem by objectName below root.

    Args:
        root (Any): Root item.
        name (str): objectName to look for.

    Returns:
        Any: The item, or None.
    """
    if root is None:
        return None
    if root.objectName() == name:
        return root
    for child in root.childItems():
        found = _find_item(child, name)
        if found is not None:
            return found
    return None


class ScenarioDriver(QObject):
    """
    Class: ScenarioDriver
    Description: Runs the automatic measurement scenarios (ARCHITEKTUR 16.1.4). It finds
        QML items only by objectName and uses public bridge slots.

    Attributes:
        warmup_s (float): Pause before the scroll scenario starts.
        scroll_s (float): Duration of the scroll run.
        pause_s (float): Pause between switches.
        page_timeout_s (float): Wait limit per browse page and for its images.
        soak_ref_s (float): Seconds until the soak reference mark.
        soak_end_s (float): Seconds until the soak end mark.
        finished (bool): True once the scenario ended.
    """

    def __init__(
        self,
        window: QQuickWindow | None,
        frames: FrameRecorder | None,
        *,
        app: Any,
        installed: Any,
        browser: Any,
        parent: QObject | None = None,
    ) -> None:
        """
        Function: ScenarioDriver.__init__
        Description: Stores the bridges; no timer exists before start().

        Args:
            window (QQuickWindow | None): Main window.
            frames (FrameRecorder | None): Frame recorder for the sections; None records nothing.
            app (Any): AppBridge (setCurrentTab).
            installed (Any): InstalledController.
            browser (Any): BrowserController.
            parent (QObject | None): Qt parent.

        Returns:
            None
        """
        super().__init__(parent)
        self._window = window
        self._app = app
        self._installed = installed
        self._browser = browser
        self._frames = frames
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._pump)
        self._steps: Steps | None = None
        self._sleep_until = 0
        self._predicate: Callable[[], bool] | None = None
        self._deadline = 0
        self._scroll_t0: int | None = None
        self.warmup_s = 2.0
        self.scroll_s = 10.0
        self.pause_s = 1.0
        self.page_timeout_s = 15.0
        self.soak_ref_s = float(SOAK_REF_S)
        self.soak_end_s = float(SOAK_END_S)
        self.quit_when_done = True
        self.finished = False

    def start(self, scenario: str) -> bool:
        """
        Function: ScenarioDriver.start
        Description: Starts a scenario. "idle" does nothing; an unknown name logs a warning
            and starts nothing.

        Args:
            scenario (str): One of perf.SCENARIOS.

        Returns:
            bool: True if the scenario was accepted.
        """
        if scenario not in perf.SCENARIOS:
            _LOG.warning("Unknown measurement scenario ignored: %.40r", scenario)
            return False
        factories: dict[str, Callable[[], Steps]] = {
            "scroll": self._scroll,
            "browse3": self._browse3,
            "soak": self._soak,
        }
        factory = factories.get(scenario)
        if factory is None:
            return True
        self._steps = factory()
        self._timer.start()
        return True

    def stop(self) -> None:
        """
        Function: ScenarioDriver.stop
        Description: Stops the scenario timer.

        Args:
            None

        Returns:
            None
        """
        self._timer.stop()

    @Slot()
    def _pump(self) -> None:
        """
        Function: ScenarioDriver._pump
        Description: Advances the scenario when its current sleep or condition is over.

        Args:
            None

        Returns:
            None
        """
        now = time.monotonic_ns()
        if now < self._sleep_until:
            return
        if self._predicate is not None:
            if not self._predicate() and now < self._deadline:
                return
            self._predicate = None
        if self._steps is None:
            return
        try:
            wait = next(self._steps)
        except StopIteration:
            self._steps = None
            self._timer.stop()
            self.finished = True
            return
        if isinstance(wait, tuple):
            self._predicate = wait[0]
            self._deadline = now + int(wait[1] * 1e9)
        else:
            self._sleep_until = now + int(wait * 1e9)

    @Slot()
    def _on_scroll_frame(self) -> None:
        """
        Function: ScenarioDriver._on_scroll_frame
        Description: Moves the installed grid one step per frame: from the top to the end
            and back within the scroll duration, then asks for the next frame.

        Args:
            None

        Returns:
            None
        """
        start = self._scroll_t0
        if start is None or self._window is None:
            return
        frac = min((time.monotonic_ns() - start) / 1e9 / self.scroll_s, 1.0)
        grid = self._item("installedGrid")
        if grid is not None:
            extent = max(0.0, float(grid.property("contentHeight")) - float(grid.height()))
            grid.setProperty("contentY", (1.0 - abs(2.0 * frac - 1.0)) * extent)
        self._window.update()

    def _frame_start(self, name: str) -> None:
        """
        Function: ScenarioDriver._frame_start
        Description: Starts a frame recording if the "frames" feature is on.

        Args:
            name (str): Section name.

        Returns:
            None
        """
        if self._frames is not None:
            self._frames.start(name)

    def _frame_stop(self) -> None:
        """
        Function: ScenarioDriver._frame_stop
        Description: Ends the running frame recording if the "frames" feature is on.

        Args:
            None

        Returns:
            None
        """
        if self._frames is not None:
            self._frames.stop()

    def _item(self, name: str) -> Any:
        """
        Function: ScenarioDriver._item
        Description: Looks up an item of the main window by objectName.

        Args:
            name (str): objectName.

        Returns:
            Any: The item, or None.
        """
        if self._window is None:
            return None
        found = _find_item(self._window.contentItem(), name)
        if found is None:
            for key in ("header", "footer"):
                found = _find_item(self._window.property(key), name)
                if found is not None:
                    break
        return found

    def _images_loading(self) -> bool:
        """
        Function: ScenarioDriver._images_loading
        Description: Tells whether any image of the browse grid is still loading.

        Args:
            None

        Returns:
            bool: True while at least one image has the status Loading.
        """
        grid = self._item("browseGrid")
        if grid is None:
            return False
        for item in grid.findChildren(QQuickItem):
            is_image = item.metaObject().className().startswith("QQuickImage")
            if is_image and item.property("status") == _IMAGE_LOADING:
                return True
        return False

    def _browse_pages(self) -> Steps:
        """
        Function: ScenarioDriver._browse_pages
        Description: Steps that open Browse and load pages 1 to 3, each until the page and
            its images are ready or the timeout is over.

        Args:
            None

        Returns:
            Steps: Generator of wait instructions.
        """
        self._app.setCurrentTab(1)
        for page in (1, 2, 3):
            yield 0.3
            self._browser.goToPage(page)
            yield 0.2
            yield (lambda: self._browser.state in _TERMINAL_BROWSE_STATES, self.page_timeout_s)
            yield (lambda: not self._images_loading(), self.page_timeout_s)

    def _browse3(self) -> Steps:
        """
        Function: ScenarioDriver._browse3
        Description: Scenario browse3: three browse pages, then the mark browse3_done; the
            app stays open.

        Args:
            None

        Returns:
            Steps: Generator of wait instructions.
        """
        perf.mark("scenario_start", scenario="browse3")
        yield from self._browse_pages()
        perf.mark("browse3_done")

    def _scroll(self) -> Steps:
        """
        Function: ScenarioDriver._scroll
        Description: Scenario scroll: scroll the installed grid, then switch view mode and
            page 5 times each (one frame file per section), then quit the application.

        Args:
            None

        Returns:
            Steps: Generator of wait instructions.
        """
        original_mode = str(self._installed.viewMode)
        self._app.setCurrentTab(0)
        self._installed.setViewMode("grid")
        yield self.warmup_s
        perf.mark("scenario_start", scenario="scroll")
        if self._window is not None:
            self._window.frameSwapped.connect(self._on_scroll_frame)
        self._frame_start("scroll")
        self._scroll_t0 = time.monotonic_ns()
        if self._window is not None:
            self._window.update()
        yield self.scroll_s
        self._scroll_t0 = None
        if self._window is not None:
            self._window.frameSwapped.disconnect(self._on_scroll_frame)
        self._frame_stop()
        self._frame_start("switch")
        for _ in range(5):
            self._installed.setViewMode("list")
            yield self.pause_s
            self._installed.setViewMode("grid")
            yield self.pause_s
        for _ in range(5):
            self._app.setCurrentTab(1)
            yield self.pause_s
            self._app.setCurrentTab(0)
            yield self.pause_s
        self._frame_stop()
        self._installed.setViewMode(original_mode)
        perf.mark("scenario_end", scenario="scroll")
        if self.quit_when_done:
            QCoreApplication.quit()

    def _toggle_mods(self, count: int) -> None:
        """
        Function: ScenarioDriver._toggle_mods
        Description: Switches the first mods on and off again (pending changes only; nothing
            is applied to the game folder).

        Args:
            count (int): Number of mods to toggle.

        Returns:
            None
        """
        original = [
            (row.info.folder_name, bool(row.enabled))
            for row in self._installed.source_model().rows()[:count]
        ]
        for folder, enabled in original:
            self._installed.setEnabled(folder, not enabled)
        for folder, enabled in original:
            self._installed.setEnabled(folder, enabled)

    def _soak(self) -> Steps:
        """
        Function: ScenarioDriver._soak
        Description: Scenario soak (NFA-51): loop of browse, search, mod toggling and back
            to Installed; marks soak_ref after the reference time and soak_end at the end.

        Args:
            None

        Returns:
            Steps: Generator of wait instructions.
        """
        begin = time.monotonic()
        ref_done = False
        perf.mark("scenario_start", scenario="soak")
        while True:
            elapsed = time.monotonic() - begin
            if not ref_done and elapsed >= self.soak_ref_s:
                ref_done = True
                perf.mark("soak_ref")
            if elapsed >= self.soak_end_s:
                perf.mark("soak_end")
                return
            yield from self._browse_pages()
            self._browser.setSearch("a")
            yield self.pause_s + 0.5
            yield (lambda: self._browser.state in _TERMINAL_BROWSE_STATES, self.page_timeout_s)
            self._browser.setSearch("")
            yield self.pause_s + 0.5
            self._app.setCurrentTab(0)
            yield self.pause_s
            self._toggle_mods(10)
            yield self.pause_s


FALLBACK_MS: Final = 2000


class _SignalBridge(QObject):
    """
    Class: _SignalBridge
    Description: Turns SIGINT and SIGTERM into QCoreApplication.exit(0) (which also ends
        local event loops such as the first-run loop) and writes the measurement files
        first. A wake-up socket and a QSocketNotifier let Python run the handler without any
        polling timer. If the application does not end within FALLBACK_MS, or a second
        signal arrives, the previous handlers are restored and the signal is raised again,
        so the behaviour is never worse than without the measurement mode.

    Attributes:
        None
    """

    def __init__(
        self, on_signal: Callable[[], None] | None = None, parent: QObject | None = None
    ) -> None:
        """
        Function: _SignalBridge.__init__
        Description: Installs the handlers and the wake-up socket (main thread only).

        Args:
            on_signal (Callable[[], None] | None): Called once on the first signal to write
                the measurement files (must be idempotent).
            parent (QObject | None): Qt parent.

        Raises:
            ValueError: If called outside the main thread.
            OSError: If the wake-up socket cannot be created.

        Returns:
            None
        """
        super().__init__(parent)
        self._on_signal = on_signal
        self._rsock: socket.socket | None = None
        self._wsock: socket.socket | None = None
        self._notifier: QSocketNotifier | None = None
        self._previous: dict[int, Any] = {}
        self._old_fd = -1
        self._received = 0
        self._closed = False
        try:
            self._rsock, self._wsock = socket.socketpair()
            self._rsock.setblocking(False)
            self._wsock.setblocking(False)
            for sig in (signal.SIGINT, signal.SIGTERM):
                self._previous[sig] = signal.signal(sig, self._handler)
            self._old_fd = signal.set_wakeup_fd(self._wsock.fileno(), warn_on_full_buffer=False)
        except (ValueError, OSError):
            self.restore()
            raise
        self._notifier = QSocketNotifier(self._rsock.fileno(), QSocketNotifier.Type.Read, self)
        self._notifier.activated.connect(self._on_wakeup)

    @Slot()
    def _on_wakeup(self) -> None:
        """
        Function: _SignalBridge._on_wakeup
        Description: Drains the wake-up socket; entering Python lets the signal handler run.

        Args:
            None

        Returns:
            None
        """
        try:
            if self._rsock is not None:
                self._rsock.recv(4096)
        except OSError:
            _LOG.debug("wake-up socket was empty")

    def _handler(self, signum: int, frame: object) -> None:
        """
        Function: _SignalBridge._handler
        Description: First signal: write the measurement files, end all event loops and arm
            the fallback timer. Second signal: fall back at once.

        Args:
            signum (int): Signal number.
            frame (object): Interrupted frame (unused).

        Returns:
            None
        """
        self._received += 1
        if self._received > 1:
            self._fallback(signum)
            return
        _LOG.info("Signal %d received: quitting", signum)
        if self._on_signal is not None:
            try:
                self._on_signal()
            except Exception:
                _LOG.warning("Writing the measurement files failed", exc_info=True)
        QCoreApplication.exit(0)
        QTimer.singleShot(FALLBACK_MS, self, lambda: self._fallback(signum))

    def _fallback(self, signum: int) -> None:
        """
        Function: _SignalBridge._fallback
        Description: Restores the previous handlers and raises the signal again so the
            default behaviour (end of the process) takes place.

        Args:
            signum (int): The received signal.

        Returns:
            None
        """
        if self._closed:
            return
        _LOG.warning("Application did not end after signal %d: default handling", signum)
        self.restore()
        signal.raise_signal(signum)

    def restore(self) -> None:
        """
        Function: _SignalBridge.restore
        Description: Restores the previous handlers and closes the sockets; harmless when
            repeated.

        Args:
            None

        Returns:
            None
        """
        self._closed = True
        try:
            signal.set_wakeup_fd(self._old_fd)
            for sig, previous in self._previous.items():
                signal.signal(sig, previous)
        except ValueError:
            _LOG.debug("signals can only be restored in the main thread")
        self._previous = {}
        if self._notifier is not None:
            try:
                self._notifier.setEnabled(False)
            except RuntimeError:
                _LOG.debug("notifier already deleted")
        for sock in (self._rsock, self._wsock):
            if sock is not None:
                sock.close()


_SIGNALS: list[_SignalBridge] = []


def restore_signals() -> None:
    """
    Function: restore_signals
    Description: Removes the quit handlers for SIGINT and SIGTERM again.

    Args:
        None

    Returns:
        None
    """
    while _SIGNALS:
        bridge = _SIGNALS.pop()
        bridge.restore()


@dataclass
class PerfHooks:
    """
    Class: PerfHooks
    Description: The measurement objects of one engine.

    Attributes:
        frames (FrameRecorder | None): Frame recorder (feature "frames").
        watchdog (UiWatchdog | None): UI watchdog (feature "watchdog").
        driver (ScenarioDriver | None): Scenario driver (only with an engine).
        scenario (str | None): Requested scenario.
    """

    frames: FrameRecorder | None
    watchdog: UiWatchdog | None
    driver: ScenarioDriver | None
    scenario: str | None

    def on_ui_ready(self) -> None:
        """
        Function: PerfHooks.on_ui_ready
        Description: Starts the requested scenario once the UI is ready.

        Args:
            None

        Returns:
            None
        """
        if self.driver is not None and self.scenario is not None:
            self.driver.start(self.scenario)
        elif self.frames is not None:
            self.frames.start("session")

    def write_files(self) -> None:
        """
        Function: PerfHooks.write_files
        Description: Stops watchdog and scenario and writes a running frame recording;
            safe to call more than once.

        Args:
            None

        Returns:
            None
        """
        if self.watchdog is not None:
            self.watchdog.stop()
        if self.driver is not None:
            self.driver.stop()
        if self.frames is not None and self.frames.running:
            self.frames.stop()

    def shutdown(self) -> None:
        """
        Function: PerfHooks.shutdown
        Description: Writes the measurement files and removes the signal handlers.

        Args:
            None

        Returns:
            None
        """
        self.write_files()
        restore_signals()


def install_perf_hooks(
    window: QQuickWindow | None,
    settings: PerfSettings,
    engine: QQmlApplicationEngine | None = None,
) -> PerfHooks:
    """
    Function: install_perf_hooks
    Description: Creates the measurement objects for the enabled features and starts the
        watchdog. The scenario driver needs the engine (bridges) and starts on UI ready.
        SIGINT and SIGTERM are mapped to QCoreApplication.exit() (main thread only), which
        also ends local event loops; the measurement files are written first.

    Args:
        window (QQuickWindow | None): Main window, or None.
        settings (PerfSettings): Enabled measurement settings (needs an output folder).
        engine (QQmlApplicationEngine | None): Engine with the cp_* bridge attributes.

    Returns:
        PerfHooks: The created objects.

    Raises:
        ValueError: If the settings have no output folder.
    """
    out_dir = settings.out_dir
    if out_dir is None:
        raise ValueError("measurement settings without output folder")
    parent: QObject | None = engine
    frames = FrameRecorder(window, out_dir, parent) if "frames" in settings.features else None
    watchdog = UiWatchdog(out_dir, parent) if "watchdog" in settings.features else None
    if watchdog is not None:
        watchdog.start()
    driver = None
    if engine is not None and settings.scenario is not None:
        driver = ScenarioDriver(
            window,
            frames,
            app=engine.cp_app,  # type: ignore[attr-defined]
            installed=engine.cp_installed,  # type: ignore[attr-defined]
            browser=engine.cp_refs[3],  # type: ignore[attr-defined]
            parent=engine,
        )
    hooks = PerfHooks(frames, watchdog, driver, settings.scenario)
    core = QCoreApplication.instance()
    if core is not None:
        core.aboutToQuit.connect(hooks.shutdown)
        if not _SIGNALS:
            try:
                _SIGNALS.append(_SignalBridge(hooks.write_files, core))
            except (ValueError, OSError):
                _LOG.warning("Signal handlers not installed (no main thread or no socket)")
    return hooks
