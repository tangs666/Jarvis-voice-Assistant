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
