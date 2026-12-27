"""Unit tests for v8.2 fixes (code + unit tests only, zero live desktop actions):
1. Final transcript suffix/duplicate dedup (<=3s) + single-char confirmation whitelist
   in both AudioRecorder and JarvisOrchestrator.submit_user_input.
2. Multi-segment AudioPlayer echo reference (>=0.8s retention) + 3-condition barge-in gate
   + queue narrator prompt never interrupts active task.
3. Traceable pause reasons (token.reason propagation, steps.jsonl data.paused_reason,
   unified Chinese mapping, MouseTakeoverMonitor sustained threshold & window-switch guard).
4. Input verification failure diagnostics (ocr_observed + crop_screenshot_path in steps.jsonl)
   and retry pre-check preventing duplicate Ctrl+V pastes.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from jarvis.audio.player import AudioPlayer
from jarvis.audio.recorder import AudioRecorder
from jarvis.config import AudioConfig, load_config
from jarvis.core.cancellation import CancellationToken
from jarvis.core.events import EventBus
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.core.state import StateMachine
from jarvis.gui_agent.audit import StepLogger
from jarvis.gui_agent.executor import ChatAdapter
from jarvis.gui_agent.models import ActionType, GUIAction, StepExecutionResult, WindowMeta
from jarvis.gui_agent.safety import MouseTakeoverMonitor
from jarvis.gui_agent.task_manager import GUITaskManager, format_pause_reason, is_confirm_whitelist_utterance
from jarvis.memory.store import MemoryStore


class _MockProbeASR:
    def __init__(self, partial: str, final: str = "") -> None:
        self.partial = partial
        self.final = final or partial
        self.last_partial_stable = False

    @property
    def name(self) -> str:
        return "mock_probe"

    @property
    def supports_streaming_partial(self) -> bool:
        return True

    def feed_partial(self, audio: np.ndarray, sample_rate: int = 16000, channel: str = "utt") -> str:
        return self.partial

    def reset_stream(self, channel: str = "utt") -> None:
        return None

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self.final


# ---------- 1. Final transcript dedup & single-char whitelist ----------


def test_recorder_drops_trailing_fragment_and_non_whitelist_single_char() -> None:
    cfg = AudioConfig(use_silero_vad=False)
    transcripts: list[str] = []
    logs: list[str] = []
    pending_confirm = {"active": False}
    rec = AudioRecorder(
        cfg,
        _MockProbeASR("在当前QQ页面发送你真帅。"),
        on_transcript=transcripts.append,
        on_log=lambda m, lvl: logs.append(m),
        has_pending_confirm_fn=lambda: pending_confirm["active"],
    )

    audio = np.ones(4800, dtype=np.float32) * 0.05
    rec._finish_utterance(audio)
    assert transcripts == ["在当前QQ页面发送你真帅。"]

    # Trailing fragment "真。" within 3s -> dropped and logged!
    rec.asr = _MockProbeASR("真。")
    rec._finish_utterance(audio)
    assert transcripts == ["在当前QQ页面发送你真帅。"]
    assert any("忽略" in lg for lg in logs)

    # Suffix "真帅。" within 3s -> dropped as duplicate fragment!
    rec.asr = _MockProbeASR("真帅。")
    rec._finish_utterance(audio)
    assert transcripts == ["在当前QQ页面发送你真帅。"]
    assert any("忽略重复语音残片" in lg for lg in logs)

    # Explicit confirmation reply "发送" when confirm is pending -> ALLOWED!
    pending_confirm["active"] = True
    rec.asr = _MockProbeASR("发送")
    rec._finish_utterance(audio)
    assert transcripts == ["在当前QQ页面发送你真帅。", "发送"]

    # Non-whitelist single char "呃" / pure punct "。" -> dropped even outside 3s window!
    rec._last_submitted_ts = time.monotonic() - 10.0
    for noise in ("呃", "。", "？"):
        rec.asr = _MockProbeASR(noise)
        rec._finish_utterance(audio)
    assert transcripts == ["在当前QQ页面发送你真帅。", "发送"]

    # Whitelist single-char confirmation words -> allowed!
    for word in ("对", "是", "好", "嗯", "不", "发", "取消", "清空"):
        assert is_confirm_whitelist_utterance(word) is True
        rec._last_submitted_ts = time.monotonic() - 10.0
        rec.asr = _MockProbeASR(word)
        rec._finish_utterance(audio)
    assert len(transcripts) == 2 + 8


def test_orchestrator_submit_user_input_dedup_and_single_char_guard(tmp_path: Path) -> None:
    cfg = load_config()
    cfg.tts.engine = "disabled"
    cfg.asr.engine = "disabled"
    mem = MemoryStore(tmp_path / "test.db")
    orch = JarvisOrchestrator(cfg, memory_store=mem, enable_audio_hardware=False)
    try:
        with patch.object(orch, "process_turn", return_value="ok"):
            # Single-char non-whitelist with no pending confirm -> ignored, NOT saved in DB!
            assert orch.submit_user_input("真。") is None
            assert orch.submit_user_input("。") is None
            assert mem.get_recent_messages(orch.session.id, limit=10) == []

            # Duplicate within 2s -> processed only once!
            t1 = orch.submit_user_input("打开记事本", speak_reply=False)
            t2 = orch.submit_user_input("打开记事本", speak_reply=False)
            assert t1 is not None and t2 is None
            msgs = mem.get_recent_messages(orch.session.id, limit=10)
            assert [m.content for m in msgs if m.role == "user"] == ["打开记事本"]
    finally:
        orch.stop()


# ---------- 2. Multi-segment echo reference & 3-condition barge-in ----------


def test_player_retains_two_recent_segments_and_recorder_blocks_echo() -> None:
    player = AudioPlayer()
    player.register_text("开始：在当前QQ页面发送你真帅，确认发送吗？")
    player.register_text("先排队，做完这个就办")
    segs = player.recent_playback_texts
    assert len(segs) == 2
    assert "开始：在当前QQ页面发送你真帅，确认发送吗？" in segs
    assert "先排队，做完这个就办" in segs

    sr = 16000
    block = 480
    t = np.arange(block, dtype=np.float32) / sr
    quiet = 0.004 * np.sin(2 * np.pi * 300.0 * t)   # rms ~0.0028 < thr 0.028
    loud = 0.08 * np.sin(2 * np.pi * 300.0 * t)     # rms ~0.0566 > thr 0.028
    cfg = AudioConfig(
        sample_rate=sr,
        block_ms=30,
        barge_in_threshold=0.028,
        barge_in_frames=3,
        echo_suppression_enabled=True,
        barge_in_min_chars=4,
        use_silero_vad=False,
    )

    # Low-RMS cross-segment echo partial -> MUST NOT trigger barge-in!
    reasons: list[str] = []
    logs: list[str] = []
    rec = AudioRecorder(
        cfg,
        _MockProbeASR("开始在当前页面发送你先排队做完这个就重视"),
        on_barge_in=reasons.append,
        on_log=lambda m, lvl: logs.append(m),
        is_speaking_fn=lambda: True,
        playback_text_fn=lambda: player.playback_text,
        playback_texts_fn=lambda: player.recent_playback_texts,
    )
    for _ in range(4):
        rec._process_frame_once(quiet)
    assert reasons == []
    assert any("忽略回声候选" in lg for lg in logs)

    # Low-RMS non-echo speech (energy NOT above threshold) -> MUST NOT trigger barge-in!
    rec.asr = _MockProbeASR("打开记事本写会议纪要")
    for _ in range(4):
        rec._process_frame_once(quiet)
    assert reasons == []
    assert any("能量未过阈" in lg for lg in logs)

    # High-RMS echo overlapping segment 2 -> MUST NOT trigger barge-in!
    rec.asr = _MockProbeASR("先排队做完这个就办")
    for _ in range(4):
        rec._process_frame_once(loud)
    assert reasons == []

    # High-RMS non-echo genuine 4+ char speech across 2 frames -> triggers ONCE!
    rec._clear_playback_capture()
    rec.asr = _MockProbeASR("打开浏览器搜索天气")
    rec._process_frame_once(loud)
    assert reasons == []
    rec._process_frame_once(loud)
    assert reasons == ["voice_barge_in"]


async def test_queue_prompt_does_not_interrupt_running_task() -> None:
    cfg = load_config()
    cfg.gui_agent.mouse_takeover_enabled = False
    spoken: list[str] = []
    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=MagicMock(),
        speak_fn=spoken.append,
    )
    tok = CancellationToken()
    tm._running_flag = True
    tm._active_token = tok

    reply = await tm.handle_user_input("打开记事本")
    assert reply == "先排队，做完这个就办"
    assert tok.is_cancelled is False
    assert tm.emergency_stop.is_stopped is False
    assert tm.queue_size == 1
    assert any("先排队" in s for s in spoken)


# ---------- 3. Traceable pause reasons & MouseTakeoverMonitor tuning ----------


def test_format_pause_reason_and_step_logger_persists_data(tmp_path: Path) -> None:
    assert format_pause_reason("user_pause") == "已暂停（界面操作）"
    assert format_pause_reason("orb_click") == "已暂停（界面操作）"
    assert format_pause_reason("hotkey_stop") == "已暂停（急停热键）"
    assert format_pause_reason("mouse_takeover") == "已暂停，你接管了"
    assert format_pause_reason("voice_barge_in") == "已暂停（检测到你的插话）"
    assert format_pause_reason("voice_keyword:停") == "已暂停（检测到你的插话）"

    logger = StepLogger(log_dir=tmp_path)
    action = GUIAction(action=ActionType.CHAT_DRAFT, app="qq", text="你真帅")
    res_paused = StepExecutionResult(
        ok=False,
        action="chat_draft",
        paused=True,
        error="已暂停（检测到你的插话）",
        data={"paused_reason": "已暂停（检测到你的插话）"},
    )
    logger.log_step("task_p", 0, action, res_paused, attempt=2)
    raw_lines = (tmp_path / "task_p" / "steps.jsonl").read_text(encoding="utf-8").splitlines()
    obj = json.loads(raw_lines[0])
    assert obj["data"]["paused_reason"] == "已暂停（检测到你的插话）"


async def test_chat_adapter_propagates_token_pause_reason(tmp_path: Path) -> None:
    desktop = MagicMock()
    win = WindowMeta(hwnd=123, title="QQ", process="QQ.exe", rect=(100, 0, 1380, 900))
    desktop.find_window.return_value = win
    desktop.focus_window.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.read_uia_controls.return_value = []
    adapter = ChatAdapter(desktop, MagicMock(), sensor, screenshot_dir=tmp_path)

    tok = CancellationToken()
    tok.cancel("已暂停（检测到你的插话）")
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window", return_value=MagicMock(is_login_window=False, input_box_xy=(900, 760), chat_partner="我的手机")),
    ):
        res = await adapter.draft_message("qq", "", "你真帅", token=tok)
    assert res.paused is True
    assert res.error == "已暂停（检测到你的插话）"
    assert res.data["paused_reason"] == "已暂停（检测到你的插话）"


def test_mouse_takeover_ignores_window_switch_and_small_moves() -> None:
    pos = [100, 100]
    fg = [1001]
    events: list[str] = []
    mon = MouseTakeoverMonitor(
        threshold_px=80,
        poll_interval_s=0.05,
        min_sustained_polls=4,
        on_takeover=events.append,
        cursor_pos_fn=lambda: (pos[0], pos[1]),
        foreground_hwnd_fn=lambda: fg[0],
    )
    mon._suppress_until = time.monotonic() - 1.0
    assert mon.check_once() is False

    # Small casual moves (40px x 5) MUST NOT trigger
    for _ in range(5):
        pos[0] += 40
        assert mon.check_once() is False
    assert events == []

    # Brief 2-poll move (90px x 2) below min_sustained_polls=4 MUST NOT trigger
    for _ in range(2):
        pos[0] += 90
        assert mon.check_once() is False
    assert events == []

    # Large move while switching foreground window (1001 -> 2002) MUST NOT trigger
    fg[0] = 2002
    pos[0] += 400
    assert mon.check_once() is False
    assert events == []

    # Sustained 4-poll large sweep on same window -> triggers!
    mon._suppress_until = time.monotonic() - 1.0
    for i in range(4):
        pos[0] += 95
        triggered = mon.check_once()
        assert triggered is (i == 3)
    assert events == ["已暂停，你接管了"]


# ---------- 4. Verification failure diagnostics & retry idempotency ----------


async def test_chat_draft_logs_crop_and_ocr_and_skips_duplicate_paste_on_retry(tmp_path: Path) -> None:
    desktop = MagicMock()
    win = WindowMeta(hwnd=555, title="QQ", process="QQ.exe", rect=(1280, 0, 2577, 1602))
    desktop.find_window.return_value = win
    desktop.focus_window.return_value = (True, "ok")
    desktop.mouse_action.return_value = (True, "ok")
    desktop.send_hotkey.return_value = (True, "ok")

    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.read_uia_controls.return_value = []
    sensor.check_sensitive_input_context.return_value = (False, "")

    shot_dir = tmp_path / "shots"
    fake_crop = str(shot_dir / "crop.png")
    adapter = ChatAdapter(desktop, MagicMock(), sensor, screenshot_dir=shot_dir)
    logger = StepLogger(log_dir=tmp_path / "logs")

    # Attempt 1: pastes once, OCR misses twice -> saves crop screenshot & ocr_observed to steps.jsonl
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch.object(adapter, "_read_focused_edit_value", return_value=None),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window", return_value=MagicMock(is_login_window=False, input_box_xy=(2186, 1426), chat_partner="我的手机")),
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(False, "模糊识别文本")),
        patch("jarvis.gui_agent.executor.chat_adapter.save_input_box_crop", return_value=fake_crop),
    ):
        r1 = await adapter.draft_message("qq", "", "你真帅", is_retry=False)

    assert r1.ok is False
    assert r1.data["ocr_observed"] == "模糊识别文本"
    assert r1.data["crop_screenshot_path"] == fake_crop
    paste_count_1 = [c.args[0] for c in desktop.send_hotkey.call_args_list].count("ctrl+v")
    assert paste_count_1 == 1

    logger.log_step("t_diag", 0, GUIAction(action=ActionType.CHAT_DRAFT, app="qq", text="你真帅"), r1, attempt=1)
    logged = json.loads((tmp_path / "logs" / "t_diag" / "steps.jsonl").read_text(encoding="utf-8").strip())
    assert logged["data"]["ocr_observed"] == "模糊识别文本"
    assert logged["data"]["crop_screenshot_path"] == fake_crop

    # Attempt 2 (retry): re-inspects and sees "你真帅" already in box -> SUCCEEDS with NO second ctrl+v!
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch.object(adapter, "_read_focused_edit_value", return_value=None),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window", return_value=MagicMock(is_login_window=False, input_box_xy=(2186, 1426), chat_partner="我的手机")),
        patch("jarvis.gui_agent.executor.chat_adapter.verify_input_box_contains", return_value=(True, "你真帅")),
    ):
        r2 = await adapter.draft_message("qq", "", "你真帅", is_retry=True)

    assert r2.ok is True
    assert r2.data["verified"] is True
    assert r2.data["reused_existing_input"] is True
    paste_count_2 = [c.args[0] for c in desktop.send_hotkey.call_args_list].count("ctrl+v")
    assert paste_count_2 == 1  # MUST NOT paste twice!
