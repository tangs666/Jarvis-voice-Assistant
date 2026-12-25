"""Regression tests for the 4 live desktop usability fixes (v7.8):
1. Main dashboard/settings window restored alongside the floating orb in UI v2.
2. Instant TTS interrupt & real submit_user_input wiring (zero silent drop).
3. Speech sanitizer strips <think>, snake_case tool names, YAML/KV tool lines, JSON, URLs, paths.
4. Natural browser/Douyin routing + app window wait + alias-aware verification.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarvis.audio.chunker import SentenceChunker, sanitize_for_speech
from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.gui_agent.executor import ActionExecutor, BrowserAdapter, ChatAdapter, FileDesktopAdapter, VideoAdapter
from jarvis.gui_agent.models import ActionType, GUIAction, ScreenObservation, StepExecutionResult, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController
from jarvis.gui_agent.verifier import ActionVerifier
from jarvis.os_control.action_router import parse_direct_action

SRC_DIR = Path(__file__).resolve().parents[1] / "src"


def test_sanitize_for_speech_strips_junk_keeps_chinese() -> None:
    raw = (
        "<think>先分析一下用户的意图</think>\n"
        "好的，正在使用 `browser_open` 打开哔哩哔哩网站。\n"
        "目标网站：https://www.bilibili.com\n"
        "- action: type\n"
        "- text: 女美\n"
        "{\"action\": \"click\", \"target\": \"search\"}\n"
        "路径 C:\\Users\\T\\Desktop\\test.txt\n"
        "[环境自检] 页面已经加载完成，请问还有什么需要吗？"
    )
    cleaned = sanitize_for_speech(raw)
    assert "<think>" not in cleaned
    assert "先分析" not in cleaned
    assert "browser_open" not in cleaned
    assert "bilibili.com" not in cleaned
    assert "action" not in cleaned.lower()
    assert "女美" not in cleaned
    assert "click" not in cleaned.lower()
    assert "Users" not in cleaned
    assert "环境自检" not in cleaned
    assert "页面已经加载完成" in cleaned


def test_sentence_chunker_strips_streaming_think_block() -> None:
    chunker = SentenceChunker(min_chars=4, max_chars=40, first_min_chars=4, first_max_chars=24)
    deltas = ["好的，", "<thi", "nk>我要调用 `browser_open`", " 并检查结果</th", "ink>已经帮你", "打开了。"]
    out: list[str] = []
    for d in deltas:
        out.extend(chunker.push(d))
    tail = chunker.flush()
    if tail:
        out.append(tail)
    joined = " ".join(out)
    assert "think" not in joined.lower()
    assert "browser_open" not in joined
    assert "我要调用" not in joined
    assert "好的" in joined
    assert "已经帮你打开了" in joined


def test_action_planner_and_router_handle_natural_browser_and_douyin() -> None:
    planner = ActionPlanner()

    for phrase in (
        "帮我打开浏览器里的哔哩哔哩。",
        "请用浏览器打开B站",
        "在浏览器里打开知乎",
    ):
        plan = planner.parse_fast_plan(phrase)
        assert plan is not None, f"missed: {phrase}"
        assert plan.steps[0].action == ActionType.OPEN_URL

    p_bili = planner.parse_fast_plan("帮我打开浏览器里的哔哩哔哩。")
    assert p_bili is not None and p_bili.steps[0].target == "哔哩哔哩"

    p_search = planner.parse_fast_plan("请用浏览器打开B站搜索vivo手机")
    assert p_search is not None
    assert p_search.steps[0].action == ActionType.OPEN_URL
    assert p_search.steps[0].text == "vivo手机"

    p_dy_app = planner.parse_fast_plan("打开抖音")
    assert p_dy_app is not None and p_dy_app.steps[0].action == ActionType.OPEN_APP
    assert p_dy_app.steps[0].target == "抖音"

    p_dy_web = planner.parse_fast_plan("打开网页版抖音")
    assert p_dy_web is not None and p_dy_web.steps[0].action == ActionType.OPEN_URL

    d_bili = parse_direct_action("帮我打开浏览器里的哔哩哔哩。")
    assert d_bili is not None and d_bili.tool == "browser_open"
    assert d_bili.arguments["target"] == "哔哩哔哩"


def test_action_verifier_matches_english_process_aliases() -> None:
    verifier = ActionVerifier(max_retries=2)
    obs = ScreenObservation(
        active_window=WindowMeta(hwnd=1, title="Desktop", process="explorer.exe"),
        windows=[WindowMeta(hwnd=2, title="Video Player", process="douyin.exe")],
    )
    res_ok = StepExecutionResult(ok=True, action="open_app", summary="抖音已打开")
    ver = verifier.verify(GUIAction(action=ActionType.OPEN_APP, target="抖音"), res_ok, observation=obs)
    assert ver.passed is True

    obs_browser = ScreenObservation(
        active_window=WindowMeta(hwnd=3, title="Douyin", process="msedge.exe"),
        windows=[WindowMeta(hwnd=3, title="Douyin", process="msedge.exe")],
    )
    res_fb = StepExecutionResult(ok=True, action="open_app", method_used="browser_fallback", summary="已在浏览器打开抖音")
    ver_fb = verifier.verify(GUIAction(action=ActionType.OPEN_APP, target="抖音"), res_fb, observation=obs_browser)
    assert ver_fb.passed is True


async def test_video_open_platform_waits_for_window_and_falls_back() -> None:
    desktop = MagicMock()
    calls = {"n": 0}

    def _find(alias: str):
        calls["n"] += 1
        if alias == "douyin" and calls["n"] >= 3:
            return WindowMeta(hwnd=9, title="抖音", process="douyin.exe")
        return None

    desktop.find_window.side_effect = _find
    desktop.focus_window.return_value = (True, "ok")
    launcher = MagicMock()
    launcher.launch.return_value = (True, "launched")
    browser = MagicMock()
    sensor = MagicMock()
    video = VideoAdapter(desktop, launcher, browser, sensor)

    with patch("jarvis.gui_agent.executor.video_adapter.resolve_app_executable", return_value=Path("C:/douyin.exe")):
        res = await video.open_platform("抖音", timeout_s=3.0)
    assert res.ok is True
    assert res.method_used == "native_video_client"
    assert res.summary == "抖音已打开"

    # When native exe is missing -> clean browser fallback
    desktop2 = MagicMock()
    desktop2.find_window.return_value = None
    browser2 = MagicMock()

    async def _fake_open_url(target: str, **kw):
        return StepExecutionResult(ok=True, action="open_url", method_used="daily_ctrl_l", summary="已打开抖音", data={"url": "https://www.douyin.com"})

    browser2.open_url = _fake_open_url
    video2 = VideoAdapter(desktop2, MagicMock(), browser2, sensor)
    with patch("jarvis.gui_agent.executor.video_adapter.resolve_app_executable", return_value=None):
        res2 = await video2.open_platform("快手", timeout_s=1.0)
    assert res2.ok is True
    assert res2.method_used == "browser_fallback"


def test_orchestrator_interrupt_cancels_one_shot_tts_immediately(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.memory.db_path = str(tmp_path / "mem.db")
    cfg.tts.muted = False
    orch = JarvisOrchestrator(cfg, enable_audio_hardware=False)

    enqueued: list[str] = []

    class _FakePlayer:
        is_available = True
        is_playing = True
        current_rms = 0.0

        def enqueue(self, clip) -> None:
            enqueued.append(str(clip))

        def stop(self) -> None:
            self.is_playing = False

        def shutdown(self) -> None:
            self.is_playing = False

    class _SlowTTS:
        name = "fake_slow"

        async def synthesize(self, text: str, token=None):
            await asyncio.sleep(0.25)
            return f"clip:{text}"

    orch.player = _FakePlayer()  # type: ignore[assignment]
    orch.tts = _SlowTTS()  # type: ignore[assignment]
    orch.start()
    try:
        orch._loop.call_soon_threadsafe(
            lambda: asyncio.create_task(orch._speak_one_shot("第一句话应该被打断。第二句话也不该播出来。"))
        )
        time.sleep(0.05)
        old_epoch = orch._speech_epoch
        orch.interrupt("user_pause")
        assert orch._speech_epoch > old_epoch
        assert orch.player.is_playing is False
        time.sleep(0.4)
        assert enqueued == [], f"stale TTS leaked after interrupt: {enqueued}"
    finally:
        orch.stop()


def test_ui_v2_dashboard_and_interrupt_wiring_subprocess() -> None:
    probe = r"""
import json, sys
sys.path.insert(0, r"__SRC__")
from types import SimpleNamespace
from unittest.mock import MagicMock
from PySide6.QtWidgets import QApplication
from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.ui_v2.manager import JarvisV2UIManager

app = QApplication.instance() or QApplication([])
cfg = AppConfig()
bus = EventBus()

orch = MagicMock()
orch.player = SimpleNamespace(is_playing=True)
orch.state_machine = SimpleNamespace(state=SimpleNamespace(value="SPEAKING"))
orch.recorder = SimpleNamespace(is_listening=False)
orch.gui_agent = SimpleNamespace(is_running=False)

ui = JarvisV2UIManager(
    cfg,
    bus,
    orchestrator=orch,
    show_on_init=False,
    dashboard_url="about:blank",
    show_dashboard_on_init=False,
)

# Send command calls submit_user_input (NOT nonexistent submit_text!)
ui._on_send_command("打开浏览器里的哔哩哔哩")
orch.submit_user_input.assert_called_with("打开浏览器里的哔哩哔哩", speak_reply=True)

# Pause calls orchestrator.interrupt()
ui._on_pause_task()
orch.interrupt.assert_called_with("user_pause")

# Single-click orb while SPEAKING interrupts first, then starts listening
orch.interrupt.reset_mock()
ui._on_toggle_listen()
orch.interrupt.assert_called_with("orb_click")
orch.set_listening.assert_called_with(True)

# Dashboard toggle opens & hides cleanly; closeEvent hides rather than destroying
assert ui.dashboard is not None
assert not ui.dashboard.isVisible()
ui.bridge.toggleDashboard()
app.processEvents()
assert ui.dashboard.isVisible()
ui.dashboard.close()
app.processEvents()
assert not ui.dashboard.isVisible()
ui.bridge.toggleDashboard()
app.processEvents()
assert ui.dashboard.isVisible()

ui.close()
print(json.dumps({"ok": True}))
""".replace("__SRC__", str(SRC_DIR))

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
