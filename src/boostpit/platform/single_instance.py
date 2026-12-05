"""Single-instance guard: a per-user local socket used to forward 1-click URLs (ADR-010)."""

from __future__ import annotations

import getpass
import logging
import os
import stat
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QLocalServer, QLocalSocket

logger = logging.getLogger(__name__)

MAX_MESSAGE_BYTES = 8 * 1024
OPEN_PREFIX = "OPEN "
ACTIVATE_LINE = "ACTIVATE"
_CONNECTION_TIMEOUT_MS = 2000


def default_server_name() -> str:
    """
    Function: default_server_name
    Description: Builds the per-user socket name. On Linux this is an absolute
        path below $XDG_RUNTIME_DIR; otherwise (Windows, or no runtime dir) a
        plain QLocalServer name that is unique per user. The cache fallback directory must be
        a real directory (no symlink) owned by the current user, otherwise a plain name is used.

    Args:
        None

    Returns:
        str: Absolute socket path or QLocalServer name.
    """
    user = _current_user()
    if sys.platform.startswith("win"):
        return f"boostpit-{user}"
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and hasattr(os, "getuid"):
        return str(Path(runtime_dir) / f"boostpit-{os.getuid()}.sock")
    # No runtime dir: never use a fixed name in the shared /tmp; use a private user directory.
    cache_home = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    private_dir = Path(cache_home) / "boostpit"
    try:
        private_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(private_dir, flags)
        try:
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
                logger.warning("Refusing socket directory %s: not owned by the user", private_dir)
                return f"boostpit-{user}"
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
    except OSError:
        logger.warning("Cannot create private socket directory %s", private_dir)
        return f"boostpit-{user}"
    return str(private_dir / "instance.sock")


def _current_user() -> str:
    """
    Function: _current_user
    Description: Returns the current user name, or "user" if it cannot be determined.

    Args:
        None

    Returns:
        str: User name usable inside a socket name.
    """
    try:
        name = getpass.getuser()
    except (KeyError, OSError, ImportError):
        return "user"
    return "".join(c for c in name if c.isalnum() or c in "-_") or "user"


class SingleInstance(QObject):
    """
    Class: SingleInstance
    Description: Detects a running primary instance through a user-only local
        socket and forwards "OPEN <url>" / "ACTIVATE" lines to it. The URL is
        only transported here; validation happens in gamebanana.oneclick.

    Attributes:
        message_received (Signal[str]): Emitted with the URL, or "" for
            "bring the window to the front".
    """

    message_received = Signal(str)

    def __init__(self, server_name: str | None = None, parent: QObject | None = None) -> None:
        """
        Function: SingleInstance.__init__
        Description: Creates the guard without opening any socket yet.

        Args:
            server_name (str | None): Socket path or name; defaults to default_server_name().
            parent (QObject | None): Optional Qt parent.

        Returns:
            None
        """
        super().__init__(parent)
        self._name = server_name or default_server_name()
        self._server: QLocalServer | None = None

    @property
    def server_name(self) -> str:
        """
        Function: SingleInstance.server_name
        Description: Returns the socket path or name in use.

        Args:
            None

        Returns:
            str: The socket path or name.
        """
        return self._name

    def send_to_primary(self, message: str, timeout_ms: int = 2000) -> bool:
        """
        Function: SingleInstance.send_to_primary
        Description: Sends one protocol line to the primary instance. An empty
            message sends ACTIVATE; anything else is sent as given (expected
            form "OPEN <url>") and validated by the receiver.

        Args:
            message (str): "OPEN <url>" or "" for ACTIVATE.
            timeout_ms (int): Timeout for connecting and flushing. Defaults to 2000.

        Returns:
            bool: True if the line was handed to the primary instance.
        """
        line = message if message else ACTIVATE_LINE
        if "\n" in line or "\r" in line:
            logger.warning("Refusing to send a multi-line message")
            return False
        data = line.encode("utf-8") + b"\n"
        if len(data) > MAX_MESSAGE_BYTES:
            logger.warning("Refusing to send an oversized message (%d bytes)", len(data))
            return False
        sock = QLocalSocket()
        try:
            sock.connectToServer(self._name)
            if not sock.waitForConnected(timeout_ms):
                return False
            sock.write(data)
            ok = sock.waitForBytesWritten(timeout_ms)
            sock.disconnectFromServer()
            if sock.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                sock.waitForDisconnected(timeout_ms)
            return ok
        finally:
            sock.abort()

    def start_primary(self) -> bool:
        """
        Function: SingleInstance.start_primary
        Description: Becomes the primary instance by listening on the socket.
            A live primary makes this return False; an orphaned socket file
            (no listener) is removed first.

        Args:
            None

        Returns:
            bool: True if this process now listens as the primary instance.
        """
        if self._server is not None and self._server.isListening():
            return True
        # Probe first: QLocalServer.listen() silently replaces an existing socket
        # file on Unix, so listening blindly would steal a live primary's socket.
        if self._probe_alive():
            return False
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(self._name):
            if server.serverError() == QAbstractSocket.SocketError.AddressInUseError:
                QLocalServer.removeServer(self._name)  # orphaned socket: retry once
                listening = server.listen(self._name)
            else:
                listening = False
            if not listening:
                logger.error("Cannot listen on %s: %s", self._name, server.errorString())
                server.deleteLater()
                return False
        server.newConnection.connect(self._on_new_connection)
        self._server = server
        return True

    def close(self) -> None:
        """
        Function: SingleInstance.close
        Description: Stops listening and removes the socket.

        Args:
            None

        Returns:
            None
        """
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None

    def _probe_alive(self) -> bool:
        """
        Function: SingleInstance._probe_alive
        Description: Checks whether a live listener answers on the socket.

        Args:
            None

        Returns:
            bool: True if a connection could be established.
        """
        sock = QLocalSocket()
        try:
            sock.connectToServer(self._name)
            return bool(sock.waitForConnected(500))
        finally:
            sock.abort()

    def _on_new_connection(self) -> None:
        """
        Function: SingleInstance._on_new_connection
        Description: Accepts pending connections and starts reading from each.

        Args:
            None

        Returns:
            None
        """
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if conn is None:
                break
            buffer = bytearray()
            timer = QTimer(conn)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda c=conn: c.abort())
            timer.start(_CONNECTION_TIMEOUT_MS)
            conn.readyRead.connect(lambda c=conn, b=buffer: self._on_ready_read(c, b))
            conn.disconnected.connect(conn.deleteLater)
            if conn.bytesAvailable():
                self._on_ready_read(conn, buffer)

    def _on_ready_read(self, conn: QLocalSocket, buffer: bytearray) -> None:
        """
        Function: SingleInstance._on_ready_read
        Description: Collects incoming bytes, enforces the size limit and
            processes the first complete line.

        Args:
            conn (QLocalSocket): The client connection.
            buffer (bytearray): Per-connection receive buffer.

        Returns:
            None
        """
        buffer.extend(conn.readAll().data())
        newline = buffer.find(b"\n")
        if newline < 0:
            if len(buffer) > MAX_MESSAGE_BYTES:
                logger.warning("Dropped oversized single-instance message")
                buffer.clear()
                conn.abort()
            return
        if newline + 1 > MAX_MESSAGE_BYTES:
            logger.warning("Dropped oversized single-instance message")
            message = None
        else:
            message = self._process_line(bytes(buffer[:newline]))
        buffer.clear()
        # Finish with the connection first; slots may run nested event loops
        # (modal dialogs) that delete it, so emit decoupled afterwards.
        conn.disconnectFromServer()
        if message is not None:
            QTimer.singleShot(0, self, lambda m=message: self.message_received.emit(m))

    def _process_line(self, raw: bytes) -> str | None:
        """
        Function: SingleInstance._process_line
        Description: Validates one protocol line and returns the message to
            deliver. Unknown prefixes, bad encoding and empty URLs are dropped with a warning.

        Args:
            raw (bytes): The line without the trailing newline.

        Returns:
            str | None: URL, "" for ACTIVATE, or None if the line was dropped.
        """
        try:
            line = raw.decode("utf-8").rstrip("\r")
        except UnicodeDecodeError:
            logger.warning("Dropped single-instance message: invalid UTF-8")
            return None
        if line == ACTIVATE_LINE:
            return ""
        elif line.startswith(OPEN_PREFIX) and line[len(OPEN_PREFIX) :].strip():
            return line[len(OPEN_PREFIX) :].strip()
        logger.warning("Dropped single-instance message with unknown prefix")
        return None
