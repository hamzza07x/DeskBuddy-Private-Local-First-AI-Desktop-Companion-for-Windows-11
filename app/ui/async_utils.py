"""Helpers for running blocking work off the Qt GUI thread."""

from __future__ import annotations

import logging
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

logger = logging.getLogger(__name__)


class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], signals: _TaskSignals):
        super().__init__()
        self.setAutoDelete(True)
        self._fn = fn
        self._signals = signals

    def run(self) -> None:  # noqa: D401 - QRunnable API
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 - delivered to the UI as a message
            logger.error("Background task failed: %s\n%s", exc, traceback.format_exc(limit=6))
            try:
                self._signals.failed.emit(str(exc) or exc.__class__.__name__)
            except RuntimeError:
                pass
        else:
            try:
                self._signals.finished.emit(result)
            except RuntimeError:
                pass


class TaskRunner(QObject):
    """Run callables on a thread pool and deliver results back on the UI thread."""

    def __init__(self, parent: QObject | None = None, *, max_threads: int = 4):
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, int(max_threads)))
        self._active: dict[int, tuple[_TaskSignals, Callable | None, Callable | None, Callable | None]] = {}

    def run(
        self,
        fn: Callable[[], Any],
        *,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_finally: Callable[[], None] | None = None,
    ) -> None:
        signals = _TaskSignals(self)
        key = id(signals)
        self._active[key] = (signals, on_done, on_error, on_finally)

        def _done(result: object) -> None:
            entry = self._active.pop(key, None)
            signals.deleteLater()
            if not entry:
                return
            _sig, done_cb, _err_cb, final_cb = entry
            try:
                if done_cb:
                    done_cb(result)
            finally:
                if final_cb:
                    final_cb()

        def _failed(message: str) -> None:
            entry = self._active.pop(key, None)
            signals.deleteLater()
            if not entry:
                return
            _sig, _done_cb, err_cb, final_cb = entry
            try:
                if err_cb:
                    err_cb(message)
            finally:
                if final_cb:
                    final_cb()

        signals.finished.connect(_done)
        signals.failed.connect(_failed)
        self._pool.start(_Task(fn, signals))

    def shutdown(self, wait_ms: int = 1500) -> None:
        self._pool.clear()
        self._pool.waitForDone(wait_ms)
