"""Offscreen PyQt6 smoke tests for HUD, Arc Reactor, Orb, Telemetry, Chat, and Settings."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from jarvis.config import AppConfig
from jarvis.core.events import EventType
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.core.state import JarvisState
from jarvis.memory.store import MemoryStore
from jarvis.ui.main_window import JarvisHUDWindow
from jarvis.ui.theme import HUD_QSS
from jarvis.ui.widgets.settings_dialog import SettingsDialog


def test_ui_smoke_offscreen() -> None:
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(HUD_QSS)

    cfg = AppConfig()
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, memory_store=store, enable_audio_hardware=False)
    win = JarvisHUDWindow(orch)
    win.show()

    # Drive synthetic events through EventBus -> QtEventBridge
    orch.events.emit(EventType.STATE_CHANGED, {"state": JarvisState.RESEARCHING.value, "detail": "Keenable Pro"})
    orch.events.emit(EventType.AUDIO_LEVEL, {"level": 0.65, "spectrum": [0.3] * 32})
    orch.events.emit(EventType.USER_MESSAGE, {"text": "搜索最新的 AI 新闻"})
    orch.events.emit(
        EventType.RESEARCH_SOURCES,
        {
            "query": "AI 新闻",
            "mode": "realtime",
            "latency_ms": 142.0,
            "sources": [{"title": "Keenable AI", "url": "https://keenable.ai", "fetched": True}],
        },
    )
    orch.events.emit(EventType.ASSISTANT_TOKEN, {"delta": "为你找到"}, turn_id=1)
    orch.events.emit(EventType.ASSISTANT_TOKEN, {"delta": "最新 AI 动态。"}, turn_id=1)
    orch.events.emit(EventType.ASSISTANT_DONE, {"text": "为你找到最新 AI 动态。", "latency_ms": 320.0}, turn_id=1)
    orch.events.log("Smoke test OK", "INFO")

    app.processEvents()

    # Verify Orb switch and back
    win.show_orb()
    app.processEvents()
    win.show_hud()
    app.processEvents()

    # Verify SettingsDialog builds cleanly
    dlg = SettingsDialog(orch, parent=win)
    assert dlg.windowTitle()
    dlg.close()

    win.close()
    app.processEvents()
