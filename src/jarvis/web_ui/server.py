"""Async aiohttp HTTP + WebSocket server powering the WebGL2 GLSL HUD & Brain UI."""

from __future__ import annotations

import asyncio
import json
import socket
import time
from pathlib import Path
from typing import Any

import psutil
from aiohttp import WSMsgType, web

from jarvis import __codename__, __version__
from jarvis.config import PROJECT_ROOT
from jarvis.core.events import Event, EventType
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.llm.ollama_provider import OllamaProvider
from jarvis.llm.router import PROVIDER_PRESETS
from jarvis.memory.personas import list_personas
from jarvis.os_control.windows import get_gpu_stats
from jarvis.vision.screen import get_active_window_context
from jarvis.web.keenable_client import KeenableClient

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _find_free_port(preferred: int = 8765) -> int:
    for port in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
        except OSError:
            continue
    return preferred


class JarvisWebServer:
    """Bridges JarvisOrchestrator + EventBus to the browser/pywebview WebGL2 HUD via WS & REST."""

    def __init__(self, orchestrator: JarvisOrchestrator, *, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.orchestrator = orchestrator
        self.host = host
        self.port = _find_free_port(port)
        self.on_collapse_to_orb: Any = None
        self._app = self._create_app()
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._clients: set[web.WebSocketResponse] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._unsub: Any = None
        self._telemetry_task: asyncio.Task[None] | None = None
        self._last_audio_push = 0.0
        self._heartbeat = 0
        self._last_net = psutil.net_io_counters()
        self._gpu_cache: dict[str, Any] | None = None
        self._gpu_tick = 0

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _create_app(self) -> web.Application:
        @web.middleware
        async def _no_cache_static_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
            resp = await handler(request)
            if request.path == "/" or request.path.startswith("/static/"):
                resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
                resp.headers["Pragma"] = "no-cache"
            return resp

        app = web.Application(client_max_size=32 * 1024 * 1024, middlewares=[_no_cache_static_middleware])
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/ws", self._handle_ws)
        app.router.add_static("/static", str(STATIC_DIR), show_index=False)

        app.router.add_get("/api/snapshot", self._api_snapshot)
        app.router.add_post("/api/chat", self._api_chat)
        app.router.add_post("/api/interrupt", self._api_interrupt)
        app.router.add_post("/api/voice/toggle", self._api_voice_toggle)
        app.router.add_post("/api/ptt/start", self._api_ptt_start)
        app.router.add_post("/api/ptt/stop", self._api_ptt_stop)
        app.router.add_post("/api/tts/toggle", self._api_tts_toggle)
        app.router.add_get("/api/voiceprint", self._api_voiceprint_get)
        app.router.add_post("/api/voiceprint/enroll", self._api_voiceprint_enroll)
        app.router.add_post("/api/voiceprint/toggle", self._api_voiceprint_toggle)
        app.router.add_delete("/api/voiceprint", self._api_voiceprint_delete)
        app.router.add_post("/api/vision", self._api_vision)
        app.router.add_post("/api/upload", self._api_upload)
        app.router.add_post("/api/action/resolve", self._api_action_resolve)
        app.router.add_post("/api/persona", self._api_persona)
        app.router.add_post("/api/theme", self._api_theme)
        app.router.add_post("/api/protocol", self._api_protocol)
        app.router.add_get("/api/captures/{filename}", self._api_capture_file)

        # Keenable AI Browser Workbench
        app.router.add_get("/api/keenable/search", self._api_keenable_search)
        app.router.add_post("/api/keenable/fetch", self._api_keenable_fetch)
        app.router.add_get("/api/keenable/monitors", self._api_monitors_list)
        app.router.add_post("/api/keenable/monitors", self._api_monitors_create)
        app.router.add_post("/api/keenable/monitors/{id}/trigger", self._api_monitors_trigger)
        app.router.add_delete("/api/keenable/monitors/{id}", self._api_monitors_delete)
        app.router.add_post("/api/keenable/timemachine", self._api_timemachine)

        # Memory Cortex Graph
        app.router.add_get("/api/memory", self._api_memory_list)
        app.router.add_post("/api/memory", self._api_memory_add)
        app.router.add_delete("/api/memory/{id}", self._api_memory_delete)

        # Settings & Diagnostics
        app.router.add_get("/api/desktop/windows", self._api_desktop_windows)
        app.router.add_get("/api/gui/status", self._api_gui_status)
        app.router.add_get("/api/gui/replay", self._api_gui_replay)
        app.router.add_post("/api/gui/pause", self._api_gui_pause)
        app.router.add_post("/api/gui/resume", self._api_gui_resume)
        app.router.add_get("/api/settings", self._api_settings_get)
        app.router.add_post("/api/settings", self._api_settings_save)
        app.router.add_post("/api/settings/test-keenable", self._api_test_keenable)
        app.router.add_get("/api/settings/ollama-models", self._api_ollama_models)
        app.router.add_post("/api/ui/collapse-to-orb", self._api_collapse_to_orb)
        return app

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()
        self._unsub = self.orchestrator.events.subscribe(None, self._on_bus_event)
        self._telemetry_task = asyncio.create_task(self._telemetry_loop())

    async def stop(self) -> None:
        if self._telemetry_task:
            self._telemetry_task.cancel()
        if self._unsub:
            self._unsub()
            self._unsub = None
        for ws in list(self._clients):
            try:
                await ws.close()
            except Exception:
                pass
        self._clients.clear()
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    def _on_bus_event(self, event: Event) -> None:
        if not self._clients or self._loop is None or not self._loop.is_running():
            return
        if event.type == EventType.AUDIO_LEVEL:
            now = time.monotonic()
            if now - self._last_audio_push < 0.032:  # ~30 Hz smooth interpolation
                return
            self._last_audio_push = now
        msg = json.dumps(
            {
                "type": event.type.value,
                "payload": event.payload,
                "turn_id": event.turn_id,
                "timestamp": event.timestamp,
            },
            ensure_ascii=False,
        )
        asyncio.run_coroutine_threadsafe(self._broadcast(msg), self._loop)

    async def _broadcast(self, raw: str) -> None:
        dead: list[web.WebSocketResponse] = []
        for ws in list(self._clients):
            try:
                await ws.send_str(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    async def _telemetry_loop(self) -> None:
        while True:
            try:
                if self._clients:
                    self._heartbeat += 1
                    cpu = psutil.cpu_percent(interval=None)
                    mem = psutil.virtual_memory()
                    cur_net = psutil.net_io_counters()
                    down_kb = max(0.0, (cur_net.bytes_recv - self._last_net.bytes_recv) / 1024.0 / 1.5)
                    up_kb = max(0.0, (cur_net.bytes_sent - self._last_net.bytes_sent) / 1024.0 / 1.5)
                    self._last_net = cur_net

                    self._gpu_tick += 1
                    if self._gpu_tick % 4 == 1:
                        gpu = await asyncio.to_thread(get_gpu_stats)
                        self._gpu_cache = gpu.to_dict() if gpu else None
                    win = await asyncio.to_thread(get_active_window_context)
                    self.orchestrator.desktop.record_external_window(win.title, win.process_name, win.hwnd)

                    payload = {
                        "heartbeat": self._heartbeat,
                        "cpu": round(cpu, 1),
                        "ram_percent": round(mem.percent, 1),
                        "ram_used_gb": round(mem.used / (1024**3), 1),
                        "down_kb": round(down_kb, 1),
                        "up_kb": round(up_kb, 1),
                        "gpu": self._gpu_cache,
                        "window": win.to_summary(),
                        "llm_route": f"{self.orchestrator.llm.provider_name}/{self.orchestrator.llm.model_name}",
                        "listening": self.orchestrator.recorder.is_listening,
                        "tts_muted": self.orchestrator.tts_muted,
                        "voiceprint": self.orchestrator.voiceprint_status(),
                        "asr": self.orchestrator.asr.name,
                    }
                    await self._broadcast(json.dumps({"type": "TELEMETRY_TICK", "payload": payload}, ensure_ascii=False))
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(1.5)

    def _snapshot_data(self) -> dict[str, Any]:
        orch = self.orchestrator
        msgs = [
            {
                "role": m.role,
                "content": m.content,
                "sources": m.sources,
                "created_at": m.created_at,
            }
            for m in orch.memory.get_recent_messages(orch.session.id, limit=30)
        ]
        facts = [
            {"id": f.id, "category": f.category, "content": f.content, "source": f.source}
            for f in orch.memory.list_facts(limit=500)
        ]
        return {
            "version": __version__,
            "codename": __codename__,
            "state": orch.state_machine.state.value,
            "state_label": orch.state_machine.state.label,
            "theme": orch.config.ui.theme,
            "persona": orch.config.persona,
            "personas": [
                {"id": p.id, "name": p.name, "badge": p.badge, "description": p.description}
                for p in list_personas()
            ],
            "llm_route": f"{orch.llm.provider_name}/{orch.llm.model_name}",
            "keenable": orch.keenable.stats,
            "listening": orch.recorder.is_listening,
            "tts_muted": orch.tts_muted,
            "voiceprint": orch.voiceprint_status(),
            "asr": orch.asr.name,
            "tts": orch.tts.name,
            "desktop_control": True,
            "messages": msgs,
            "facts": facts,
        }

    # ---------- Handlers ----------
    async def _handle_index(self, request: web.Request) -> web.Response:
        index_path = STATIC_DIR / "index.html"
        return web.FileResponse(index_path)

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30.0)
        await ws.prepare(request)
        self._clients.add(ws)
        try:
            await ws.send_str(json.dumps({"type": "SNAPSHOT", "payload": self._snapshot_data()}, ensure_ascii=False))
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        if data.get("type") == "ping":
                            await ws.send_str('{"type":"pong"}')
                    except Exception:
                        pass
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self._clients.discard(ws)
        return ws

    async def _api_snapshot(self, request: web.Request) -> web.Response:
        return web.json_response(self._snapshot_data())

    async def _api_chat(self, request: web.Request) -> web.Response:
        body = await request.json()
        text = str(body.get("text", "")).strip()
        speak = bool(body.get("speak", True))
        if not text:
            return web.json_response({"ok": False, "error": "empty"}, status=400)
        tid = self.orchestrator.submit_user_input(text, speak_reply=speak)
        return web.json_response({"ok": True, "turn_id": tid})

    async def _api_interrupt(self, request: web.Request) -> web.Response:
        self.orchestrator.interrupt("user")
        return web.json_response({"ok": True})

    async def _api_voice_toggle(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        want = body.get("enabled")
        if want is None:
            want = not self.orchestrator.recorder.is_listening
        ok = self.orchestrator.set_listening(bool(want))
        return web.json_response(
            {
                "ok": ok,
                "listening": self.orchestrator.recorder.is_listening,
                "asr": self.orchestrator.asr.name,
            }
        )

    async def _api_ptt_start(self, request: web.Request) -> web.Response:
        return web.json_response(self.orchestrator.start_ptt())

    async def _api_ptt_stop(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        submit = bool(body.get("submit", True)) if isinstance(body, dict) else True
        return web.json_response(self.orchestrator.stop_ptt(submit=submit))

    async def _api_tts_toggle(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        want_muted = body.get("muted")
        if want_muted is None:
            want_muted = not self.orchestrator.tts_muted
        muted = self.orchestrator.set_tts_muted(bool(want_muted))
        return web.json_response({"ok": True, "muted": muted})

    async def _api_voiceprint_get(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, **self.orchestrator.voiceprint_status()})

    async def _api_voiceprint_enroll(self, request: web.Request) -> web.Response:
        res = self.orchestrator.start_voiceprint_enrollment(target_samples=3)
        return web.json_response(res)

    async def _api_voiceprint_toggle(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        want = body.get("enabled")
        if want is None:
            want = not self.orchestrator.config.audio.voiceprint_enabled
        return web.json_response(self.orchestrator.set_voiceprint_enabled(bool(want)))

    async def _api_voiceprint_delete(self, request: web.Request) -> web.Response:
        return web.json_response(self.orchestrator.clear_voiceprint())

    async def _api_vision(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        mode = str(body.get("mode", "fullscreen"))
        try:
            cap = await asyncio.to_thread(self.orchestrator.trigger_screen_vision, mode)
            fname = Path(str(cap["path"])).name
            return web.json_response({"ok": True, "capture": cap, "preview_url": f"/api/captures/{fname}"})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_capture_file(self, request: web.Request) -> web.Response:
        name = Path(request.match_info["filename"]).name
        p = PROJECT_ROOT / "data" / "captures" / name
        if not p.is_file():
            return web.Response(status=404)
        return web.FileResponse(p)

    async def _api_upload(self, request: web.Request) -> web.Response:
        reader = await request.multipart()
        field = await reader.next()
        if field is None or not field.filename:
            return web.json_response({"ok": False, "error": "no file"}, status=400)
        safe_name = Path(field.filename).name
        up_dir = PROJECT_ROOT / "data" / "uploads"
        up_dir.mkdir(parents=True, exist_ok=True)
        dest = up_dir / safe_name
        data = await field.read(decode=False)
        dest.write_bytes(data)
        try:
            attached = self.orchestrator.attach_document(str(dest))
            return web.json_response({"ok": True, "filename": attached})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def _api_action_resolve(self, request: web.Request) -> web.Response:
        body = await request.json()
        ok = self.orchestrator.guard.resolve(str(body.get("id", "")), bool(body.get("approved", False)))
        return web.json_response({"ok": ok})

    async def _api_persona(self, request: web.Request) -> web.Response:
        body = await request.json()
        pid = str(body.get("persona_id", "jarvis"))
        self.orchestrator.set_persona(pid)
        return web.json_response({"ok": True, "persona": self.orchestrator.config.persona})

    async def _api_theme(self, request: web.Request) -> web.Response:
        body = await request.json()
        theme = str(body.get("theme", "stark_gold"))
        self.orchestrator.set_theme(theme)
        return web.json_response({"ok": True, "theme": theme})

    async def _api_protocol(self, request: web.Request) -> web.Response:
        body = await request.json()
        cmd = str(body.get("command", "/briefing"))
        tid = self.orchestrator.submit_user_input(cmd, speak_reply=True)
        return web.json_response({"ok": True, "turn_id": tid})

    # ---- Keenable Workbench ----
    async def _api_keenable_search(self, request: web.Request) -> web.Response:
        q = request.query.get("q", "").strip()
        mode = request.query.get("mode", "pro")
        if not q:
            return web.json_response({"ok": False, "error": "empty query"}, status=400)
        try:
            resp = await self.orchestrator.keenable.search(q, mode="realtime" if mode == "realtime" else "pro", max_results=8)
            self.orchestrator.events.emit(EventType.KEENABLE_USAGE, self.orchestrator.keenable.stats)
            return web.json_response({"ok": True, "results": [r.model_dump() for r in resp.results], "latency_ms": resp.latency_ms, "stats": self.orchestrator.keenable.stats})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_keenable_fetch(self, request: web.Request) -> web.Response:
        body = await request.json()
        url = str(body.get("url", "")).strip()
        prompt = body.get("prompt")
        try:
            resp = await self.orchestrator.keenable.fetch([url], prompt=str(prompt) if prompt else None)
            page = resp.results[0] if resp.results else None
            self.orchestrator.events.emit(EventType.KEENABLE_USAGE, self.orchestrator.keenable.stats)
            if page and page.status == "ok":
                return web.json_response({"ok": True, "title": page.title or url, "url": page.url, "content": page.content, "latency_ms": resp.latency_ms})
            err = page.error.message if (page and page.error) else "无法读取网页"
            return web.json_response({"ok": False, "error": err}, status=502)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_monitors_list(self, request: web.Request) -> web.Response:
        try:
            mons = await self.orchestrator.keenable.list_monitors(status="active")
            return web.json_response({"ok": True, "monitors": [m.model_dump() for m in mons]})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_monitors_create(self, request: web.Request) -> web.Response:
        body = await request.json()
        q = str(body.get("query", "")).strip()
        interval = str(body.get("interval", "1h"))
        importance = str(body.get("min_importance", "notable"))
        try:
            mon = await self.orchestrator.keenable.create_monitor(q, interval=interval, min_importance=importance)  # type: ignore[arg-type]
            return web.json_response({"ok": True, "monitor": mon.model_dump()})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_monitors_trigger(self, request: web.Request) -> web.Response:
        mid = request.match_info["id"]
        try:
            await self.orchestrator.keenable.trigger_monitor(mid)
            return web.json_response({"ok": True})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_monitors_delete(self, request: web.Request) -> web.Response:
        mid = request.match_info["id"]
        try:
            await self.orchestrator.keenable.delete_monitor(mid)
            return web.json_response({"ok": True})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_timemachine(self, request: web.Request) -> web.Response:
        body = await request.json()
        target = str(body.get("target", "")).strip()
        date_s = str(body.get("date", "2025-01-01")).strip()
        try:
            if target.startswith(("http://", "https://")):
                resp = await self.orchestrator.keenable.time_machine_fetch([target], as_of=date_s)
                p = resp.results[0] if resp.results else None
                return web.json_response({"ok": True, "text": p.content if (p and p.status == "ok") else "该时间点无快照。"})
            resp = await self.orchestrator.keenable.time_machine_search(target, as_of=date_s, max_results=6)
            txt = "\n\n".join(f"[{i}] {r.title}\n{r.url}\n{r.best_snippet}" for i, r in enumerate(resp.results, 1)) or "未找到快照。"
            return web.json_response({"ok": True, "text": txt})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    # ---- Memory Cortex ----
    async def _api_memory_list(self, request: web.Request) -> web.Response:
        q = request.query.get("q", "").strip()
        facts = self.orchestrator.memory.recall_facts(q, limit=50) if q else self.orchestrator.memory.list_facts(limit=500)
        return web.json_response({"ok": True, "facts": [{"id": f.id, "category": f.category, "content": f.content, "source": f.source} for f in facts]})

    async def _api_memory_add(self, request: web.Request) -> web.Response:
        body = await request.json()
        content = str(body.get("content", "")).strip()
        cat = str(body.get("category", "manual")).strip() or "manual"
        if not content:
            return web.json_response({"ok": False, "error": "empty"}, status=400)
        f = self.orchestrator.memory.remember_fact(content, category=cat, source="ui")
        return web.json_response({"ok": True, "fact": {"id": f.id, "category": f.category, "content": f.content}})

    async def _api_memory_delete(self, request: web.Request) -> web.Response:
        fid = int(request.match_info["id"])
        ok = self.orchestrator.memory.delete_fact(fid)
        return web.json_response({"ok": ok})

    async def _api_desktop_windows(self, request: web.Request) -> web.Response:
        wins = await asyncio.to_thread(self.orchestrator.desktop.list_windows, 25)
        return web.json_response({"ok": True, "windows": [w.to_dict() for w in wins]})

    async def _api_gui_status(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, **self.orchestrator.gui_agent.status()})

    async def _api_gui_replay(self, request: web.Request) -> web.Response:
        return web.json_response(self.orchestrator.gui_agent.get_replay())

    async def _api_gui_pause(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, **self.orchestrator.gui_agent.pause("已暂停")})

    async def _api_gui_resume(self, request: web.Request) -> web.Response:
        if getattr(self.orchestrator.gui_agent, "_paused_steps", None):
            loop = getattr(self.orchestrator, "_loop", None)
            if loop is not None and loop.is_running():
                asyncio.run_coroutine_threadsafe(self.orchestrator.gui_agent.resume_paused_task(), loop)
            else:
                asyncio.create_task(self.orchestrator.gui_agent.resume_paused_task())
            return web.json_response({"ok": True, "resumed": True, **self.orchestrator.gui_agent.status()})
        return web.json_response({"ok": True, "resumed": False, **self.orchestrator.gui_agent.resume()})

    # ---- Settings ----
    async def _api_settings_get(self, request: web.Request) -> web.Response:
        cfg = self.orchestrator.config
        return web.json_response(
            {
                "config": cfg.masked_dump(),
                "presets": [
                    {"id": p.id, "label": p.label, "provider": p.provider, "base_url": p.base_url, "model": p.model, "note": p.note}
                    for p in PROVIDER_PRESETS
                ],
            }
        )

    async def _api_settings_save(self, request: web.Request) -> web.Response:
        body = await request.json()
        cfg = self.orchestrator.config.model_copy(deep=True)
        if "persona" in body:
            cfg.persona = str(body["persona"])
        if "theme" in body:
            cfg.ui.theme = str(body["theme"])  # type: ignore[assignment]
        llm = body.get("llm") or {}
        if llm:
            if llm.get("provider"):
                cfg.llm.provider = str(llm["provider"])  # type: ignore[assignment]
            if llm.get("model"):
                cfg.llm.model = str(llm["model"])
            if "base_url" in llm:
                if cfg.llm.provider == "ollama":
                    cfg.llm.ollama_base_url = str(llm["base_url"] or "http://localhost:11434")
                    cfg.llm.base_url = ""
                else:
                    cfg.llm.base_url = str(llm["base_url"])
            if llm.get("api_key") and "..." not in str(llm["api_key"]):
                cfg.llm.api_key = str(llm["api_key"])
            if "auto_web_routing" in llm:
                cfg.llm.auto_web_routing = bool(llm["auto_web_routing"])
        keenable = body.get("keenable") or {}
        if keenable:
            if keenable.get("api_key") and "..." not in str(keenable["api_key"]):
                cfg.keenable.api_key = str(keenable["api_key"])
            if keenable.get("default_mode"):
                cfg.keenable.default_mode = str(keenable["default_mode"])  # type: ignore[assignment]
        tts = body.get("tts") or {}
        if tts:
            if tts.get("engine"):
                cfg.tts.engine = str(tts["engine"])  # type: ignore[assignment]
            if tts.get("voice"):
                cfg.tts.voice = str(tts["voice"])
            if "muted" in tts:
                cfg.tts.muted = bool(tts["muted"])
        audio = body.get("audio") or {}
        if audio:
            if "barge_in_threshold" in audio:
                try:
                    thr = float(audio["barge_in_threshold"])
                    cfg.audio.barge_in_threshold = max(0.005, min(0.5, thr))
                except (TypeError, ValueError):
                    pass
            if "vad_silence_ms" in audio:
                try:
                    sil = int(audio["vad_silence_ms"])
                    cfg.audio.vad_silence_ms = max(150, min(3000, sil))
                except (TypeError, ValueError):
                    pass
            if "voiceprint_threshold" in audio:
                try:
                    vt = float(audio["voiceprint_threshold"])
                    cfg.audio.voiceprint_threshold = max(0.2, min(0.95, vt))
                except (TypeError, ValueError):
                    pass
        gui_agent = body.get("gui_agent") or {}
        if gui_agent:
            if gui_agent.get("startup_mode") in ("manual", "listen", "resident"):
                cfg.gui_agent.startup_mode = str(gui_agent["startup_mode"])  # type: ignore[assignment]
            if gui_agent.get("browser_mode") in ("daily", "managed"):
                cfg.gui_agent.browser_mode = str(gui_agent["browser_mode"])  # type: ignore[assignment]
            if gui_agent.get("emergency_stop_hotkey"):
                cfg.gui_agent.emergency_stop_hotkey = str(gui_agent["emergency_stop_hotkey"]).strip()
            if gui_agent.get("toggle_ui_hotkey"):
                cfg.gui_agent.toggle_ui_hotkey = str(gui_agent["toggle_ui_hotkey"]).strip()
            if "demo_test_mode" in gui_agent:
                cfg.gui_agent.demo_test_mode = bool(gui_agent["demo_test_mode"])
            if "coexist_overlay_mode" in gui_agent:
                cfg.gui_agent.coexist_overlay_mode = bool(gui_agent["coexist_overlay_mode"])
            if "orb_avoid_margin_px" in gui_agent:
                try:
                    cfg.gui_agent.orb_avoid_margin_px = max(40, min(400, int(gui_agent["orb_avoid_margin_px"])))
                except (TypeError, ValueError):
                    pass
            if isinstance(gui_agent.get("known_conflict_overlays"), list):
                cfg.gui_agent.known_conflict_overlays = [
                    str(x).strip() for x in gui_agent["known_conflict_overlays"] if str(x).strip()
                ]
            if "confirm_before_send" in gui_agent:
                cfg.gui_agent.confirm_before_send = bool(gui_agent["confirm_before_send"])
            if "mouse_takeover_enabled" in gui_agent:
                cfg.gui_agent.mouse_takeover_enabled = bool(gui_agent["mouse_takeover_enabled"])
            if isinstance(gui_agent.get("allowed_apps"), list):
                cfg.gui_agent.allowed_apps = [str(x).strip() for x in gui_agent["allowed_apps"] if str(x).strip()]
        self.orchestrator.reload_config(cfg, persist=True)
        return web.json_response({"ok": True})

    async def _api_test_keenable(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        cfg = self.orchestrator.config.keenable.model_copy(deep=True)
        raw_key = str(body.get("api_key", "")).strip()
        if raw_key and "..." not in raw_key:
            cfg.api_key = raw_key
        try:
            async with KeenableClient(cfg) as client:
                if client.is_authenticated:
                    ov = await client.get_account_overview()
                    return web.json_response({"ok": True, "mode": "API Key", "org": ov["identity"].get("org_name"), "balance_usd": ov.get("balance_usd")})
                resp = await client.search("keenable ai", mode="realtime", max_results=1, use_cache=False)
                return web.json_response({"ok": True, "mode": "Public Keyless", "latency_ms": round(resp.latency_ms, 1)})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def _api_ollama_models(self, request: web.Request) -> web.Response:
        prov = OllamaProvider(self.orchestrator.config.llm)
        models = await prov.list_models()
        await prov.aclose()
        return web.json_response({"ok": True, "models": models})

    async def _api_collapse_to_orb(self, request: web.Request) -> web.Response:
        cb = self.on_collapse_to_orb
        if callable(cb):
            cb()
            return web.json_response({"ok": True})
        return web.json_response({"ok": False, "error": "当前模式未启用悬浮球"}, status=400)
