"""Tests for Mark XCIX v5.3: responsive voice barge-in, stop commands, resampler & HD Matcha TTS."""

from __future__ import annotations

import io
import time
import wave

import numpy as np
import pytest

from jarvis.audio.asr import ASREngine
from jarvis.audio.player import resample_pcm
from jarvis.audio.recorder import AudioRecorder, is_interrupt_only_command
from jarvis.audio.tts import _find_sherpa_tts_dir, create_tts_engine
from jarvis.config import AudioConfig, TTSConfig


class _SeqASR(ASREngine):
    def __init__(self, outputs: list[str]) -> None:
        self._outputs = list(outputs)

    @property
    def name(self) -> str:
        return "seq_asr"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self._outputs.pop(0) if self._outputs else ""


def test_barge_in_triggers_under_loud_digital_playback() -> None:
    """Normal user speech (rms ~0.04) must cut playback even when playback_rms is 0.25."""
    sr = 16000
    block = 480
    cfg = AudioConfig(
        sample_rate=sr,
        block_ms=30,
        barge_in_threshold=0.022,
        barge_in_frames=3,
    )
    speaking = {"active": True}
    barge_reasons: list[str] = []

    def _on_barge(reason: str) -> None:
        barge_reasons.append(reason)
        speaking["active"] = False

    rec = AudioRecorder(
        cfg,
        _SeqASR([]),
        on_barge_in=_on_barge,
        is_speaking_fn=lambda: speaking["active"],
        playback_rms_fn=lambda: 0.25,  # previously pushed threshold to ~0.1325!
    )

    t = np.arange(block, dtype=np.float32) / sr
    # Gentle normal speech: peak 0.06 -> rms ~0.042
    normal_speech = 0.06 * np.sin(2 * np.pi * 300.0 * t)
    rec._process_frame_once(normal_speech)
    rec._process_frame_once(normal_speech)
    assert barge_reasons == []
    rec._process_frame_once(normal_speech)
    assert barge_reasons == ["voice_barge_in"]
    assert speaking["active"] is False


def test_interrupt_only_commands_stop_without_submitting_turn() -> None:
    kws = AudioConfig().interrupt_keywords
    assert is_interrupt_only_command("停一停。", kws) is True
    assert is_interrupt_only_command("听一听", kws) is True
    assert is_interrupt_only_command("别说了！", kws) is True
    assert is_interrupt_only_command("停", kws) is True
    assert is_interrupt_only_command("停车场在哪里", kws) is False
    assert is_interrupt_only_command("等一下帮我查今天天气", kws) is False

    sr = 16000
    block = 480
    cfg = AudioConfig(
        sample_rate=sr,
        block_ms=30,
        vad_silence_ms=150,
        vad_preroll_ms=60,
        vad_min_speech_ms=90,
        min_threshold=0.010,
        use_silero_vad=False,
    )
    barge_reasons: list[str] = []
    transcripts: list[str] = []
    rec = AudioRecorder(
        cfg,
        _SeqASR(["停一停。", "停车场在哪里"]),
        on_barge_in=barge_reasons.append,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: False,
    )

    t = np.arange(block, dtype=np.float32) / sr
    quiet = np.zeros(block, dtype=np.float32)
    speech = 0.12 * np.sin(2 * np.pi * 320.0 * t)

    # First utterance: "停一停。" -> stops playback, NOT submitted to LLM
    for _ in range(5):
        rec._process_frame_once(speech)
    for _ in range(8):
        rec._process_frame_once(quiet)
    assert barge_reasons == ["voice_stop:停一停。"]
    assert transcripts == []

    # Second utterance: "停车场在哪里" -> normal user query, submitted!
    for _ in range(5):
        rec._process_frame_once(speech)
    for _ in range(8):
        rec._process_frame_once(quiet)
    assert transcripts == ["停车场在哪里"]


async def test_resample_pcm_and_hd_matcha_tts() -> None:
    x = np.linspace(-1.0, 1.0, 22050, dtype=np.float32)
    y = resample_pcm(x, 22050, 24000)
    assert y.dtype == np.float32
    assert abs(y.size - 24000) <= 1

    model_dir = _find_sherpa_tts_dir()
    if model_dir is None:
        pytest.skip("Local Sherpa TTS model not installed")

    engine = create_tts_engine(TTSConfig(engine="auto", voice="zh-CN-YunxiNeural"))
    assert engine.name == "sherpa_tts"
    engine.warm_up()

    t0 = time.perf_counter()
    clip = await engine.synthesize("你好呀，我是贾维斯。")
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert clip is not None
    assert clip.format == "wav"
    assert clip.data.startswith(b"RIFF")
    with wave.open(io.BytesIO(clip.data), "rb") as wf:
        sr = wf.getframerate()
    assert sr >= 22050, f"Expected HD >=22050 Hz WAV, got {sr} Hz"
    assert dt_ms < 1000.0, f"Expected <1000ms warm synthesis, got {dt_ms:.1f}ms"
    await engine.aclose()
