"""Thread-safe state machine for J.A.R.V.I.S. runtime states."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum


class JarvisState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    RESEARCHING = "RESEARCHING"
    SPEAKING = "SPEAKING"
    INTERRUPTED = "INTERRUPTED"
    EXECUTING = "EXECUTING"
    AWAITING_CONFIRM = "AWAITING_CONFIRM"
    PAUSED_TAKEOVER = "PAUSED_TAKEOVER"
    ERROR = "ERROR"

    @property
    def label(self) -> str:
        return {
            JarvisState.IDLE: "STANDBY",
            JarvisState.LISTENING: "LISTENING",
            JarvisState.THINKING: "THINKING",
            JarvisState.RESEARCHING: "BROWSING",
            JarvisState.SPEAKING: "SPEAKING",
            JarvisState.INTERRUPTED: "ABORTED",
            JarvisState.EXECUTING: "EXECUTING",
            JarvisState.AWAITING_CONFIRM: "CONFIRM",
            JarvisState.PAUSED_TAKEOVER: "PAUSED",
            JarvisState.ERROR: "ERROR",
        }[self]


@dataclass(frozen=True)
class StateSnapshot:
    state: JarvisState
    previous: JarvisState
    detail: str
    turn_id: int | None
    timestamp: float


StateListener = Callable[[StateSnapshot], None]


class StateMachine:
    """Thread-safe runtime state tracker with transition notifications."""

    def __init__(self, initial: JarvisState = JarvisState.IDLE) -> None:
        self._lock = threading.RLock()
        self._state = initial
        self._previous = initial
        self._detail = ""
        self._turn_id: int | None = None
        self._updated_at = time.time()
        self._listeners: list[StateListener] = []

    @property
    def state(self) -> JarvisState:
        with self._lock:
            return self._state

    @property
    def snapshot(self) -> StateSnapshot:
        with self._lock:
            return StateSnapshot(
                state=self._state,
                previous=self._previous,
                detail=self._detail,
                turn_id=self._turn_id,
                timestamp=self._updated_at,
            )

    def subscribe(self, listener: StateListener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def _unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return _unsubscribe

    def transition(
        self,
        new_state: JarvisState,
        detail: str = "",
        turn_id: int | None = None,
        *,
        force_notify: bool = False,
    ) -> StateSnapshot:
        with self._lock:
            changed = (new_state != self._state) or (detail != self._detail) or force_notify
            self._previous = self._state
            self._state = new_state
            self._detail = detail
            if turn_id is not None:
                self._turn_id = turn_id
            elif new_state == JarvisState.IDLE:
                self._turn_id = None
            self._updated_at = time.time()
            snap = StateSnapshot(
                state=self._state,
                previous=self._previous,
                detail=self._detail,
                turn_id=self._turn_id,
                timestamp=self._updated_at,
            )
            listeners = list(self._listeners) if changed else []

        for listener in listeners:
            try:
                listener(snap)
            except Exception:
                # Never let a subscriber crash state transitions.
                pass
        return snap
