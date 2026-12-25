"""Stage 2 full-duplex task-time trio tests: hold 6s notify, read-only progress query, and InputLedger rewrite."""

from __future__ import annotations

import asyncio
import io
import time
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from jarvis.audio.asr import ASREngine
from jarvis.audio.player import AudioPlayer
from jarvis.audio.recorder import AudioRecorder
from jarvis.audio.tts import AudioClip
from jarvis.config import AppConfig, AudioConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.executor import ActionExecutor, ExecutionContext
from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction, TaskRecord, TaskStatus, WindowMeta
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController
from jarvis.gui_agent.task_manager import GUITaskManager, is_progress_query


def _make_wav_bytes(duration_s: float = 0.08, sr: int = 16000) -> bytes:
    samples = np.zeros(int(sr * duration_s), dtype=np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _make_manager(tmp_path: Path, *, speak_fn=None) -> GUITaskManager:
    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    return GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=MagicMock(),
        sensor=MagicMock(),
        browser_cdp=MagicMock(),
        speak_fn=speak_fn,
    )


def _make_type_executor(field_state: dict[str, str], events: list[str], *, return_readback: str | None = None):
    clip_state = {"text": "USER_CLIP"}

    def _get_clip():
        return clip_state["text"]

    def _set_clip(val: str) -> bool:
        clip_state["text"] = val
        events.append(f"set:{val}")
        return True

    def _hotkey(combo: str):
        events.append(f"hk:{combo}")
        if combo == "ctrl+a":
            field_state["selected"] = "1"
        elif combo == "ctrl+v":
            if field_state.get("selected") == "1":
                field_state["text"] = clip_state["text"]
                field_state["selected"] = "0"
            else:
                field_state["text"] = field_state["text"] + clip_state["text"]
        return True, "ok"

    desktop = MagicMock()
    desktop.send_hotkey.side_effect = _hotkey
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1001, title="记事本", process="notepad.exe")
    sensor.check_sensitive_block.return_value = (False, "")

    ex = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=MagicMock(),
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["记事本", "notepad"]),
        emergency_stop=EmergencyStopController(),
    )

    async def _fake_read(active_win, *, ctx, include_ocr=False):
        if return_readback is not None and include_ocr:
            return return_readback, "uia"
        return field_state["text"], "uia"

    ex._read_input_text = _fake_read  # type: ignore[method-assign]
    return ex, _get_clip, _set_clip, clip_state


class _EchoSeqASR(ASREngine):
    def __init__(self, text: str) -> None:
        self._text = text

    @property
    def name(self) -> str:
        return "echo_seq"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self._text


async def test_hold_does_not_cancel_token(tmp_path: Path) -> None:
    spoken: list[str] = []
    tm = _make_manager(tmp_path, speak_fn=spoken.append)
    token = CancellationToken()
    tm._running_flag = True
    tm._active_token = token

    tm.suspend_for_speech()
    assert tm.is_running is True
    assert tm.emergency_stop.is_stopped is False
    assert token.is_cancelled is False

    waiter = asyncio.create_task(tm._wait_for_speech_hold())
    await asyncio.sleep(0.08)
    assert not waiter.done()
    assert token.is_cancelled is False
    assert tm.emergency_stop.is_stopped is False

    tm.finish_speech()
    await asyncio.wait_for(waiter, timeout=1.0)
    assert token.is_cancelled is False
    assert tm.emergency_stop.is_stopped is False
    assert tm.is_running is True
    tm._running_flag = False


async def test_hold_6s_notifies_once(tmp_path: Path) -> None:
    spoken: list[str] = []
    tm = _make_manager(tmp_path, speak_fn=spoken.append)
    token = CancellationToken()
    tm._running_flag = True
    tm._active_token = token
    tm.suspend_for_speech()
    # Backdate hold start past 6.0s to verify the real threshold immediately
    tm._speech_hold_started_at = time.monotonic() - 6.1

    waiter = asyncio.create_task(tm._wait_for_speech_hold())
    await asyncio.sleep(0.18)
    assert not waiter.done(), "Must keep holding even after the 6s reminder"
    assert spoken == ["我在等你说完"]
    assert token.is_cancelled is False
    assert tm.emergency_stop.is_stopped is False

    tm.finish_speech()
    await asyncio.wait_for(waiter, timeout=1.0)
    assert spoken == ["我在等你说完"]
    tm._running_flag = False


async def test_progress_query_does_not_touch_plan(tmp_path: Path) -> None:
    spoken: list[str] = []
    tm = _make_manager(tmp_path, speak_fn=spoken.append)
    assert is_progress_query("到哪了") is True
    assert is_progress_query("现在进度怎么样") is True
    assert is_progress_query("打开进度页面") is False

    steps = [
        GUIAction(action=ActionType.OPEN_APP, target="记事本"),
        GUIAction(action=ActionType.TYPE, text="测试草稿"),
        GUIAction(action=ActionType.SPEAK, text="完成"),
    ]
    plan = ActionPlan(goal="打开记事本写草稿", steps=steps, source="deterministic")
    rec = TaskRecord(goal=plan.goal, status=TaskStatus.RUNNING, plan=plan, completed_steps=1, total_steps=3)
    token = CancellationToken()
    tm._running_flag = True
    tm._active_task = rec
    tm._active_token = token
    tm._remaining_steps = list(steps[1:])
    from jarvis.gui_agent.models import StepExecutionResult

    tm.logger.log_step(rec.task_id, 0, steps[0], StepExecutionResult(ok=True, action="open_app", summary="记事本已打开"))
    tm.executor.execute = MagicMock()  # type: ignore[method-assign]

    reply = await tm.handle_user_input("到哪了")
    assert "第2步" in reply and "共3步" in reply
    assert "记事本已打开" in reply
    assert spoken == [reply]
    assert tm._remaining_steps == list(steps[1:])
    assert tm._active_task.plan is plan
    assert tm._pending_correction is None
    assert token.is_cancelled is False
    assert tm.queue_size == 0
    tm.executor.execute.assert_not_called()
    tm._running_flag = False


async def test_progress_query_answer_goes_through_player(tmp_path: Path) -> None:
    player = AudioPlayer()
    player._available = True  # Test real _play_clip -> playback_text tracking without requiring speaker HW
    player._stream_sr = 16000
    dummy_stream = MagicMock()
    player._ensure_stream = lambda: dummy_stream  # type: ignore[method-assign]
    wav_bytes = _make_wav_bytes(0.05)

    def _speak_via_player(text: str) -> None:
        clip = AudioClip(data=wav_bytes, format="wav", text=text)
        player._play_clip(clip)

    tm = _make_manager(tmp_path, speak_fn=_speak_via_player)
    steps = [
        GUIAction(action=ActionType.OPEN_APP, target="记事本"),
        GUIAction(action=ActionType.TYPE, text="你好"),
    ]
    rec = TaskRecord(goal="记事本写字", status=TaskStatus.RUNNING, completed_steps=1, total_steps=2)
    tm._running_flag = True
    tm._active_task = rec
    tm._remaining_steps = list(steps[1:])

    reply = await tm.handle_user_input("做到哪了")
    assert reply
    assert reply in player.playback_text
    assert dummy_stream.write.called
    player.shutdown()
    tm._running_flag = False


async def test_progress_answer_not_self_interrupted(tmp_path: Path) -> None:
    answer_holder = {"text": ""}

    def _speak_capture(text: str) -> None:
        answer_holder["text"] = text

    tm = _make_manager(tmp_path, speak_fn=_speak_capture)
    steps = [
        GUIAction(action=ActionType.OPEN_APP, target="记事本"),
        GUIAction(action=ActionType.TYPE, text="你好"),
    ]
    rec = TaskRecord(goal="记事本写字", status=TaskStatus.RUNNING, completed_steps=1, total_steps=2)
    tm._running_flag = True
    tm._active_task = rec
    tm._remaining_steps = list(steps[1:])

    reply = await tm.handle_user_input("到哪步了")
    assert answer_holder["text"] == reply

    barge_events: list[str] = []
    transcripts: list[str] = []
    recorder = AudioRecorder(
        AudioConfig(
            sample_rate=16000,
            block_ms=30,
            vad_endpoint_ms=150,
            vad_preroll_ms=60,
            vad_min_speech_ms=60,
            barge_in_threshold=0.022,
            barge_in_frames=3,
            echo_suppression_enabled=True,
            use_silero_vad=False,
        ),
        _EchoSeqASR(reply),
        on_barge_in=barge_events.append,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: True,
        playback_text_fn=lambda: answer_holder["text"],
    )
    t = np.arange(480, dtype=np.float32) / 16000.0
    speech = (0.07 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    quiet = np.zeros(480, dtype=np.float32)
    recorder._process_frame_once(quiet)
    for _ in range(3):
        recorder._process_frame_once(speech)
    for _ in range(7):
        recorder._process_frame_once(quiet)

    assert barge_events == []
    assert transcripts == []
    tm._running_flag = False


async def test_rewrite_replaces_instead_of_appending(tmp_path: Path) -> None:
    field_state = {"text": "", "selected": "0"}
    events: list[str] = []
    ex, _get_clip, _set_clip, clip_state = _make_type_executor(field_state, events)

    async def _fast_sleep(_s: float, token=None) -> bool:
        return True

    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=_set_clip),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fast_sleep),
    ):
        r1 = await ex.execute(GUIAction(action=ActionType.TYPE, target="note_box", text="hello"))
        r2 = await ex.execute(GUIAction(action=ActionType.TYPE, target="note_box", text="world"))

    assert r1.ok and r1.data["verify_state"] == "complete"
    assert r2.ok and r2.data["verify_state"] == "complete"
    assert field_state["text"] == "world"
    assert "hk:ctrl+a" in events
    assert not any("enter" in e.lower() for e in events)
    assert clip_state["text"] == "USER_CLIP"


async def test_foreign_text_protected_by_confirm(tmp_path: Path) -> None:
    field_state = {"text": "我自己打的字", "selected": "0"}
    events: list[str] = []
    ex, _get_clip, _set_clip, clip_state = _make_type_executor(field_state, events)

    async def _fast_sleep(_s: float, token=None) -> bool:
        return True

    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=_set_clip),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fast_sleep),
    ):
        blocked = await ex.execute(GUIAction(action=ActionType.TYPE, target="note_box", text="新文字"))
        assert not blocked.ok
        assert blocked.needs_confirm is True
        assert blocked.confirm_prompt == "输入框里有你自己打的内容，要我替换吗？"
        assert events == []
        assert field_state["text"] == "我自己打的字"

        replaced = await ex.execute(
            GUIAction(action=ActionType.TYPE, target="note_box", text="新文字"),
            ExecutionContext(approved_high_risk=True),
        )

    assert replaced.ok
    assert replaced.data["verify_state"] == "complete"
    assert field_state["text"] == "新文字"
    assert clip_state["text"] == "USER_CLIP"


async def test_type_partial_requires_separate_confirm(tmp_path: Path) -> None:
    field_state = {"text": "", "selected": "0"}
    events: list[str] = []
    ex, _get_clip, _set_clip, _clip_state = _make_type_executor(
        field_state,
        events,
        return_readback="晚上一起",
    )

    async def _fast_sleep(_s: float, token=None) -> bool:
        return True

    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=_set_clip),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fast_sleep),
    ):
        res = await ex.execute(GUIAction(action=ActionType.TYPE, target="note_box", text="晚上一起吃饭"))

    assert not res.ok
    assert res.needs_confirm is True
    assert res.data["verify_state"] == "partial"
    assert "补全" in res.confirm_prompt
    assert events.count("hk:ctrl+v") == 1


async def test_type_mismatch_retries_once_then_stops(tmp_path: Path) -> None:
    field_state = {"text": "", "selected": "0"}
    events: list[str] = []
    ex, _get_clip, _set_clip, _clip_state = _make_type_executor(
        field_state,
        events,
        return_readback="错误内容",
    )

    async def _fast_sleep(_s: float, token=None) -> bool:
        return True

    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=_set_clip),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fast_sleep),
    ):
        res = await ex.execute(GUIAction(action=ActionType.TYPE, target="note_box", text="期望内容"))

    assert not res.ok
    assert res.data["verify_state"] == "mismatch"
    assert events.count("hk:ctrl+v") == 2
    assert "已重试1次" in res.error
