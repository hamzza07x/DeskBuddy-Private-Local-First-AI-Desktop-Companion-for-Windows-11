"""Thread-safe in-process pub/sub used to decouple workers from the Qt UI."""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from typing import Any, Callable

logger = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], None]


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self._all_handlers: list[Callable[[str, dict[str, Any]], None]] = []
        self._history: list[tuple[str, dict[str, Any]]] = []
        self._history_limit = 200

    def subscribe(self, topic: str, handler: Handler) -> None:
        with self._lock:
            if handler not in self._handlers[topic]:
                self._handlers[topic].append(handler)

    def subscribe_all(self, handler: Callable[[str, dict[str, Any]], None]) -> None:
        """Receive every topic as ``handler(topic, payload)`` (used by the UI bridge)."""
        with self._lock:
            if handler not in self._all_handlers:
                self._all_handlers.append(handler)

    def unsubscribe_all(self, handler: Callable[[str, dict[str, Any]], None]) -> None:
        with self._lock:
            if handler in self._all_handlers:
                self._all_handlers.remove(handler)

    def unsubscribe(self, topic: str, handler: Handler) -> None:
        with self._lock:
            handlers = self._handlers.get(topic, [])
            if handler in handlers:
                handlers.remove(handler)

    def publish(self, topic: str, payload: dict[str, Any] | None = None) -> None:
        data = dict(payload or {})
        with self._lock:
            handlers = list(self._handlers.get(topic, []))
            all_handlers = list(self._all_handlers)
            self._history.append((topic, data))
            if len(self._history) > self._history_limit:
                self._history = self._history[-self._history_limit:]
        for handler in handlers:
            try:
                handler(data)
            except Exception:
                logger.exception("Event handler for topic '%s' failed", topic)
        for listener in all_handlers:
            try:
                listener(topic, data)
            except Exception:
                logger.exception("Global event listener failed for topic '%s'", topic)

    def history(self, topic: str | None = None, limit: int = 30) -> list[tuple[str, dict[str, Any]]]:
        with self._lock:
            items = [item for item in self._history if topic is None or item[0] == topic]
            return items[-limit:]
