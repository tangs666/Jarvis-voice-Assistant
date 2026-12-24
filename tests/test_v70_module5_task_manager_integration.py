"""Tests for Module 5 (v7.0): GUITaskManager, wake-word gate, queue(max=3), and Web UI API."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from jarvis.audio.asr import ASREngine
from jarvis.audio.recorder import AudioRecorder
from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.core.state import StateMachine
from jarvis.gui_agent.audit import StepLogger
from jarvis.gui_agent.models import StepExecutionResult, WindowMeta
from jarvis.gui_agent.task_manager import GUITaskManager, classify_mid_task_input
from jarvis.memory.store import MemoryStore
from jarvis.web_ui.server import JarvisWebServer


class _StubASR(ASREngine):
    def __init__(self, text: str) -> None:
        self._text = text

    @property
    def name(self) -> str:
        return "stub"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        return self._text


def test_wake_word_gate_in_listen_mode() -> None:
    cfg = AppConfig()
    cfg.audio.wake_words = ["贾维斯", "糖果"]
    received: list[str] = []
    task_active = [False]

    rec = AudioRecorder(
        cfg.audio,
        _StubASR("今天天气不错"),
        on_transcript=received.append,
        wake_word_required=True,
        is_task_active_fn=lambda: task_active[0],
    )
    rec._finish_utterance(np.ones(4000, dtype=np.float32))
    assert received == []  # dropped without wake word

    rec.set_asr(_StubASR("贾维斯，打开D盘的资料文件夹"))
    rec._finish_utterance(np.ones(4000, dtype=np.float32))
    assert received == ["打开D盘的资料文件夹"]

    # During active GUI task, wake word MUST be bypassed for instant interrupts!
    task_active[0] = True
    rec.set_asr(_StubASR("等一下，改成发给王五"))
    rec._finish_utterance(np.ones(4000, dtype=np.float32))
    assert received[-1] == "等一下，改成发给王五"


def test_mid_task_input_classifier() -> None:
    assert classify_mid_task_input("等一下，改成发给王五") == "interrupt_modify"
    assert classify_mid_task_input("停，不对") == "interrupt_modify"
    assert classify_mid_task_input("顺便把标题也改一下") == "merge_supplement"
    assert classify_mid_task_input("打开抖音搜vivo手机") == "queue_new"


async def test_task_queue_max_three_and_overflow_drop(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.gui_agent.max_task_queue = 3
    cfg.gui_agent.mouse_takeover_enabled = False
    events = EventBus()
    sm = StateMachine()
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.observe.return_value = MagicMock(sensitive_blocked=False, active_window=WindowMeta(title="桌面", process="explorer.exe"), screenshot_path=None)

    exe = MagicMock()
    exe.chat = MagicMock(active_draft=None)
    release = asyncio.Event()

    async def _slow_exec(action: object, ctx: object = None) -> StepExecutionResult:
        await release.wait()
        return StepExecutionResult(ok=True, action="open_folder", summary="ok")

    exe.execute = _slow_exec
    tm = GUITaskManager(cfg, events=events, state_machine=sm, sensor=sensor, executor=exe, logger=StepLogger(log_dir=tmp_path))

    t1 = asyncio.create_task(tm.handle_user_input("打开D盘的资料文件夹"))
    await asyncio.sleep(0.05)
    assert tm.is_running is True

    # Enqueue 3 independent tasks -> allowed
    r1 = await tm.handle_user_input("打开桌面文件夹")
    r2 = await tm.handle_user_input("打开下载文件夹")
    r3 = await tm.handle_user_input("打开文档文件夹")
    assert "先排队" in r1 and "先排队" in r2 and "先排队" in r3
    assert tm.queue_size == 3

    # 4th queued task -> dropped!
    r4 = await tm.handle_user_input("打开图片文件夹")
    assert "队列已满" in r4
    assert tm.queue_size == 3

    release.set()
    await t1
    assert tm.queue_size == 0


async def test_web_ui_gui_endpoints_and_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import jarvis.config as cfg_mod

    monkeypatch.setattr(cfg_mod, "USER_CONFIG_PATH", tmp_path / "user_config.yaml")
    cfg = AppConfig()
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, memory_store=store, enable_audio_hardware=False)
    server = JarvisWebServer(orch, port=0)

    async with TestClient(TestServer(server._app)) as client:
        st = await (await client.get("/api/gui/status")).json()
        assert st["ok"] is True and st["running"] is False

        pz = await (await client.post("/api/gui/pause")).json()
        assert pz["ok"] is True and pz["stopped"] is True

        rs = await (await client.post("/api/gui/resume")).json()
        assert rs["ok"] is True and rs["stopped"] is False

        rp = await (await client.get("/api/gui/replay")).json()
        assert "steps" in rp

        saved = await (
            await client.post(
                "/api/settings",
                json={"gui_agent": {"startup_mode": "listen", "browser_mode": "daily", "emergency_stop_hotkey": "Ctrl+Alt+P"}},
            )
        ).json()
        assert saved["ok"] is True
        assert orch.config.gui_agent.startup_mode == "listen"
        assert orch.config.gui_agent.emergency_stop_hotkey == "Ctrl+Alt+P"

    await orch._aclose_clients()
    store.close()
