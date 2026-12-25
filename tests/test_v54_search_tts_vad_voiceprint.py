"""Tests for Mark XCIX v5.4: code-block TTS suppression, Zh TTS sanitizer, fenced tool calls, Silero VAD, and voiceprint lock."""

from __future__ import annotations

import io
import wave

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from jarvis.audio.asr import is_noise_hallucination, normalize_jarvis_hotwords
from jarvis.audio.chunker import SentenceChunker, sanitize_for_speech
from jarvis.audio.recorder import is_interrupt_only_command
from jarvis.audio.tts import _prepare_zh_tts_text, create_tts_engine
from jarvis.audio.vad import SileroVAD, _find_silero_vad_model
from jarvis.audio.voiceprint import VoiceprintVerifier
from jarvis.config import AppConfig, AudioConfig, TTSConfig
from jarvis.core.orchestrator import JarvisOrchestrator, build_search_query
from jarvis.memory.store import MemoryStore
from jarvis.tools.registry import parse_react_tool_calls
from jarvis.web_ui.server import JarvisWebServer


def test_sentence_chunker_swallows_streaming_code_and_tool_blocks() -> None:
    chunker = SentenceChunker(min_chars=4, max_chars=70, first_min_chars=4, first_max_chars=24)
    tokens = [
        "好的，我来",
        "帮你查一下。",
        "\n```py",
        "thon\n",
        '{"name": "web_search", "arguments": {"query": "OpenAI"}}',
        "\n```\n",
        "查完啦。",
    ]
    out: list[str] = []
    for t in tokens:
        out.extend(chunker.push(t))
    tail = chunker.flush()
    if tail:
        out.append(tail)

    joined = "".join(out)
    assert "好的，我来帮你查一下。" in joined
    assert "查完啦。" in joined
    assert "web_search" not in joined
    assert "python" not in joined
    assert "```" not in joined

    # Also strip unclosed trailing block in sanitize_for_speech
    assert sanitize_for_speech('好的。```python\n{"name":"web_search"') == "好的。"


def test_prepare_zh_tts_text_cleans_english_and_json() -> None:
    out = _prepare_zh_tts_text("OpenAI GPT-4 Turbo")
    assert "欧朋人工智能" in out
    assert "吉皮提" in out
    assert "特博" in out
    assert "4" in out
    assert " " not in out
    assert "-" not in out

    assert _prepare_zh_tts_text('```python\n{"name": "web_search"}\n```') == ""
    assert _prepare_zh_tts_text('{"name": "keenable_search", "query": "test"}') == ""
    assert _prepare_zh_tts_text("hello world") == ""


def test_parse_react_tool_calls_fenced_python_and_json() -> None:
    raw = (
        "好的，我这就为您查询。\n\n"
        "```python\n"
        '{"name": "web_search", "arguments": {"query": "OpenAI 最新模型 2026"}}\n'
        "```\n"
    )
    cleaned, calls = parse_react_tool_calls(raw, valid_names={"keenable_search", "web_search"})
    assert cleaned == "好的，我这就为您查询。"
    assert len(calls) == 1
    assert calls[0].name == "keenable_search"
    assert calls[0].arguments["query"] == "OpenAI 最新模型 2026"

    # Non-tool fenced python snippet is NOT treated as a tool call
    code_reply = "示例代码：\n```python\nprint('hi')\n```"
    c2, calls2 = parse_react_tool_calls(code_reply, valid_names={"keenable_search", "web_search"})
    assert calls2 == []
    assert "print" in c2


def test_repeated_stop_command_and_noise_hallucination() -> None:
    kws = AudioConfig().interrupt_keywords
    assert is_interrupt_only_command("停停停停。", kws) is True
    assert is_interrupt_only_command("停停停啊！", kws) is True
    assert is_interrupt_only_command("听一听", kws) is False
    assert is_interrupt_only_command("别说了", kws) is True
    assert is_interrupt_only_command("停车场在哪里", kws) is False

    assert is_noise_hallucination("あ。", "zh") is True
    assert is_noise_hallucination("不レ。", "zh") is True
    assert is_noise_hallucination("cecece", "zh") is True
    assert is_noise_hallucination("그.", "zh") is True
    assert is_noise_hallucination("你好贾维斯", "zh") is False
    assert is_noise_hallucination("OpenAI GPT", "zh") is False

    assert normalize_jarvis_hotwords("掐GPT最新模型") == "ChatGPT最新模型"
    assert normalize_jarvis_hotwords("open airI推出了什么") == "OpenAI推出了什么"


def test_build_search_query_context_and_year() -> None:
    class _Msg:
        def __init__(self, role: str, content: str) -> None:
            self.role = role
            self.content = content

    hist = [_Msg("user", "习近平和美国总统特朗普最新的会谈")]
    q = build_search_query("说了什么？", history_records=hist)
    assert "特朗普" in q
    assert "说了什么" in q

    q2 = build_search_query("帮我查一下 OpenAI 最新的模型")
    assert "OpenAI" in q2
    assert "2026" in q2 or "202" in q2


async def test_silero_vad_and_voiceprint_verifier(tmp_path) -> None:
    silero_path = _find_silero_vad_model()
    if silero_path is None:
        pytest.skip("Silero VAD model not installed")

    vad = SileroVAD(silero_path, sample_rate=16000, block_ms=30, threshold=0.52, silence_ms=600, min_speech_ms=150)
    quiet_noise = np.random.default_rng(0).normal(0.0, 0.002, 480).astype(np.float32)
    for _ in range(30):
        assert vad.process_frame(quiet_noise) is None
    assert vad.is_speaking is False

    # Use real synthesized Mandarin audio to test voiceprint enrollment + verification
    tts = create_tts_engine(TTSConfig(engine="auto"))
    if tts.name != "sherpa_tts":
        pytest.skip("Local Sherpa TTS model not installed")
    clip = await tts.synthesize("你好，我是贾维斯，现在开始测试声纹识别功能。")
    await tts.aclose()
    assert clip is not None
    with wave.open(io.BytesIO(clip.data), "rb") as wf:
        sr = wf.getframerate()
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    from jarvis.audio.player import resample_pcm

    pcm16k = resample_pcm(pcm, sr, 16000)
    vp = VoiceprintVerifier(profile_path=tmp_path / "vp.npy")
    assert vp.is_available is True
    vp.start_enrollment(target_samples=2)
    c1, tgt, done1 = vp.add_enrollment_sample(pcm16k, 16000)
    assert (c1, tgt, done1) == (1, 2, False)
    c2, tgt2, done2 = vp.add_enrollment_sample(pcm16k, 16000)
    assert (c2, tgt2, done2) == (2, 2, True)
    assert vp.is_enrolled is True
    ok, sim = vp.verify(pcm16k, 16000, threshold=0.52)
    assert ok is True
    assert sim > 0.95
    vp.clear()
    assert vp.is_enrolled is False


async def test_voiceprint_rest_api(tmp_path) -> None:
    cfg = AppConfig()
    cfg.audio.voiceprint_profile_path = str(tmp_path / "vp_api.npy")
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, memory_store=store, enable_audio_hardware=False)
    server = JarvisWebServer(orch, port=0)

    async with TestClient(TestServer(server._app)) as client:
        st = await (await client.get("/api/voiceprint")).json()
        assert st["ok"] is True
        assert st["enrolled"] is False

        tog = await (await client.post("/api/voiceprint/toggle", json={"enabled": True})).json()
        assert tog["ok"] is True
        assert tog["enabled"] is True

        enr = await (await client.post("/api/voiceprint/enroll")).json()
        assert enr["ok"] is True
        assert enr["enrolling"] is True

        clr = await (await client.delete("/api/voiceprint")).json()
        assert clr["ok"] is True
        assert clr["enrolled"] is False
        assert clr["enabled"] is False

    await orch._aclose_clients()
    store.close()
