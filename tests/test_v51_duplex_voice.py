"""Tests for Mark XCIX v5.1 full-duplex voice, streaming TTS fast-path, and mute toggle."""

from __future__ import annotations

from collections.abc import AsyncIterator
import threading
import time
from typing import Any

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from jarvis.audio.asr import ASREngine, normalize_jarvis_hotwords
from jarvis.audio.chunker import SentenceChunker
from jarvis.audio.recorder import AudioRecorder
from jarvis.audio.tts import AudioClip, TTSEngine
from jarvis.audio.vad import AdaptiveVAD
from jarvis.config import AppConfig, AudioConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.core.events import Event, EventType
from jarvis.core.orchestrator import JarvisOrchestrator, needs_tools
from jarvis.llm.base import LLMProvider, StreamChunk
from jarvis.memory.store import MemoryStore
from jarvis.web_ui.server import JarvisWebServer


class _CaptureASR(ASREngine):
    def __init__(self) -> None:
        self.last_audio: np.ndarray | None = None

    @property
    def name(self) -> str:
        return "mock_asr"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        self.last_audio = audio.copy()
        return "糖果你好"


class _SpyLLM(LLMProvider):
    def __init__(self, chunks: list[str]) -> None:
        self._chunks = chunks
        self.seen_tools: list[Any] = []

    @property
    def provider_name(self) -> str:
        return "spy"

    @property
    def model_name(self) -> str:
        return "spy-fast"

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        top_p: float = 0.9,
        token: CancellationToken | None = None,
    ) -> AsyncIterator[StreamChunk]:
        self.seen_tools.append(tools)
        for i, txt in enumerate(self._chunks):
            yield StreamChunk(delta_text=txt, done=(i == len(self._chunks) - 1))

    async def list_models(self) -> list[str]:
        return ["spy-fast"]

    async def health_check(self) -> dict[str, Any]:
        return {"provider": "spy", "model": "spy-fast", "base_url": "", "online": True}


class _SpyTTS(TTSEngine):
    def __init__(self) -> None:
        self.spoken: list[str] = []

    @property
    def name(self) -> str:
        return "spy_tts"

    async def synthesize(self, text: str, token: CancellationToken | None = None) -> AudioClip | None:
        self.spoken.append(text)
        return AudioClip(data=b"RIFF", format="wav", sample_rate=24000)


def test_normalize_jarvis_hotwords_v51() -> None:
    assert normalize_jarvis_hotwords("你好价位上") == "你好贾维斯"
    assert normalize_jarvis_hotwords("你好加位上") == "你好贾维斯"
    assert normalize_jarvis_hotwords("家位上帮我查") == "贾维斯帮我查"
    assert normalize_jarvis_hotwords("假位上") == "贾维斯"
    assert normalize_jarvis_hotwords("佳位上") == "贾维斯"


def test_adaptive_vad_seed_speech_and_relaxed_zcr() -> None:
    sr = 16000
    block = 480
    vad = AdaptiveVAD(
        sample_rate=sr,
        block_ms=30,
        silence_ms=150,
        preroll_ms=90,
        min_speech_ms=100,
        min_threshold=0.010,
    )
    # High-frequency-ish short syllable (ZCR ~0.62, previously dropped by 0.55 cap)
    rng = np.random.default_rng(7)
    sign_wave = np.array([1.0 if i % 2 == 0 else -1.0 for i in range(block)], dtype=np.float32)
    bright_frame = 0.08 * (0.62 * sign_wave + 0.38 * rng.uniform(-0.1, 0.1, block).astype(np.float32))
    # Verify our ZCR is above old 0.55 threshold and below new 0.72
    t = np.arange(block, dtype=np.float32) / sr
    # 5200 Hz tone has ZCR = 2*5200/16000 = 0.65
    high_zcr_syllable = 0.12 * np.sin(2 * np.pi * 5200.0 * t)
    voiced, _ = vad._is_speech_frame(high_zcr_syllable)
    assert voiced is True
    assert bright_frame.size == block

    # Seed interrupting frames and confirm flush preserves them
    seed_a = 0.18 * np.sin(2 * np.pi * 320.0 * t)
    seed_b = 0.20 * np.sin(2 * np.pi * 360.0 * t)
    vad.seed_speech([seed_a, seed_b, seed_a])
    assert vad.is_speaking is True

    silence = np.zeros(block, dtype=np.float32)
    captured = None
    for _ in range(10):
        res = vad.process_frame(silence)
        if res is not None:
            captured = res
            break
    assert captured is not None
    assert captured.size >= block * 8  # 3 seeded frames + 5 silence hangover frames


def test_recorder_barge_in_carries_speech_into_asr() -> None:
    sr = 16000
    block = 480
    cfg = AudioConfig(
        sample_rate=sr,
        block_ms=30,
        vad_silence_ms=150,
        vad_preroll_ms=90,
        vad_min_speech_ms=90,
        barge_in_threshold=0.032,
        barge_in_frames=5,
        echo_suppression_enabled=False,
        use_silero_vad=False,
    )
    asr = _CaptureASR()
    speaking = {"active": True}
    barge_reasons: list[str] = []
    transcripts: list[str] = []

    def _on_barge(reason: str) -> None:
        barge_reasons.append(reason)
        speaking["active"] = False

    rec = AudioRecorder(
        cfg,
        asr,
        on_transcript=transcripts.append,
        on_barge_in=_on_barge,
        is_speaking_fn=lambda: speaking["active"],
        playback_rms_fn=lambda: 0.04,  # dynamic threshold = max(0.032, 0.038) = 0.038
    )

    t = np.arange(block, dtype=np.float32) / sr
    quiet = np.zeros(block, dtype=np.float32)
    loud_user = 0.14 * np.sin(2 * np.pi * 320.0 * t)  # rms ~0.099 > 0.038

    rec._process_frame_once(quiet)
    for _ in range(4):
        rec._process_frame_once(loud_user)
    assert barge_reasons == []  # needs 5 consecutive frames

    rec._process_frame_once(loud_user)
    assert barge_reasons == ["voice_barge_in"]
    assert speaking["active"] is False
    assert rec._vad.is_speaking is True

    # Continue with silence until VAD closes utterance
    for _ in range(8):
        rec._process_frame_once(quiet)

    assert transcripts == ["糖果你好"]
    assert asr.last_audio is not None
    # Seeded audio must contain the interrupting loud frames (1 preroll + 5 loud + 5 silence = 11 frames)
    assert asr.last_audio.size >= block * 10
    assert float(np.max(np.abs(asr.last_audio))) > 0.1


def test_sentence_chunker_fast_first_chunk() -> None:
    chunker = SentenceChunker(min_chars=8, max_chars=75, first_min_chars=4, first_max_chars=24)
    first = chunker.push("你好呀，我是你的贾维斯")
    assert first == ["你好呀，"]
    # Subsequent text should NOT split on short comma because fast-first is already consumed
    second = chunker.push("，今天状态很好")
    assert second == []
    third = chunker.push("。")
    assert third == ["我是你的贾维斯，今天状态很好。"]


def test_needs_tools_routing() -> None:
    assert needs_tools("你好糖果") is False
    assert needs_tools("你好贾维斯") is False
    assert needs_tools("在吗") is False
    assert needs_tools("讲个笑话") is False

    assert needs_tools("今天北京天气怎么样") is True
    assert needs_tools("帮我搜一下 AI 最新新闻") is True
    assert needs_tools("打开计算器") is True
    assert needs_tools("现在几点了") is True
    assert needs_tools("帮我记住我喜欢美式咖啡") is True
    assert needs_tools("看看这个链接 https://example.com") is True
    assert needs_tools("查看一下 CPU 和内存") is True
    assert needs_tools("你好", has_attachment=True) is True


async def test_tts_mute_toggle_and_streaming_fast_path() -> None:
    cfg = AppConfig()
    store = MemoryStore(":memory:")
    llm = _SpyLLM(["你好呀朋友，", "我是糖果，", "随时为你服务。"])
    tts = _SpyTTS()
    orch = JarvisOrchestrator(
        cfg,
        llm_provider=llm,
        tts_engine=tts,
        memory_store=store,
        enable_audio_hardware=False,
    )
    events: list[Event] = []
    orch.events.subscribe(None, events.append)
    # Pretend player output device is available so TTS synthesis path is exercised
    orch.player._available = True

    reply = await orch.process_turn("你好糖果", speak_reply=True)
    assert "糖果" in reply
    # Casual fast-path skips tool schemas completely
    assert llm.seen_tools == [None]
    # Fast first-chunk streaming TTS triggered
    assert len(tts.spoken) >= 2
    assert tts.spoken[0] == "你好呀朋友，"
    done_ev = [e for e in events if e.type == EventType.ASSISTANT_DONE][-1]
    assert "llm_first_ms" in done_ev.payload
    assert "total_ms" in done_ev.payload

    # Muting stops TTS synthesis immediately and emits TTS_STATE_CHANGED
    tts.spoken.clear()
    assert orch.set_tts_muted(True) is True
    assert any(e.type == EventType.TTS_STATE_CHANGED and e.payload["muted"] is True for e in events)
    await orch.process_turn("你好贾维斯", speak_reply=True)
    assert tts.spoken == []

    # Verify REST API toggle + snapshot
    server = JarvisWebServer(orch, port=0)
    async with TestClient(TestServer(server._app)) as client:
        snap = await (await client.get("/api/snapshot")).json()
        assert snap["tts_muted"] is True

        r1 = await (await client.post("/api/tts/toggle", json={})).json()
        assert r1 == {"ok": True, "muted": False}
        assert orch.tts_muted is False

        r2 = await (await client.post("/api/tts/toggle", json={"muted": True})).json()
        assert r2 == {"ok": True, "muted": True}
        assert orch.tts_muted is True

    orch.player.shutdown()
    store.close()


class _BlockingASR(ASREngine):
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    @property
    def name(self) -> str:
        return "blocking_asr"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        self.calls += 1
        self.started.set()
        assert self.release.wait(2.0)
        return f"命令{self.calls}"


class _SilentASR(ASREngine):
    @property
    def name(self) -> str:
        return "silent_asr"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return ""


def _fast_duplex_recorder(asr: ASREngine, transcripts: list[str]) -> AudioRecorder:
    rec = AudioRecorder(
        AudioConfig(
            vad_silence_ms=150,
            vad_preroll_ms=30,
            vad_min_speech_ms=40,
            min_threshold=0.01,
            use_silero_vad=False,
        ),
        asr,
        on_transcript=transcripts.append,
        is_speaking_fn=lambda: False,
    )
    rec._ensure_transcription_worker()
    return rec


def _feed_one_utterance(rec: AudioRecorder, speech: np.ndarray, quiet: np.ndarray) -> None:
    for _ in range(4):
        rec._process_frame_once(speech)
    for _ in range(7):
        rec._process_frame_once(quiet)


def test_asr_worker_keeps_capture_responsive_and_invalidates_stale_results() -> None:
    block = 480
    t = np.arange(block, dtype=np.float32) / 16000
    speech = 0.12 * np.sin(2 * np.pi * 320.0 * t)
    quiet = np.zeros(block, dtype=np.float32)

    transcripts: list[str] = []
    asr = _BlockingASR()
    rec = _fast_duplex_recorder(asr, transcripts)
    _feed_one_utterance(rec, speech, quiet)
    assert asr.started.wait(1.0)

    # The first ASR call is blocked; a second complete utterance must still be
    # segmented and queued by the audio consumer instead of being dropped inline.
    _feed_one_utterance(rec, speech, quiet)
    assert asr.calls == 1
    assert rec.pending_transcriptions == 1
    asr.release.set()
    deadline = time.monotonic() + 1.0
    while len(transcripts) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert transcripts == ["命令1", "命令2"]
    rec.stop()

    # A result that finishes after listening stops belongs to the old generation
    # and must not become a new user command.
    stale_transcripts: list[str] = []
    stale_asr = _BlockingASR()
    stale = _fast_duplex_recorder(stale_asr, stale_transcripts)
    _feed_one_utterance(stale, speech, quiet)
    assert stale_asr.started.wait(1.0)
    stale.stop()
    stale_asr.release.set()
    stale._utterance_queue.join()
    assert stale_transcripts == []


def test_task_speech_emits_soft_pause_and_resume_grace() -> None:
    block = 480
    t = np.arange(block, dtype=np.float32) / 16000
    speech = 0.12 * np.sin(2 * np.pi * 320.0 * t)
    quiet = np.zeros(block, dtype=np.float32)
    calls: list[str] = []
    rec = AudioRecorder(
        AudioConfig(
            vad_silence_ms=150,
            vad_preroll_ms=30,
            vad_min_speech_ms=40,
            use_silero_vad=False,
        ),
        _SilentASR(),
        on_speech_start=lambda: calls.append("start"),
        on_speech_end=lambda: calls.append("end"),
        is_speaking_fn=lambda: False,
        is_task_active_fn=lambda: True,
    )
    _feed_one_utterance(rec, speech, quiet)
    assert calls == ["start", "end"]
