"""Batch 7 unit tests: targeted chat clear, read-back verified clear, anti-hallucination, and barge-in log throttling."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from jarvis.config import AppConfig, AudioConfig
from jarvis.core.events import EventBus
from jarvis.core.orchestrator import JarvisOrchestrator, _FAKE_ACTION_CLAIM_RE
from jarvis.core.state import StateMachine
from jarvis.gui_agent.executor.chat_adapter import ChatAdapter
from jarvis.gui_agent.models import ActionType, GUIAction, StepExecutionResult, WindowMeta
from jarvis.gui_agent.planner import (
    ActionPlanner,
    is_clear_correction,
    is_gui_agent_intent,
    match_clear_cmd,
    match_targeted_chat_clear,
)
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.gui_agent.verifier import ActionVerifier
from jarvis.audio.recorder import AudioRecorder
from jarvis.memory.store import MemoryStore


def _make_task_manager(tmp_path) -> GUITaskManager:
    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "gui_logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "gui_shots")
    cfg.gui_agent.mouse_takeover_enabled = False
    return GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        llm=None,
        desktop=MagicMock(),
        sensor=MagicMock(),
    )


def test_match_targeted_chat_clear_positives_and_negatives() -> None:
    # Positives
    for utt in (
        "QQ当前聊天框的内容删去。",
        "QQ当前聊天框的内容删丢。",
        "当前窗口聊天框里的内容删去啊。",
        "把聊天框里的字删掉",
        "清空输入框里的内容",
        "把当前聊天框内容清除",
    ):
        assert match_targeted_chat_clear(utt) is True, f"expected True for {utt!r}"
        assert is_gui_agent_intent(utt) is True, f"expected GUI intent for {utt!r}"

    # Pure short clear words stay in match_clear_cmd, NOT targeted
    assert match_clear_cmd("删去") is True
    assert match_clear_cmd("删丢") is True
    assert match_clear_cmd("删净") is True
    assert match_targeted_chat_clear("删掉吧") is False

    # Negatives
    for utt in (
        "删掉吧然后把QQ关掉",
        "清空，改成你好",
        "把QQ好友删掉",
        "删除聊天记录",
        "别删",
        "没让你删",
    ):
        assert match_targeted_chat_clear(utt) is False, f"expected False for {utt!r}"


def test_is_clear_correction_positives_and_negatives() -> None:
    for utt in (
        "你哪里清空了，你都没清空呢，只是选中了。",
        "你都没删除呢。",
        "只是选中了",
        "再删一次",
    ):
        assert is_clear_correction(utt) is True, f"expected True for {utt!r}"

    for utt in (
        "今天怎么没反应",
        "你没听懂",
        "别删",
        "没让你删",
        "删除电脑文件失败",
        "我觉得你没清空电脑文件",
    ):
        assert is_clear_correction(utt) is False, f"expected False for {utt!r}"


def test_fake_action_claim_re_covers_clear_and_delete_hallucinations() -> None:
    assert _FAKE_ACTION_CLAIM_RE.search("已完成清空操作。当前聊天框内容已删除") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("现在输入框已经完全清空了。") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("输入框已空了") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("内容已经被删除了") is not None
    assert _FAKE_ACTION_CLAIM_RE.search("未能自动执行该桌面操作，请重试。") is None


@pytest.mark.asyncio
async def test_no_draft_targeted_clear_executes_directly_while_pure_clear_clarifies(tmp_path) -> None:
    tm = _make_task_manager(tmp_path)
    exec_spy = AsyncMock(
        return_value=StepExecutionResult(
            ok=True,
            action="chat_clear",
            method_used="verified_hotkey_clear",
            summary="输入框已清空",
            data={"cleared": True, "verified": True},
        )
    )
    plan_spy = AsyncMock(side_effect=AssertionError("LLM planner must not be called"))
    tm.executor.execute = exec_spy  # type: ignore[method-assign]
    tm.planner.plan = plan_spy  # type: ignore[method-assign]

    # Targeted clear without draft -> executes CHAT_CLEAR directly
    r_targeted = await tm.handle_user_input("把当前聊天框里的内容删掉")
    assert "已清空" in r_targeted
    assert exec_spy.await_count == 1
    assert exec_spy.await_args.args[0].action == ActionType.CHAT_CLEAR
    assert plan_spy.await_count == 0

    # Pure short clear without draft -> clarification only, zero executor calls
    exec_spy.reset_mock()
    r_pure = await tm.handle_user_input("删掉吧")
    assert "没有" in r_pure and "删哪里" in r_pure
    assert exec_spy.await_count == 0


@pytest.mark.asyncio
async def test_clear_correction_routes_to_gui_agent_not_casual_llm(tmp_path) -> None:
    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "gui_logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "gui_shots")
    cfg.gui_agent.mouse_takeover_enabled = False
    cfg.llm.auto_web_routing = False
    store = MemoryStore(tmp_path / "orch.db", embed_enabled=False)

    mock_llm = MagicMock()
    mock_llm.provider_name = "ollama"
    mock_llm.model_name = "qwen2.5:7b"
    orch = JarvisOrchestrator(cfg, llm_provider=mock_llm, memory_store=store, enable_audio_hardware=False)
    try:
        orch._run_agent_loop = AsyncMock(side_effect=AssertionError("must NOT fall into casual LLM loop"))  # type: ignore[method-assign]
        exec_spy = AsyncMock(
            return_value=StepExecutionResult(
                ok=True,
                action="chat_clear",
                summary="输入框已清空",
                data={"cleared": True, "verified": True},
            )
        )
        orch.gui_agent.executor.execute = exec_spy  # type: ignore[method-assign]

        reply = await orch.process_turn("你都没删除呢。", speak_reply=False)
        assert "已清空" in reply
        assert exec_spy.await_count == 1
        assert exec_spy.await_args.args[0].action == ActionType.CHAT_CLEAR
    finally:
        store.close()


@pytest.mark.asyncio
async def test_clear_and_retype_real_window_verification_retries_and_honest_failure(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desktop = MagicMock()
    hotkeys: list[tuple[tuple, dict]] = []

    def _fake_hotkey(*args, **kwargs):
        hotkeys.append((args, kwargs))
        return True, "ok"

    desktop.send_hotkey.side_effect = _fake_hotkey
    desktop.mouse_action.return_value = (True, "ok")

    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=88888, title="QQ", process="QQ.exe")
    sensor.check_sensitive_input_context.return_value = (False, "")

    adapter = ChatAdapter(desktop, MagicMock(), sensor, screenshot_dir=tmp_path)
    monkeypatch.setattr(adapter, "_find_input_via_uia", lambda hwnd: (500, 620))
    monkeypatch.setattr(adapter, "_verify_composer_focused", lambda hwnd: (True, "ok"))

    # Case 1: Real window, round 1 succeeds on read-back -> ok=True, verified=True
    monkeypatch.setattr(adapter, "_is_real_hwnd", lambda hwnd: True)
    monkeypatch.setattr(adapter, "_read_composer_text", AsyncMock(return_value=(True, "")))
    r1 = await adapter.clear_and_retype("")
    assert r1.ok is True
    assert r1.data.get("verified") is True
    assert r1.summary == "输入框已清空"

    # Case 2: Real window, round 1 still has text, round 2 clears it -> retries & succeeds
    hotkeys.clear()
    read_r2 = AsyncMock(side_effect=[(True, "在我的ipad发送"), (True, "")])
    monkeypatch.setattr(adapter, "_read_composer_text", read_r2)
    r2 = await adapter.clear_and_retype("")
    assert r2.ok is True
    assert read_r2.await_count == 2
    assert any(args == ("delete",) for args, _ in hotkeys)

    # Case 3: Real window, all 3 rounds still have leftover text -> honest failure, no_retry, verifier fails
    hotkeys.clear()
    monkeypatch.setattr("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", lambda: "orig_clip")
    monkeypatch.setattr("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", lambda _t: True)
    read_r3 = AsyncMock(return_value=(True, "残留文字"))
    monkeypatch.setattr(adapter, "_read_composer_text", read_r3)
    r3 = await adapter.clear_and_retype("")
    assert r3.ok is False
    assert r3.data.get("cleared") is False
    assert r3.data.get("no_retry") is True
    assert "已清空" not in (r3.summary or "")
    assert "残留文字" in (r3.error or "")

    verifier = ActionVerifier(max_retries=2)
    ver = verifier.verify(GUIAction(action=ActionType.CHAT_CLEAR, text=""), r3, attempt=1)
    assert ver.passed is False
    assert ver.should_retry is False

    # Case 4: Non-real hwnd (mock environment) -> single-positional-arg ctrl+a & backspace, returns ok=True
    hotkeys.clear()
    monkeypatch.setattr(adapter, "_is_real_hwnd", lambda hwnd: False)
    r4 = await adapter.clear_and_retype("")
    assert r4.ok is True
    assert (("ctrl+a",), {}) in hotkeys
    assert (("backspace",), {}) in hotkeys

    # Case 5: Foreground is NOT a chat app -> refuses and never calls send_hotkey
    desktop.send_hotkey.reset_mock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=123, title="记事本", process="notepad.exe")
    r5 = await adapter.clear_and_retype("")
    assert r5.ok is False
    desktop.send_hotkey.assert_not_called()


def test_empty_chat_draft_error_is_non_retryable() -> None:
    verifier = ActionVerifier(max_retries=2)
    res = StepExecutionResult(ok=False, action="chat_draft", error="消息内容不能为空")
    ver = verifier.verify(GUIAction(action=ActionType.CHAT_DRAFT, app="qq", text=""), res, attempt=1)
    assert ver.passed is False
    assert ver.should_retry is False


def test_bargein_diag_log_throttling_preserves_bargein_decision() -> None:
    sr = 16000
    quiet = np.full(sr * 30 // 1000, 0.002, dtype=np.float32)

    class _SeqASR:
        supports_streaming_partial = True

        def __init__(self) -> None:
            self.i = 0

        def feed_partial(self, frame, sample_rate=16000):
            self.i += 1
            return f"播报期重复识别片段内容{self.i}"

        def reset_stream(self) -> None:
            pass

        def transcribe(self, audio, sample_rate=16000, language="zh"):
            self.i += 1
            return f"播报期重复识别片段内容{self.i}"

    logs: list[str] = []
    reasons: list[str] = []
    cfg = AudioConfig(
        sample_rate=sr,
        block_ms=30,
        barge_in_threshold=0.028,
        barge_in_frames=3,
        echo_suppression_enabled=True,
        barge_in_min_chars=4,
        use_silero_vad=False,
    )
    rec = AudioRecorder(
        cfg,
        _SeqASR(),
        on_barge_in=reasons.append,
        on_log=lambda m, lvl: logs.append(m),
        is_speaking_fn=lambda: True,
        playback_text_fn=lambda: "完全不同的播报文本内容用于测试能量门槛",
    )
    for _ in range(20):
        rec._process_frame_once(quiet)

    assert reasons == []
    energy_logs = [m for m in logs if "能量未过阈" in m]
    assert 1 <= len(energy_logs) <= 2
