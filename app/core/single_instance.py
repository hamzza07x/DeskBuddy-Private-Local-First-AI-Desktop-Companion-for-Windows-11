"""Single-instance enforcement and activation hand-off.

A named Win32 mutex scoped to the resolved data root prevents two copies from
monitoring or writing the same database. A per-user local socket lets the
second launch ask the running instance to show its dashboard instead.
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

ERROR_ALREADY_EXISTS = 183


def instance_key(home: str | Path) -> str:
    resolved = str(Path(home).expanduser().resolve()).lower().encode("utf-8")
    return hashlib.sha256(resolved).hexdigest()[:16]


def mutex_name(home: str | Path) -> str:
    return f"Local\\DeskBuddy-{instance_key(home)}"


def server_name(home: str | Path) -> str:
    return f"DeskBuddy-activate-{instance_key(home)}"


class SingleInstanceLock:
    """Holds a named mutex for the lifetime of the primary instance."""

    def __init__(self, home: str | Path):
        self.home = Path(home)
        self.name = mutex_name(home)
        self._handle = None
        self.already_running = False

    def acquire(self) -> bool:
        if sys.platform != "win32":
            # Non-Windows path used only by unit tests/development: process-local best effort.
            self.already_running = False
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
        handle = kernel32.CreateMutexW(None, False, self.name)
        last_error = ctypes.get_last_error()
        if not handle:
            raise OSError(f"Could not create the DeskBuddy single-instance mutex (error {last_error})")
        self._handle = handle
        self.already_running = last_error == ERROR_ALREADY_EXISTS
        if self.already_running:
            self.release()
            return False
        return True

    def release(self) -> None:
        if self._handle and sys.platform == "win32":
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
                kernel32.CloseHandle(self._handle)
            except Exception:
                logger.debug("Could not close single-instance mutex", exc_info=True)
        self._handle = None

    def __del__(self) -> None:
        try:
            self.release()
        except Exception:
            pass


def notify_existing_instance(home: str | Path, message: bytes = b"show") -> bool:
    """Ask the already-running instance to surface its dashboard."""
    try:
        from PySide6.QtNetwork import QLocalSocket

        socket = QLocalSocket()
        socket.connectToServer(server_name(home))
        if not socket.waitForConnected(400):
            return False
        socket.write(message)
        socket.flush()
        socket.waitForBytesWritten(300)
        socket.disconnectFromServer()
        return True
    except Exception:
        logger.debug("Could not notify the running DeskBuddy instance", exc_info=True)
        return False


def create_activation_server(home: str | Path, parent=None):
    """Create a QLocalServer that emits ``messageReceived(str)``."""
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtNetwork import QLocalServer

    class ActivationServer(QObject):
        messageReceived = Signal(str)

        def __init__(self) -> None:
            super().__init__(parent)
            self._server = QLocalServer(self)
            self._server.newConnection.connect(self._on_connection)
            self._name = server_name(home)

        def start(self) -> bool:
            # Remove a stale socket left by a crashed previous process.
            QLocalServer.removeServer(self._name)
            if not self._server.listen(self._name):
                logger.warning("Activation socket could not listen: %s", self._server.errorString())
                return False
            return True

        def _on_connection(self) -> None:
            while self._server.hasPendingConnections():
                socket = self._server.nextPendingConnection()
                if socket is None:
                    continue
                if socket.waitForReadyRead(150):
                    data = bytes(socket.readAll()).decode("utf-8", errors="replace").strip()
                    self.messageReceived.emit(data or "show")
                socket.disconnectFromServer()
                socket.deleteLater()

        def close(self) -> None:
            try:
                self._server.close()
                QLocalServer.removeServer(self._name)
            except Exception:
                pass

    return ActivationServer()
