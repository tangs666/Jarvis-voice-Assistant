"""Typed thread-safe EventBus decoupling audio, LLM, web, and Qt UI."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class EventType(str, Enum):
    STATE_CHANGED = "STATE_CHANGED"
    AUDIO_LEVEL = "AUDIO_LEVEL"
    PARTIAL_TRANSCRIPT = "PARTIAL_TRANSCRIPT"
    PARTIAL_SPEECH = "PARTIAL_SPEECH"
    FINAL_TRANSCRIPT = "FINAL_TRANSCRIPT"
    USER_MESSAGE = "USER_MESSAGE"
    ASSISTANT_TOKEN = "ASSISTANT_TOKEN"
    ASSISTANT_DONE = "ASSISTANT_DONE"
    TOOL_CALL_START = "TOOL_CALL_START"
    TOOL_CALL_RESULT = "TOOL_CALL_RESULT"
    RESEARCH_SOURCES = "RESEARCH_SOURCES"
    SYSTEM_LOG = "SYSTEM_LOG"
    ERROR = "ERROR"
    KEENABLE_USAGE = "KEENABLE_USAGE"
    PERSONA_CHANGED = "PERSONA_CHANGED"
    REMINDER_TRIGGERED = "REMINDER_TRIGGERED"
    ACTION_CONFIRM_REQUEST = "ACTION_CONFIRM_REQUEST"
    SCREEN_CAPTURED = "SCREEN_CAPTURED"
    DOCUMENT_ATTACHED = "DOCUMENT_ATTACHED"
    MONITOR_ALERT = "MONITOR_ALERT"
    THEME_CHANGED = "THEME_CHANGED"
    MEMORY_UPDATED = "MEMORY_UPDATED"
    MEMORY_RECALLED = "MEMORY_RECALLED"
    LLM_ROUTE_CHANGED = "LLM_ROUTE_CHANGED"
    TTS_STATE_CHANGED = "TTS_STATE_CHANGED"
    VOICEPRINT_STATUS = "VOICEPRINT_STATUS"
    GUI_TASK_STARTED = "GUI_TASK_STARTED"
    GUI_STEP_PROGRESS = "GUI_STEP_PROGRESS"
    GUI_STEP_DONE = "GUI_STEP_DONE"
    GUI_TASK_PAUSED = "GUI_TASK_PAUSED"
    GUI_TASK_COMPLETED = "GUI_TASK_COMPLETED"
    GUI_REPLAY_READY = "GUI_REPLAY_READY"
    GUI_SELF_WINDOW_MODE = "GUI_SELF_WINDOW_MODE"


@dataclass(frozen=True)
class Event:
    type: EventType
    payload: dict[str, Any] = field(default_factory=dict)
    turn_id: int | None = None
    timestamp: float = field(default_factory=time.time)


SyncSubscriber = Callable[[Event], None]
AsyncSubscriber = Callable[[Event], Awaitable[None]]


class EventBus:
    """Pub-sub bus supporting both sync listeners (e.g. Qt bridge) and async handlers."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sync_subs: dict[EventType | None, list[SyncSubscriber]] = defaultdict(list)
        self._async_subs: dict[EventType | None, list[tuple[asyncio.AbstractEventLoop | None, AsyncSubscriber]]] = (
            defaultdict(list)
        )

    def subscribe(
        self,
        event_type: EventType | None,
        callback: SyncSubscriber,
    ) -> Callable[[], None]:
        """Subscribe synchronously. Pass event_type=None to receive all events."""
        with self._lock:
            self._sync_subs[event_type].append(callback)

        def _unsubscribe() -> None:
            with self._lock:
                subs = self._sync_subs.get(event_type)
                if subs and callback in subs:
                    subs.remove(callback)

        return _unsubscribe

    def subscribe_async(
        self,
        event_type: EventType | None,
        callback: AsyncSubscriber,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> Callable[[], None]:
        """Subscribe an async coroutine handler."""
        try:
            target_loop = loop or asyncio.get_running_loop()
        except RuntimeError:
            target_loop = None

        entry = (target_loop, callback)
        with self._lock:
            self._async_subs[event_type].append(entry)

        def _unsubscribe() -> None:
            with self._lock:
                subs = self._async_subs.get(event_type)
                if subs and entry in subs:
                    subs.remove(entry)

        return _unsubscribe

    def publish(self, event: Event) -> None:
        with self._lock:
            sync_handlers = list(self._sync_subs.get(event.type, ()))
            sync_handlers.extend(self._sync_subs.get(None, ()))
            async_handlers = list(self._async_subs.get(event.type, ()))
            async_handlers.extend(self._async_subs.get(None, ()))

        for handler in sync_handlers:
            try:
                handler(event)
            except Exception:
                pass

        for target_loop, handler in async_handlers:
            try:
                if target_loop is not None and target_loop.is_running():
                    asyncio.run_coroutine_threadsafe(handler(event), target_loop)
                else:
                    running = asyncio.get_running_loop()
                    running.create_task(handler(event))
            except RuntimeError:
                pass

    def emit(
        self,
        event_type: EventType,
        payload: dict[str, Any] | None = None,
        *,
        turn_id: int | None = None,
    ) -> Event:
        ev = Event(type=event_type, payload=payload or {}, turn_id=turn_id)
        self.publish(ev)
        return ev

    def log(self, message: str, level: str = "INFO", *, turn_id: int | None = None) -> Event:
        return self.emit(
            EventType.SYSTEM_LOG,
            {"message": message, "level": level},
            turn_id=turn_id,
        )
