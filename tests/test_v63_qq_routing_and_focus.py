"""Tests for Candy (糖果) Mark XCIX v6.3: screenshot bugfixes, filler stripping, probe fallback & inverted OCR."""

from __future__ import annotations

from unittest.mock import patch

from jarvis import __version__
from jarvis.core.orchestrator import _FAKE_ACTION_CLAIM_RE
from jarvis.os_control.action_router import PendingChatAction, parse_direct_action, parse_followup_action
from jarvis.os_control.desktop import DesktopController, WindowInfo
from jarvis.os_control.sky_context import ChatWindowContext
from jarvis.os_control.windows import AppLauncher


def test_version_is_630() -> None:
    parts = tuple(int(x) for x in __version__.split(".")[:3])
    assert parts >= (6, 3, 1)


def test_exact_user_screenshot_sentences() -> None:
    launcher = AppLauncher()

    # 1. Greeting prefix no longer breaks app launch
    a1 = parse_direct_action("你好呀，帮我打开QQ。", launcher)
    assert a1 is not None and a1.tool == "launch_app"
    assert a1.arguments["name"].lower() == "qq"

    # 2. Must route to send_chat_message, NEVER hijacked by inspect_active_chat!
    a2 = parse_direct_action("嗯，在当前这个聊天框里输入这个你真帅。", launcher)
    assert a2 is not None and a2.tool == "send_chat_message"
    assert a2.arguments == {"app": "qq", "contact": "", "message": "你真帅", "auto_send": False}

    # 3. Pure inspection query still routes to inspect_active_chat
    a3 = parse_direct_action("现在QQ里是谁的聊天框？", launcher)
    assert a3 is not None and a3.tool == "inspect_active_chat"

    # 4. Multi-clause follow-up extracts contact and enforces draft-only
    pending = PendingChatAction(app="qq", contact="", message="你太帅了", auto_send=False)
    f = parse_followup_action("在聊天框里就可以了。由我来决定发不发送，就是这个ME的小号。", pending)
    assert f is not None and f.tool == "send_chat_message"
    assert f.arguments == {"app": "qq", "contact": "ME的小号", "message": "你太帅了", "auto_send": False}


def test_expanded_anti_hallucination_regex() -> None:
    assert _FAKE_ACTION_CLAIM_RE.search("好的，我已经将'你太帅了'这句话输入到了当前的QQ聊天窗口中。") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("应该已经打开了，正在切换到 QQ 聊天窗口。") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("应用已运行，并切换到了 QQ 聊天窗口。") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("现在，我已经成功启动了 QQ") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("正在为您打开 QQ 应用，请稍等片刻。") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("已经帮您打开了桌面的文件夹。") is not None
    # Legitimate honest message must NOT be flagged
    assert _FAKE_ACTION_CLAIM_RE.search("未能自动执行该桌面操作，请重试。") is None


def test_v631_trailing_asr_noise_and_chat_page_phrasing() -> None:
    launcher = AppLauncher()

    # Exact [113] from jarvis.db: trailing ASR noise after comma must STILL launch QQ!
    a113 = parse_direct_action("帮我打开QQ啊，你要东西吗？", launcher)
    assert a113 is not None and a113.tool == "launch_app"
    assert a113.arguments["name"].lower() == "qq"

    # Exact [105] from jarvis.db: "聊天页" + "发送一个文字，文字是这样的，你太帅了。"
    a105 = parse_direct_action("并在当前这个聊天页里发送一个文字，文字是这样的，你太帅了。", launcher)
    assert a105 is not None and a105.tool == "send_chat_message"
    assert a105.arguments["contact"] == ""
    assert a105.arguments["message"] == "你太帅了"

    # Non-regression: regular questions must NOT be hijacked by first-clause fallback
    assert parse_direct_action("今天有什么AI新闻，帮我查一下", launcher) is None
    assert parse_direct_action("你好呀，现在几点了？", launcher) is None


async def test_launch_app_falls_through_when_focus_fails() -> None:
    from unittest.mock import MagicMock

    from jarvis.llm.base import ToolCallRequest
    from jarvis.os_control.guard import ActionGuard
    from jarvis.tools.extended_tools import register_extended_tools
    from jarvis.tools.registry import ToolRegistry

    reg = ToolRegistry()
    fake_launcher = MagicMock()
    fake_launcher.launch.return_value = (True, "已启动应用：qq")
    register_extended_tools(reg, MagicMock(), ActionGuard(), fake_launcher)

    fake_win = WindowInfo(hwnd=555, title="QQ", process="QQ.exe", pid=111, minimized=False, maximized=False)
    with (
        patch("jarvis.os_control.desktop.DesktopController.find_window", return_value=fake_win),
        patch("jarvis.os_control.desktop.DesktopController.focus_window", return_value=(False, "窗口存在但未能置顶：QQ")),
    ):
        res = await reg.execute(ToolCallRequest(id="t1", name="launch_app", arguments={"name": "QQ"}))
        assert res.ok is True
        fake_launcher.launch.assert_called_once_with("QQ")


async def test_smart_probe_fallback_verified_and_unverified() -> None:
    dc = DesktopController()
    fake_win = WindowInfo(hwnd=12345, title="QQ", process="QQ.exe", pid=999, minimized=False, maximized=False)
    missed_ctx = ChatWindowContext(app="QQ", hwnd=12345, rect=(800, 0, 1700, 1000), has_open_chat=False)

    clicks: list[tuple[int, int]] = []
    hotkeys: list[str] = []

    with (
        patch.object(dc, "find_window", return_value=fake_win),
        patch.object(dc, "focus_window", return_value=(True, "ok")),
        patch.object(dc, "is_window_foreground", return_value=True),
        patch.object(dc, "mouse_action", side_effect=lambda act, x=None, y=None, delta=-360: (clicks.append((x or 0, y or 0)) or (True, "ok"))),
        patch.object(dc, "send_hotkey", side_effect=lambda k: (hotkeys.append(k) or (True, "ok"))),
        patch("jarvis.os_control.desktop._win32_get_clipboard", return_value=""),
        patch("jarvis.os_control.desktop._win32_set_clipboard", return_value=True),
        patch("jarvis.os_control.desktop.inspect_chat_window", return_value=missed_ctx),
    ):
        # Case A: probe click + paste succeeds on OCR verification!
        with patch("jarvis.os_control.desktop.verify_input_box_contains", return_value=(True, "你真帅")):
            res_ok = await dc.send_chat_message_detailed("QQ", "", "你真帅", auto_send=False)
            assert res_ok.ok is True
            assert res_ok.verified is True
            assert res_ok.needs_contact is False
            assert len(clicks) >= 1
            assert "ctrl+v" in hotkeys
            assert "enter" not in hotkeys

        # Case B: probe click + paste fails OCR verification -> honestly sets needs_contact=True!
        clicks.clear()
        hotkeys.clear()
        with patch("jarvis.os_control.desktop.verify_input_box_contains", return_value=(False, "")):
            res_fail = await dc.send_chat_message_detailed("QQ", "", "你真帅", auto_send=False)
            assert res_fail.ok is False
            assert res_fail.verified is False
            assert res_fail.needs_contact is True
            assert "enter" not in hotkeys
