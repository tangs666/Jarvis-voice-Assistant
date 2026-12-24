"""Part 1 live-hardening regression tests: Case 5 (3-condition load), Case 6 (short-video scene), Item 4 (sensitive input), Item 5 (admin elevation)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter
from jarvis.gui_agent.models import WindowMeta
from jarvis.gui_agent.sensing.screen_sensor import is_viewport_non_blank


def test_case5_blank_white_page_fails_open_url_and_saves_screenshot(tmp_path: Path) -> None:
    blank = Image.new("RGB", (640, 480), (255, 255, 255))
    non_blank, ratio = is_viewport_non_blank(blank)
    assert not non_blank and ratio < 0.01

    desktop = MagicMock()
    desktop.list_windows.return_value = [
        MagicMock(hwnd=111, title="douyin.com/search/vivo", process="msedge.exe", minimized=False, area=800000)
    ]
    desktop.focus_window.return_value = (True, "ok")
    desktop.send_hotkey.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.screenshot_dir = tmp_path / "shots"
    sensor.check_sensitive_block.return_value = (False, "")
    calls = [0]

    def _meta():
        calls[0] += 1
        return WindowMeta(hwnd=111, title="新标签页" if calls[0] == 1 else "douyin.com/search/vivo", process="msedge.exe", rect=(0, 0, 640, 480))

    sensor.get_active_window_meta.side_effect = _meta
    sensor.capture_screen_pil.return_value = blank

    adapter = BrowserAdapter(desktop, MagicMock(), sensor, default_mode="daily")
    with (
        patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.browser_adapter.DEFAULT_WAIT_TIMEOUT_S", 0.3),
    ):
        res = asyncio.run(adapter.open_url("抖音", search_query="vivo"))

    assert not res.ok
    assert "非空白渲染内容" in res.error
    assert res.data["checks"]["content_ok"] is False
    shot = Path(str(res.data.get("screenshot_path", "")))
    assert shot.is_file() and shot.suffix == ".png"


def test_case5_rendered_page_passes_all_three_conditions(tmp_path: Path) -> None:
    arr = np.full((480, 640, 3), 245, dtype=np.uint8)
    arr[140:420, 40:280] = (30, 120, 220)
    arr[140:420, 320:580] = (220, 80, 40)
    rendered = Image.fromarray(arr)
    non_blank, ratio = is_viewport_non_blank(rendered)
    assert non_blank and ratio >= 0.08

    desktop = MagicMock()
    desktop.list_windows.return_value = [
        MagicMock(hwnd=111, title="vivo手机-哔哩哔哩", process="msedge.exe", minimized=False, area=800000)
    ]
    desktop.focus_window.return_value = (True, "ok")
    desktop.send_hotkey.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.screenshot_dir = tmp_path / "shots"
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.side_effect = [
        WindowMeta(hwnd=111, title="新标签页", process="msedge.exe", rect=(0, 0, 640, 480)),
        WindowMeta(hwnd=111, title="vivo手机-哔哩哔哩", process="msedge.exe", rect=(0, 0, 640, 480)),
        WindowMeta(hwnd=111, title="vivo手机-哔哩哔哩", process="msedge.exe", rect=(0, 0, 640, 480)),
    ]
    sensor.capture_screen_pil.return_value = rendered

    adapter = BrowserAdapter(desktop, MagicMock(), sensor, default_mode="daily")
    with (
        patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", return_value=True),
    ):
        res = asyncio.run(adapter.open_url("哔哩哔哩", search_query="vivo手机"))

    assert res.ok
    checks = res.data["checks"]
    assert checks["url_ok"] is True
    assert checks["title_ok"] is True
    assert checks["content_ok"] is True


def test_case6_short_video_scene_classification_and_guard() -> None:
    from jarvis.gui_agent.executor.video_adapter import VideoAdapter, classify_video_scene

    assert classify_video_scene("Rick Astley_哔哩哔哩", "msedge.exe", url="https://www.bilibili.com/video/BV1GJ411x7h7")[0] == "single_video_page"
    assert classify_video_scene("vivo手机 - 抖音搜索", "msedge.exe", url="https://www.douyin.com/search/vivo")[0] == "unknown"
    assert classify_video_scene("抖音", "douyin.exe")[0] == "short_video_feed"
    assert classify_video_scene("推荐 - 抖音", "msedge.exe", url="https://www.douyin.com/video/7400001")[0] == "short_video_feed"
    assert classify_video_scene("Shorts - YouTube", "chrome.exe", url="https://www.youtube.com/shorts/abc123")[0] == "short_video_feed"

    desktop = MagicMock()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(
        hwnd=999,
        title="【官方 MV】Rick Astley_哔哩哔哩_bilibili",
        process="msedge.exe",
        rect=(0, 0, 1280, 720),
    )
    adapter = VideoAdapter(desktop, MagicMock(), MagicMock(), sensor)
    with patch("jarvis.gui_agent.executor.video_adapter.read_browser_address_url", return_value="https://www.bilibili.com/video/BV1GJ411x7h7"):
        res = asyncio.run(adapter.swipe("down", 2))
    assert not res.ok
    assert res.error == "当前不确定是不是短视频流"
    desktop.send_hotkey.assert_not_called()


def test_item4_sensitive_input_keywords_block_type_and_click() -> None:
    from jarvis.gui_agent.executor.action_executor import ActionExecutor
    from jarvis.gui_agent.models import ActionType, GUIAction
    from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController, match_sensitive_input_keyword
    from jarvis.gui_agent.sensing.screen_sensor import ScreenSensor

    keywords = ["密码", "passwd", "登录", "验证", "支付", "卡号", "验证码", "身份证"]
    for kw in keywords:
        assert match_sensitive_input_keyword(f"请输入{kw}继续") is not None, f"missed keyword {kw}"

        desktop = MagicMock()
        sensor = ScreenSensor(desktop=desktop)
        win = WindowMeta(hwnd=0, title=f"用户{kw}窗口", process="notepad.exe")
        sensor.get_active_window_meta = lambda w=win: w  # type: ignore[method-assign]
        sensor.check_sensitive_block = lambda active=None: (False, "")  # type: ignore[method-assign]

        ex = ActionExecutor(
            desktop=desktop,
            sensor=sensor,
            browser=MagicMock(),
            chat=MagicMock(),
            video=MagicMock(),
            files=MagicMock(),
            whitelist=AppWhitelistGuard(["notepad"]),
            emergency_stop=EmergencyStopController(),
        )
        res = asyncio.run(ex.execute(GUIAction(action=ActionType.TYPE, text="secret123")))
        assert not res.ok and res.sensitive_blocked is True, f"TYPE not blocked for {kw}"
        assert "手动输入" in res.error
        desktop.send_hotkey.assert_not_called()


def test_item5_admin_elevated_window_exact_message_no_retry(tmp_path: Path) -> None:
    from jarvis.config import AppConfig
    from jarvis.core.events import EventBus
    from jarvis.core.state import StateMachine
    from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction
    from jarvis.gui_agent.task_manager import GUITaskManager
    from jarvis.os_control.desktop import ADMIN_ELEVATION_ERROR

    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    spoken: list[str] = []
    mgr = GUITaskManager(cfg, events=EventBus(), state_machine=StateMachine(), speak_fn=spoken.append)
    mgr.sensor.observe = lambda **kw: None  # type: ignore[method-assign]
    mgr.sensor.check_sensitive_block = lambda: (False, "")  # type: ignore[method-assign]
    mgr.sensor.get_active_window_meta = lambda: WindowMeta(hwnd=98765, title="记事本", process="notepad.exe")  # type: ignore[method-assign]

    calls = [0]

    def _elev(_hwnd: int) -> bool:
        calls[0] += 1
        return True

    with patch("jarvis.gui_agent.executor.action_executor.is_window_elevated_above_current", side_effect=_elev):
        plan = ActionPlan(goal="输入测试", steps=[GUIAction(action=ActionType.TYPE, text="hello")], source="deterministic")
        out = asyncio.run(mgr._run_steps_plan(plan))

    assert ADMIN_ELEVATION_ERROR in out
    assert calls[0] == 1  # Immediate fail, ZERO retries!


