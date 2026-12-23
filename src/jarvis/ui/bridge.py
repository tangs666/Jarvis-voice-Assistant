"""Thread-safe EventBus -> Qt main thread signal bridge."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QObject, pyqtSignal

from jarvis.core.events import Event, EventBus


class QtEventBridge(QObject):
    """Marshals background EventBus events onto the Qt GUI thread via queued signals."""

    event_received = pyqtSignal(object)

    def __init__(self, bus: EventBus, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus = bus
        self._unsub: Callable[[], None] = bus.subscribe(None, self._forward)

    def _forward(self, event: Event) -> None:
        self.event_received.emit(event)

    def close(self) -> None:
        self._unsub()
