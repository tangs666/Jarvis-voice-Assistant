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


async def test_clipboard_unreadable_empty_box_no_foreign_confirm_and_no_mismatch(tmp_path: Path) -> None:
    clip_state = {"text": "用户原有剪贴板内容"}
    hotkeys: list[str] = []

    def _get_clip():
        return clip_state["text"]

    def _set_clip(val: str) -> bool:
        clip_state["text"] = val
        return True

    def _hotkey(combo: str):
        hotkeys.append(combo)
        # Simulate control where Ctrl+C copies nothing (clipboard stays at sentinel)
        return True, "ok"

    desktop = MagicMock()
    desktop.send_hotkey.side_effect = _hotkey
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1001, title="记事本", process="notepad.exe", pid=42)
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
    ex._is_real_win32_window = lambda _w: True  # type: ignore[method-assign]
    ex._read_uia_input_value = lambda _w: None  # type: ignore[method-assign]
    ex._read_ocr_input_value = lambda _w: None  # type: ignore[method-assign]

    async def _fast_sleep(_s: float, token=None) -> bool:
        return True

    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=_set_clip),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fast_sleep),
    ):
        # Probe directly returns None (never returns old clipboard text) and restores user clipboard
        probed = await ex._read_clipboard_input_value(
            WindowMeta(hwnd=1001, title="记事本", process="notepad.exe", pid=42),
            ctx=ExecutionContext(),
        )
        assert probed is None
        assert clip_state["text"] == "用户原有剪贴板内容"

        # Full TYPE on empty/unreadable box must NOT trigger foreign-text confirm and must NOT fail as mismatch
        res = await ex.execute(GUIAction(action=ActionType.TYPE, target="empty_box", text="你好世界"))

    assert res.ok is True
    assert res.needs_confirm is False
    assert res.data["verify_state"] == "uncertain"
    assert res.data["degraded"] is True
    assert clip_state["text"] == "用户原有剪贴板内容"
    assert "ctrl+v" in hotkeys


def test_ocr_reads_only_focused_control_rect_or_uncertain() -> None:
    from types import SimpleNamespace

    from PIL import Image

    from jarvis.gui_agent.models import ScreenObservation

    desktop = MagicMock()
    sensor = MagicMock()
    win = WindowMeta(hwnd=1001, title="记事本", process="notepad.exe", pid=42, rect=(0, 0, 800, 600))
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
    ex._is_real_win32_window = lambda _w: True  # type: ignore[method-assign]

    # Case A: Cannot determine focused control rect -> returns None (must degrade to uncertain)
    ex._get_focused_control_rect = lambda _w: None  # type: ignore[method-assign]
    assert ex._read_ocr_input_value(win) is None
    sensor.observe.assert_not_called()
    sensor.capture_screen_pil.assert_not_called()

    # Case B: Focused control rect exists -> crops that region and runs OCR on it
    ex._get_focused_control_rect = lambda _w: (100, 200, 400, 260)  # type: ignore[method-assign]
    dummy_img = Image.new("RGB", (300, 60), (0, 0, 0))
    sensor.capture_screen_pil.return_value = dummy_img
    with patch(
        "jarvis.gui_agent.executor.action_executor.ocr_pil_image",
        return_value=[SimpleNamespace(text="框内文字", x=10, y=10, w=80, h=20)],
    ):
        assert ex._read_ocr_input_value(win) == "框内文字"
    sensor.capture_screen_pil.assert_called_once_with(region=(100, 200, 400, 260))

    # Case C: Cropped OCR unavailable -> filters observe().ocr_lines strictly by focused rect
    sensor.capture_screen_pil.return_value = None
    sensor.observe.return_value = ScreenObservation(
        active_window=win,
        ocr_lines=[
            {"text": "顶栏无关文字", "x": 10, "y": 10, "w": 120, "h": 20},
            {"text": "焦点框内容", "x": 120, "y": 210, "w": 120, "h": 30},
        ],
    )
    assert ex._read_ocr_input_value(win) == "焦点框内容"


def test_uia_read_returns_none_when_focus_belongs_to_other_window() -> None:
    import sys
    from types import SimpleNamespace

    desktop = MagicMock()
    sensor = MagicMock()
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
    ex._is_real_win32_window = lambda _w: True  # type: ignore[method-assign]
    target_win = WindowMeta(hwnd=1001, title="记事本", process="notepad.exe", pid=42)

    foreign_ctrl = SimpleNamespace(
        IsPassword=False,
        ProcessId=999,
        NativeWindowHandle=2002,
        GetValuePattern=lambda: SimpleNamespace(Value="别的窗口文本"),
    )
    fake_auto = SimpleNamespace(GetFocusedControl=lambda: foreign_ctrl)

    with (
        patch.dict(sys.modules, {"uiautomation": fake_auto}),
        patch("ctypes.windll.user32.GetAncestor", return_value=2002),
    ):
        assert ex._read_uia_input_value(target_win) is None


async def test_multistep_plan_continues_remaining_steps_after_replace_confirm(tmp_path: Path) -> None:
    spoken: list[str] = []
    tm = _make_manager(tmp_path, speak_fn=spoken.append)
    tm.sensor.get_active_window_meta.return_value = WindowMeta(hwnd=3003, title="记事本", process="notepad.exe")
    tm.sensor.check_sensitive_block.return_value = (False, "")
    tm.sensor.observe.return_value = None

    field_state = {"text": "手打旧文字", "selected": "0"}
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

    tm.desktop.send_hotkey.side_effect = _hk

    async def _fake_read(active_win, *, ctx, include_ocr=False):
        return field_state["text"], "uia"

    tm.executor._read_input_text = _fake_read  # type: ignore[method-assign]

    async def _fast_sleep(_s: float, token=None) -> bool:
        return True

    plan = ActionPlan(
        goal="替换文字并播报完成",
        steps=[
            GUIAction(action=ActionType.TYPE, target="editor", text="新内容"),
            GUIAction(action=ActionType.SPEAK, text="后续步骤已执行"),
        ],
        source="deterministic",
    )
    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=lambda: clip_state["text"]),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=lambda v: (clip_state.__setitem__("text", v) or True)),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fast_sleep),
    ):
        prompt = await tm._run_steps_plan(plan)
        assert prompt == "输入框里有你自己打的内容，要我替换吗？"
        assert field_state["text"] == "手打旧文字"
        assert tm._active_task is not None
        assert tm._active_task.completed_steps == 0

        final_reply = await tm.handle_user_input("替换")

    assert field_state["text"] == "新内容"
    assert "后续步骤已执行" in final_reply
    assert any("后续步骤已执行" in s for s in spoken)
    assert tm._active_task.completed_steps == 2
    assert tm._active_task.status == TaskStatus.COMPLETED


async def test_progress_reply_includes_recent_multiple_steps(tmp_path: Path) -> None:
    from jarvis.gui_agent.models import StepExecutionResult

    spoken: list[str] = []
    tm = _make_manager(tmp_path, speak_fn=spoken.append)
    steps = [
        GUIAction(action=ActionType.OPEN_APP, target="微信"),
        GUIAction(action=ActionType.FOCUS_WINDOW, target="微信"),
        GUIAction(action=ActionType.TYPE, text="你好"),
        GUIAction(action=ActionType.SPEAK, text="完成"),
    ]
    plan = ActionPlan(goal="多步任务", steps=steps, source="deterministic")
    rec = TaskRecord(goal=plan.goal, status=TaskStatus.RUNNING, plan=plan, completed_steps=3, total_steps=4)
    tm._running_flag = True
    tm._active_task = rec
    tm._remaining_steps = list(steps[3:])
    tm.logger.log_step(rec.task_id, 0, steps[0], StepExecutionResult(ok=True, action="open_app", summary="微信已打开"))
    tm.logger.log_step(rec.task_id, 1, steps[1], StepExecutionResult(ok=True, action="focus_window", summary="窗口已置前"))
    tm.logger.log_step(rec.task_id, 2, steps[2], StepExecutionResult(ok=True, action="type", summary="草稿已填入"))

    reply = await tm.handle_user_input("到哪了")
    assert "微信已打开" in reply
    assert "窗口已置前" in reply
    assert "草稿已填入" in reply
    assert spoken == [reply]
    tm._running_flag = False


async def test_progress_query_keeps_hold_until_playback_ends(tmp_path: Path) -> None:
    playing = {"active": False}

    def _speak_starts_playback(_text: str) -> None:
        playing["active"] = True

    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=MagicMock(),
        sensor=MagicMock(),
        browser_cdp=MagicMock(),
        speak_fn=_speak_starts_playback,
        is_playing_fn=lambda: playing["active"],
    )
    tm._running_flag = True
    tm._active_task = TaskRecord(goal="测试任务", status=TaskStatus.RUNNING, completed_steps=1, total_steps=3)
    tm._remaining_steps = [GUIAction(action=ActionType.SPEAK, text="下一步")]

    await tm.handle_user_input("做到哪了")
    assert playing["active"] is True

    waiter = asyncio.create_task(tm._wait_for_speech_hold())
    await asyncio.sleep(0.15)
    assert not waiter.done(), "Next step must stay held while progress reply is playing"

    # Playback ends -> hold releases after the 0.35s grace period
    playing["active"] = False
    tm.notify_reply_playback_ended()
    await asyncio.wait_for(waiter, timeout=1.0)
    tm._running_flag = False


async def test_progress_query_keeps_hold_when_tts_starts_after_1s(tmp_path: Path) -> None:
    from jarvis.core.state import JarvisState

    playing = {"active": False}
    sm = StateMachine()
    cfg = AppConfig()
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=sm,
        desktop=MagicMock(),
        sensor=MagicMock(),
        browser_cdp=MagicMock(),
        speak_fn=lambda _text: None,
        is_playing_fn=lambda: playing["active"] or sm.state == JarvisState.SPEAKING,
    )
    assert 2.5 <= tm._progress_reply_start_timeout_s <= 3.0
    tm._running_flag = True
    tm._active_task = TaskRecord(goal="测试延迟开播", status=TaskStatus.RUNNING, completed_steps=1, total_steps=3)
    tm._remaining_steps = [GUIAction(action=ActionType.SPEAK, text="下一步")]

    await tm.handle_user_input("到哪了")
    waiter = asyncio.create_task(tm._wait_for_speech_hold())

    # Before 1s: TTS has not started yet, hold MUST remain active
    await asyncio.sleep(0.8)
    assert not waiter.done(), "Hold dropped before delayed TTS started"

    # At 1.0s: TTS enters SPEAKING state (even while player.is_playing is still False)
    await asyncio.sleep(0.2)
    sm.transition(JarvisState.SPEAKING, "进度播报中")
    await asyncio.sleep(0.2)
    assert not waiter.done(), "Hold must stay active while state_machine is SPEAKING"

    # Playback ends -> hold releases
    sm.transition(JarvisState.IDLE)
    tm.notify_reply_playback_ended()
    await asyncio.wait_for(waiter, timeout=1.0)
    tm._running_flag = False
