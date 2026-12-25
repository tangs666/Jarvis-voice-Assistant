"""Stage 1 full-duplex streaming perception, dual-threshold endpointing, echo guard, and latency ledger tests."""

from __future__ import annotations

import json
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from jarvis.audio.asr import ASREngine, SenseVoiceASR, create_asr_engine
from jarvis.audio.recorder import AudioRecorder, is_tts_echo
from jarvis.config import ASRConfig, AudioConfig, PROJECT_ROOT
from jarvis.core.events import EventBus, EventType
from jarvis.core.latency import LatencyLedger


def _make_fake_sense_voice(decode_fn: Any, *, min_partial_seconds: float = 1.2) -> SenseVoiceASR:
    """Create a SenseVoiceASR instance without loading ONNX weights for unit tests."""
    asr = object.__new__(SenseVoiceASR)
    asr._language = "zh"
    asr._recognizer = None
    asr.last_emotion = ""
    asr._init_partial_state()
    asr._min_partial_seconds = min_partial_seconds
    asr._decode = decode_fn  # type: ignore[method-assign]
    return asr


def _speech_and_quiet(block: int = 480, amp: float = 0.12) -> tuple[np.ndarray, np.ndarray]:
    t = np.arange(block, dtype=np.float32) / 16000.0
    speech = (amp * np.sin(2.0 * np.pi * 320.0 * t)).astype(np.float32)
    quiet = np.zeros(block, dtype=np.float32)
    return speech, quiet


class _FixedPartialASR(ASREngine):
    def __init__(self, partials: list[str] | str, final: str = "打开浏览器", *, stable: bool = True) -> None:
        self._partials = [partials] if isinstance(partials, str) else list(partials)
        self._idx = 0
        self._final = final
        self._stable = stable
        self.reset_channels: list[str] = []
        self.feed_channels: list[str] = []

    @property
    def name(self) -> str:
        return "fixed_partial"

    @property
    def supports_streaming_partial(self) -> bool:
        return True

    @property
    def last_partial_stable(self) -> bool:
        return self._stable

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self._final

    def feed_partial(self, audio: np.ndarray, sample_rate: int = 16000, *, channel: str = "utt") -> str:
        self.feed_channels.append(channel)
        if not self._partials:
            return ""
        val = self._partials[min(self._idx, len(self._partials) - 1)]
        if self._idx < len(self._partials) - 1:
            self._idx += 1
        return val

    def reset_stream(self, channel: str = "utt") -> None:
        self.reset_channels.append(channel)


def _fast_cfg(**overrides: Any) -> AudioConfig:
    params: dict[str, Any] = {
        "sample_rate": 16000,
        "block_ms": 30,
        "vad_endpoint_ms": 150,
        "vad_max_wait_ms": 850,
        "vad_preroll_ms": 30,
        "vad_min_speech_ms": 40,
        "vad_min_threshold": 0.01,
        "use_silero_vad": False,
    }
    params.update(overrides)
    return AudioConfig(**params)


def test_partial_not_emitted_below_min_buffer() -> None:
    calls = 0

    def _decode(pcm: np.ndarray, sample_rate: int = 16000) -> str:
        nonlocal calls
        calls += 1
        return "开饭时间"

    asr = _make_fake_sense_voice(_decode, min_partial_seconds=1.2)
    emitted: list[tuple[str, bool]] = []
    rec = AudioRecorder(
        _fast_cfg(vad_endpoint_ms=300),
        asr,
        on_partial=lambda t, s: emitted.append((t, s)),
        is_speaking_fn=lambda: False,
    )
    speech, _quiet = _speech_and_quiet(480)
    # Feed 1.0s (< 1.2s minimum buffer threshold) = 33 * 30ms = 0.99s
    for _ in range(33):
        rec._process_frame_once(speech)

    assert calls == 0
    assert emitted == []


def test_partial_filters_single_char_junk() -> None:
    outputs = iter(["。", "太。", "开饭时间"])
    asr = _make_fake_sense_voice(lambda pcm, sample_rate=16000: next(outputs), min_partial_seconds=1.2)
    emitted: list[str] = []

    pcm = np.full(16000, 0.05, dtype=np.float32)
    assert asr.feed_partial(pcm, 16000, channel="utt") == ""
    # Now >= 1.2s
    r1 = asr.feed_partial(np.full(4800, 0.05, dtype=np.float32), 16000, channel="utt")
    asr._last_decode_ts = 0.0
    r2 = asr.feed_partial(np.full(480, 0.05, dtype=np.float32), 16000, channel="utt")
    asr._last_decode_ts = 0.0
    r3 = asr.feed_partial(np.full(480, 0.05, dtype=np.float32), 16000, channel="utt")
    emitted.extend([r1, r2, r3])

    assert r1 == ""
    assert r2 == ""
    assert r3 == "开饭时间"
    assert emitted == ["", "", "开饭时间"]


def test_partial_stable_flag() -> None:
    seq = iter(["开饭时间", "开饭时间早上", "早上9点", "开饭"])
    asr = _make_fake_sense_voice(lambda pcm, sample_rate=16000: next(seq), min_partial_seconds=0.1)
    chunk = np.full(3200, 0.05, dtype=np.float32)

    assert asr.feed_partial(chunk, 16000, channel="utt") == "开饭时间"
    assert asr.last_partial_stable is False

    asr._last_decode_ts = 0.0
    assert asr.feed_partial(chunk, 16000, channel="utt") == "开饭时间早上"
    assert asr.last_partial_stable is True

    asr._last_decode_ts = 0.0
    assert asr.feed_partial(chunk, 16000, channel="utt") == "早上9点"
    assert asr.last_partial_stable is False

    asr._last_decode_ts = 0.0
    assert asr.feed_partial(chunk, 16000, channel="utt") == "开饭"
    assert asr.last_partial_stable is False


def test_partial_skips_when_recognizer_busy() -> None:
    decode_calls = 0

    def _decode(pcm: np.ndarray, sample_rate: int = 16000) -> str:
        nonlocal decode_calls
        decode_calls += 1
        return "不应该执行"

    asr = _make_fake_sense_voice(_decode, min_partial_seconds=0.1)
    asr._last_partial_text = "上一句缓存"
    held = threading.Event()
    release = threading.Event()

    def _hold_lock() -> None:
        with asr._lock:
            held.set()
            release.wait(2.0)

    t = threading.Thread(target=_hold_lock, daemon=True)
    t.start()
    assert held.wait(1.0)
    try:
        t0 = time.perf_counter()
        result = asr.feed_partial(np.full(3200, 0.05, dtype=np.float32), 16000, channel="utt")
        dt_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        release.set()
        t.join(timeout=1.0)

    assert result == "上一句缓存"
    assert decode_calls == 0
    assert dt_ms < 50.0


def test_partial_interval_adapts() -> None:
    delays = iter([0.25, 0.01])

    def _decode(pcm: np.ndarray, sample_rate: int = 16000) -> str:
        time.sleep(next(delays))
        return "开饭时间"

    asr = _make_fake_sense_voice(_decode, min_partial_seconds=0.1)
    chunk = np.full(3200, 0.05, dtype=np.float32)

    asr.feed_partial(chunk, 16000, channel="utt")
    assert asr._interval == 0.45

    asr._last_decode_ts = 0.0
    asr.feed_partial(chunk, 16000, channel="utt")
    assert asr._interval == 0.30


def test_utt_probe_buffers_isolated() -> None:
    seen_lengths: list[int] = []

    def _decode(pcm: np.ndarray, sample_rate: int = 16000) -> str:
        seen_lengths.append(int(pcm.size))
        return "探测回声文本"

    asr = _make_fake_sense_voice(_decode, min_partial_seconds=1.2)
    # Feed 3.0s on probe channel -> triggers decode
    probe_out = asr.feed_partial(np.full(48000, 0.05, dtype=np.float32), 16000, channel="probe")
    assert probe_out == "探测回声文本"
    assert len(seen_lengths) == 1

    # Feed 0.5s on utt channel -> must start from 0 and NOT inherit probe buffer or text
    utt_out = asr.feed_partial(np.full(8000, 0.05, dtype=np.float32), 16000, channel="utt")
    assert utt_out == ""
    assert len(seen_lengths) == 1
    assert asr._utt_buf.size == 8000
    assert asr._probe_buf.size == 48000

    # Resetting probe must leave utt untouched
    asr.reset_stream(channel="probe")
    assert asr._probe_buf.size == 0
    assert asr._probe_partial_text == ""
    assert asr._utt_buf.size == 8000

    # Resetting utt must leave newly fed probe untouched
    asr.feed_partial(np.full(3200, 0.05, dtype=np.float32), 16000, channel="probe")
    asr.reset_stream(channel="utt")
    assert asr._utt_buf.size == 0
    assert asr._probe_buf.size == 3200


def test_endpoint_complete_dispatches_immediately() -> None:
    transcripts: list[str] = []
    asr = _FixedPartialASR("打开浏览器", final="打开浏览器")
    rec = AudioRecorder(
        _fast_cfg(vad_endpoint_ms=150, vad_max_wait_ms=850),
        asr,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: False,
    )
    speech, quiet = _speech_and_quiet(480)
    for _ in range(4):
        rec._process_frame_once(speech)
    for _ in range(6):
        rec._process_frame_once(quiet)

    assert transcripts == ["打开浏览器"]
    assert rec._pending == []


def test_endpoint_incomplete_waits_max_then_merges() -> None:
    # (a) Timeout flushes the held incomplete utterance after vad_max_wait_ms
    received_audio: list[int] = []

    class _LenASR(_FixedPartialASR):
        def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
            received_audio.append(int(audio.size))
            return "把那个文件"

    rec_a = AudioRecorder(
        _fast_cfg(vad_endpoint_ms=150, vad_max_wait_ms=850),
        _LenASR("把那个文件"),
        is_speaking_fn=lambda: False,
    )
    speech, quiet = _speech_and_quiet(480)
    for _ in range(4):
        rec_a._process_frame_once(speech)
    for _ in range(6):
        rec_a._process_frame_once(quiet)

    assert received_audio == [], "Incomplete utterance must wait up to vad_max_wait_ms"
    assert len(rec_a._pending) == 1
    assert 0.7 <= (rec_a._pending_deadline - time.monotonic()) <= 0.9

    # Simulate reaching the max wait deadline
    rec_a._pending_deadline = time.monotonic() - 0.01
    rec_a._process_frame_once(quiet)
    assert len(received_audio) == 1
    assert rec_a._pending == []

    # (b) Continuing to speak before deadline merges both segments into one dispatch
    merged_lengths: list[int] = []

    class _MergeASR(_FixedPartialASR):
        def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
            merged_lengths.append(int(audio.size))
            return "把那个文件打开吧"

    asr_b = _MergeASR("把那个文件")
    rec_b = AudioRecorder(
        _fast_cfg(vad_endpoint_ms=150, vad_max_wait_ms=850),
        asr_b,
        is_speaking_fn=lambda: False,
    )
    for _ in range(4):
        rec_b._process_frame_once(speech)
    for _ in range(6):
        rec_b._process_frame_once(quiet)
    assert len(rec_b._pending) == 1
    first_len = int(rec_b._pending[0].size)

    # Second clause arrives before deadline and completes the sentence
    asr_b._partials = ["把那个文件打开吧"]
    asr_b._idx = 0
    for _ in range(4):
        rec_b._process_frame_once(speech)
    for _ in range(6):
        rec_b._process_frame_once(quiet)

    assert len(merged_lengths) == 1
    assert merged_lengths[0] > first_len
    assert rec_b._pending == []


def test_no_partial_short_utterance_not_delayed() -> None:
    transcripts: list[str] = []
    asr = _FixedPartialASR("", final="关闭窗口")
    rec = AudioRecorder(
        _fast_cfg(vad_endpoint_ms=150, vad_max_wait_ms=850),
        asr,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: False,
    )
    speech, quiet = _speech_and_quiet(480)
    # 0.8s short speech with empty partial -> must dispatch immediately on endpoint
    for _ in range(26):
        rec._process_frame_once(speech)
    for _ in range(6):
        rec._process_frame_once(quiet)

    assert transcripts == ["关闭窗口"]
    assert rec._pending == []


def test_echo_stop_word_bypasses_guard() -> None:
    kws = AudioConfig().interrupt_keywords
    # Even if playback reference literally contains the stop word, stop word must bypass echo guard
    assert is_tts_echo("停一下", "如果你需要可以对我说停一下", threshold=0.80, interrupt_keywords=kws) is False
    assert is_tts_echo("stop", "please say stop to pause", threshold=0.80, interrupt_keywords=kws) is False

    speaking = {"active": True}
    reasons: list[str] = []
    transcripts: list[str] = []

    def _interrupt(reason: str) -> None:
        reasons.append(reason)
        speaking["active"] = False

    # Partial path stop word during playback
    rec_partial = AudioRecorder(
        _fast_cfg(barge_in_threshold=0.022, barge_in_frames=3, echo_suppression_enabled=True),
        _FixedPartialASR("停一下", final="停一下"),
        on_barge_in=_interrupt,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: speaking["active"],
        playback_text_fn=lambda: "如果你需要可以对我说停一下",
    )
    speech, quiet = _speech_and_quiet(480, amp=0.06)
    rec_partial._process_frame_once(quiet)
    for _ in range(3):
        rec_partial._process_frame_once(speech)
    assert any(r.startswith("voice_keyword:") for r in reasons)
    assert speaking["active"] is False

    # Final path stop word during playback
    speaking["active"] = True
    reasons.clear()
    transcripts.clear()
    rec_final = AudioRecorder(
        _fast_cfg(barge_in_threshold=0.022, barge_in_frames=3, echo_suppression_enabled=True),
        _FixedPartialASR("", final="停一下"),
        on_barge_in=_interrupt,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: speaking["active"],
        playback_text_fn=lambda: "如果你需要可以对我说停一下",
    )
    rec_final._process_frame_once(quiet)
    for _ in range(3):
        rec_final._process_frame_once(speech)
    for _ in range(7):
        rec_final._process_frame_once(quiet)
    assert reasons == ["voice_stop:停一下"]
    assert transcripts == []


def test_echo_guard_active_after_playback() -> None:
    ref = "你好呀，我是贾维斯，正在为你播报。"
    transcripts: list[str] = []
    rec = AudioRecorder(
        _fast_cfg(echo_suppression_enabled=True),
        _FixedPartialASR("", final=ref),
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: False,
        playback_text_fn=lambda: ref,
    )
    speech, quiet = _speech_and_quiet(480)

    # Playback just ended 300ms ago (inside 500ms guard window) -> echo ignored
    rec._echo_protect_until = time.monotonic() + 0.20  # 300ms elapsed of 500ms window
    for _ in range(4):
        rec._process_frame_once(speech)
    for _ in range(6):
        rec._process_frame_once(quiet)
    assert transcripts == []

    # 600ms after playback ended (past 500ms guard window) -> same text accepted normally
    rec._echo_protect_until = time.monotonic() - 0.10
    for _ in range(4):
        rec._process_frame_once(speech)
    for _ in range(6):
        rec._process_frame_once(quiet)
    assert transcripts == [ref]


def test_latency_ledger_emits_all_fields() -> None:
    ledger = LatencyLedger()
    ledger.begin_turn(turn=7)
    base = 100.0
    ledger.mark("speech_start", base)
    ledger.mark("first_partial", base + 0.18)
    ledger.mark("speech_endpoint", base + 0.42)
    ledger.mark("asr_final", base + 0.56)
    ledger.mark("llm_first", base + 0.78)
    ledger.mark("tts_first_audio", base + 0.94)
    ledger.mark("playback_end", base + 1.85)

    bus = EventBus()
    logs: list[str] = []
    bus.subscribe(EventType.SYSTEM_LOG, lambda ev: logs.append(str(ev.payload.get("message", ""))))
    payload = ledger.format_log_payload()
    bus.log(json.dumps(payload, ensure_ascii=False), "INFO", turn_id=7)

    assert len(logs) == 1
    parsed = json.loads(logs[0])
    assert parsed["kind"] == "latency"
    assert parsed["turn"] == 7
    for key in ("first_partial_ms", "endpoint_ms", "asr_ms", "llm_first_ms", "tts_first_ms", "e2e_ms"):
        assert key in parsed
        assert parsed[key] > 0


def test_real_sense_voice_rolling_partial_produces_chinese_text() -> None:
    model_dir = PROJECT_ROOT / "models" / "sense-voice" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
    wav_path = model_dir / "test-zh.wav"
    if not (model_dir / "model.int8.onnx").is_file() or not wav_path.is_file():
        pytest.skip("Local SenseVoice model or test-zh.wav not available")

    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    assert rate == 16000

    asr = create_asr_engine(ASRConfig(engine="sense_voice", sense_voice_model_path=str(model_dir)))
    assert asr.name == "sense_voice"
    assert asr.supports_streaming_partial is True

    partials: list[str] = []
    step = int(rate * 0.35)
    for pos in range(0, pcm.size, step):
        txt = asr.feed_partial(pcm[pos : pos + step], rate, channel="utt")
        if txt and (not partials or txt != partials[-1]):
            partials.append(txt)
        # Allow next rolling decode window to fire deterministically on fast CPUs
        if pos + step >= int(rate * 1.2):
            time.sleep(0.32)

    final_text = asr.transcribe(pcm, rate)
    assert partials, "Expected at least one non-empty Chinese partial from real SenseVoice model"
    assert any("开饭" in p or "早上" in p for p in partials), f"Unexpected partials: {partials}"
    assert final_text == "开饭时间早上9点至下午5点。"


def test_pending_deadline_flushes_even_while_vad_speaking() -> None:
    transcripts: list[str] = []
    asr = _FixedPartialASR("把那个文件", final="把那个文件")
    rec = AudioRecorder(
        _fast_cfg(vad_endpoint_ms=150, vad_max_wait_ms=850),
        asr,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: False,
    )
    speech, _quiet = _speech_and_quiet(480)
    # Seed an overdue pending segment while VAD is actively speaking
    rec._pending = [speech.copy()]
    rec._pending_deadline = time.monotonic() - 0.05
    rec._last_emitted_partial = "把那个文件"
    rec._process_frame_once(speech)
    assert rec._vad.is_speaking is True
    assert rec._pending == []
    assert transcripts == ["把那个文件"]


def test_real_sense_voice_recorder_partial_keeps_opening_chars() -> None:
    import os

    model_dir = PROJECT_ROOT / "models" / "sense-voice" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
    wav_path = model_dir / "test-zh.wav"
    vad_path = PROJECT_ROOT / "models" / "vad" / "silero_vad.onnx"
    if not (model_dir / "model.int8.onnx").is_file() or not wav_path.is_file() or not vad_path.is_file():
        pytest.skip("Local SenseVoice or Silero VAD files not available")

    os.environ["SILERO_VAD_MODEL_PATH"] = str(vad_path)
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    assert rate == 16000

    asr = create_asr_engine(ASRConfig(engine="sense_voice", sense_voice_model_path=str(model_dir)))
    partials: list[str] = []
    transcripts: list[str] = []
    rec = AudioRecorder(
        AudioConfig(
            sample_rate=rate,
            block_ms=30,
            use_silero_vad=True,
            vad_endpoint_ms=300,
            vad_max_wait_ms=850,
            vad_preroll_ms=300,
            vad_min_speech_ms=120,
        ),
        asr,
        on_partial=lambda t, _s: partials.append(t),
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: False,
    )
    rec._ensure_transcription_worker()
    block = rate * 30 // 1000
    next_tick = time.perf_counter()
    for pos in range(0, pcm.size, block):
        rec._process_frame_once(pcm[pos : pos + block])
        next_tick += 0.03
        rem = next_tick - time.perf_counter()
        if rem > 0:
            time.sleep(rem)
    for _ in range(45):
        rec._process_frame_once(np.zeros(block, dtype=np.float32))
        next_tick += 0.03
        rem = next_tick - time.perf_counter()
        if rem > 0:
            time.sleep(rem)
    deadline = time.monotonic() + 5.0
    while not transcripts and time.monotonic() < deadline:
        if rec._pending and time.monotonic() >= rec._pending_deadline:
            rec._flush_pending(None)
        time.sleep(0.01)
    rec._utterance_queue.join()
    rec.stop()

    assert partials, "Expected rolling partials from real AudioRecorder + SileroVAD + SenseVoiceASR"
    assert any(p.startswith("开饭") for p in partials), f"Opening chars clipped in partials: {partials}"
    assert transcripts == ["开饭时间早上9点至下午5点。"]
