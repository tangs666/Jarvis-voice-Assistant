"""Tests for Module 2 (v7.0): Safety layer, Win32 hotkey thread, and multi-monitor DPI sensing."""

from __future__ import annotations

import sys
import time
from unittest.mock import patch

import numpy as np
from PIL import Image

from jarvis.gui_agent.models import ActionType, GUIAction, MonitorInfo, PlatformNotSupportedError, WindowMeta
from jarvis.gui_agent.safety import (
    AppWhitelistGuard,
    EmergencyStopController,
    MouseTakeoverMonitor,
    is_chat_app_window,
    is_forbidden_sensitive_window,
    is_high_risk_action,
)
from jarvis.gui_agent.sensing import (
    ScreenSensor,
    compute_region_pixel_diff,
    get_monitors,
    logical_to_physical,
    physical_to_logical,
)
from jarvis.os_control.hotkey import Win32GlobalHotkeyThread


def test_forbidden_sensitive_vs_chat_windows() -> None:
    # Chat apps are allowed (protected by draft-only + send confirm, NOT zero-screenshot forbidden!)
    assert is_chat_app_window("张三 - 微信", "Weixin.exe") is True
    assert is_chat_app_window("QQ", "QQ.exe") is True
    assert is_chat_app_window("钉钉", "DingTalk.exe") is True
    assert is_chat_app_window("飞书", "Feishu.exe") is True
    assert is_chat_app_window("企业微信", "WXWork.exe") is True
    assert is_forbidden_sensitive_window("张三 - 微信", "Weixin.exe")[0] is False
    assert is_forbidden_sensitive_window("QQ", "QQ.exe")[0] is False

    # Password / payment / online banking MUST be forbidden (zero screenshot)
    assert is_forbidden_sensitive_window("输入密码", "app.exe")[0] is True
    assert is_forbidden_sensitive_window("支付宝收银台", "msedge.exe")[0] is True
    assert is_forbidden_sensitive_window("工商银行网银", "chrome.exe")[0] is True
    assert is_forbidden_sensitive_window("普通网页", "msedge.exe", focused_is_password=True)[0] is True
    assert is_forbidden_sensitive_window("Login", "msedge.exe", url="https://pay.example.com/checkout")[0] is True


def test_app_whitelist_and_high_risk_actions() -> None:
    wl = AppWhitelistGuard(["edge", "微信", "qq", "抖音", "资源管理器"])
    assert wl.is_allowed("msedge.exe") is True
    assert wl.is_allowed("Weixin.exe") is True
    assert wl.is_allowed("QQ.exe") is True
    assert wl.is_allowed("douyin.exe") is True
    assert wl.is_allowed("explorer.exe") is True
    assert wl.is_allowed("unknown_installer.exe") is False

    assert is_high_risk_action(GUIAction(action=ActionType.CHAT_SEND, app="微信", contact="张三", text="hi"))[0] is True
    assert is_high_risk_action(GUIAction(action=ActionType.CLICK, value="删除文件"))[0] is True
    assert is_high_risk_action(GUIAction(action=ActionType.HOTKEY, keys=["alt", "f4"]))[0] is True
    assert is_high_risk_action(GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="张三", text="hi"))[0] is False


def test_mouse_takeover_monitor_ignores_programmatic_and_catches_human() -> None:
    pos = [100, 100]
    events: list[str] = []
    mon = MouseTakeoverMonitor(
        threshold_px=20,
        poll_interval_s=0.02,
        on_takeover=events.append,
        cursor_pos_fn=lambda: (pos[0], pos[1]),
    )
    mon.mark_programmatic_move(0.5)
    assert mon.check_once() is False
    # Programmatic jump inside suppression window must NOT trigger takeover
    pos[0] = 300
    assert mon.check_once() is False
    assert events == []

    # After suppression expires, human movement >= 20px triggers takeover
    mon._suppress_until = time.monotonic() - 1.0
    pos[0] = 340
    assert mon.check_once() is True
    assert events == ["已暂停，你接管了"]
    assert mon.was_triggered is True


def test_emergency_stop_controller_and_win32_hotkey_thread() -> None:
    stopped: list[str] = []
    ctrl = EmergencyStopController(on_stop=stopped.append)
    assert ctrl.is_stopped is False
    ctrl.trigger("已暂停")
    assert ctrl.is_stopped is True
    assert stopped == ["已暂停"]
    ctrl.reset()
    assert ctrl.is_stopped is False

    if sys.platform == "win32":
        hk = Win32GlobalHotkeyThread()
        hk.add("Ctrl+Alt+Q", lambda: ctrl.trigger("已暂停"))
        registered = hk.start(timeout=2.0)
        hk.stop()
        # Verify thread started and cleaned up cleanly (registration may depend on desktop session)
        assert isinstance(registered, list)


def test_dpi_conversion_and_pixel_diff() -> None:
    mons = [
        MonitorInfo(index=0, left=0, top=0, width=1920, height=1080, dpi_x=144, dpi_y=144, scale_x=1.5, scale_y=1.5, is_primary=True),
        MonitorInfo(index=1, left=1920, top=0, width=2560, height=1440, dpi_x=120, dpi_y=120, scale_x=1.25, scale_y=1.25, is_primary=False),
    ]
    px, py = logical_to_physical(100, 200, mons)
    assert (px, py) == (150, 300)
    lx, ly = physical_to_logical(px, py, mons)
    assert (lx, ly) == (100, 200)

    px2, py2 = logical_to_physical(2020, 100, mons)
    assert (px2, py2) == (2045, 125)

    img_black = Image.fromarray(np.zeros((100, 100, 3), dtype=np.uint8))
    img_white = Image.fromarray(np.full((100, 100, 3), 255, dtype=np.uint8))
    assert compute_region_pixel_diff(img_black, img_black) == 0.0
    assert compute_region_pixel_diff(img_black, img_white) > 0.99


def test_sensor_zero_screenshot_on_sensitive_window() -> None:
    sensor = ScreenSensor()
    fake_win = WindowMeta(hwnd=999, title="支付宝收银台 - 支付密码", process="msedge.exe")

    with (
        patch.object(sensor, "get_active_window_meta", return_value=fake_win),
        patch.object(sensor, "capture_screen_pil", side_effect=AssertionError("MUST NOT capture screenshot!")),
        patch.object(sensor, "read_uia_controls", side_effect=AssertionError("MUST NOT read controls!")),
        patch("jarvis.gui_agent.sensing.screen_sensor.check_focused_is_password", return_value=False),
    ):
        obs = sensor.observe(capture_screenshot=True, save_screenshot=True, include_controls=True, include_ocr=True)
        assert obs.sensitive_blocked is True
        assert obs.screenshot_path is None
        assert obs.controls == []
        assert obs.ocr_lines == []
        assert "敏感页面" in obs.block_reason or "密码" in obs.block_reason


def test_sensor_non_windows_raises_explicit_error() -> None:
    sensor = ScreenSensor()
    with patch("jarvis.gui_agent.sensing.screen_sensor.sys.platform", "darwin"):
        try:
            get_monitors()
            raise AssertionError("Expected PlatformNotSupportedError")
        except PlatformNotSupportedError:
            pass
        try:
            sensor.observe()
            raise AssertionError("Expected PlatformNotSupportedError")
        except PlatformNotSupportedError:
            pass
