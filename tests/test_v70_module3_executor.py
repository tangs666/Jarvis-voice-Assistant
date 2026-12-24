"""Tests for Module 3 (v7.0): Unified ActionExecutor and daily/managed browser, chat, video, file adapters."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from jarvis.gui_agent.executor import (
    ActionExecutor,
    BrowserAdapter,
    ChatAdapter,
    ExecutionContext,
    FileDesktopAdapter,
    VideoAdapter,
    parse_top_titles_from_text,
)
from jarvis.gui_agent.executor.chat_adapter import fuzzy_match_contact, normalize_chat_app
from jarvis.gui_agent.models import ActionType, GUIAction, WindowMeta
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController


def _make_executor() -> tuple[ActionExecutor, MagicMock, MagicMock, MagicMock, EmergencyStopController]:
    desktop = MagicMock()
    desktop.find_window.return_value = MagicMock(hwnd=111, title="Microsoft Edge", process="msedge.exe")
    desktop.focus_window.return_value = (True, "已切换窗口")
    desktop.send_hotkey.return_value = (True, "ok")
    desktop.mouse_action.return_value = (True, "ok")
    desktop.open_folder.return_value = (True, "已打开文件夹：D:\\资料")
    desktop.open_file.return_value = (True, "已打开文件：report.pdf")

    launcher = MagicMock()
    launcher.launch.return_value = (True, "已启动")

    cdp = MagicMock()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=111, title="bilibili", process="msedge.exe", rect=(0, 0, 1280, 720))
    sensor.read_uia_controls.return_value = []
    sensor.find_uia_element.return_value = None

    browser = BrowserAdapter(desktop, cdp, sensor, default_mode="daily")
    chat = ChatAdapter(desktop, launcher, sensor)
    video = VideoAdapter(desktop, launcher, browser, sensor, pixel_diff_threshold=0.02)
    files = FileDesktopAdapter(desktop, launcher, sensor)
    wl = AppWhitelistGuard(["edge", "chrome", "微信", "qq", "钉钉", "飞书", "企业微信", "抖音", "快手", "资源管理器"])
    estop = EmergencyStopController()
    exe = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=browser,
        chat=chat,
        video=video,
        files=files,
        whitelist=wl,
        emergency_stop=estop,
    )
    return exe, desktop, cdp, sensor, estop


def test_parse_top_titles_from_copied_text() -> None:
    raw = """
    首页
    番剧
    vivo X200 Pro 手机深度评测
    vivo手机拍照对比旗舰横评
    为什么今年 vivo 手机销量这么猛
    12.3万播放
    更多
    """
    titles = parse_top_titles_from_text(raw, query="vivo", count=3)
    assert len(titles) == 3
    assert all("vivo" in t.lower() for t in titles)


def test_chat_normalization_and_fuzzy_contact() -> None:
    assert normalize_chat_app("wechat").label == "微信"
    assert normalize_chat_app("QQ").label == "QQ"
    assert normalize_chat_app("钉钉").label == "钉钉"
    assert normalize_chat_app("飞书").label == "飞书"
    assert normalize_chat_app("企业微信").label == "企业微信"

    assert fuzzy_match_contact("张三", ["王五", "张三（同事）", "李四"]) == "张三（同事）"
    assert fuzzy_match_contact("李四", ["张三", "李四"]) == "李四"


async def test_daily_browser_never_starts_cdp_and_extracts_top3() -> None:
    exe, desktop, cdp, _sensor, _estop = _make_executor()
    clip_state = ["original"]

    def _get_clip() -> str:
        return clip_state[0]

    def _set_clip(val: str) -> bool:
        clip_state[0] = val
        return True

    with (
        patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", side_effect=_set_clip),
    ):
        r1 = await exe.execute(GUIAction(action=ActionType.OPEN_URL, target="哔哩哔哩", text="vivo手机"))
        assert r1.ok is True
        assert r1.method_used == "daily_ctrl_l"
        cdp.open_page.assert_not_called()
        hotkeys = [c.args[0] for c in desktop.send_hotkey.call_args_list]
        assert "ctrl+l" in hotkeys and "ctrl+v" in hotkeys and "enter" in hotkeys
        assert clip_state[0] == "original"  # prior clipboard restored!

        # Simulate Ctrl+A / Ctrl+C copying search result text
        def _hk_copy(key: str) -> tuple[bool, str]:
            if key == "ctrl+c":
                clip_state[0] = "首页\nvivo手机开箱体验评测\nvivo手机拍照实测对比\nvivo手机续航测试报告\n"
            return True, "ok"

        desktop.send_hotkey.side_effect = _hk_copy
        r2 = await exe.execute(GUIAction(action=ActionType.BROWSER_READ_TOP, text="vivo手机", amount=3))
        assert r2.ok is True
        assert r2.method_used == "daily_clipboard"
        assert len(r2.data["titles"]) == 3


async def test_chat_draft_never_sends_and_requires_confirm() -> None:
    exe, desktop, _cdp, _sensor, _estop = _make_executor()
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window") as mock_insp,
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(True, "晚上一起吃饭")),
    ):
        mock_insp.return_value = MagicMock(input_box_xy=(500, 600), rect=(0, 0, 900, 700), chat_partner="张三")
        # Draft with empty contact (reuse active chat) MUST NOT press Enter!
        r_draft = await exe.execute(GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="", text="晚上一起吃饭"))
        assert r_draft.ok is True
        assert r_draft.needs_confirm is True
        assert r_draft.data["sent"] is False
        assert "晚上一起吃饭" in r_draft.confirm_prompt
        hotkeys = [c.args[0] for c in desktop.send_hotkey.call_args_list]
        assert "enter" not in hotkeys

        # Unapproved CHAT_SEND MUST be blocked by ActionExecutor high-risk gate!
        r_send_blocked = await exe.execute(GUIAction(action=ActionType.CHAT_SEND))
        assert r_send_blocked.ok is False
        assert r_send_blocked.needs_confirm is True

        # Approved CHAT_SEND sends cleanly
        r_send_ok = await exe.execute(GUIAction(action=ActionType.CHAT_SEND), ExecutionContext(approved_high_risk=True))
        assert r_send_ok.ok is True
        assert r_send_ok.data["sent"] is True


async def test_video_swipe_detects_stuck_after_two_unchanged() -> None:
    exe, _desktop, _cdp, sensor, _estop = _make_executor()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=111, title="抖音-记录美好生活", process="douyin.exe", rect=(0, 0, 1280, 720))
    static_img = Image.fromarray(np.full((80, 80, 3), 120, dtype=np.uint8))
    sensor.capture_screen_pil.return_value = static_img

    res = await exe.execute(GUIAction(action=ActionType.VIDEO_SWIPE, direction="down", amount=3))
    assert res.ok is False
    assert "滑不动了" in res.error
    assert res.data["unchanged_streak"] == 2


async def test_executor_blocks_whitelist_sensitive_and_emergency_stop() -> None:
    exe, _desktop, _cdp, sensor, estop = _make_executor()

    # 1. Non-whitelist app requires confirmation
    r_wl = await exe.execute(GUIAction(action=ActionType.OPEN_APP, target="sketchy_tool"))
    assert r_wl.ok is False and r_wl.needs_confirm is True

    # 2. Sensitive window blocks everything before action runs
    sensor.check_sensitive_block.return_value = (True, "检测到密码输入框")
    r_sens = await exe.execute(GUIAction(action=ActionType.SCREENSHOT))
    assert r_sens.ok is False and r_sens.sensitive_blocked is True

    # 3. Emergency stop aborts immediately
    sensor.check_sensitive_block.return_value = (False, "")
    estop.trigger("已暂停")
    r_stop = await exe.execute(GUIAction(action=ActionType.OPEN_FOLDER, path="D:\\资料"))
    assert r_stop.ok is False and r_stop.paused is True and "已暂停" in r_stop.error
