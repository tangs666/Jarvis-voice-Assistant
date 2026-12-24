"""Stage 4 tests for the decoupled PySide6 + QWebEngineView 3-layer UI v2 skeleton."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from jarvis.ui_v2.bridge import (
    UI_EVENT_TYPES,
    UI_STATES,
    build_action_point_payload,
    build_confirm_request_payload,
    build_plan_update_payload,
    build_speak_payload,
    build_state_change_payload,
    build_volume_payload,
    map_jarvis_state_to_ui,
)

UI_V2_DIR = Path(__file__).resolve().parents[1] / "src" / "jarvis" / "ui_v2"
WEB_DIR = UI_V2_DIR / "web"


def test_state_mapping_and_event_payloads() -> None:
    assert set(UI_STATES) == {"idle", "listening", "thinking", "speaking", "confirm", "error"}
    assert set(UI_EVENT_TYPES) == {
        "state_change",
        "plan_update",
        "speak",
        "confirm_request",
        "action_point",
        "volume",
    }
    assert map_jarvis_state_to_ui("IDLE") == "idle"
    assert map_jarvis_state_to_ui("LISTENING") == "listening"
    assert map_jarvis_state_to_ui("THINKING") == "thinking"
    assert map_jarvis_state_to_ui("RESEARCHING") == "thinking"
    assert map_jarvis_state_to_ui("EXECUTING") == "thinking"
    assert map_jarvis_state_to_ui("SPEAKING") == "speaking"
    assert map_jarvis_state_to_ui("AWAITING_CONFIRM") == "confirm"
    assert map_jarvis_state_to_ui("PAUSED_TAKEOVER") == "confirm"
    assert map_jarvis_state_to_ui("ERROR") == "error"

    p_st = build_state_change_payload("LISTENING")
    assert p_st["state"] == "listening" and p_st["label"] == "我在听…"

    p_plan = build_plan_update_payload("B站搜索", [{"text": "打开浏览器", "status": "done"}], current_index=1)
    assert p_plan["goal"] == "B站搜索" and p_plan["steps"][0]["status"] == "done"

    p_spk = build_speak_payload("已打开")
    assert p_spk["text"] == "已打开" and p_spk["visible"] is True

    p_cfm = build_confirm_request_payload("确认发送？", ["发送", "取消"], anchor_rect=(10, 20, 100, 80))
    assert p_cfm["options"] == ["发送", "取消"] and p_cfm["anchor_rect"] == [10, 20, 100, 80]

    p_ap = build_action_point_payload(120, 200, 60, 40, label="搜索框")
    assert p_ap["x"] == 120 and p_ap["w"] == 60 and p_ap["visible"] is True

    p_vol = build_volume_payload(1.5, source="tts", bands=[0.2, 1.8, -0.3])
    assert p_vol["rms"] == 1.0 and p_vol["source"] == "tts" and p_vol["bands"] == [0.2, 1.0, 0.0]


def test_ui_v2_static_hygiene_no_native_layout_widgets_and_zero_cdn() -> None:
    forbidden_qt = re.compile(r"\b(QPushButton|QLabel|QComboBox)\b")
    for py_file in UI_V2_DIR.glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert not forbidden_qt.search(src), f"Forbidden native widget found in {py_file.name}"

    required_assets = ("qwebchannel.js", "tokens.css", "orb_shell.html", "orb_shader.js", "orb-asset.png", "console.html")
    for asset in required_assets:
        assert (WEB_DIR / asset).is_file(), f"Missing local offline asset: {asset}"

    cdn_re = re.compile(r"https?://(?!www\.w3\.org/2000/svg)", re.IGNORECASE)
    for web_file in WEB_DIR.iterdir():
        if web_file.suffix in (".html", ".css", ".js") and web_file.name != "qwebchannel.js":
            txt = web_file.read_text(encoding="utf-8")
            assert not cdn_re.search(txt), f"External CDN URL found in {web_file.name}"


def test_orb_shader_stage5_structure() -> None:
    shader_js = (WEB_DIR / "orb_shader.js").read_text(encoding="utf-8")
    # Single WebGL context + 3D folded ribbon mesh + tilted orbital ring + dotted-mesh tail + smooth dust points
    assert shader_js.count('getContext("webgl"') == 1
    assert "progRibbon" in shader_js
    assert "progRing" in shader_js
    assert "progTail" in shader_js
    assert "progDust" in shader_js
    assert "Canvas2DOrbRenderer" in shader_js
    assert "lowSpec" in shader_js
    for st in ("idle", "listening", "thinking", "speaking", "confirm", "error"):
        assert f"{st}:" in shader_js


def test_ui_v2_pyside6_three_layer_skeleton_subprocess() -> None:
    """Run PySide6 smoke test in an isolated subprocess to avoid loading PyQt6 & PySide6 DLLs together."""
    probe = r"""
import json, sys
sys.path.insert(0, r"__SRC__")
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication
from jarvis.config import AppConfig
from jarvis.core.events import EventBus, EventType
from jarvis.ui_v2.manager import JarvisV2UIManager

app = QApplication.instance() or QApplication([])
cfg = AppConfig()
bus = EventBus()
ui = JarvisV2UIManager(cfg, bus, orchestrator=None, show_on_init=False)

assert ui.orb.width() == 160 and ui.orb.height() == 160
assert ui.console.width() == 360
assert ui.orb.web_view.page().profile() is ui.console.web_view.page().profile()
assert bool(ui.overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput)
assert ui.overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
assert ui.confirm_card.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

# Emit all 6 states and confirm JSON events captured by bridge
for st in ("IDLE", "LISTENING", "EXECUTING", "SPEAKING", "AWAITING_CONFIRM", "ERROR", "IDLE"):
    bus.emit(EventType.STATE_CHANGED, {"state": st, "detail": "test"})
    app.processEvents()

emitted_states = [p["state"] for t, p in ui.bridge.last_events if t == "state_change"]
assert emitted_states == ["idle", "listening", "thinking", "speaking", "confirm", "error", "idle"], emitted_states

# Emit real mic & TTS volume envelopes and confirm JSON bridge forwards source + rms + bands
bus.emit(EventType.AUDIO_LEVEL, {"rms": 0.42, "level": 0.65, "source": "mic", "spectrum": [0.2] * 32})
app.processEvents()
bus.emit(EventType.AUDIO_LEVEL, {"rms": 0.0, "level": 0.0, "source": "mic", "spectrum": [0.0] * 32})
app.processEvents()
bus.emit(EventType.AUDIO_LEVEL, {"rms": 0.51, "level": 0.78, "source": "tts", "spectrum": [0.4] * 32})
app.processEvents()

vol_events = [p for t, p in ui.bridge.last_events if t == "volume"]
assert any(v["source"] == "mic" and v["rms"] == 0.65 for v in vol_events), vol_events
assert any(v["source"] == "tts" and v["rms"] == 0.78 for v in vol_events), vol_events

# Verify self-window mode transitions do not raise
ui._apply_self_window_mode({"mode": "hidden"})
ui._apply_self_window_mode({"mode": "restore"})
ui._apply_self_window_mode({"mode": "collapsed_orb", "suggested_pos": [1200, 500]})
ui._apply_self_window_mode({"mode": "restore"})

ui.close()
print(json.dumps({"ok": True, "states": emitted_states}))
""".replace("__SRC__", str(UI_V2_DIR.parents[1]))

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        timeout=25,
        env=env,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["ok"] is True
