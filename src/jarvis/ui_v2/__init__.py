"""PySide6 + QWebEngineView 3-layer UI v2 skeleton (strictly decoupled from business logic)."""

from jarvis.ui_v2.bridge import (
    UI_STATES,
    UI_EVENT_TYPES,
    build_action_point_payload,
    build_confirm_request_payload,
    build_plan_update_payload,
    build_speak_payload,
    build_state_change_payload,
    build_volume_payload,
    map_jarvis_state_to_ui,
)

__all__ = [
    "UI_STATES",
    "UI_EVENT_TYPES",
    "build_action_point_payload",
    "build_confirm_request_payload",
    "build_plan_update_payload",
    "build_speak_payload",
    "build_state_change_payload",
    "build_volume_payload",
    "map_jarvis_state_to_ui",
]


def __getattr__(name: str):
    if name in ("JarvisV2UIManager", "run_pyside6_ui"):
        from jarvis.ui_v2 import manager

        return getattr(manager, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
