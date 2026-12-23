"""Tests for Mark XCIX v5.2: ASR homophones, echo guard, local Sherpa TTS, and settings."""

from __future__ import annotations

import time

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from jarvis.audio.asr import ASREngine, normalize_jarvis_hotwords
from jarvis.audio.recorder import AudioRecorder
from jarvis.audio.tts import _find_sherpa_tts_dir, create_tts_engine
from jarvis.config import AppConfig, AudioConfig, TTSConfig
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.memory.store import MemoryStore
from jarvis.web_ui.server import JarvisWebServer


class _SeqASR(ASREngine):
    def __init__(self, outputs: list[str]) -> None:
        self._outputs = list(outputs)

    @property
    def name(self) -> str:
        return "seq_asr"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self._outputs.pop(0) if self._outputs else ""


def test_normalize_jarvis_homophones_v52() -> None:
    assert normalize_jarvis_hotwords("你好交微丝") == "你好贾维斯"
    assert normalize_jarvis_hotwords("叫微丝") == "贾维斯"
    assert normalize_jarvis_hotwords("加微丝") == "贾维斯"
    assert normalize_jarvis_hotwords("假维丝") == "贾维斯"
    assert normalize_jarvis_hotwords("交微诗") == "贾维斯"
    assert normalize_jarvis_hotwords("价位上") == "贾维斯"
    assert normalize_jarvis_hotwords("你好堂果") == "你好糖果"
    assert normalize_jarvis_hotwords("你好唐果") == "你好糖果"


def test_recorder_post_tts_echo_guard() -> None:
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
    speaking = {"active": True}
    transcripts: list[str] = []
    rec = AudioRecorder(
        cfg,
        _SeqASR(["吧。", "你好贾维斯"]),
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: speaking["active"],
    )

    t = np.arange(block, dtype=np.float32) / sr
    quiet = np.zeros(block, dtype=np.float32)
    speech = 0.12 * np.sin(2 * np.pi * 320.0 * t)

    # First frame while speaking -> sets _was_speaking = True
    rec._process_frame_once(quiet)
    # Playback ends
    speaking["active"] = False
    rec._process_frame_once(quiet)

    # Stray single-syllable echo "吧。" immediately after playback ends -> discarded
    for _ in range(5):
        rec._process_frame_once(speech)
    for _ in range(8):
        rec._process_frame_once(quiet)
    assert transcripts == []

    # Normal utterance right after -> accepted
    for _ in range(5):
        rec._process_frame_once(speech)
    for _ in range(8):
        rec._process_frame_once(quiet)
    assert transcripts == ["你好贾维斯"]


async def test_sherpa_local_tts_synthesis_and_auto_select() -> None:
    if _find_sherpa_tts_dir() is None:
        pytest.skip("Local Sherpa TTS model not installed")

    cfg = TTSConfig(engine="auto", voice="zh-CN-YunxiNeural")
    engine = create_tts_engine(cfg)
    assert engine.name == "sherpa_tts"

    # Warm load
    clip0 = await engine.synthesize("你好呀，")
    assert clip0 is not None
    assert clip0.format == "wav"
    assert clip0.data.startswith(b"RIFF")

    # Measure warm synthesis speed (< 1.0s!)
    t0 = time.perf_counter()
    clip = await engine.synthesize("你好，我是 J.A.R.V.I.S.，随时为你服务。")
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert clip is not None
    assert clip.format == "wav"
    assert clip.data.startswith(b"RIFF")
    assert len(clip.data) > 4000
    assert dt_ms < 1000.0, f"Expected <1000ms local TTS, got {dt_ms:.1f}ms"
    await engine.aclose()


async def test_web_ui_settings_saves_tts_engine(tmp_path) -> None:
    cfg = AppConfig()
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, memory_store=store, enable_audio_hardware=False)
    server = JarvisWebServer(orch, port=0)

    # Avoid overwriting user's real data/config.yaml during test
    import jarvis.core.orchestrator as orch_mod

    orig_save = orch_mod.save_user_config
    orch_mod.save_user_config = lambda c, path=None: tmp_path / "config.yaml"
    try:
        async with TestClient(TestServer(server._app)) as client:
            r = await client.post("/api/settings", json={"tts": {"engine": "edge_tts", "voice": "zh-CN-XiaoxiaoNeural"}})
            data = await r.json()
            assert data["ok"] is True
            assert orch.config.tts.engine == "edge_tts"
            assert orch.config.tts.voice == "zh-CN-XiaoxiaoNeural"
            assert orch.tts.name == "edge_tts"
    finally:
        orch_mod.save_user_config = orig_save
        await orch._aclose_clients()
        store.close()
