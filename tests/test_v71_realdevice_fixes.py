"""Tests for real-device acceptance fixes on duplex/merged:
1. Native Douyin/Kuaishou single-path search + flexible phrasing + _sanitize_plan + execution double-safety.
2. Window name normalization ('QQ(QQ.exe)' -> 'qq') + 6 current-chat drafting phrasings.
3. False-pause governance: tightened interrupt keywords, echo/2-probe barge-in guard,
   MouseTakeoverMonitor velocity check, Spacebar PTT tightening, and human-readable pause wording.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from jarvis.audio.recorder import AudioRecorder, _echo_overlap_score, is_interrupt_only_command, is_tts_echo
from jarvis.config import AudioConfig, LEGACY_NOISY_INTERRUPT_KEYWORDS, load_config
from jarvis.core.events import EventBus, EventType
from jarvis.core.orchestrator import JarvisOrchestrator, format_interrupt_pause_reason
from jarvis.core.state import JarvisState, StateMachine
from jarvis.gui_agent.executor import ActionExecutor, BrowserAdapter
from jarvis.gui_agent.models import ActionType, GUIAction, ScreenObservation, StepExecutionResult, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner, is_gui_agent_intent
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController, MouseTakeoverMonitor
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.os_control.desktop import DesktopController, WindowInfo, normalize_window_query


class _SeqPartialASR:
    def __init__(self, partials: list[str], final: str = "") -> None:
        self._partials = list(partials)
        self._idx = 0
        self._final = final
        self.last_partial_stable = False

    @property
    def name(self) -> str:
        return "mock_partial"

    @property
    def supports_streaming_partial(self) -> bool:
        return True

    def feed_partial(self, audio: np.ndarray, sample_rate: int = 16000, channel: str = "utt") -> str:
        if not self._partials:
            return ""
        val = self._partials[min(self._idx, len(self._partials) - 1)]
        self._idx += 1
        return val

    def reset_stream(self, channel: str = "utt") -> None:
        self._idx = 0

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self._final


# ---------- 1. Douyin / Kuaishou native single-path ----------


@pytest.mark.parametrize(
    ("utterance", "expected_plat", "expected_query"),
    [
        ("开抖音并搜索vivo手机", "抖音", "vivo手机"),
        ("打开抖音搜一下vivo手机", "抖音", "vivo手机"),
        ("去抖音找vivo手机", "抖音", "vivo手机"),
        ("在抖音里搜索结果vivo手机", "抖音", "vivo手机"),
        ("抖音搜索vivo手机", "抖音", "vivo手机"),
        ("帮我开抖音搜索一下vivo手机", "抖音", "vivo手机"),
        ("快手搜一下vivo手机", "快手", "vivo手机"),
    ],
)
def test_native_video_search_seven_phrasings(utterance: str, expected_plat: str, expected_query: str) -> None:
    planner = ActionPlanner()
    assert is_gui_agent_intent(utterance) is True
    plan = planner.parse_fast_plan(utterance)
    assert plan is not None
    assert len(plan.steps) == 1
    step = plan.steps[0]
    assert step.action == ActionType.OPEN_URL
    assert step.target == expected_plat
    assert step.text == expected_query
    assert step.meta.get("prefer_native") is True


def test_bare_video_open_web_hint_and_other_sites_preserved() -> None:
    planner = ActionPlanner()
    for phrase in ("开抖音", "打开抖音"):
        p = planner.parse_fast_plan(phrase)
        assert p is not None
        assert len(p.steps) == 1
        assert p.steps[0].action == ActionType.OPEN_APP
        assert p.steps[0].target == "抖音"

    p_web = planner.parse_fast_plan("用浏览器打开抖音搜索vivo手机")
    assert p_web is not None
    assert p_web.steps[0].action == ActionType.OPEN_URL
    assert p_web.steps[0].meta.get("prefer_native") is False
    assert any(s.action == ActionType.BROWSER_READ_TOP for s in p_web.steps)

    p_bili = planner.parse_fast_plan("打开浏览器，哔哩哔哩搜索vivo手机")
    assert p_bili is not None
    assert [s.action for s in p_bili.steps] == [ActionType.OPEN_URL, ActionType.BROWSER_READ_TOP]
    assert p_bili.steps[0].target == "哔哩哔哩"
    assert p_bili.steps[0].text == "vivo手机"

    p_zhihu = planner.parse_fast_plan("知乎搜索人工智能")
    assert p_zhihu is not None
    assert [s.action for s in p_zhihu.steps] == [ActionType.OPEN_URL, ActionType.BROWSER_READ_TOP]

    p_baidu = planner.parse_fast_plan("百度搜索Python")
    assert p_baidu is not None
    assert [s.action for s in p_baidu.steps] == [ActionType.OPEN_URL, ActionType.BROWSER_READ_TOP]


async def test_executor_skips_browser_read_top_after_native_video_and_no_cold_launch() -> None:
    desktop = MagicMock()
    desktop.list_windows.return_value = []
    desktop.find_window.return_value = None
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=77, title="抖音", process="douyin.exe")
    sensor.check_sensitive_input_context.return_value = (False, "")

    browser = BrowserAdapter(desktop, MagicMock(), sensor, default_mode="daily")
    with patch.object(browser, "_launch_daily_browser_process") as mock_launch:
        r_no_cold = await browser.read_top_results(query="vivo手机", count=3, allow_cold_launch=False)
    assert r_no_cold.ok is False
    mock_launch.assert_not_called()

    mock_browser = MagicMock()
    mock_browser.read_top_results = AsyncMock()
    executor = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=mock_browser,
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["抖音", "douyin.exe", "edge", "qq"]),
        emergency_stop=EmergencyStopController(),
    )
    executor._last_success_method_used = "native_video_search"
    res = await executor.execute(GUIAction(action=ActionType.BROWSER_READ_TOP, text="vivo手机", amount=3))
    assert res.ok is True
    assert res.method_used == "skipped_native_flow"
    mock_browser.read_top_results.assert_not_called()


# ---------- 2. _sanitize_plan ----------


def test_sanitize_plan_cleans_native_douyin_and_focus_window() -> None:
    planner = ActionPlanner()
    llm_steps = [
        GUIAction(action=ActionType.OPEN_URL, target="抖音", text="vivo手机", meta={}),
        GUIAction(action=ActionType.BROWSER_READ_TOP, text="vivo手机", amount=3),
    ]
    cleaned = planner._sanitize_plan("开抖音并搜索vivo手机", llm_steps)
    assert len(cleaned) == 1
    assert cleaned[0].action == ActionType.OPEN_URL
    assert cleaned[0].meta.get("prefer_native") is True

    obs = ScreenObservation(active_window=WindowMeta(hwnd=10, title="QQ", process="QQ.exe"))
    qq_steps = [
        GUIAction(action=ActionType.FOCUS_WINDOW, match="QQ(QQ.exe)"),
        GUIAction(action=ActionType.CHAT_DRAFT, app="qq", contact="", text="你真帅"),
    ]
    cleaned_qq = planner._sanitize_plan("在目前的QQ聊天框里发送你真帅", qq_steps, observation=obs)
    assert len(cleaned_qq) == 1
    assert cleaned_qq[0].action == ActionType.CHAT_DRAFT

    qq_other_fg = ScreenObservation(active_window=WindowMeta(hwnd=11, title="Notepad", process="notepad.exe"))
    cleaned_qq_norm = planner._sanitize_plan("在QQ聊天框里输入你真帅", qq_steps, observation=qq_other_fg)
    assert len(cleaned_qq_norm) == 2
    assert cleaned_qq_norm[0].match == "qq"

    send_cleaned = planner._sanitize_plan("发消息", [GUIAction(action=ActionType.CHAT_SEND)])
    assert send_cleaned[0].action == ActionType.ASK_USER


# ---------- 3. Window name normalization ----------


def test_normalize_window_query_and_find_windows() -> None:
    assert normalize_window_query("QQ(QQ.exe)") == "qq"
    assert normalize_window_query("微信(WeChat.exe)") == "微信"
    assert normalize_window_query("微信（WeChat）") == "微信"
    assert normalize_window_query("msedge.exe") == "msedge"

    dc = DesktopController()
    fake_win = WindowInfo(hwnd=501, title="QQ", process="QQ.exe", pid=1234, minimized=False, maximized=False, rect=(0, 0, 1000, 700))
    with patch.object(dc, "list_windows", return_value=[fake_win]):
        hits1 = dc.find_windows("QQ(QQ.exe)")
        hits2 = dc.find_windows("qq")
    assert [w.hwnd for w in hits1] == [501]
    assert [w.hwnd for w in hits2] == [501]


# ---------- 4. 6 current-chat drafting phrasings ----------


@pytest.mark.parametrize(
    ("utterance", "expected_app"),
    [
        ("在目前的QQ聊天框里发送你真帅", "qq"),
        ("在现在的QQ聊天框里发送你真帅", "qq"),
        ("在目前这个QQ聊天窗口里输入你真帅", "qq"),
        ("在QQ当前聊天框发送你真帅", "qq"),
        ("QQ当前聊天框发送你真帅", "qq"),
        ("在当前聊天框发送你真帅", ""),
    ],
)
def test_current_chat_six_phrasings_draft_only(utterance: str, expected_app: str) -> None:
    planner = ActionPlanner()
    assert is_gui_agent_intent(utterance) is True
    plan = planner.parse_fast_plan(utterance)
    assert plan is not None
    assert len(plan.steps) == 1
    step = plan.steps[0]
    assert step.action == ActionType.CHAT_DRAFT
    assert step.app == expected_app
    assert step.contact == ""
    assert step.text == "你真帅"
    assert all(s.action not in (ActionType.CHAT_SEND, ActionType.FOCUS_WINDOW) for s in plan.steps)


# ---------- 5. MouseTakeoverMonitor velocity check ----------


def test_mouse_takeover_ignores_slow_drift_and_catches_fast_move() -> None:
    pos = [100, 100]
    events: list[str] = []
    mon = MouseTakeoverMonitor(
        threshold_px=24,
        poll_interval_s=0.05,
        on_takeover=events.append,
        cursor_pos_fn=lambda: (pos[0], pos[1]),
    )
    mon._suppress_until = time.monotonic() - 1.0
    assert mon.check_once() is False

    # Slow drift totaling 100px (5px per poll x 20) MUST NOT trigger
    for _ in range(20):
        pos[0] += 5
        assert mon.check_once() is False
    assert events == []

    # Programmatic jump inside suppression window MUST NOT trigger
    mon.mark_programmatic_move(0.5)
    pos[0] += 200
    assert mon.check_once() is False
    assert events == []

    # Two consecutive fast polls >= 24px trigger takeover
    mon._suppress_until = time.monotonic() - 1.0
    pos[0] += 26
    assert mon.check_once() is False
    pos[0] += 26
    assert mon.check_once() is True
    assert events == ["已暂停，你接管了"]

    # Single extreme flick >= 1.5 * threshold (36px) also triggers
    events2: list[str] = []
    pos2 = [10, 10]
    mon2 = MouseTakeoverMonitor(
        threshold_px=24,
        poll_interval_s=0.05,
        on_takeover=events2.append,
        cursor_pos_fn=lambda: (pos2[0], pos2[1]),
    )
    mon2._suppress_until = time.monotonic() - 1.0
    assert mon2.check_once() is False
    pos2[0] += 40
    assert mon2.check_once() is True
    assert events2 == ["已暂停，你接管了"]


# ---------- 6. Interrupt keyword tightening & config filter ----------


def test_interrupt_keywords_tightened_and_filtered(tmp_path: Path) -> None:
    cfg = AudioConfig()
    assert cfg.barge_in_min_chars == 4
    for noisy in LEGACY_NOISY_INTERRUPT_KEYWORDS:
        assert noisy not in cfg.interrupt_keywords
        assert is_interrupt_only_command(noisy, cfg.interrupt_keywords) is False

    for bad in ("停车场在哪里", "别说话太快", "算了吧", "停一停", "听一听"):
        assert is_interrupt_only_command(bad, cfg.interrupt_keywords) is False

    for strong in ("停", "停一下", "停止", "暂停", "别说了", "stop"):
        assert is_interrupt_only_command(strong, cfg.interrupt_keywords) is True

    # Legacy YAML with noisy words gets filtered on load_config
    default_yaml = tmp_path / "default.yaml"
    user_yaml = tmp_path / "user.yaml"
    default_yaml.write_text("audio:\n  interrupt_keywords:\n    - 停\n    - 听一听\n    - 算了\n    - 停止\n", encoding="utf-8")
    user_yaml.write_text("audio:\n  interrupt_keywords:\n    - 安静\n    - 打住\n    - 够了\n    - 停一下\n", encoding="utf-8")
    loaded = load_config(default_path=default_yaml, user_path=user_yaml, env_path=tmp_path / ".env", environ={})
    assert loaded.audio.interrupt_keywords == ["停一下"]


# ---------- 7. Echo suppression & 2-probe stability ----------


def test_echo_short_partial_silent_and_human_four_char_stable_confirms() -> None:
    sr = 16000
    block = 480
    t = np.arange(block, dtype=np.float32) / sr
    loud = 0.08 * np.sin(2 * np.pi * 300.0 * t)
    playback = "你好呀，我正在为你播报今天的新闻内容。"

    assert _echo_overlap_score("今日新闻", playback) >= 0.5
    assert is_tts_echo("你好", playback) is True

    cfg = AudioConfig(
        sample_rate=sr,
        block_ms=30,
        barge_in_threshold=0.025,
        barge_in_frames=3,
        echo_suppression_enabled=True,
        barge_in_min_chars=4,
        use_silero_vad=False,
    )

    # Case A: 2-char echo partial during loud TTS frame -> NO status prompt, NO barge_in
    statuses_a: list[str] = []
    reasons_a: list[str] = []
    logs_a: list[str] = []
    rec_a = AudioRecorder(
        cfg,
        _SeqPartialASR(["你好", "你好", "你好", "你好"]),
        on_barge_in=reasons_a.append,
        on_status=statuses_a.append,
        on_log=lambda m, lvl: logs_a.append(m),
        is_speaking_fn=lambda: True,
        playback_text_fn=lambda: playback,
    )
    for _ in range(4):
        rec_a._process_frame_once(loud)
    assert reasons_a == []
    assert all("正在确认你的插话" not in s for s in statuses_a)
    assert logs_a

    # Case B: >=4 char unrelated human speech stable across 2 probe updates -> confirms ONCE with voice_barge_in
    reasons_b: list[str] = []
    speaking_b = {"active": True}
    rec_b = AudioRecorder(
        cfg,
        _SeqPartialASR(["打开浏览器", "打开浏览器"]),
        on_barge_in=lambda r: (reasons_b.append(r), speaking_b.__setitem__("active", False)),
        is_speaking_fn=lambda: speaking_b["active"],
        playback_text_fn=lambda: playback,
    )
    rec_b._process_frame_once(loud)
    assert reasons_b == []  # 1st probe update is not yet 2 consecutive
    rec_b._process_frame_once(loud)
    assert reasons_b == ["voice_barge_in"]

    # Case C: Single strong stop word "停" during playback still stops immediately
    reasons_c: list[str] = []
    rec_c = AudioRecorder(
        cfg,
        _SeqPartialASR(["停"]),
        on_barge_in=reasons_c.append,
        is_speaking_fn=lambda: True,
        playback_text_fn=lambda: playback,
    )
    rec_c._process_frame_once(loud)
    assert reasons_c == ["voice_keyword:停"]


async def test_task_manager_ignores_single_char_stop_in_non_playback() -> None:
    cfg = load_config()
    tm = GUITaskManager(cfg, events=EventBus(), state_machine=StateMachine(), desktop=MagicMock())
    tm._running_flag = True
    with patch.object(tm, "pause") as mock_pause:
        await tm.handle_user_input("停")
        mock_pause.assert_not_called()
        await tm.handle_user_input("停一下")
        mock_pause.assert_called_once_with("已暂停")


# ---------- 8. Spacebar PTT tightening ----------


def test_spacebar_ptt_requires_active_window_and_500ms_hold() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QKeyEvent
    from PyQt6.QtWidgets import QApplication
    from jarvis.ui.main_window import JarvisHUDWindow

    app = QApplication.instance() or QApplication([])
    assert app is not None

    cfg = load_config()
    cfg.ui.boot_animation = False
    orch = MagicMock()
    orch.config = cfg
    orch.events = EventBus()
    orch.state_machine = StateMachine()
    orch.start_ptt.return_value = {"ok": True}
    orch.stop_ptt.return_value = {"ok": True}
    orch.keenable.stats = {"mode": "Public Keyless", "authenticated": False, "balance_usd": None, "credits_remaining": None}
    orch.llm.provider_name = "mock"
    orch.llm.model_name = "mock"
    orch.asr.name = "mock"
    orch.tts_muted = False
    orch.voiceprint_status.return_value = {"enrolled": False, "enrolling": False, "enabled": False, "available": False}

    win = JarvisHUDWindow(orch)
    assert win._space_hold_timer.interval() == 500

    press = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    release = QKeyEvent(QKeyEvent.Type.KeyRelease, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)

    # Inactive window -> ignored
    with patch.object(win, "isActiveWindow", return_value=False):
        win.keyPressEvent(press)
        assert win._space_down is False
        assert win._space_hold_timer.isActive() is False
        orch.start_ptt.assert_not_called()

    # Active window + short press (<500ms) -> does NOT call _interrupt or start_ptt
    with (
        patch.object(win, "isActiveWindow", return_value=True),
        patch.object(win, "_interrupt") as mock_int,
    ):
        win.keyPressEvent(press)
        assert win._space_hold_timer.isActive() is True
        win.keyReleaseEvent(release)
        assert win._ptt_active is False
        mock_int.assert_not_called()
        orch.start_ptt.assert_not_called()

    # Active window + hold >=500ms (timer fires) -> calls start_ptt
    with patch.object(win, "isActiveWindow", return_value=True):
        win.keyPressEvent(press)
        win._begin_space_ptt()
        assert win._ptt_active is True
        orch.start_ptt.assert_called_once()
        win.keyReleaseEvent(release)
        orch.stop_ptt.assert_called_once_with(submit=True)

    win.close()


# ---------- 9. Pause wording mapping ----------


def test_orchestrator_interrupt_maps_human_pause_wording() -> None:
    assert format_interrupt_pause_reason("hotkey_stop") == "已暂停（急停热键）"
    assert format_interrupt_pause_reason("user_pause") == "已暂停（界面操作）"
    assert format_interrupt_pause_reason("orb_click") == "已暂停（界面操作）"
    assert format_interrupt_pause_reason("mouse_takeover") == "已暂停，你接管了"
    assert format_interrupt_pause_reason("voice_stop:停") == "已暂停（语音指令）"
    assert format_interrupt_pause_reason("voice_barge_in") == "已暂停（检测到你的插话）"
    assert format_interrupt_pause_reason("voice_keyword:停") == "已暂停（检测到你的插话）"
    assert format_interrupt_pause_reason("voice_confirmed:改成搜索") == "已暂停（检测到你的插话）"
    assert format_interrupt_pause_reason("ptt_hold") == "已暂停（你按了空格接管）"
    assert format_interrupt_pause_reason("user") == "已暂停"

    cfg = load_config()
    cfg.tts.engine = "disabled"
    cfg.asr.engine = "disabled"
    bus = EventBus()
    logs: list[str] = []
    bus.subscribe(EventType.SYSTEM_LOG, lambda ev: logs.append(str(ev.payload.get("message", ""))))

    orch = JarvisOrchestrator(cfg, event_bus=bus, enable_audio_hardware=False)
    try:
        orch.gui_agent._running_flag = True
        with patch.object(orch.gui_agent, "pause") as mock_pause:
            for raw_reason, expected_msg in (
                ("voice_barge_in", "已暂停（检测到你的插话）"),
                ("ptt_hold", "已暂停（你按了空格接管）"),
                ("hotkey_stop", "已暂停（急停热键）"),
                ("user_pause", "已暂停（界面操作）"),
                ("orb_click", "已暂停（界面操作）"),
                ("voice_stop:停", "已暂停（语音指令）"),
            ):
                orch.interrupt(raw_reason)
                assert mock_pause.call_args.kwargs["reason"] == expected_msg
                assert any(raw_reason in line for line in logs)
    finally:
        orch.stop()
