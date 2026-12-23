"""Comprehensive tests for J.A.R.V.I.S. Mark LXXXV (v4.0) upgrades."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx

from jarvis.audio.sfx import synthesize_cue
from jarvis.config import AppConfig, KeenableConfig, LLMConfig, SentinelConfig
from jarvis.core.events import EventType
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.core.state import JarvisState
from jarvis.llm.base import StreamChunk
from jarvis.llm.pollinations_provider import PollinationsProvider
from jarvis.llm.router import SmartLLMRouter
from jarvis.memory.store import MemoryStore
from jarvis.os_control.guard import ActionGuard, RiskLevel
from jarvis.os_control.windows import AppLauncher
from jarvis.sentinel import JarvisSentinel, extract_candidate_facts
from jarvis.vision.documents import read_local_document
from jarvis.web.keenable_client import KeenableClient
from jarvis.web.researcher import KeenableResearcher


async def test_keenable_monitors_v2_billing_and_versions() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/auth/user":
            return httpx.Response(200, json={"user_id": "u1", "email": "t@ex.com", "display_name": None, "org_id": "o1", "org_name": "StarkLab"})
        if req.url.path == "/v1/billing":
            return httpx.Response(
                200,
                json={"object": "billing", "prices": [], "account": {"balance": {"available": {"amount": 399.98, "currency": "usd"}}}},
            )
        if req.url.path == "/v1/usage":
            return httpx.Response(200, json={"requests": 3})
        if req.url.path == "/v2/monitors" and req.method == "POST":
            body = json.loads(req.content)
            assert body["search"]["query"] == "Arc Reactor"
            return httpx.Response(200, json={"id": "mon_1", "name": "Arc Reactor", "status": "active", "search": {"query": "Arc Reactor"}, "min_importance": "notable"})
        if req.url.path == "/v2/monitors" and req.method == "GET":
            return httpx.Response(200, json={"monitors": [{"id": "mon_1", "name": "Arc Reactor", "status": "active", "search": {"query": "Arc Reactor"}, "min_importance": "notable"}]})
        if req.url.path == "/v2/monitors/mon_1/trigger":
            return httpx.Response(200, json={"ok": True})
        if req.url.path == "/v2/monitors/mon_1/deliveries":
            return httpx.Response(200, json={"deliveries": [{"id": "dlv_1", "results": [{"id": "r1", "url": "https://example.com", "title": "Breakthrough", "snippet": "news", "importance": "major"}]}]})
        if req.url.path == "/v2/monitors/mon_1" and req.method == "DELETE":
            return httpx.Response(200, json={"status": "deleted"})
        if req.url.path == "/v1/time-machine/versions":
            return httpx.Response(200, json={"url": "https://example.com", "versions": [{"captured_at": "2025-01-01T00:00:00Z", "title": "Old"}], "has_more": False, "next_cursor": None})
        return httpx.Response(404)

    async with KeenableClient(KeenableConfig(api_key="test_key"), transport=httpx.MockTransport(handler)) as c:
        ov = await c.get_account_overview()
        assert ov["balance_usd"] == 399.98
        assert ov["identity"]["org_name"] == "StarkLab"
        assert c.stats["balance_usd"] == 399.98

        m = await c.create_monitor("Arc Reactor")
        assert m.id == "mon_1"
        mons = await c.list_monitors()
        assert len(mons) == 1
        assert (await c.trigger_monitor("mon_1"))["ok"] is True
        dlvs = await c.get_monitor_deliveries("mon_1")
        assert dlvs[0].results[0].importance == "major"
        versions = await c.time_machine_versions("https://example.com")
        assert versions[0].captured_at == "2025-01-01T00:00:00Z"
        assert await c.delete_monitor("mon_1") is True


async def test_multi_hop_dossier_generation(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/search":
            return httpx.Response(200, json={"id": "s1", "query": "ai", "mode": "pro", "results": [{"id": "1", "title": "Doc A", "url": "https://a.example/x", "description": "", "snippet": "snippet A"}]})
        return httpx.Response(200, json={"id": "f1", "status": "ok", "results": [{"id": "1", "url": "https://a.example/x", "status": "ok", "title": "Doc A", "content": "Deep body", "description": "", "truncated": False, "total_chars": 9, "image": None, "favicon": None}]})

    async with KeenableClient(KeenableConfig(api_key="test_key"), transport=httpx.MockTransport(handler)) as c:
        r = KeenableResearcher(c)
        report = await r.multi_hop_research("AI", top_k=2, save_dossier=True, output_dir=tmp_path)
        assert report.dossier_md_path and Path(report.dossier_md_path).is_file()
        assert report.dossier_html_path and Path(report.dossier_html_path).is_file()
        assert "STARK 情报档案" in Path(report.dossier_md_path).read_text(encoding="utf-8")


async def test_pollinations_and_smart_router_fallback() -> None:
    def poll_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"choices": [{"message": {"content": "Hello from free fallback"}}]},
        )

    def offline_ollama(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    from jarvis.llm.ollama_provider import OllamaProvider

    cfg = LLMConfig(provider="auto", enable_pollinations_fallback=True)
    routes: list[str] = []
    router = SmartLLMRouter(
        cfg,
        on_route_change=routes.append,
        ollama_provider=OllamaProvider(cfg, transport=httpx.MockTransport(offline_ollama)),
        free_provider=PollinationsProvider(cfg, transport=httpx.MockTransport(poll_handler)),
    )
    chunks = [ch async for ch in router.stream_chat([{"role": "user", "content": "hi"}])]
    assert any("Hello from free fallback" in c.delta_text for c in chunks)
    assert router.provider_name == "pollinations"
    assert any("pollinations/" in r for r in routes)


def test_local_document_reader(tmp_path: Path) -> None:
    md_file = tmp_path / "notes.md"
    md_file.write_text("# Stark Notes\nArc Reactor v4", encoding="utf-8")
    doc = read_local_document(md_file)
    assert doc.kind == "text"
    assert "Arc Reactor v4" in doc.text


async def test_action_guard_and_app_launcher() -> None:
    seen: list[dict] = []
    guard = ActionGuard(on_request=seen.append)
    assert await guard.request_approval("safe", "ok", risk=RiskLevel.SAFE) is True

    async def _approve_later() -> None:
        await asyncio.sleep(0.03)
        guard.resolve(seen[0]["id"], True)

    t = asyncio.create_task(_approve_later())
    approved = await guard.request_approval("run py", "print(1)", risk=RiskLevel.MEDIUM)
    await t
    assert approved is True

    launcher = AppLauncher()
    hit = launcher.find("计算器")
    assert hit is not None and "calc" in hit[1].lower()


def test_sfx_and_sentinel_auto_memory() -> None:
    pcm = synthesize_cue("boot_chime")
    assert pcm.size > 1000
    facts = extract_candidate_facts("我叫托尼，我喜欢用Python写代码")
    assert len(facts) >= 1


def test_secret_scanner_detects_keenable_key() -> None:
    spec = importlib.util.spec_from_file_location("check_secrets", Path(__file__).resolve().parents[1] / "scripts" / "check_secrets.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fake_key = "keen_" + "abc12345_" + ("0" * 32)
    assert len(mod.scan_text(f"KEY={fake_key}", "dummy.py")) == 1
    assert mod.scan_text("KEENABLE_API_KEY=", ".env.example") == []


def test_mark85_hud_ui_smoke() -> None:
    from PyQt6.QtWidgets import QApplication

    from jarvis.ui.main_window import JarvisHUDWindow
    from jarvis.ui.theme import build_qss

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(build_qss("stark_gold"))

    cfg = AppConfig()
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, memory_store=store, enable_audio_hardware=False)
    win = JarvisHUDWindow(orch)
    win.show()

    orch.events.emit(EventType.STATE_CHANGED, {"state": JarvisState.RESEARCHING.value, "detail": "Multi-Hop"})
    orch.events.emit(EventType.AUDIO_LEVEL, {"level": 0.7, "spectrum": [0.4] * 32})
    orch.events.emit(EventType.ACTION_CONFIRM_REQUEST, {"id": "a1", "title": "测试确认", "detail": "print(42)", "risk": "MEDIUM"})
    orch.events.emit(EventType.ASSISTANT_TOKEN, {"delta": "```python\nprint('hi')\n```"}, turn_id=1)
    orch.events.emit(EventType.ASSISTANT_DONE, {"text": "```python\nprint('hi')\n```"}, turn_id=1)
    app.processEvents()

    win.apply_theme("combat_red")
    win.show_helmet()
    app.processEvents()
    win.show_orb()
    app.processEvents()
    win.show_hud()
    app.processEvents()

    win.close()
    app.processEvents()
