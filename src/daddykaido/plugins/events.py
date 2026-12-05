"""Lightweight, fault-tolerant synchronous/async-friendly event bus."""

from __future__ import annotations

import logging
from typing import Any, Callable

EventHandler = Callable[[str, dict[str, Any]], None]


class EventBus:
    """Instance-scoped pub/sub event bus where broken listeners never crash emitters."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._listeners: dict[str, list[EventHandler]] = {}
        self._wildcard_listeners: list[EventHandler] = []
        self._logger = logger or logging.getLogger("daddykaido.events")

    def on(self, event_name: str, handler: EventHandler) -> Callable[[], None]:
        """Subscribe handler to event_name (or '*' for all events). Returns an unsubscribe callable."""
        if event_name == "*":
            self._wildcard_listeners.append(handler)

            def _unsub_wild() -> None:
                if handler in self._wildcard_listeners:
                    self._wildcard_listeners.remove(handler)

            return _unsub_wild

        bucket = self._listeners.setdefault(event_name, [])
        bucket.append(handler)

        def _unsub() -> None:
            if handler in bucket:
                bucket.remove(handler)

        return _unsub

    def off(self, event_name: str, handler: EventHandler) -> None:
        """Remove a previously registered handler."""
        if event_name == "*":
            if handler in self._wildcard_listeners:
                self._wildcard_listeners.remove(handler)
            return
        bucket = self._listeners.get(event_name)
        if bucket and handler in bucket:
            bucket.remove(handler)

    def emit(self, event_name: str, payload: dict[str, Any] | None = None) -> int:
        """Emit an event to matching and wildcard subscribers; returns count of notified handlers."""
        data = dict(payload) if payload is not None else {}
        handlers = list(self._listeners.get(event_name, ())) + list(self._wildcard_listeners)
        delivered = 0
        for handler in handlers:
            try:
                handler(event_name, data)
                delivered += 1
            except Exception as exc:
                self._logger.warning("Event listener failed for '%s': %s", event_name, exc)
        return delivered
