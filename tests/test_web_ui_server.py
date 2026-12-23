"""Tests for Mark XCIX WebGL2 aiohttp HTTP+WebSocket server and SenseVoice hotword normalizer."""

from __future__ import annotations

import json

import aiohttp

from jarvis.audio.asr import normalize_jarvis_hotwords
from jarvis.config import AppConfig
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.memory.store import MemoryStore
from jarvis.web_ui.server import JarvisWebServer


def test_normalize_jarvis_hotwords() -> None:
    assert normalize_jarvis_hotwords("<|zh|><|NEUTRAL|><|Speech|>您好要交微诗") == "您好要贾维斯"
    assert normalize_jarvis_hotwords("打开可乐宝搜索") == "打开Keenable搜索"
    assert normalize_jarvis_hotwords("你好贾维斯") == "你好贾维斯"


async def test_web_ui_server_rest_and_ws() -> None:
    cfg = AppConfig()
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, memory_store=store, enable_audio_hardware=False)
    server = JarvisWebServer(orch, port=0)
    await server.start()

    try:
        async with aiohttp.ClientSession() as session:
            # 1. Index & WebGL2 static assets
            async with session.get(f"{server.url}/") as r:
                assert r.status == 200
                html = await r.text()
                assert "orb_webgl.js" in html
                assert "brain_graph.js" in html

            async with session.get(f"{server.url}/static/orb_webgl.js") as r:
                assert r.status == 200
                js = await r.text()
                assert "#version 300 es" in js

            # 2. Settings & presets
            async with session.get(f"{server.url}/api/settings") as r:
                assert r.status == 200
                data = await r.json()
                assert len(data["presets"]) >= 5

            # 3. Memory Cortex CRUD
            async with session.post(f"{server.url}/api/memory", json={"content": "用户偏好 WebGL2 全息界面", "category": "preference"}) as r:
                assert r.status == 200
                created = await r.json()
                fid = created["fact"]["id"]

            async with session.get(f"{server.url}/api/memory") as r:
                data = await r.json()
                assert any(f["id"] == fid for f in data["facts"])

            async with session.delete(f"{server.url}/api/memory/{fid}") as r:
                assert r.status == 200

            # 4. WebSocket SNAPSHOT
            async with session.ws_connect(f"{server.url.replace('http', 'ws')}/ws") as ws:
                msg = await ws.receive_str(timeout=3.0)
                parsed = json.loads(msg)
                assert parsed["type"] == "SNAPSHOT"
                assert parsed["payload"]["codename"] == "Mark XCIX"
                await ws.send_str('{"type":"ping"}')
                pong = await ws.receive_str(timeout=3.0)
                assert "pong" in pong
    finally:
        await server.stop()
        store.close()
