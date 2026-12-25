"""QWebChannel JSON bridge & canonical state/event payload builders for UI v2."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

UI_STATES: tuple[str, ...] = ("idle", "listening", "thinking", "speaking", "confirm", "error")
UI_EVENT_TYPES: tuple[str, ...] = (
    "state_change",
    "plan_update",
    "speak",
    "confirm_request",
    "action_point",
    "volume",
)

UI_STATE_LABELS: dict[str, str] = {
    "idle": "",
    "listening": "我在听…",
    "thinking": "正在处理…",
    "speaking": "正在说…",
    "confirm": "等你确认",
    "error": "没做成",
}

_JARVIS_TO_UI_STATE: dict[str, str] = {
    "IDLE": "idle",
    "LISTENING": "listening",
    "THINKING": "thinking",
    "RESEARCHING": "thinking",
    "EXECUTING": "thinking",
    "SPEAKING": "speaking",
    "INTERRUPTED": "idle",
    "AWAITING_CONFIRM": "confirm",
    "PAUSED_TAKEOVER": "confirm",
    "ERROR": "error",
}


def map_jarvis_state_to_ui(raw_state: str) -> str:
    """Map runtime JarvisState enum value into one of the 6 canonical orb/UI states."""
    key = (raw_state or "").strip().upper()
    if key in _JARVIS_TO_UI_STATE:
        return _JARVIS_TO_UI_STATE[key]
    low = (raw_state or "").strip().lower()
    if low in UI_STATES:
        return low
    return "idle"


def build_state_change_payload(state: str, *, detail: str = "", label: str | None = None) -> dict[str, Any]:
    ui_state = map_jarvis_state_to_ui(state)
    return {
        "state": ui_state,
        "label": UI_STATE_LABELS[ui_state] if label is None else str(label)[:8],
        "detail": str(detail or ""),
        "ts": round(time.time(), 3),
    }


def build_plan_update_payload(goal: str, steps: list[dict[str, Any]], *, current_index: int = 0) -> dict[str, Any]:
    return {
        "goal": str(goal or ""),
        "current_index": int(current_index),
        "steps": [
            {
                "text": str(s.get("text", "")),
                "status": str(s.get("status", "pending")),
            }
            for s in steps
        ],
        "ts": round(time.time(), 3),
    }


def build_speak_payload(text: str, *, visible: bool = True, duration_ms: int = 3200) -> dict[str, Any]:
    return {
        "text": str(text or ""),
        "visible": bool(visible and str(text or "").strip()),
        "duration_ms": max(300, int(duration_ms)),
        "ts": round(time.time(), 3),
    }


def build_confirm_request_payload(
    question: str,
    options: list[str] | None = None,
    *,
    anchor_rect: tuple[int, int, int, int] | list[int] | None = None,
    visible: bool = True,
) -> dict[str, Any]:
    return {
        "question": str(question or ""),
        "options": list(options or ["确认", "取消"]),
        "anchor_rect": list(anchor_rect) if anchor_rect is not None else None,
        "visible": bool(visible),
        "ts": round(time.time(), 3),
    }


def build_action_point_payload(
    x: int,
    y: int,
    w: int = 44,
    h: int = 44,
    *,
    label: str = "",
    visible: bool = True,
) -> dict[str, Any]:
    return {
        "x": int(x),
        "y": int(y),
        "w": max(16, int(w)),
        "h": max(16, int(h)),
        "label": str(label or ""),
        "visible": bool(visible),
        "ts": round(time.time(), 3),
    }


def build_volume_payload(rms: float, *, source: str = "mic", bands: list[float] | None = None) -> dict[str, Any]:
    clamped = max(0.0, min(1.0, float(rms)))
    norm_bands = [max(0.0, min(1.0, float(v))) for v in (bands or [])[:32]]
    return {
        "rms": round(clamped, 4),
        "source": "tts" if source == "tts" else "mic",
        "bands": norm_bands,
        "ts": round(time.time(), 3),
    }


def create_qt_bridge_class() -> type:
    """Lazy-create the PySide6 QObject subclass so importing bridge helpers never pulls Qt DLLs."""
    from PySide6.QtCore import QObject, Signal, Slot

    class JarvisWebChannelBridge(QObject):
        """JSON-only bidirectional QWebChannel bridge shared by OrbWindow and ConsoleWindow."""

        eventEmitted = Signal(str, str)  # (event_type, json_payload)

        def __init__(
            self,
            *,
            on_send_command: Callable[[str], Any] | None = None,
            on_toggle_listen: Callable[[], Any] | None = None,
            on_pause_task: Callable[[], Any] | None = None,
            on_resolve_confirm: Callable[[str], Any] | None = None,
            on_toggle_console: Callable[[], Any] | None = None,
            on_toggle_dashboard: Callable[[], Any] | None = None,
            on_save_orb_position: Callable[[int, int], Any] | None = None,
            on_set_low_spec: Callable[[bool], Any] | None = None,
            on_set_mic_test: Callable[[bool], Any] | None = None,
            on_radial_action: Callable[[str], Any] | None = None,
            parent: QObject | None = None,
        ) -> None:
            super().__init__(parent)
            self._on_send_command = on_send_command
            self._on_toggle_listen = on_toggle_listen
            self._on_pause_task = on_pause_task
            self._on_resolve_confirm = on_resolve_confirm
            self._on_toggle_console = on_toggle_console
            self._on_toggle_dashboard = on_toggle_dashboard
            self._on_save_orb_position = on_save_orb_position
            self._on_set_low_spec = on_set_low_spec
            self._on_set_mic_test = on_set_mic_test
            self._on_radial_action = on_radial_action
            self.last_events: list[tuple[str, dict[str, Any]]] = []

        def emit_json(self, event_type: str, payload: dict[str, Any]) -> bool:
            if event_type not in UI_EVENT_TYPES:
                return False
            try:
                raw = json.dumps(payload, ensure_ascii=False)
                self.last_events.append((event_type, dict(payload)))
                if len(self.last_events) > 64:
                    self.last_events = self.last_events[-64:]
                self.eventEmitted.emit(event_type, raw)
                return True
            except Exception:
                return False

        @Slot(str)
        def sendCommand(self, text: str) -> None:
            if self._on_send_command is not None and text.strip():
                self._on_send_command(text.strip())

        @Slot()
        def toggleListen(self) -> None:
            if self._on_toggle_listen is not None:
                self._on_toggle_listen()

        @Slot()
        def pauseTask(self) -> None:
            if self._on_pause_task is not None:
                self._on_pause_task()

        @Slot(str)
        def resolveConfirm(self, choice: str) -> None:
            if self._on_resolve_confirm is not None:
                self._on_resolve_confirm(choice)

        @Slot()
        def toggleConsole(self) -> None:
            if self._on_toggle_console is not None:
                self._on_toggle_console()

        @Slot()
        def toggleDashboard(self) -> None:
            if self._on_toggle_dashboard is not None:
                self._on_toggle_dashboard()

        @Slot(int, int)
        def saveOrbPosition(self, x: int, y: int) -> None:
            if self._on_save_orb_position is not None:
                self._on_save_orb_position(int(x), int(y))

        @Slot(bool)
        def setLowSpecMode(self, enabled: bool) -> None:
            if self._on_set_low_spec is not None:
                self._on_set_low_spec(bool(enabled))

        @Slot(bool)
        def setMicTestMode(self, enabled: bool) -> None:
            if self._on_set_mic_test is not None:
                self._on_set_mic_test(bool(enabled))

        @Slot(str)
        def triggerRadialAction(self, action_id: str) -> None:
            if self._on_radial_action is not None:
                self._on_radial_action(action_id)

    return JarvisWebChannelBridge
