"""Cross-thread and asyncio cooperative cancellation primitives."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class CancelledError(Exception):
    """Raised when an operation is cooperatively cancelled by a CancellationToken."""

    def __init__(self, reason: str = "cancelled") -> None:
        super().__init__(reason)
        self.reason = reason


class CancellationToken:
    """Thread-safe cancellation token bridging threading.Event and asyncio.Event."""

    def __init__(self, parent: CancellationToken | None = None) -> None:
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._reason: str = ""
        self._callbacks: list[Callable[[str], None]] = []
        self._async_waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        self._parent = parent
        self._parent_unsub: Callable[[], None] | None = None
        if parent is not None:
            self._parent_unsub = parent.on_cancel(self.cancel)

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "user") -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._reason = reason
            self._event.set()
            callbacks = list(self._callbacks)
            waiters = list(self._async_waiters)
            self._callbacks.clear()
            self._async_waiters.clear()

        for loop, ev in waiters:
            try:
                if loop.is_running():
                    loop.call_soon_threadsafe(ev.set)
                else:
                    ev.set()
            except RuntimeError:
                pass

        for cb in callbacks:
            try:
                cb(reason)
            except Exception:
                pass

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise CancelledError(self.reason or "cancelled")

    def on_cancel(self, callback: Callable[[str], None]) -> Callable[[], None]:
        already_cancelled = False
        reason = ""
        with self._lock:
            if self._event.is_set():
                already_cancelled = True
                reason = self._reason
            else:
                self._callbacks.append(callback)

        if already_cancelled:
            try:
                callback(reason)
            except Exception:
                pass
            return lambda: None

        def _remove() -> None:
            with self._lock:
                if callback in self._callbacks:
                    self._callbacks.remove(callback)

        return _remove

    def bind_async_event(self, loop: asyncio.AbstractEventLoop | None = None) -> asyncio.Event:
        target_loop = loop or asyncio.get_running_loop()
        ev = asyncio.Event()
        with self._lock:
            if self._event.is_set():
                ev.set()
            else:
                self._async_waiters.append((target_loop, ev))
        return ev

    async def wait_async(self, timeout: float | None = None) -> bool:
        if self.is_cancelled:
            return True
        ev = self.bind_async_event()
        try:
            if timeout is None:
                await ev.wait()
            else:
                await asyncio.wait_for(ev.wait(), timeout=timeout)
            return True
        except TimeoutError:
            return self.is_cancelled

    def child(self) -> CancellationToken:
        return CancellationToken(parent=self)

    def dispose(self) -> None:
        if self._parent_unsub is not None:
            self._parent_unsub()
            self._parent_unsub = None


@dataclass
class TurnContext:
    """Metadata and cancellation scope for a single user interaction turn."""

    turn_id: int
    token: CancellationToken = field(default_factory=CancellationToken)
    started_at: float = field(default_factory=time.monotonic)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def elapsed_ms(self) -> float:
        return (time.monotonic() - self.started_at) * 1000.0

    def cancel(self, reason: str = "interrupted") -> None:
        self.token.cancel(reason)
