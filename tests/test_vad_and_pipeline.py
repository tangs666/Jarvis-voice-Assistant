"""Tests for AudioAnalyzer, AdaptiveVAD, and Orchestrator slash command pipeline."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import numpy as np

from jarvis.audio.vad import AdaptiveVAD, AudioAnalyzer
from jarvis.config import AppConfig, KeenableConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.llm.base import LLMProvider, StreamChunk
from jarvis.memory.store import MemoryStore
from jarvis.web.keenable_client import KeenableClient


def test_audio_analyzer_spectrum() -> None:
    analyzer = AudioAnalyzer(sample_rate=16000, num_bands=32)
    t = np.linspace(0, 0.05, 800, endpoint=False, dtype=np.float32)
    tone = 0.5 * np.sin(2 * np.pi * 440.0 * t)
    metrics = analyzer.analyze(tone)
    assert metrics.rms > 0.2
    assert 0.0 < metrics.level <= 1.0
    assert len(metrics.spectrum) == 32
    assert max(metrics.spectrum) > 0.1


def test_adaptive_vad_captures_utterance_with_preroll() -> None:
    sr = 16000
    block = 480  # 30ms
    vad = AdaptiveVAD(
        sample_rate=sr,
        block_ms=30,
        silence_ms=150,
        preroll_ms=90,
        min_speech_ms=90,
        min_threshold=0.02,
    )
    silence = np.zeros(block, dtype=np.float32)
    t = np.arange(block, dtype=np.float32) / sr
    speech = 0.25 * np.sin(2 * np.pi * 300.0 * t)

    for _ in range(5):
        assert vad.process_frame(silence) is None
    for _ in range(6):
        assert vad.process_frame(speech) is None
    assert vad.is_speaking is True

    captured = None
    for _ in range(10):
        res = vad.process_frame(silence)
        if res is not None:
            captured = res
            break
    assert captured is not None
    # Contains preroll + speech + hangover
    assert captured.size > block * 10


class _DummyLLM(LLMProvider):
    @property
    def provider_name(self) -> str:
        return "dummy"

    @property
    def model_name(self) -> str:
        return "dummy-1"

    async def stream_chat(self, messages, *, tools=None, temperature=0.7, top_p=0.9, token: CancellationToken | None = None) -> AsyncIterator[StreamChunk]:
        yield StreamChunk(delta_text="基于 Keenable 的综合结论 [1]。", done=True)

    async def list_models(self) -> list[str]:
        return ["dummy-1"]

    async def health_check(self) -> dict[str, Any]:
        return {"provider": "dummy", "model": "dummy-1", "base_url": "", "online": True}


async def test_orchestrator_slash_commands() -> None:
    def keenable_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/auth/user":
            return httpx.Response(
                200,
                json={"user_id": "u1", "email": "dev@example.com", "display_name": "Dev", "org_id": "o1", "org_name": "TestOrg"},
            )
        if req.url.path == "/v1/search":
            return httpx.Response(
                200,
                json={
                    "id": "srh_1",
                    "query": json.loads(req.content)["query"],
                    "mode": "realtime",
                    "results": [{"id": "1", "title": "Keenable Docs", "url": "https://docs.keenable.ai", "description": "", "snippet": "AI search API"}],
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "fch_1",
                "status": "ok",
                "results": [{"id": "1", "url": "https://docs.keenable.ai", "status": "ok", "title": "Docs", "content": "# Keenable API", "description": "", "truncated": False, "total_chars": 14, "image": None, "favicon": None}],
            },
        )

    cfg = AppConfig()
    store = MemoryStore(":memory:")
    kclient = KeenableClient(KeenableConfig(api_key="keen_test"), transport=httpx.MockTransport(keenable_handler))
    orch = JarvisOrchestrator(cfg, llm_provider=_DummyLLM(), keenable_client=kclient, memory_store=store, enable_audio_hardware=False)

    s_out = await orch.process_turn("/search keenable", speak_reply=False)
    assert "Keenable Docs" in s_out

    f_out = await orch.process_turn("/fetch https://docs.keenable.ai", speak_reply=False)
    assert "# Keenable API" in f_out

    r_out = await orch.process_turn("/research keenable", speak_reply=False)
    assert "综合结论" in r_out

    p_out = await orch.process_turn("/persona candy", speak_reply=False)
    assert "糖果" in p_out

    st_out = await orch.process_turn("/status", speak_reply=False)
    assert "系统状态报告" in st_out

    cl_out = await orch.process_turn("/clear", speak_reply=False)
    assert "全新对话会话" in cl_out

    await kclient.aclose()
    store.close()
