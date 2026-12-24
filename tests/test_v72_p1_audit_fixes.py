"""Targeted regression tests for all 10 P1 audit fixes (Batch 2)."""

from __future__ import annotations

import asyncio
import inspect
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from jarvis.audio.recorder import AudioRecorder
from jarvis.config import AppConfig, AudioConfig, LLMConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.env_check import EnvCheckReport, check_platform_permissions, run_startup_self_check
from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter
from jarvis.gui_agent.executor.chat_adapter import ActiveDraft, ChatAdapter
from jarvis.gui_agent.executor.file_adapter import FileDesktopAdapter
from jarvis.gui_agent.models import (
    ActionPlan,
    ActionType,
    GUIAction,
    ScreenObservation,
    StepExecutionResult,
    UIElementInfo,
    VerificationResult,
    WindowMeta,
)
from jarvis.gui_agent.planner.action_planner import ActionPlanner, is_gui_agent_intent
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.gui_agent.verifier.action_verifier import ActionVerifier
from jarvis.llm.router import SmartLLMRouter
from jarvis.os_control.desktop import DesktopController, WindowInfo
from jarvis.os_control.sky_context import OCRLine, _parse_chat_context_from_ocr, ocr_pil_image


# ---- B5-1: Multi-window ranking & detached chat window reuse ----
def test_b5_find_windows_ranking_and_browser_selection() -> None:
    d = DesktopController()
    wins = [
        WindowInfo(hwnd=1, title="J.A.R.V.I.S. Mark XCIX", process="msedge.exe", pid=10, rect=(0, 0, 1400, 900)),
        WindowInfo(hwnd=2, title="小窗", process="msedge.exe", pid=11, minimized=True, rect=(0, 0, 1920, 1080)),
        WindowInfo(hwnd=3, title="侧边栏", process="msedge.exe", pid=12, minimized=False, rect=(0, 0, 500, 500)),
        WindowInfo(hwnd=4, title="主浏览器 - Edge", process="msedge.exe", pid=13, minimized=False, rect=(0, 0, 1600, 1000)),
        WindowInfo(hwnd=5, title="主浏览器", process="chrome.exe", pid=14, minimized=False, rect=(0, 0, 800, 600)),
    ]
    with patch.object(d, "list_windows", return_value=wins):
        ranked = d.find_windows("msedge")
        assert [w.hwnd for w in ranked] == [4, 3, 2]
        assert d.find_window("msedge").hwnd == 4  # type: ignore[union-attr]
        assert d.find_window("主浏览器").hwnd == 5  # type: ignore[union-attr]

        adapter = BrowserAdapter(d, MagicMock(), MagicMock())
        chosen = adapter._find_daily_browser()
        assert chosen is not None and chosen.hwnd == 4


def test_b5_chat_adapter_reuses_detached_chat_window() -> None:
    desktop = MagicMock()
    desktop.list_windows.return_value = [
        WindowInfo(hwnd=100, title="微信", process="WeChat.exe", pid=1, rect=(0, 0, 900, 700)),
        WindowInfo(hwnd=200, title="张三（同事）", process="WeChat.exe", pid=1, rect=(100, 100, 700, 600)),
    ]
    desktop.focus_window.return_value = (True, "ok")
    desktop.mouse_action.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.read_uia_controls.return_value = [
        UIElementInfo(name="输入框", control_type="EditControl", rect=(150, 480, 650, 580)),
    ]

    chat = ChatAdapter(desktop, MagicMock(), sensor)
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value="orig"),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(True, "ok")),
        patch.object(chat, "_is_real_hwnd", return_value=False),
        patch.object(chat, "_read_focused_edit_value", return_value="晚上一起吃饭"),
    ):
        res = asyncio.run(chat.draft_message("微信", "张三", "晚上一起吃饭"))
    assert res.ok and res.needs_confirm
    assert res.data["contact"] == "张三（同事）"
    # Detached window matched -> MUST NOT press Ctrl+F search hotkey!
    hotkeys = [c.args[0] for c in desktop.send_hotkey.call_args_list]
    assert "ctrl+f" not in hotkeys
    assert "enter" not in hotkeys
    assert "ctrl+v" in hotkeys


# ---- B6-1: Elevated window guard prevents relaunching non-tray app ----
def test_b6_open_app_refuses_relaunch_on_focus_failure() -> None:
    desktop = MagicMock()
    desktop.find_window.return_value = WindowInfo(hwnd=99, title="记事本", process="notepad.exe", pid=99)
    desktop.focus_window.return_value = (False, "窗口存在但未能置顶")
    launcher = MagicMock()
    adapter = FileDesktopAdapter(desktop, launcher, MagicMock())
    res = adapter.open_app("记事本")
    assert not res.ok
    assert "管理员权限" in res.error
    launcher.launch.assert_not_called()


# ---- D12-1: Chinese failure report with visible controls/OCR ----
def test_d12_chinese_failure_report_and_diagnostic_observe(tmp_path: Path) -> None:
    v = ActionVerifier(max_retries=0)
    obs = ScreenObservation(
        active_window=WindowMeta(hwnd=1, title="Edge 浏览器", process="msedge.exe"),
        controls=[
            UIElementInfo(name="地址栏"),
            UIElementInfo(name="密码", is_password=True),
            UIElementInfo(name="刷新"),
        ],
        ocr_lines=[{"text": "网络异常"}, {"text": "重试"}],
    )
    ver = VerificationResult(passed=False, reason="页面没加载出来", should_retry=False)
    msg = v.format_stuck_report(GUIAction(action=ActionType.OPEN_URL, target="bilibili"), ver, obs)
    assert "打开网页" in msg
    assert "Edge 浏览器（msedge.exe）" in msg
    assert "地址栏" in msg and "刷新" in msg and "网络异常" in msg
    assert "密码" not in msg  # Password control name never leaked!


# ---- E15-1 + F18-1: Consecutive interrupt versioning & resume_paused_task ----
def test_e15_consecutive_interrupts_and_f18_resume(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    mgr = GUITaskManager(cfg, events=EventBus(), state_machine=StateMachine())
    mgr.chat.active_draft = ActiveDraft(app="微信", app_label="微信", contact="张三", text="hi", created_at=time.monotonic())

    replan_calls: list[str] = []

    async def _fake_replan(goal, rem, corr, obs=None, token=None):
        replan_calls.append(corr)
        if "李四" in corr:
            # Simulate second interrupt arriving while first replan is in flight!
            mgr._pending_correction = "改成发给王五"
            mgr._correction_seq += 1
            return ActionPlan(
                goal="改为发给李四",
                steps=[GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="李四", text="hi")],
                source="replan",
            )
        return ActionPlan(
            goal="改为发给王五",
            steps=[GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="王五", text="hi")],
            source="replan",
        )

    executed_contacts: list[str] = []

    async def _fake_exec(action: GUIAction, ctx=None):
        executed_contacts.append(action.contact)
        return StepExecutionResult(ok=True, action=action.action.value, summary="ok", needs_confirm=True, data={"verified": True, "sent": False})

    mgr.planner.replan_remaining = _fake_replan  # type: ignore[method-assign]
    mgr.executor.execute = _fake_exec  # type: ignore[method-assign]
    mgr.sensor.observe = lambda **kw: ScreenObservation(active_window=WindowMeta(title="微信", process="WeChat.exe"))  # type: ignore[method-assign]

    async def _run():
        from jarvis.gui_agent.models import TaskRecord, TaskStatus

        plan = ActionPlan(
            goal="发给张三",
            steps=[GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="张三", text="hi")],
            source="deterministic",
        )
        record = TaskRecord(goal=plan.goal, status=TaskStatus.RUNNING, plan=plan, total_steps=1)
        mgr._active_task = record
        mgr._running_flag = True
        mgr._pending_correction = "改成发给李四"
        mgr._correction_seq = 1
        return await mgr._execute_plan_loop(record, plan)

    asyncio.run(_run())
    assert executed_contacts == ["王五"]
    assert mgr.chat.active_draft is None  # Stale 张三 draft cleared!

    # F18-1: resume_paused_task runs saved steps and accepts "你继续"
    mgr._paused_steps = [GUIAction(action=ActionType.SPEAK, text="继续播报")]
    mgr._paused_goal = "恢复测试"
    out = asyncio.run(mgr.handle_user_input("你继续吧"))
    assert out == "ok"


# ---- F17-1 + G21-1: EnvCheckReport is_admin, qt hotkey wiring, cancellable WinRT OCR ----
def test_f17_g21_env_check_and_cancellable_ocr() -> None:
    report = run_startup_self_check(AppConfig())
    assert isinstance(report, EnvCheckReport)
    assert "is_admin" in report.to_dict()
    _, _, hints = check_platform_permissions()
    assert any("路径" in h for h in hints)

    # Verify run_qt_gui registers Win32GlobalHotkeyThread + self-check
    from jarvis import app as app_mod

    src = inspect.getsource(app_mod.run_qt_gui)
    assert "run_startup_self_check" in src
    assert "Win32GlobalHotkeyThread" in src
    assert "emergency_stop_hotkey" in src

    # Cancellable OCR kills Popen immediately when token is cancelled
    if sys.platform == "win32":
        tok = CancellationToken()
        tok.cancel("stop")
        fake_proc = MagicMock()
        fake_proc.poll.return_value = None
        img = Image.new("RGB", (60, 20), (255, 255, 255))
        with patch("jarvis.os_control.sky_context.subprocess.Popen", return_value=fake_proc):
            lines = ocr_pil_image(img, token=tok)
        assert lines == []
        fake_proc.kill.assert_called_once()


# ---- I30-1: listen mode 8s awake window ----
def test_i30_listen_mode_awake_window() -> None:
    import numpy as np

    class _FakeASR:
        name = "fake"

        def __init__(self, texts: list[str]) -> None:
            self._texts = list(texts)

        def transcribe(self, audio, sample_rate=16000):
            return self._texts.pop(0)

    asr = _FakeASR(["贾维斯", "打开记事本", "切到浏览器"])
    heard: list[str] = []
    woke: list[int] = []
    rec = AudioRecorder(
        AudioConfig(wake_words=["贾维斯", "糖果"]),
        asr,  # type: ignore[arg-type]
        wake_word_required=True,
        wake_window_seconds=8.0,
        on_wake=lambda: woke.append(1),
        on_transcript=heard.append,
    )
    buf = np.zeros(1600, dtype=np.float32)
    rec._finish_utterance(buf, from_ptt=False)  # Wake only -> extends window, fires on_wake
    assert woke == [1] and heard == []
    rec._finish_utterance(buf, from_ptt=False)  # Follow-up inside window -> passes!
    assert heard == ["打开记事本"]
    rec._awake_until = time.monotonic() - 1.0  # Window expired
    rec._finish_utterance(buf, from_ptt=False)  # Blocked without wake word!
    assert heard == ["打开记事本"]


# ---- H29-1: Block pollinations fallback from receiving screen summaries ----
def test_h29_blocks_public_pollinations_screen_summary() -> None:
    llm_cfg = LLMConfig(provider="auto", api_key="", base_url="", enable_pollinations_fallback=True)
    router = SmartLLMRouter(llm_cfg, auto_start_ollama=False)
    router._probe_ollama_chat_models = lambda: asyncio.sleep(0, result=[])  # type: ignore[method-assign]
    planner = ActionPlanner(llm=router, allow_public_screen_summary=False)
    obs = ScreenObservation(active_window=WindowMeta(title="私人文档", process="winword.exe"))
    with pytest.raises(PermissionError, match="pollinations"):
        asyncio.run(planner.plan("帮我点一下右下角那个奇怪按钮", obs))


# ---- H25-1: Unified WINDOW_CONTROL & standalone OPEN_APP fast-planning ----
def test_h25_unified_window_control_and_open_app() -> None:
    planner = ActionPlanner()
    cases = [
        ("最小化所有窗口", ActionType.WINDOW_CONTROL, "minimize_all", ""),
        ("列出当前窗口", ActionType.WINDOW_CONTROL, "list", ""),
        ("最小化记事本", ActionType.WINDOW_CONTROL, "minimize", "记事本"),
        ("最大化微信", ActionType.WINDOW_CONTROL, "maximize", "微信"),
        ("还原浏览器窗口", ActionType.WINDOW_CONTROL, "restore", "浏览器"),
        ("打开记事本", ActionType.OPEN_APP, "", "记事本"),
        ("打开微信", ActionType.OPEN_APP, "", "微信"),
    ]
    for text, exp_act, exp_op, exp_tgt in cases:
        assert is_gui_agent_intent(text), f"missing intent for {text}"
        plan = planner.parse_fast_plan(text)
        assert plan is not None and len(plan.steps) == 1
        step = plan.steps[0]
        assert step.action == exp_act
        assert step.operation == exp_op
        assert step.target == exp_tgt


# ---- H26-1: Proportional OCR Send-button anchor ----
def test_h26_proportional_ocr_anchor_scales_with_window() -> None:
    small_rect = (0, 0, 800, 600)
    large_rect = (0, 0, 2000, 1400)
    send_line = [OCRLine(text="发送", x=100, y=100, w=60, h=30)]
    c_small = _parse_chat_context_from_ocr("微信", 1, small_rect, send_line, (600, 460), [], scale=(1.0, 1.0))
    c_large = _parse_chat_context_from_ocr("微信", 1, large_rect, send_line, (1800, 1260), [], scale=(1.0, 1.0))
    assert c_small.send_button_xy and c_small.input_box_xy
    assert c_large.send_button_xy and c_large.input_box_xy
    dx_small = c_small.send_button_xy[0] - c_small.input_box_xy[0]
    dx_large = c_large.send_button_xy[0] - c_large.input_box_xy[0]
    dy_small = c_small.send_button_xy[1] - c_small.input_box_xy[1]
    dy_large = c_large.send_button_xy[1] - c_large.input_box_xy[1]
    assert dx_large > dx_small
    assert dy_large > dy_small
