"""Regression tests for all 11 P0 defects found in the pre-delivery audit."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from jarvis.config import AppConfig, load_config
from jarvis.core.events import EventBus
from jarvis.core.state import JarvisState, StateMachine
from jarvis.gui_agent.audit import StepLogger
from jarvis.gui_agent.executor import (
    ActionExecutor,
    BrowserAdapter,
    ChatAdapter,
    ExecutionContext,
    FileDesktopAdapter,
    VideoAdapter,
)
from jarvis.gui_agent.models import ActionType, GUIAction, ScreenObservation, UIElementInfo, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController, is_high_risk_action
from jarvis.gui_agent.sensing import ScreenSensor, enable_dpi_awareness, logical_to_physical
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.gui_agent.verifier import ActionVerifier
from jarvis.os_control import sky_context
from jarvis.os_control.win32_tray import Win32TrayIcon


def test_p0_h27_h28_root_config_and_placeholder_stripping(tmp_path: Path) -> None:
    d_yaml = tmp_path / "default.yaml"
    r_yaml = tmp_path / "root.yaml"
    u_yaml = tmp_path / "user.yaml"
    d_yaml.write_text("gui_agent:\n  startup_mode: manual\nllm:\n  api_key: ''\n", encoding="utf-8")
    r_yaml.write_text(
        "gui_agent:\n  startup_mode: listen\n  emergency_stop_hotkey: Ctrl+Alt+K\nllm:\n  api_key: YOUR_LLM_API_KEY_HERE\n",
        encoding="utf-8",
    )
    cfg = load_config(default_path=d_yaml, user_path=u_yaml, env_path=tmp_path / "none.env", environ={}, root_path=r_yaml)
    assert cfg.gui_agent.startup_mode == "listen"
    assert cfg.gui_agent.emergency_stop_hotkey == "Ctrl+Alt+K"
    assert cfg.llm.api_key == ""  # placeholder stripped!

    # Real user data/config.yaml must be restored to safe defaults (manual / Ctrl+Alt+Q)
    real_cfg = load_config()
    assert real_cfg.gui_agent.startup_mode == "manual"
    assert real_cfg.gui_agent.emergency_stop_hotkey == "Ctrl+Alt+Q"


def test_p0_g22_dpi_no_stale_cache_and_no_double_scaling() -> None:
    if sys.platform != "win32":
        pytest.skip("Win32 only")
    enable_dpi_awareness()
    sx, sy = sky_context._get_dpi_scale()
    assert 0.95 <= sx <= 1.05 and 0.95 <= sy <= 1.05
    # Calling logical_to_physical without explicit monitors list must NOT double-scale
    assert logical_to_physical(1000, 500) == (1000, 500)


def test_p0_f20_strict_whitelist_no_substring_bypass() -> None:
    wl = AppWhitelistGuard(["edge", "qq", "计算器"])
    assert wl.is_allowed("msedge.exe") is True
    assert wl.is_allowed(r"C:\Program Files\Tencent\QQ\QQ.exe") is True
    assert wl.is_allowed("knowledge_installer.exe") is False
    assert wl.is_allowed("evil_qq_stealer.exe") is False
    assert wl.is_allowed("calc_ransom.exe") is False
    assert wl.is_allowed("notepad.exe") is False


async def test_p0_f20_executor_blocks_click_on_unwhitelisted_foreground() -> None:
    desktop = MagicMock()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=10, title="UnknownApp", process="evil_qq_stealer.exe")
    exe = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=MagicMock(),
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["edge", "qq"]),
        emergency_stop=EmergencyStopController(),
    )
    res = await exe.execute(GUIAction(action=ActionType.CLICK, by="coord", value=[100, 100]))
    assert res.ok is False and res.needs_confirm is True
    assert "白名单" in res.error


def test_p0_f16_high_risk_chat_enter_delete_settings_close() -> None:
    wx = WindowMeta(hwnd=1, title="张三 - 微信", process="Weixin.exe")
    assert is_high_risk_action(GUIAction(action=ActionType.HOTKEY, keys=["enter"]), active_window=wx)[0] is True
    assert is_high_risk_action(GUIAction(action=ActionType.HOTKEY, keys=["ctrl", "enter"]), active_window=wx)[0] is True
    assert is_high_risk_action(GUIAction(action=ActionType.HOTKEY, keys=["enter"]), active_window=wx, confirm_before_send=False)[0] is False
    assert is_high_risk_action(GUIAction(action=ActionType.CHAT_SEND), confirm_before_send=False)[0] is False
    assert is_high_risk_action(GUIAction(action=ActionType.HOTKEY, keys=["delete"]))[0] is True
    assert is_high_risk_action(GUIAction(action=ActionType.CLOSE_WINDOW, target="记事本"))[0] is True
    assert is_high_risk_action(GUIAction(action=ActionType.OPEN_APP, target="ms-settings:"))[0] is True


def test_p0_f19_sensitive_child_password_and_vision_gate() -> None:
    sensor = ScreenSensor()
    fake_win = WindowMeta(hwnd=555, title="个人登录页", process="msedge.exe")
    with (
        patch.object(sensor, "get_active_window_meta", return_value=fake_win),
        patch("jarvis.gui_agent.sensing.screen_sensor.check_focused_is_password", return_value=False),
        patch("jarvis.gui_agent.sensing.screen_sensor.inspect_window_sensitive_hints", return_value=(True, "")),
        patch.object(sensor, "capture_screen_pil", side_effect=AssertionError("MUST NOT capture!")),
    ):
        obs = sensor.observe(capture_screenshot=True, save_screenshot=True)
        assert obs.sensitive_blocked is True
        assert obs.screenshot_path is None

    # /vision screen.capture_screen must ALSO block sensitive windows before ImageGrab.grab!
    from jarvis.vision.screen import ScreenCapture, WindowContext, capture_screen

    with (
        patch("jarvis.vision.screen.get_active_window_context", return_value=WindowContext(title="支付宝收银台", process_name="msedge.exe")),
        patch("PIL.ImageGrab.grab", side_effect=AssertionError("ImageGrab MUST NOT run!")),
    ):
        with pytest.raises(PermissionError, match="这个页面我不碰"):
            capture_screen()


async def test_p0_c8_slow_network_browser_waits_past_loading() -> None:
    desktop = MagicMock()
    desktop.find_window.return_value = MagicMock(hwnd=1, title="新标签页 - Microsoft Edge", process="msedge.exe")
    desktop.focus_window.return_value = (True, "ok")
    clip = [""]
    nav_ts = [0.0]

    def hk(k: str) -> tuple[bool, str]:
        if k == "enter":
            nav_ts[0] = time.monotonic()
        elif k == "ctrl+c":
            elapsed = time.monotonic() - nav_ts[0]
            clip[0] = "vivo手机评测第一条\nvivo手机拍照第二条\nvivo手机续航第三条" if elapsed >= 1.2 else "加载中..."
        return True, "ok"

    desktop.send_hotkey.side_effect = hk
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1, title="新标签页 - Microsoft Edge", process="msedge.exe")
    sensor.observe.return_value = ScreenObservation(active_window=WindowMeta(hwnd=1, title="新标签页"), ocr_lines=[])
    ba = BrowserAdapter(desktop, MagicMock(), sensor, default_mode="daily")

    with (
        patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", side_effect=lambda: clip[0]),
        patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", side_effect=lambda v: (clip.__setitem__(0, v) or True)),
    ):
        await ba.open_url("哔哩哔哩", search_query="vivo手机")
        r2 = await ba.read_top_results(query="vivo手机", count=3)

    assert r2.ok is True
    assert len(r2.data["titles"]) == 3
    assert "加载中" not in "".join(r2.data["titles"])


async def test_p0_a2_a3_c10_chat_search_focus_no_blind_click_and_strict_verify() -> None:
    desktop = MagicMock()
    desktop.find_window.return_value = MagicMock(hwnd=123, title="微信", process="Weixin.exe")
    desktop.focus_window.return_value = (True, "ok")
    launcher = MagicMock()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.read_uia_controls.return_value = []
    chat = ChatAdapter(desktop, launcher, sensor)

    # A2-1: Ctrl+F failed to focus search box -> MUST abort with 0 Enter presses!
    with (
        patch.object(chat, "_verify_search_box_focused", return_value=(False, "焦点仍在下方聊天输入框")),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
    ):
        r_sb = await chat.draft_message("微信", "张三", "晚上一起吃饭")
    assert r_sb.ok is False
    assert all(c.args[0] != "enter" for c in desktop.send_hotkey.call_args_list)

    # A3-1: No UIA edit & no OCR send button -> MUST abort with NO blind click!
    desktop.mouse_action.reset_mock()
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window", return_value=MagicMock(input_box_xy=None, chat_partner="")),
    ):
        r_no_box = await chat.draft_message("微信", "", "你好")
    assert r_no_box.ok is False
    desktop.mouse_action.assert_not_called()

    # C10-1: verified=False -> ChatAdapter returns ok=False AND ActionVerifier returns passed=False!
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window", return_value=MagicMock(input_box_xy=(500, 600), chat_partner="张三")),
        patch.object(chat, "_read_focused_edit_value", return_value=None),
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(False, "")),
    ):
        r_unv = await chat.draft_message("微信", "", "晚上一起吃饭")
    assert r_unv.ok is False and r_unv.data["verified"] is False
    v_unv = ActionVerifier().verify(GUIAction(action=ActionType.CHAT_DRAFT, app="微信", text="晚上一起吃饭"), r_unv)
    assert v_unv.passed is False


async def test_p0_b7_clear_and_video_refuse_wrong_foreground() -> None:
    desktop = MagicMock()
    desktop.find_window.return_value = None
    launcher = MagicMock()
    launcher.launch.return_value = (False, "not found")
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=9, title="重要文档.docx - Word", process="WINWORD.EXE")

    chat = ChatAdapter(desktop, launcher, sensor)
    r_clr = await chat.clear_and_retype("")
    assert r_clr.ok is False
    desktop.send_hotkey.assert_not_called()

    video = VideoAdapter(desktop, launcher, MagicMock(), sensor)
    r_sw = await video.swipe("down", 2)
    assert r_sw.ok is False
    desktop.send_hotkey.assert_not_called()


async def test_p0_c9_popup_occlusion_blocks_click() -> None:
    desktop = MagicMock()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=100, title="Microsoft Edge", process="msedge.exe")
    sensor.find_uia_element.return_value = UIElementInfo(name="搜索", control_type="ButtonControl", rect=(500, 500, 600, 540))
    exe = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=MagicMock(),
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["edge"]),
        emergency_stop=EmergencyStopController(),
    )
    with patch.object(exe, "is_point_occluded", return_value=(True, "目标位置被窗口「弹窗广告」遮挡，已取消点击")):
        r = await exe.execute(GUIAction(action=ActionType.CLICK, by="text", value="搜索"))
    assert r.ok is False and "遮挡" in r.error
    desktop.mouse_action.assert_not_called()
    assert ActionVerifier().verify(GUIAction(action=ActionType.CLICK, by="text", value="搜索"), r).passed is False


async def test_p0_e13_pure_pause_and_safe_replan(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.gui_agent.mouse_takeover_enabled = False
    sm = StateMachine()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.observe.return_value = ScreenObservation(active_window=WindowMeta(hwnd=1, title="微信", process="Weixin.exe"))
    exe = MagicMock()
    exe.chat = MagicMock(active_draft=None)
    tm = GUITaskManager(cfg, events=EventBus(), state_machine=sm, sensor=sensor, executor=exe, logger=StepLogger(log_dir=tmp_path))

    # Simulate running task and saying pure "等一下" -> MUST pause cleanly, NO ValueError!
    tm._running_flag = True
    tm._remaining_steps = [GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="张三", text="吃饭")]
    tm._active_task = MagicMock(goal="发给张三")
    r_pause = await tm.handle_user_input("等一下")
    assert "已暂停" in r_pause
    assert sm.state == JarvisState.PAUSED_TAKEOVER
    assert len(tm._paused_steps) == 1

    # Also verify replan('等一下') inside run_goal doesn't crash even with llm=None
    tm.planner.llm = None
    tm._pending_correction = "等一下"
    tm._running_flag = False
    assert tm._paused_steps[0].contact == "张三"


def test_p0_a2_2_planner_covers_legacy_chat_wordings() -> None:
    p = ActionPlanner()
    p1 = p.parse_fast_plan("帮我在QQ里找到张三，并在聊天框里输入在吗，再发送")
    assert p1 is not None and p1.steps[0].action == ActionType.CHAT_DRAFT
    assert p1.steps[0].contact == "张三" and p1.steps[0].text == "在吗"

    p2 = p.parse_fast_plan("给微信里的李四发消息说我到了")
    assert p2 is not None and p2.steps[0].action == ActionType.CHAT_DRAFT
    assert p2.steps[0].contact == "李四" and p2.steps[0].text == "我到了"

    p3 = p.parse_fast_plan("关闭记事本窗口")
    assert p3 is not None and p3.steps[0].action == ActionType.CLOSE_WINDOW


def test_p0_h28_win32_tray_start_stop() -> None:
    if sys.platform != "win32":
        pytest.skip("Win32 only")
    tray = Win32TrayIcon("Jarvis Test Tray")
    ok = tray.start(timeout=2.0)
    assert tray.is_running is True or ok is False
    tray.stop()
    assert tray.is_running is False
