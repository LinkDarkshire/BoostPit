"""Background workers: run blocking functions in a QThreadPool (NFA-09)."""

from __future__ import annotations

import inspect
import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

_LOG = logging.getLogger(__name__)
_ACTIVE: set[Worker] = set()


class WorkerSignals(QObject):
    """
    Class: WorkerSignals
    Description: Signals emitted by a Worker. The thread in which this object is created
        decides where connected callables run: normally the GUI thread. The preview provider
        creates its workers in the Qt image loader thread, so its callbacks run there. The
        Worker must be kept alive (see keep_alive) until finished was delivered.

    Attributes:
        result (Signal): Emitted with the return value of the function.
        error (Signal): Emitted with the raised exception.
        progress (Signal): Emitted with (percent, message).
        finished (Signal): Emitted after result or error.
    """

    result = Signal(object)
    error = Signal(object)
    progress = Signal(int, str)
    finished = Signal()


def keep_alive(worker: Worker) -> None:
    """
    Function: keep_alive
    Description: Holds a reference to a started worker until its finished signal is delivered,
        so that its signal object cannot be destroyed in another thread while run() is still
        emitting.

    Args:
        worker (Worker): The worker that is about to be started.

    Returns:
        None
    """
    _ACTIVE.add(worker)
    worker.signals.finished.connect(lambda: _ACTIVE.discard(worker))


class Worker(QRunnable):
    """
    Class: Worker
    Description: Runnable that executes a function and reports through WorkerSignals.

    Attributes:
        signals (WorkerSignals): Signal container.
        cancel_event (threading.Event): Set by cancel().
    """

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """
        Function: Worker.__init__
        Description: Stores the function; injects "cancel" and "report" keyword arguments
            if the function declares them.

        Args:
            fn (Callable[..., Any]): Function to run in the pool.
            *args (Any): Positional arguments for fn.
            **kwargs (Any): Keyword arguments for fn.
        """
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()
        self.cancel_event = threading.Event()
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}  # type: ignore[assignment]
        if "cancel" in params:
            self.kwargs["cancel"] = self.cancel_event
        if "report" in params:
            self.kwargs["report"] = self._report

    def _report(self, percent: int, message: str) -> None:
        """
        Function: Worker._report
        Description: Forwards a progress update to the progress signal.

        Args:
            percent (int): Progress in percent.
            message (str): Status text.

        Returns:
            None
        """
        self.signals.progress.emit(percent, message)

    def cancel(self) -> None:
        """
        Function: Worker.cancel
        Description: Requests cancellation by setting the cancel event.

        Args:
            None

        Returns:
            None
        """
        self.cancel_event.set()

    def run(self) -> None:
        """
        Function: Worker.run
        Description: Runs the function in a pool thread and emits result/error and finished.

        Args:
            None

        Returns:
            None
        """
        try:
            value = self.fn(*self.args, **self.kwargs)
        except BaseException as exc:  # noqa: BLE001 - must never crash the pool thread
            _LOG.debug("Worker function raised", exc_info=True)
            self.signals.error.emit(exc)
        else:
            self.signals.result.emit(value)
        finally:
            self.signals.finished.emit()


def run_in_background(
    fn: Callable[..., Any],
    *args: Any,
    on_result: Callable[[Any], None] | None = None,
    on_error: Callable[[BaseException], None] | None = None,
    pool: QThreadPool | None = None,
    **kwargs: Any,
) -> Worker:
    """
    Function: run_in_background
    Description: Starts fn in a thread pool; callbacks run in the GUI thread. Call it from
        the GUI thread.

    Args:
        fn (Callable[..., Any]): Function to run.
        *args (Any): Positional arguments for fn.
        on_result (Callable[[Any], None] | None): Called with the return value.
        on_error (Callable[[BaseException], None] | None): Called with a raised exception.
        pool (QThreadPool | None): Pool to use. Defaults to the global instance.
        **kwargs (Any): Keyword arguments for fn.

    Returns:
        Worker: The started worker (use cancel() to request cancellation).
    """
    worker = Worker(fn, *args, **kwargs)
    if on_result is not None:
        worker.signals.result.connect(on_result)
    if on_error is not None:
        worker.signals.error.connect(on_error)
    _ACTIVE.add(worker)
    worker.signals.finished.connect(lambda: _ACTIVE.discard(worker))
    (pool or QThreadPool.globalInstance()).start(worker)
    return worker
