"""Batch 1 unit tests: spoken clear/cancel synonym matching, no-draft guard, empty TYPE guard, concise confirm prompt."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.executor.action_executor import ActionExecutor, ExecutionContext
from jarvis.gui_agent.executor.chat_adapter import ActiveDraft, format_chat_confirm_prompt
from jarvis.gui_agent.models import ActionType, GUIAction, StepExecutionResult
from jarvis.gui_agent.planner import (
    ActionPlanner,
    match_cancel_cmd,
    match_clear_cmd,
    match_explicit_cancel_cmd,
)
from jarvis.gui_agent.safety import EmergencyStopController
from jarvis.gui_agent.task_manager import GUITaskManager, is_confirm_whitelist_utterance
from jarvis.gui_agent.verifier import ActionVerifier


def _make_task_manager(tmp_path) -> GUITaskManager:
    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "gui_logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "gui_shots")
    cfg.gui_agent.mouse_takeover_enabled = False
    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        llm=None,
        desktop=MagicMock(),
        sensor=MagicMock(),
    )
    return tm


def test_clear_and_cancel_synonym_matchers() -> None:
    assert match_clear_cmd("删掉吧删掉吧") is True
    assert match_clear_cmd("删掉吧，删掉吧。") is True
    assert match_clear_cmd("清空清空") is True
    assert match_clear_cmd("去掉吧不要了") is True
    assert match_clear_cmd("删掉吧然后把QQ关掉") is False
    assert match_clear_cmd("清空，改成你好") is False

    assert match_explicit_cancel_cmd("不") is False
    assert match_cancel_cmd("不") is True
    assert match_explicit_cancel_cmd("算了算了") is True
    assert match_cancel_cmd("不要发了不要发了") is True

    assert is_confirm_whitelist_utterance("删掉吧删掉吧") is True
    assert is_confirm_whitelist_utterance("嗯") is True
    assert is_confirm_whitelist_utterance("今天天气不错") is False


@pytest.mark.asyncio
async def test_pending_confirm_clear_stacked_synonyms_and_state_cleanup(tmp_path) -> None:
    tm = _make_task_manager(tmp_path)
    tm.chat.active_draft = ActiveDraft(
        app="qq",
        app_label="QQ",
        contact="我的 Pad",
        text="你太牛逼了",
        hwnd=12345,
        created_at=time.monotonic(),
    )
    tm._pending_confirm_action = GUIAction(action=ActionType.CHAT_SEND)
    tm._pending_confirm_app = "qq"
    tm._pending_overlay_hide = object()  # type: ignore[assignment]

    mock_exec = AsyncMock(
        return_value=StepExecutionResult(
            ok=True,
            action="chat_clear",
            method_used="hotkey_clear",
            summary="输入框已清空",
        )
    )
    tm.executor.execute = mock_exec  # type: ignore[method-assign]
    tm.planner.plan = AsyncMock(side_effect=AssertionError("LLM planner must not be called"))  # type: ignore[method-assign]

    reply = await tm.handle_user_input("删掉吧删掉吧。")
    assert "已清空" in reply
    assert mock_exec.await_count == 1
    sent_action = mock_exec.await_args.args[0]
    assert sent_action.action == ActionType.CHAT_CLEAR
    assert sent_action.text == ""
    assert tm.chat.active_draft is None
    assert tm._pending_confirm_action is None
    assert tm._pending_confirm_app == ""
    assert tm._pending_overlay_hide is None


@pytest.mark.asyncio
async def test_pending_confirm_clear_failure_does_not_claim_cleared(tmp_path) -> None:
    tm = _make_task_manager(tmp_path)
    tm.chat.active_draft = ActiveDraft(
        app="qq",
        app_label="QQ",
        contact="我的 Pad",
        text="测试",
        hwnd=12345,
        created_at=time.monotonic(),
    )
    tm._pending_confirm_action = GUIAction(action=ActionType.CHAT_SEND)
    tm._pending_confirm_app = "qq"
    tm._pending_overlay_hide = object()  # type: ignore[assignment]

    tm.executor.execute = AsyncMock(  # type: ignore[method-assign]
        return_value=StepExecutionResult(
            ok=False,
            action="chat_clear",
            error="当前前台不是聊天软件窗口，已拒绝执行清空",
        )
    )
    done_spy = MagicMock()
    tm.narrator.announce_done = done_spy  # type: ignore[method-assign]

    reply = await tm.handle_user_input("删掉吧删掉吧")
    assert "已清空" not in reply
    assert "不是聊天软件窗口" in reply
    assert done_spy.call_count == 0
    assert tm.chat.active_draft is None
    assert tm._pending_confirm_action is None
    assert tm._pending_confirm_app == ""
    assert tm._pending_overlay_hide is None


@pytest.mark.asyncio
async def test_pending_confirm_cancel_stacked_synonyms(tmp_path) -> None:
    tm = _make_task_manager(tmp_path)
    tm.chat.active_draft = ActiveDraft(
        app="qq",
        app_label="QQ",
        contact="我的 Pad",
        text="你太牛逼了",
        hwnd=12345,
        created_at=time.monotonic(),
    )
    tm._pending_confirm_action = GUIAction(action=ActionType.CHAT_SEND)

    reply = await tm.handle_user_input("算了算了")
    assert "已取消" in reply
    assert tm.chat.active_draft is None
    assert tm._pending_confirm_action is None


@pytest.mark.asyncio
async def test_no_draft_clear_and_cancel_fallback(tmp_path) -> None:
    tm = _make_task_manager(tmp_path)
    exec_spy = AsyncMock()
    plan_spy = AsyncMock()
    run_goal_spy = AsyncMock(return_value="normal-flow")
    tm.executor.execute = exec_spy  # type: ignore[method-assign]
    tm.planner.plan = plan_spy  # type: ignore[method-assign]
    tm.run_goal = run_goal_spy  # type: ignore[method-assign]

    reply_clear = await tm.handle_user_input("删掉吧删掉吧")
    assert "没有" in reply_clear and "删哪里" in reply_clear
    assert exec_spy.await_count == 0
    assert plan_spy.await_count == 0
    assert run_goal_spy.await_count == 0

    reply_cancel = await tm.handle_user_input("算了算了")
    assert "没有待取消" in reply_cancel
    assert exec_spy.await_count == 0
    assert run_goal_spy.await_count == 0

    # Bare "不" without draft must pass through to normal flow
    reply_no = await tm.handle_user_input("不")
    assert reply_no == "normal-flow"
    assert run_goal_spy.await_count == 1


@pytest.mark.asyncio
async def test_running_task_clear_or_cancel_pauses_cleanly(tmp_path) -> None:
    tm = _make_task_manager(tmp_path)
    tm._running_flag = True
    tm._remaining_steps = [GUIAction(action=ActionType.WAIT, seconds=1.0)]
    tm.chat.active_draft = ActiveDraft(
        app="qq",
        app_label="QQ",
        contact="我的手机",
        text="测试内容",
        hwnd=12345,
        created_at=time.monotonic(),
    )
    tm.executor.execute = AsyncMock(  # type: ignore[method-assign]
        return_value=StepExecutionResult(ok=True, action="chat_clear", summary="输入框已清空")
    )

    reply = await tm.handle_user_input("删掉吧删掉吧")
    assert reply == "已暂停，输入框已清空"
    assert tm.chat.active_draft is None
    assert tm.executor.execute.await_count == 1

    # Running without active draft -> pause and cancel without touching keyboard/mouse
    tm.emergency_stop.reset()
    tm._running_flag = True
    tm.executor.execute.reset_mock()
    reply2 = await tm.handle_user_input("算了算了")
    assert reply2 == "已暂停，已取消当前操作。"
    assert tm.executor.execute.await_count == 0


def test_parse_fast_plan_clear_with_and_without_draft() -> None:
    planner = ActionPlanner(llm=None)

    plan_with = planner.parse_fast_plan("删掉吧删掉吧", has_active_draft=True)
    assert plan_with is not None
    assert len(plan_with.steps) == 1
    assert plan_with.steps[0].action == ActionType.CHAT_CLEAR
    assert plan_with.steps[0].text == ""

    # Retype still works and is not hijacked by pure clear
    plan_retype = planner.parse_fast_plan("清空，改成你好", has_active_draft=True)
    assert plan_retype is not None
    assert len(plan_retype.steps) == 1
    assert plan_retype.steps[0].action == ActionType.CHAT_CLEAR
    assert plan_retype.steps[0].text == "你好"

    plan_without = planner.parse_fast_plan("删掉吧删掉吧", has_active_draft=False)
    assert plan_without is not None
    assert len(plan_without.steps) == 1
    assert plan_without.steps[0].action == ActionType.ASK_USER
    assert "删哪里" in plan_without.steps[0].question

    plan_cancel_without = planner.parse_fast_plan("算了算了", has_active_draft=False)
    assert plan_cancel_without is not None
    assert len(plan_cancel_without.steps) == 1
    assert plan_cancel_without.steps[0].action == ActionType.ASK_USER
    assert "没有待取消" in plan_cancel_without.steps[0].question


@pytest.mark.asyncio
async def test_sanitize_plan_and_exec_type_empty_and_command_guards(monkeypatch) -> None:
    planner = ActionPlanner(llm=None)
    sanitized = planner._sanitize_plan(
        "删掉吧删掉吧",
        [
            GUIAction(action=ActionType.TYPE, text=""),
            GUIAction(action=ActionType.TYPE, value="删掉吧删掉吧"),
            GUIAction(action=ActionType.TYPE, text="正常文字"),
        ],
    )
    assert sanitized[0].action == ActionType.ASK_USER
    assert sanitized[1].action == ActionType.ASK_USER
    assert sanitized[2].action == ActionType.TYPE
    assert sanitized[2].text == "正常文字"

    # _exec_type rejects empty text with empty_input_guard and never touches clipboard
    clip_write = MagicMock(return_value=True)
    monkeypatch.setattr("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", clip_write)
    executor = ActionExecutor(
        desktop=MagicMock(),
        sensor=MagicMock(),
        browser=MagicMock(),
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=MagicMock(is_allowed=MagicMock(return_value=True)),
        emergency_stop=EmergencyStopController(),
    )
    res = await executor._exec_type(
        GUIAction(action=ActionType.TYPE, text=""),
        ExecutionContext(),
        active_win=SimpleNamespace(hwnd=0, title="", process=""),
    )
    assert res.ok is False
    assert res.method_used == "empty_input_guard"
    assert res.data.get("no_retry") is True
    assert clip_write.call_count == 0

    # ActionVerifier treats empty_input_guard as non-retryable
    verifier = ActionVerifier(max_retries=2)
    ver = verifier.verify(GUIAction(action=ActionType.TYPE, text=""), res, attempt=1)
    assert ver.passed is False
    assert ver.should_retry is False


def test_format_chat_confirm_prompt_concise_and_truncates_preview_only() -> None:
    p = format_chat_confirm_prompt("QQ", "我的 Pad", "你太牛逼了")
    assert "我的 Pad" in p
    assert "你太牛逼了" in p
    assert "确认发送吗" in p
    assert not p.startswith("准备给")

    long_text = "这是一段超过三十个字符的非常非常长的测试消息内容用来验证截断规则不会修改原始草稿"
    assert len(long_text) > 30
    draft = ActiveDraft(app="qq", app_label="QQ", contact="我的手机", text=long_text, created_at=time.monotonic())
    p_long = format_chat_confirm_prompt(draft.app_label, draft.contact, draft.text)
    assert f"「{long_text[:30]}…」" in p_long
    assert "确认发送吗" in p_long
    # Original draft text must remain untouched
    assert len(draft.text) == len(long_text)
    assert draft.text == long_text

    p_retyped = format_chat_confirm_prompt("QQ", "", "新内容", retyped=True)
    assert p_retyped.startswith("已重新填入，")
    assert "当前聊天框" in p_retyped
    assert "「新内容」" in p_retyped
    assert "确认发送吗" in p_retyped
