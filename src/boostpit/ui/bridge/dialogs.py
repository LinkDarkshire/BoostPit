"""DialogsBridge: thread-safe message and question requests for QML (DESIGN 12.4).

MAX_PENDING: open questions beyond this limit are answered with "" at once (warning logged).
_UNSAFE_RE: C0 controls except tab and newline, DEL, and the bidi controls LRM/RLM, LRE..RLO,
LRI..PDI.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable, Sequence
from typing import Final, Literal

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal, Slot

_LOG = logging.getLogger(__name__)

MessageKind = Literal["info", "warning", "error", "question"]
MESSAGE_KINDS: Final[frozenset[str]] = frozenset({"info", "warning", "error", "question"})
MAX_TEXT_CHARS: Final = 4000
MAX_DETAILS_CHARS: Final = 20000
MAX_BUTTONS: Final = 4
MAX_TITLE_CHARS: Final = 200
MAX_LABEL_CHARS: Final = 40
MAX_PENDING: Final = 32
_UNSAFE_RE: Final = re.compile("[\x00-\x08\x0b-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _sanitize(text: str, *, single_line: bool = False) -> str:
    """
    Function: _sanitize
    Description: Removes control and bidirectional-override characters that could spoof or
        garble dialog text (message texts may come from the network).

    Args:
        text (str): Text to clean.
        single_line (bool): If True, line breaks and tabs become spaces.

    Returns:
        str: The cleaned text; line feeds and tabs survive unless single_line is set.
    """
    if single_line:
        text = re.sub(r"[\r\n\t]+", " ", text)
    return _UNSAFE_RE.sub("", text)


def _clip(text: str, limit: int) -> str:
    """
    Function: _clip
    Description: Shortens a text so that a runaway message cannot flood the UI.

    Args:
        text (str): Text to shorten.
        limit (int): Maximum number of characters.

    Returns:
        str: The text, ending in an ellipsis if it was shortened.
    """
    return text if len(text) <= limit else text[: limit - 1] + "…"


class DialogsBridge(QObject):
    """
    Class: DialogsBridge
    Description: Lets Python code (also worker threads) request message boxes and questions.
        Requests are marshalled to the GUI thread and announced to QML by signals.

    Attributes:
        messageRequested (Signal): kind, title, text, details.
        questionRequested (Signal): request id, title, text, button labels.
        _enqueue (Signal): Internal queued hop to the GUI thread.
        _pending (dict[str, tuple[tuple[str, ...], Callable[[str], None]]]): Open questions.
    """

    messageRequested = Signal(str, str, str, str)  # noqa: N815
    questionRequested = Signal(str, str, str, list)  # noqa: N815
    _enqueue = Signal(str, str, str, str, str, object)

    def __init__(self, parent: QObject | None = None) -> None:
        """
        Function: DialogsBridge.__init__
        Description: Creates the bridge; it must live in the GUI thread.

        Args:
            parent (QObject | None): Qt parent.

        Returns:
            None
        """
        super().__init__(parent)
        self._pending: dict[str, tuple[tuple[str, ...], Callable[[str], None]]] = {}
        self._enqueue.connect(self._dispatch, Qt.ConnectionType.QueuedConnection)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.cancel_all)

    def show_message(self, kind: MessageKind, title: str, text: str, details: str = "") -> None:
        """
        Function: DialogsBridge.show_message
        Description: Requests a message box. Safe to call from any thread.

        Args:
            kind (MessageKind): "info", "warning", "error" or "question".
            title (str): Dialog title.
            text (str): Message in plain language.
            details (str): Optional technical details (log excerpt).

        Returns:
            None

        Raises:
            ValueError: If kind is not one of the known kinds.
        """
        if kind not in MESSAGE_KINDS:
            raise ValueError(f"unknown message kind {kind!r}")
        self._enqueue.emit(kind, title, text, details, "", None)

    def ask(
        self,
        title: str,
        text: str,
        buttons: Sequence[str],
        on_answer: Callable[[str], None],
    ) -> str:
        """
        Function: DialogsBridge.ask
        Description: Asks a question with up to four buttons. Labels are cleaned of control
            characters and shortened to MAX_LABEL_CHARS; the answer carries the cleaned label.
            At most MAX_PENDING questions may be open: further ones are answered with ""
            immediately in the GUI thread. If the application quits while a request is still
            queued, on_answer is never called. The first button is the default
            (Enter), the last one is chosen by Esc. on_answer runs in the GUI thread with the
            chosen label, or with "" if the dialog was dismissed without choice.

        Args:
            title (str): Dialog title.
            text (str): Question text.
            buttons (Sequence[str]): Button labels, 1 to 4 entries.
            on_answer (Callable[[str], None]): Receives the chosen button label.

        Returns:
            str: Request id (pass it to answer()).

        Raises:
            ValueError: If the button list is empty, too long, or contains empty or
                duplicate labels.
        """
        labels = tuple(
            _clip(_sanitize(b, single_line=True).strip(), MAX_LABEL_CHARS) for b in buttons
        )
        if not 1 <= len(labels) <= MAX_BUTTONS or any(not label for label in labels):
            raise ValueError("ask() needs 1 to 4 non-empty button labels")
        if len(set(labels)) != len(labels):
            raise ValueError("ask() button labels must be unique")
        request_id = uuid.uuid4().hex
        self._enqueue.emit("question", title, text, "", request_id, (labels, on_answer))
        return request_id

    @Slot(str, str, str, str, str, object)
    def _dispatch(
        self,
        kind: str,
        title: str,
        text: str,
        details: str,
        request_id: str,
        payload: object,
    ) -> None:
        """
        Function: DialogsBridge._dispatch
        Description: Runs in the GUI thread and forwards one request to QML.

        Args:
            kind (str): Message kind.
            title (str): Dialog title.
            text (str): Message text.
            details (str): Details text.
            request_id (str): Question id, empty for plain messages.
            payload (object): (labels, callback) for questions, None otherwise.

        Returns:
            None
        """
        title = _clip(_sanitize(title, single_line=True), MAX_TITLE_CHARS)
        text = _clip(_sanitize(text), MAX_TEXT_CHARS)
        details = _sanitize(details)
        if request_id and isinstance(payload, tuple):
            labels, callback = payload
            if len(self._pending) >= MAX_PENDING:
                _LOG.warning("Too many open questions (%d), answering with dismissal", MAX_PENDING)
                try:
                    callback("")
                except Exception:
                    _LOG.exception("Dialog answer callback failed")
                return
            self._pending[request_id] = (labels, callback)
            self.questionRequested.emit(request_id, title, text, list(labels))
        else:
            self.messageRequested.emit(kind, title, text, _clip(details, MAX_DETAILS_CHARS))

    @Slot(str, str)
    def answer(self, request_id: str, button: str) -> None:
        """
        Function: DialogsBridge.answer
        Description: Delivers the answer of a question dialog. Must be called in the GUI
            thread (it is a QML slot). Unknown ids and labels that were
            not offered are ignored; every question is answered at most once.

        Args:
            request_id (str): Id returned by ask().
            button (str): Chosen label, or "" if dismissed.

        Returns:
            None
        """
        entry = self._pending.get(request_id)
        if entry is None:
            return
        labels, callback = entry
        if button and button not in labels:
            _LOG.warning("Ignoring answer %r that was not offered", button)
            return
        del self._pending[request_id]
        try:
            callback(button)
        except Exception:
            _LOG.exception("Dialog answer callback failed")

    def cancel_all(self) -> None:
        """
        Function: DialogsBridge.cancel_all
        Description: Answers every open question with "" (dismissed). Connected to
            QCoreApplication.aboutToQuit so that no callback waits forever.

        Args:
            None

        Returns:
            None
        """
        for request_id in list(self._pending):
            self.answer(request_id, "")

    def pending_count(self) -> int:
        """
        Function: DialogsBridge.pending_count
        Description: Number of questions still waiting for an answer.

        Args:
            None

        Returns:
            int: Pending question count.
        """
        return len(self._pending)
