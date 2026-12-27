"""All 10 acceptance test cases from Section 10 (automated deterministic verification)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.core.state import JarvisState, StateMachine
from jarvis.gui_agent.audit import StepLogger
from jarvis.gui_agent.executor import (
    ActionExecutor,
    BrowserAdapter,
    ChatAdapter,
    FileDesktopAdapter,
    VideoAdapter,
)
from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction, ScreenObservation, UIElementInfo, WindowMeta
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController
from jarvis.gui_agent.task_manager import GUITaskManager


def _build_harness(tmp_path: Path, *, spoken: list[str] | None = None) -> tuple[GUITaskManager, MagicMock, MagicMock, MagicMock]:
    cfg = AppConfig()
    cfg.gui_agent.mouse_takeover_enabled = False
    cfg.gui_agent.slow_progress_seconds = 5.0
    events = EventBus()
    sm = StateMachine()
    said = spoken if spoken is not None else []

    desktop = MagicMock()
    desktop.find_window.return_value = MagicMock(hwnd=1001, title="Microsoft Edge", process="msedge.exe")
    desktop.focus_window.return_value = (True, "已切换窗口")
    desktop.send_hotkey.return_value = (True, "ok")
    desktop.mouse_action.return_value = (True, "ok")
    desktop.open_folder.return_value = (True, "已打开文件夹：D:\\资料")

    launcher = MagicMock()
    launcher.launch.return_value = (True, "已启动")

    cdp = MagicMock()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1001, title="哔哩哔哩 vivo手机", process="msedge.exe", rect=(0, 0, 1280, 720))
    sensor.read_uia_controls.return_value = []
    sensor.find_uia_element.return_value = None
    sensor.observe.return_value = ScreenObservation(
        active_window=WindowMeta(hwnd=1001, title="哔哩哔哩 vivo手机", process="msedge.exe", rect=(0, 0, 1280, 720))
    )

    browser = BrowserAdapter(desktop, cdp, sensor, default_mode="daily", on_announce=said.append)
    chat = ChatAdapter(desktop, launcher, sensor)
    video = VideoAdapter(desktop, launcher, browser, sensor, pixel_diff_threshold=0.015)
    files = FileDesktopAdapter(desktop, launcher, sensor, screenshot_dir=tmp_path / "shots")
    wl = AppWhitelistGuard(list(cfg.gui_agent.allowed_apps))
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
    tm = GUITaskManager(
        cfg,
        events=events,
        state_machine=sm,
        desktop=desktop,
        launcher=launcher,
        browser_cdp=cdp,
        sensor=sensor,
        executor=exe,
        speak_fn=said.append,
        logger=StepLogger(log_dir=tmp_path / "logs"),
    )
    return tm, desktop, sensor, cdp


async def test_case_01_browser_bilibili_search_vivo(tmp_path: Path) -> None:
    """1. 打开浏览器，哔哩哔哩搜索vivo手机 -> 打开B站、搜索框有vivo手机、播报前3条标题."""
    spoken: list[str] = []
    tm, desktop, _sensor, cdp = _build_harness(tmp_path, spoken=spoken)
    clip = [""]

    def _hk(k: str) -> tuple[bool, str]:
        if k == "ctrl+c":
            clip[0] = "首页\nvivo手机旗舰评测第一条\nvivo手机影像对比第二条\nvivo手机续航实测第三条\n"
        return True, "ok"

    desktop.send_hotkey.side_effect = _hk
    _sensor.read_uia_controls.return_value = [
        UIElementInfo(name="张三", control_type="ListItemControl", rect=(20, 140, 200, 180)),
    ]
    with (
        patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", side_effect=lambda: clip[0]),
        patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", side_effect=lambda v: (clip.__setitem__(0, v) or True)),
    ):
        reply = await tm.handle_user_input("打开浏览器，哔哩哔哩搜索vivo手机")
    cdp.open_page.assert_not_called()  # daily mode default!
    assert "vivo手机旗舰评测第一条" in reply
    assert "vivo手机影像对比第二条" in reply
    assert "vivo手机续航实测第三条" in reply
    assert any("vivo" in s.lower() for s in spoken)


async def test_case_02_and_03_wechat_draft_then_confirm_send(tmp_path: Path) -> None:
    """2. 微信选中张三输入晚上一起吃饭 -> 不发送且完整确认；3. 接着说'发送' -> 真发出去."""
    spoken: list[str] = []
    tm, desktop, _sensor, _cdp = _build_harness(tmp_path, spoken=spoken)
    sent_events: list[str] = []

    def _hk(k: str) -> tuple[bool, str]:
        sent_events.append(k)
        return True, "ok"

    desktop.send_hotkey.side_effect = _hk
    _sensor.read_uia_controls.return_value = [
        UIElementInfo(name="张三", control_type="ListItemControl", rect=(20, 140, 200, 180)),
    ]
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window") as mock_insp,
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(True, "晚上一起吃饭")),
    ):
        mock_insp.return_value = MagicMock(input_box_xy=(500, 600), rect=(0, 0, 900, 700), chat_partner="张三")
        r2 = await tm.handle_user_input("打开微信，选中张三，输入晚上一起吃饭")

        assert tm.state_machine.state == JarvisState.AWAITING_CONFIRM
        assert "张三" in r2 and "晚上一起吃饭" in r2 and "确认发送吗" in r2
        assert tm.chat.active_draft is not None and tm.chat.active_draft.text == "晚上一起吃饭"
        # Ensure we did NOT press enter a second time to send the draft!
        enter_count_after_draft = sent_events.count("enter")

        # Case 3: explicit follow-up "发送"
        r3 = await tm.handle_user_input("发送")
        assert "已发送" in r3
        assert sent_events.count("enter") == enter_count_after_draft + 1
        assert tm.chat.active_draft is None


async def test_case_04_qq_draft_then_clear(tmp_path: Path) -> None:
    """4. 打开QQ，选中李四，输入收到 -> 填好等待；说'清空' -> 输入框清空."""
    tm, desktop, _sensor, _cdp = _build_harness(tmp_path)
    hotkeys: list[str] = []
    desktop.send_hotkey.side_effect = lambda k: (hotkeys.append(k) or (True, "ok"))
    _sensor.read_uia_controls.return_value = [
        UIElementInfo(name="李四", control_type="ListItemControl", rect=(20, 140, 200, 180)),
    ]

    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window") as mock_insp,
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(True, "收到")),
    ):
        mock_insp.return_value = MagicMock(input_box_xy=(500, 600), rect=(0, 0, 900, 700), chat_partner="李四")
        r1 = await tm.handle_user_input("打开QQ，选中李四，输入收到")
        assert "李四" in r1 and "收到" in r1
        hotkeys.clear()

        r2 = await tm.handle_user_input("清空")
        assert "已清空" in r2
        assert "ctrl+a" in hotkeys and "backspace" in hotkeys


async def test_case_05_douyin_search_vivo(tmp_path: Path) -> None:
    """5. 打开抖音，搜索vivo手机 -> 抖音打开并完成搜索."""
    tm, _desktop, sensor, _cdp = _build_harness(tmp_path)
    sensor.observe.return_value = ScreenObservation(
        active_window=WindowMeta(hwnd=1001, title="抖音搜索 vivo手机", process="msedge.exe", rect=(0, 0, 1280, 720))
    )
    with (
        patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", return_value=True),
    ):
        reply = await tm.handle_user_input("打开抖音，搜索vivo手机")
    assert "已打开网页" in reply or "抖音" in reply


async def test_case_06_swipe_two_videos(tmp_path: Path) -> None:
    """6. 下滑两个视频 -> 按键切换2次并通过像素差校验."""
    tm, desktop, sensor, _cdp = _build_harness(tmp_path)
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1001, title="抖音-记录美好生活", process="douyin.exe", rect=(0, 0, 1280, 720))
    frames = [
        Image.fromarray(np.full((80, 80, 3), 10, dtype=np.uint8)),
        Image.fromarray(np.full((80, 80, 3), 120, dtype=np.uint8)),
        Image.fromarray(np.full((80, 80, 3), 120, dtype=np.uint8)),
        Image.fromarray(np.full((80, 80, 3), 240, dtype=np.uint8)),
    ]
    sensor.capture_screen_pil.side_effect = frames
    down_count = [0]
    desktop.send_hotkey.side_effect = lambda k: (down_count.__setitem__(0, down_count[0] + (1 if k == "down" else 0)) or (True, "ok"))

    reply = await tm.handle_user_input("下滑两个视频")
    assert down_count[0] == 2
    assert "下滑2个视频" in reply


async def test_case_07_open_d_drive_folder(tmp_path: Path) -> None:
    """7. 打开D盘的资料文件夹 -> 资源管理器打开对应目录."""
    tm, desktop, _sensor, _cdp = _build_harness(tmp_path)
    reply = await tm.handle_user_input("打开D盘的资料文件夹")
    desktop.open_folder.assert_called_once()
    assert "已打开文件夹" in reply


async def test_case_08_emergency_stop_pauses_immediately(tmp_path: Path) -> None:
    """8. 执行到一半按急停热键 -> 立刻停止，语音说'已暂停'."""
    spoken: list[str] = []
    tm, desktop, sensor, _cdp = _build_harness(tmp_path, spoken=spoken)
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1001, title="抖音-记录美好生活", process="douyin.exe", rect=(0, 0, 1280, 720))

    async def _trigger_stop_during_wait() -> None:
        await asyncio.sleep(0.05)
        tm.pause("已暂停")

    def _slow_hk(k: str) -> tuple[bool, str]:
        if tm.emergency_stop.is_stopped:
            return False, "stopped"
        return True, "ok"

    desktop.send_hotkey.side_effect = _slow_hk
    sensor.capture_screen_pil.side_effect = [
        Image.fromarray(np.full((60, 60, 3), 0, dtype=np.uint8)),
        Image.fromarray(np.full((60, 60, 3), 200, dtype=np.uint8)),
        Image.fromarray(np.full((60, 60, 3), 200, dtype=np.uint8)),
        Image.fromarray(np.full((60, 60, 3), 50, dtype=np.uint8)),
    ]
    stopper = asyncio.create_task(_trigger_stop_during_wait())
    reply = await tm.handle_user_input("下滑五个视频")
    await stopper
    assert "已暂停" in reply
    assert any("已暂停" in s for s in spoken)


async def test_case_09_mid_execution_redirect_to_wangwu(tmp_path: Path) -> None:
    """9. 执行中说'等一下，改成发给王五' -> 立即改向（不排队），最终对象为王五."""
    tm, _desktop, _sensor, _cdp = _build_harness(tmp_path)
    targets_used: list[str] = []
    orig_draft = tm.chat.draft_message

    async def _intercept_draft(app: str, contact: str, text: str, *, token=None):
        targets_used.append(contact)
        if contact == "张三":
            # Simulate user interrupting mid-flight BEFORE step finishes!
            await tm.handle_user_input("等一下，改成发给王五")
        return await orig_draft(app, contact, text, token=token)

    tm.chat.draft_message = _intercept_draft  # type: ignore[method-assign]
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window") as mock_insp,
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(True, "晚上一起吃饭")),
    ):
        mock_insp.return_value = MagicMock(input_box_xy=(500, 600), rect=(0, 0, 900, 700), chat_partner="王五")
        reply = await tm.handle_user_input("打开微信，选中张三，输入晚上一起吃饭")

    assert "张三" in targets_used and "王五" in targets_used
    assert tm.queue_size == 0  # MUST NOT have queued!
    assert "王五" in reply


async def test_case_10_password_window_refused_zero_screenshot(tmp_path: Path) -> None:
    """10. 在密码输入窗口触发任务 -> 零截图、零操作、明确拒绝并说明原因."""
    spoken: list[str] = []
    tm, desktop, sensor, _cdp = _build_harness(tmp_path, spoken=spoken)
    sensor.observe.return_value = ScreenObservation(
        active_window=WindowMeta(hwnd=2222, title="登录密码输入", process="app.exe"),
        sensitive_blocked=True,
        block_reason="检测到密码输入框",
        screenshot_path=None,
    )
    sensor.check_sensitive_block.return_value = (True, "检测到密码输入框")

    reply = await tm.handle_user_input("截个图")
    assert "这个页面我不碰" in reply
    assert any("这个页面我不碰" in s for s in spoken)
    sensor.capture_screen_pil.assert_not_called()
    desktop.send_hotkey.assert_not_called()
    desktop.mouse_action.assert_not_called()


async def test_case_11_speech_soft_pause_preserves_running_task(tmp_path: Path) -> None:
    """Speech holds the next action without cancelling the task or its redirect context."""
    tm, _desktop, _sensor, _cdp = _build_harness(tmp_path)
    tm._running_flag = True
    tm.suspend_for_speech()
    assert tm.is_running is True
    assert tm.emergency_stop.is_stopped is False

    waiter = asyncio.create_task(tm._wait_for_speech_hold())
    await asyncio.sleep(0.06)
    assert not waiter.done()
    tm.finish_speech()
    await asyncio.wait_for(waiter, timeout=1.0)
    assert tm.is_running is True
    assert tm.emergency_stop.is_stopped is False
    tm._running_flag = False


async def test_case_12_mid_task_progress_query_readonly(tmp_path: Path) -> None:
    """12. 任务中问'现在做到哪了' -> 只读播报进度，原任务不中断不重来并正常完成."""
    spoken: list[str] = []
    tm, desktop, sensor, _cdp = _build_harness(tmp_path, spoken=spoken)
    sensor.get_active_window_meta.return_value = WindowMeta(
        hwnd=1001, title="抖音-记录美好生活", process="douyin.exe", rect=(0, 0, 1280, 720)
    )
    sensor.capture_screen_pil.side_effect = [
        Image.fromarray(np.full((60, 60, 3), 10, dtype=np.uint8)),
        Image.fromarray(np.full((60, 60, 3), 160, dtype=np.uint8)),
        Image.fromarray(np.full((60, 60, 3), 160, dtype=np.uint8)),
        Image.fromarray(np.full((60, 60, 3), 240, dtype=np.uint8)),
    ]
    progress_replies: list[str] = []
    count = [0]

    async def _ask_mid_task():
        await asyncio.sleep(0.05)
        progress_replies.append(await tm.handle_user_input("现在做到哪了"))

    def _hotkey(k: str):
        if k == "down":
            count[0] += 1
        return True, "ok"

    desktop.send_hotkey.side_effect = _hotkey
    querier = asyncio.create_task(_ask_mid_task())
    final_reply = await tm.handle_user_input("下滑两个视频")
    await querier

    assert progress_replies and "第" in progress_replies[0] and "共" in progress_replies[0]
    assert count[0] == 2
    assert "下滑2个视频" in final_reply


async def test_case_13_rewrite_protects_foreign_typed_text(tmp_path: Path) -> None:
    """13. 输入框已有手打内容时改口输入 -> 先询问是否替换，确认'替换'后才覆盖且不自动发送."""
    spoken: list[str] = []
    tm, desktop, sensor, _cdp = _build_harness(tmp_path, spoken=spoken)
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=3003, title="记事本", process="notepad.exe")
    sensor.check_sensitive_block.return_value = (False, "")

    field_state = {"text": "我手打的草稿", "selected": "0"}
    clip_state = {"text": ""}

    def _hk(combo: str):
        if combo == "ctrl+a":
            field_state["selected"] = "1"
        elif combo == "ctrl+v":
            if field_state["selected"] == "1":
                field_state["text"] = clip_state["text"]
                field_state["selected"] = "0"
            else:
                field_state["text"] += clip_state["text"]
        return True, "ok"

    desktop.send_hotkey.side_effect = _hk

    async def _fake_read(active_win, *, ctx, include_ocr=False):
        return field_state["text"], "uia"

    tm.executor._read_input_text = _fake_read  # type: ignore[method-assign]

    async def _fast_sleep(_s: float, token=None) -> bool:
        return True

    plan = ActionPlan(
        goal="在记事本输入新内容",
        steps=[GUIAction(action=ActionType.TYPE, target="editor", text="新内容")],
        source="deterministic",
    )
    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=lambda: clip_state["text"]),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=lambda v: (clip_state.__setitem__("text", v) or True)),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fast_sleep),
    ):
        prompt = await tm._run_steps_plan(plan)
        assert prompt == "输入框里有你自己打的内容，要我替换吗？"
        assert field_state["text"] == "我手打的草稿"
        desktop.send_hotkey.assert_not_called()

        done = await tm.handle_user_input("替换")
        assert "已输入文字" in done
        assert field_state["text"] == "新内容"
