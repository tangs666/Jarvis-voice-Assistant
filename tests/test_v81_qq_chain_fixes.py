"""Tests for QQ chain fixes & 4 follow-up fixes:
1. All 8 previously-broken + 2 unnamed-app + 7 must-not-break QQ current-chat phrasings.
2. QQ tray hidden-window detection (never Popen(QQ.exe) or ShowWindow).
3. QQ login-window detection in sky_context.inspect_chat_window & ChatAdapter (no pill fallback, 0 clicks).
4. Contact switch post-click verification & 1 retry in ChatAdapter._select_contact_opaque_uia.
5. 4 follow-up fixes: _clean_video_query, MouseTakeoverMonitor dt check,
   ActionExecutor.reset_task_state, AudioRecorder probe stop-word echo check.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from jarvis.audio.recorder import AudioRecorder
from jarvis.config import AudioConfig, load_config
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.executor import ActionExecutor, ChatAdapter
from jarvis.gui_agent.models import ActionType, GUIAction, ScreenObservation, StepExecutionResult, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner, is_gui_agent_intent
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController, MouseTakeoverMonitor
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.gui_agent.verifier import ActionVerifier
from jarvis.os_control.desktop import QQ_TRAY_HIDDEN_ERROR, WindowInfo
from jarvis.os_control.sky_context import OCRLine, _parse_chat_context_from_ocr, inspect_chat_window


# ---------- 1. Current chat window fast planner ----------


@pytest.mark.parametrize(
    "utterance",
    [
        # 8 previously broken phrasings
        "在QQ的当前聊天框里输入你真帅",
        "给QQ当前聊天框输入你真帅",
        "打开QQ并在当前聊天框内发送你真帅",
        "往QQ当前聊天框里输入你真帅",
        "往QQ当前聊天框里发送你真帅",
        "向QQ当前聊天框输入你真帅",
        "给当前QQ聊天框输入你真帅",
        "在目前打开的QQ的聊天框里输入你真帅",
        # 7 must-not-break phrasings
        "在目前的QQ聊天框里发送你真帅",
        "在QQ当前聊天框发送你真帅",
        "在当前的QQ聊天框里输入你真帅",
        "在QQ里输入你真帅",
        "帮我在QQ里输入你真帅",
        "QQ当前聊天框输入你真帅",
        "打开QQ并在当前聊天框里输入你真帅",
    ],
)
def test_qq_current_chat_all_15_phrasings_draft_only(utterance: str) -> None:
    planner = ActionPlanner()
    assert is_gui_agent_intent(utterance) is True
    plan = planner.parse_fast_plan(utterance)
    assert plan is not None
    assert len(plan.steps) == 1
    step = plan.steps[0]
    assert step.action == ActionType.CHAT_DRAFT
    assert step.app == "qq"
    assert step.contact == ""
    assert step.text == "你真帅"


@pytest.mark.parametrize(
    "utterance",
    [
        "在当前聊天框内发送你真帅",
        "在当前聊天框内输入你真帅",
    ],
)
def test_unnamed_app_current_chat_uses_foreground_window(utterance: str) -> None:
    planner = ActionPlanner()
    assert is_gui_agent_intent(utterance) is True

    # Direct parse without observation keeps app=""
    p_no_obs = planner.parse_fast_plan(utterance)
    assert p_no_obs is not None
    assert p_no_obs.steps[0].action == ActionType.CHAT_DRAFT
    assert p_no_obs.steps[0].app == ""
    assert p_no_obs.steps[0].contact == ""
    assert p_no_obs.steps[0].text == "你真帅"

    # Foreground QQ -> app="qq"
    obs_qq = ScreenObservation(active_window=WindowMeta(hwnd=1, title="QQ", process="QQ.exe"))
    p_qq = planner.parse_fast_plan(utterance, observation=obs_qq)
    assert p_qq is not None and p_qq.steps[0].app == "qq" and p_qq.steps[0].contact == ""

    # Foreground WeChat -> app="微信"
    obs_wx = ScreenObservation(active_window=WindowMeta(hwnd=2, title="微信", process="Weixin.exe"))
    p_wx = planner.parse_fast_plan(utterance, observation=obs_wx)
    assert p_wx is not None and p_wx.steps[0].app == "微信" and p_wx.steps[0].contact == ""

    # Foreground Notepad (not a chat app) -> returns None for LLM/clarification (intent still True)
    obs_np = ScreenObservation(active_window=WindowMeta(hwnd=3, title="记事本", process="notepad.exe"))
    assert planner.parse_fast_plan(utterance, observation=obs_np) is None


# ---------- 2. QQ tray hidden-window guard ----------


async def test_qq_tray_hidden_does_not_launch_or_show_window() -> None:
    desktop = MagicMock()
    desktop.find_window.return_value = None
    hidden_win = WindowInfo(hwnd=131732, title="QQ", process="QQ.exe", pid=106080, minimized=False, maximized=False, rect=(0, 0, 1297, 1602))
    desktop.find_hidden_qq_main_window.return_value = hidden_win
    launcher = MagicMock()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")

    adapter = ChatAdapter(desktop, launcher, sensor)
    with patch("ctypes.windll.user32.ShowWindow") as mock_show:
        res = await adapter.draft_message("qq", "", "你真帅")

    assert res.ok is False
    assert res.error == QQ_TRAY_HIDDEN_ERROR
    assert res.data.get("tray_hidden") is True
    assert res.data.get("no_retry") is True
    launcher.launch.assert_not_called()
    desktop.mouse_action.assert_not_called()
    mock_show.assert_not_called()

    ver = ActionVerifier(max_retries=2).verify(GUIAction(action=ActionType.CHAT_DRAFT, app="qq", text="你真帅"), res)
    assert ver.passed is False and ver.should_retry is False


# ---------- 3. Login window detection ----------


@pytest.mark.parametrize("keyword", ["登录", "自动登录", "注册账号", "其他登录方式", "扫码登录"])
def test_inspect_chat_window_detects_login_and_skips_pill_fallback(keyword: str) -> None:
    fake_img = Image.new("RGB", (960, 636), (255, 255, 255))
    ctx_pure = _parse_chat_context_from_ocr(
        "QQ",
        99,
        (100, 100, 1060, 736),
        [OCRLine(text=keyword, x=100, y=50, w=80, h=30)],
        (360, 516),
        [],
        scale=(1.0, 1.0),
    )
    assert ctx_pure.is_login_window is True
    assert ctx_pure.has_open_chat is False
    assert ctx_pure.send_button_xy is None
    assert ctx_pure.input_box_xy is None

    with (
        patch("jarvis.os_control.sky_context.capture_window_image", return_value=(fake_img, (100, 100, 1060, 736), (1.0, 1.0))),
        patch("jarvis.os_control.sky_context.ocr_pil_image", return_value=[OCRLine(text=keyword, x=100, y=50, w=80, h=30)]),
        patch("jarvis.os_control.sky_context._detect_send_button_pill") as mock_pill,
    ):
        ctx = inspect_chat_window(99, "QQ")

    assert ctx.is_login_window is True
    assert ctx.has_open_chat is False
    assert ctx.send_button_xy is None
    assert ctx.input_box_xy is None
    mock_pill.assert_not_called()


def test_normal_large_chat_with_bare_login_word_is_not_misclassified_as_login_window() -> None:
    large_rect = (1280, 0, 2577, 1602)  # 1297x1602 normal QQNT main window
    fake_img = Image.new("RGB", (1297, 1602), (245, 245, 245))
    with (
        patch("jarvis.os_control.sky_context.capture_window_image", return_value=(fake_img, large_rect, (1.0, 1.0))),
        patch("jarvis.os_control.sky_context.ocr_pil_image", return_value=[OCRLine(text="我刚登录完后台系统", x=80, y=40, w=180, h=26)]),
        patch("jarvis.os_control.sky_context._detect_send_button_pill", return_value=((2450, 1520), (2186, 1426))) as mock_pill,
    ):
        ctx = inspect_chat_window(131732, "QQ")

    assert ctx.is_login_window is False
    assert ctx.has_open_chat is True
    assert ctx.send_button_xy == (2450, 1520)
    assert ctx.input_box_xy == (2186, 1426)
    mock_pill.assert_called_once()


async def test_chat_adapter_aborts_on_login_window_without_clicking_or_pasting() -> None:
    desktop = MagicMock()
    win = WindowMeta(hwnd=888, title="QQ", process="QQ.exe", rect=(100, 100, 1060, 736))
    desktop.find_window.return_value = win
    desktop.focus_window.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.read_uia_controls.return_value = []

    adapter = ChatAdapter(desktop, MagicMock(), sensor)
    login_ctx = MagicMock(is_login_window=True, has_open_chat=False, send_button_xy=None, input_box_xy=None, chat_partner="")
    with (
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window", return_value=login_ctx),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard") as mock_set_clip,
    ):
        res = await adapter.draft_message("qq", "", "你真帅")

    assert res.ok is False
    assert "停在登录窗口" in res.error
    assert res.data.get("login_window") is True
    assert res.data.get("no_retry") is True
    desktop.mouse_action.assert_not_called()
    desktop.send_hotkey.assert_not_called()
    mock_set_clip.assert_not_called()


# ---------- 4. Contact switch verification ----------


async def test_opaque_uia_contact_switch_verifies_header_and_retries_once() -> None:
    desktop = MagicMock()
    win = WindowMeta(hwnd=999, title="QQ", process="QQ.exe", rect=(100, 0, 1380, 900))
    desktop.find_window.return_value = win
    desktop.focus_window.return_value = (True, "ok")
    desktop.mouse_action.return_value = (True, "ok")
    desktop.send_hotkey.return_value = (True, "ok")
    sensor = MagicMock()
    adapter = ChatAdapter(desktop, MagicMock(), sensor)
    spec = MagicMock(label="QQ", canonical="qq", aliases=("qq",))

    # Stage 1 fails to switch -> retries once -> still '我的Pad' -> explicit error!
    with (
        patch.object(adapter, "_find_detached_chat_window", return_value=None),
        patch("jarvis.gui_agent.executor.chat_adapter.find_sidebar_contact_ocr", return_value=[("我的手机", (260, 320))]),
        patch(
            "jarvis.gui_agent.executor.chat_adapter.inspect_chat_window",
            side_effect=[
                MagicMock(chat_partner="我的Pad", is_login_window=False),
                MagicMock(chat_partner="我的Pad", is_login_window=False),
                MagicMock(chat_partner="我的Pad", is_login_window=False),
            ],
        ),
    ):
        ok, hit, _ambig, err = await adapter._select_contact_opaque_uia(win, spec, "我的手机")
    assert ok is False and hit is None
    assert err == "点了联系人「我的手机」但会话没切换过去"
    assert desktop.mouse_action.call_count == 2

    # Stage 1 succeeds on retry!
    desktop.mouse_action.reset_mock()
    with (
        patch("jarvis.gui_agent.executor.chat_adapter.find_sidebar_contact_ocr", return_value=[("我的手机", (260, 320))]),
        patch(
            "jarvis.gui_agent.executor.chat_adapter.inspect_chat_window",
            side_effect=[
                MagicMock(chat_partner="我的Pad", is_login_window=False),
                MagicMock(chat_partner="我的Pad", is_login_window=False),
                MagicMock(chat_partner="我的手机", input_box_xy=(900, 760), is_login_window=False),
            ],
        ),
    ):
        ok_r, hit_r, _ambig_r, err_r = await adapter._select_contact_opaque_uia(win, spec, "我的手机")
    assert ok_r is True and hit_r == "我的手机" and err_r == ""
    assert desktop.mouse_action.call_count == 2

    # Stage 2 dropdown click fails to switch -> explicit error!
    desktop.mouse_action.reset_mock()
    with (
        patch.object(adapter, "_find_detached_chat_window", return_value=None),
        patch("jarvis.gui_agent.executor.chat_adapter.find_chat_search_box_ocr", return_value=(220, 95)),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch(
            "jarvis.gui_agent.executor.chat_adapter.find_sidebar_contact_ocr",
            side_effect=[
                [("无关群", (260, 320))],
                [("我的手机", (280, 200))],
            ],
        ),
        patch(
            "jarvis.gui_agent.executor.chat_adapter.inspect_chat_window",
            side_effect=[
                MagicMock(chat_partner="我的Pad", is_login_window=False),
                MagicMock(chat_partner="我的Pad", is_login_window=False),
                MagicMock(chat_partner="我的Pad", is_login_window=False),
            ],
        ),
    ):
        ok2, hit2, _ambig2, err2 = await adapter._select_contact_opaque_uia(win, spec, "我的手机")
    assert ok2 is False and hit2 is None
    assert err2 == "点了联系人「我的手机」但会话没切换过去"


# ---------- 5. 4 follow-up fixes ----------


def test_clean_video_query_preserves_meaningful_phrases() -> None:
    planner = ActionPlanner()
    p1 = planner.parse_fast_plan("抖音搜索随便的内容")
    assert p1 is not None and p1.steps[0].text == "随便的内容"

    p2 = planner.parse_fast_plan("打开抖音搜一下vivo手机")
    assert p2 is not None and p2.steps[0].text == "vivo手机"

    p3 = planner.parse_fast_plan("打开抖音搜一下随便一个vivo手机的视频")
    assert p3 is not None and p3.steps[0].text == "vivo手机"


def test_mouse_takeover_fast_flick_requires_short_dt() -> None:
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

    # 45px move after a long 0.6s gap (> max_fast_dt=0.15s) MUST NOT trigger
    mon._last_poll_ts = time.monotonic() - 0.6
    pos[0] = 145
    assert mon.check_once() is False
    assert events == []

    # 45px move within 0.04s MUST trigger fast flick
    mon._last_poll_ts = time.monotonic() - 0.04
    pos[0] = 190
    assert mon.check_once() is True
    assert events == ["已暂停，你接管了"]


async def test_action_executor_resets_task_state_on_new_task() -> None:
    cfg = load_config()
    cfg.gui_agent.mouse_takeover_enabled = False
    desktop = MagicMock()
    sensor = MagicMock()
    sensor.observe.return_value = ScreenObservation(active_window=WindowMeta(hwnd=1, title="Edge", process="msedge.exe"))
    executor = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=MagicMock(),
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["qq", "edge"]),
        emergency_stop=EmergencyStopController(),
    )
    executor._last_success_method_used = "native_video_search"
    tm = GUITaskManager(cfg, events=EventBus(), state_machine=StateMachine(), desktop=desktop, sensor=sensor, executor=executor)
    with patch.object(executor, "execute", return_value=StepExecutionResult(ok=True, action="screenshot", summary="ok")):
        await tm.run_goal("截个图")
    assert executor._last_success_method_used == ""


class _FixedProbeASR:
    def __init__(self, partial: str) -> None:
        self.partial = partial
        self.last_partial_stable = False

    @property
    def name(self) -> str:
        return "fixed_probe"

    @property
    def supports_streaming_partial(self) -> bool:
        return True

    def feed_partial(self, audio: np.ndarray, sample_rate: int = 16000, channel: str = "utt") -> str:
        return self.partial

    def reset_stream(self, channel: str = "utt") -> None:
        return None

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self.partial


def test_probe_strong_stop_checks_echo_during_playback() -> None:
    sr = 16000
    block = 480
    t = np.arange(block, dtype=np.float32) / sr
    quiet_echo = 0.005 * np.sin(2 * np.pi * 300.0 * t)
    cfg = AudioConfig(
        sample_rate=sr,
        block_ms=30,
        barge_in_threshold=0.025,
        barge_in_frames=3,
        echo_suppression_enabled=True,
        use_silero_vad=False,
    )

    # Quiet echo containing "暂停" from TTS playback itself -> MUST NOT self-interrupt!
    reasons_echo: list[str] = []
    rec_echo = AudioRecorder(
        cfg,
        _FixedProbeASR("暂停"),
        on_barge_in=reasons_echo.append,
        is_speaking_fn=lambda: True,
        playback_text_fn=lambda: "已暂停，请说后续指示",
    )
    rec_echo._process_frame_once(quiet_echo)
    assert reasons_echo == []

    # Unrelated strong stop "停" when TTS is saying weather -> interrupts immediately!
    reasons_real: list[str] = []
    rec_real = AudioRecorder(
        cfg,
        _FixedProbeASR("停"),
        on_barge_in=reasons_real.append,
        is_speaking_fn=lambda: True,
        playback_text_fn=lambda: "今天天气晴朗温度适宜",
    )
    rec_real._process_frame_once(quiet_echo)
    assert reasons_real == ["voice_keyword:停"]
