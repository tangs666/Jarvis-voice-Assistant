"""Tests for Mark XCIX v5.5 physical Spacebar short-tap interrupt & long-press Push-to-Talk."""

from __future__ import annotations

import time
from unittest.mock import patch

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from jarvis.audio.asr import ASREngine
from jarvis.audio.recorder import AudioRecorder
from jarvis.config import AppConfig, AudioConfig
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.core.state import JarvisState
from jarvis.memory.store import MemoryStore
from jarvis.web_ui.server import JarvisWebServer


class _EchoASR(ASREngine):
    def __init__(self, text: str) -> None:
        self._text = text
        self.calls: list[int] = []

    @property
    def name(self) -> str:
        return "echo_asr"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        self.calls.append(int(audio.size))
        return self._text


def test_recorder_ptt_collects_frames_and_submits_without_vad_delay() -> None:
    asr = _EchoASR("你好贾维斯")
    transcripts: list[str] = []
    cfg = AudioConfig(sample_rate=16000, block_ms=30, use_silero_vad=False)
    rec = AudioRecorder(cfg, asr, on_transcript=transcripts.append)
    # Simulate an already-running stream so unit test never touches real mic hardware
    rec._running = True

    assert rec.start_ptt() is True
    assert rec.is_ptt_active is True

    frame = np.full(480, 0.05, dtype=np.float32)
    for _ in range(10):
        rec._process_frame_once(frame)

    # Discarding PTT submits nothing
    assert rec.stop_ptt(submit=False) is True
    assert rec.is_ptt_active is False
    assert transcripts == []
    assert asr.calls == []

    # Submitting PTT immediately transcribes all captured frames + drains trailing _frame_queue frames
    assert rec.start_ptt() is True
    for _ in range(8):
        rec._process_frame_once(frame)
    # Two extra frames sitting unread in _frame_queue right as Space is released
    rec._frame_queue.put_nowait(frame.copy())
    rec._frame_queue.put_nowait(frame.copy())
    assert rec.stop_ptt(submit=True) is True
    deadline = time.monotonic() + 2.0
    while not transcripts and time.monotonic() < deadline:
        time.sleep(0.02)

    assert transcripts == ["你好贾维斯"]
    assert asr.calls == [480 * 10]


async def test_ptt_interrupts_speaking_and_rest_api() -> None:
    cfg = AppConfig()
    store = MemoryStore(":memory:")
    asr = _EchoASR("按住空格说的话")
    orch = JarvisOrchestrator(cfg, asr_engine=asr, memory_store=store, enable_audio_hardware=False)
    orch.state_machine.transition(JarvisState.SPEAKING, "播报中")
    server = JarvisWebServer(orch, port=0)

    # Simulate mic stream already running so start_ptt doesn't probe hardware devices
    orch.recorder._running = True
    with patch.object(AudioRecorder, "has_input_device", return_value=True):
        async with TestClient(TestServer(server._app)) as client:
            static_resp = await client.get("/static/app.js")
            assert static_resp.status == 200
            assert "no-store" in static_resp.headers.get("Cache-Control", "")

            r1 = await (await client.post("/api/ptt/start")).json()
            assert r1["ok"] is True
            assert r1["ptt"] is True
            assert orch.state_machine.state == JarvisState.LISTENING
            assert orch.recorder.is_ptt_active is True

            r2 = await (await client.post("/api/ptt/stop", json={"submit": False})).json()
            assert r2["ok"] is True
            assert r2["ptt"] is False
            assert r2["was_active"] is True
            assert orch.recorder.is_ptt_active is False
            assert orch.state_machine.state == JarvisState.IDLE

    await orch._aclose_clients()
    store.close()
