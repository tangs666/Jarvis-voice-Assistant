"""CLI entrypoint for J.A.R.V.I.S. Mark LXXXV (HUD, helmet, orb, cli, doctor, search, fetch, monitors)."""

from __future__ import annotations

import argparse
import asyncio
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from jarvis import __codename__, __version__
from jarvis.config import load_config
from jarvis.core.events import Event, EventBus, EventType
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.web.keenable_client import KeenableClient

console = Console()


def _cmd_doctor() -> int:
    config = load_config()
    orch = JarvisOrchestrator(config, enable_audio_hardware=False)
    diag = orch.run_diagnostics_sync(timeout=15.0)
    orch.stop()

    table = Table(title=f"J.A.R.V.I.S. {__codename__} (v{__version__}) Diagnostics", show_header=True)
    table.add_column("Subsystem", style="cyan")
    table.add_column("Status", style="bold")
    table.add_column("Details")

    table.add_row("Python", "[green]OK[/green]", sys.version.split()[0])
    llm = diag["llm"]
    route = llm.get("active_route") or f"{llm['provider']} / {llm['model']}"
    table.add_row(
        "Smart LLM Router",
        "[green]ONLINE[/green]" if llm.get("online") else "[yellow]OFFLINE[/yellow]",
        f"{route} (Ollama:{'ON' if llm.get('ollama_online') else 'OFF'} | FreeFallback:{'ON' if llm.get('pollinations_fallback') else 'OFF'})",
    )

    k = diag["keenable"]
    if k["authenticated"] and k["online"]:
        org = (k.get("identity") or {}).get("org_name") or ""
        bal = f"${k['balance_usd']:.2f} USD" if k.get("balance_usd") is not None else "active"
        table.add_row("Keenable AI Browser", "[green]AUTHENTICATED[/green]", f"Org: {org} | Balance: {bal}")
    elif k["authenticated"]:
        table.add_row("Keenable AI Browser", "[red]AUTH ERR[/red]", str(k.get("error")))
    else:
        table.add_row("Keenable AI Browser", "[cyan]PUBLIC KEYLESS[/cyan]", "Set KEENABLE_API_KEY in .env")

    gpu = diag.get("gpu")
    table.add_row("GPU Telemetry", "[green]OK[/green]" if gpu else "[dim]NONE[/dim]", f"{gpu['name']} {gpu['temperature_c']:.0f}°C" if gpu else "No nvidia-smi")
    table.add_row("ASR / TTS", "[green]READY[/green]", f"{diag['asr']} / {diag['tts']}")
    table.add_row("Audio I/O", "[green]OK[/green]" if diag["audio_output"] else "[yellow]SILENT[/yellow]", f"out={diag['audio_output']} in={diag['audio_input']}")
    console.print(table)
    return 0


def _cmd_search(query: str, *, mode: str, max_results: int) -> int:
    config = load_config()

    async def _run() -> int:
        async with KeenableClient(config.keenable) as client:
            resp = await client.search(
                query,
                mode="pro" if mode == "pro" else "realtime",
                max_results=max_results,
                use_cache=False,
            )
            tag = "Public Keyless" if resp.used_public_fallback else resp.mode
            bal = f" | bal=${client.stats['balance_usd']:.3f}" if client.stats.get("balance_usd") is not None else ""
            console.print(Panel(f"[bold cyan]{query}[/bold cyan]  |  mode: [green]{tag}[/green]  |  {resp.latency_ms:.0f} ms{bal}", title="Keenable AI Search"))
            for i, r in enumerate(resp.results, 1):
                pub = f" [dim]({r.published_at[:10]})[/dim]" if r.published_at else ""
                console.print(f"[bold]{i}. {r.title or r.url}[/bold]{pub}")
                console.print(f"   [blue]{r.url}[/blue]")
                if r.best_snippet:
                    console.print(f"   {r.best_snippet[:240]}")
                console.print()
        return 0

    return asyncio.run(_run())


def _cmd_fetch(url: str, *, prompt: str | None) -> int:
    config = load_config()

    async def _run() -> int:
        async with KeenableClient(config.keenable) as client:
            resp = await client.fetch([url], prompt=prompt, use_cache=False)
            page = resp.results[0] if resp.results else None
            if page and page.status == "ok":
                console.print(Panel(page.content[:3000], title=f"{page.title or page.url} ({resp.latency_ms:.0f} ms)"))
                return 0
            console.print(f"[red]Fetch failed:[/red] {page.error.message if (page and page.error) else 'unknown error'}")
            return 1

    return asyncio.run(_run())


def _cmd_monitors() -> int:
    config = load_config()

    async def _run() -> int:
        async with KeenableClient(config.keenable) as client:
            mons = await client.list_monitors(status="active")
            if not mons:
                console.print("[cyan]当前无活跃的 Keenable Monitors v2 监控任务。[/cyan]")
                return 0
            table = Table(title="Keenable Monitors v2")
            table.add_column("ID")
            table.add_column("Name")
            table.add_column("Query")
            table.add_column("Importance")
            for m in mons:
                table.add_row(m.id, m.name, m.query, m.min_importance)
            console.print(table)
        return 0

    return asyncio.run(_run())


def _cmd_cli() -> int:
    config = load_config()
    bus = EventBus()
    orch = JarvisOrchestrator(config, event_bus=bus, enable_audio_hardware=False)

    def _on_ev(ev: Event) -> None:
        if ev.type == EventType.ASSISTANT_TOKEN:
            console.print(str(ev.payload.get("delta", "")), end="")
        elif ev.type == EventType.ASSISTANT_DONE:
            console.print()
        elif ev.type == EventType.ERROR:
            console.print(f"\n[red]错误:[/red] {ev.payload.get('message')}")

    bus.subscribe(None, _on_ev)
    orch.start()
    console.print(f"[bold yellow]◈ J.A.R.V.I.S. {__codename__} CLI[/bold yellow] — 输入 /help 查看指令，exit 退出。")
    try:
        while True:
            text = input("\nYou > ").strip()
            if not text:
                continue
            if text.lower() in ("exit", "quit"):
                break
            asyncio.run(orch.process_turn(text, speak_reply=False))
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        orch.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jarvis", description=f"J.A.R.V.I.S. {__codename__}")
    parser.add_argument("--v2", action="store_true", help="Launch PySide6 3-layer floating orb + console UI v2")
    parser.add_argument("--mic-test", action="store_true", help="Start UI v2 with live microphone reaction test active")
    parser.add_argument("--qt", action="store_true", help="Launch legacy PyQt6 HUD")
    parser.add_argument("--browser", action="store_true", help="Open WebGL2 HUD in Edge/browser app window")
    parser.add_argument("--orb", action="store_true", help="Start in 3D Mini Floating Orb mode")
    parser.add_argument("--helmet", action="store_true", help="Start in Full-Screen Helmet Overlay mode")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("doctor", help="Run full diagnostics")
    sub.add_parser("cli", help="Launch interactive terminal mode")
    sub.add_parser("monitors", help="List active Keenable Monitors v2")
    p_web = sub.add_parser("web", help="Run WebGL2 HUD server")
    p_web.add_argument("--port", type=int, default=8765)

    p_search = sub.add_parser("search", help="Run a Keenable web search")
    p_search.add_argument("query")
    p_search.add_argument("--mode", choices=["realtime", "pro"], default="pro")
    p_search.add_argument("--max-results", type=int, default=5)

    p_fetch = sub.add_parser("fetch", help="Fetch clean Markdown from a URL")
    p_fetch.add_argument("url")
    p_fetch.add_argument("--prompt", default=None)

    args = parser.parse_args(argv)
    if args.command == "doctor":
        return _cmd_doctor()
    if args.command == "cli":
        return _cmd_cli()
    if args.command == "monitors":
        return _cmd_monitors()
    if args.command == "search":
        return _cmd_search(args.query, mode=args.mode, max_results=args.max_results)
    if args.command == "fetch":
        return _cmd_fetch(args.url, prompt=args.prompt)
    if args.command == "web":
        from jarvis.app import run_web_desktop

        return run_web_desktop(port=args.port, browser_only=True)

    from jarvis.app import run_qt_gui, run_web_desktop

    if args.v2:
        from jarvis.ui_v2.manager import run_pyside6_ui

        return run_pyside6_ui(mic_test=bool(args.mic_test))
    if args.helmet:
        return run_qt_gui(start_mode="helmet")
    if args.orb:
        return run_qt_gui(start_mode="orb")
    if args.qt:
        return run_qt_gui(start_mode="hud")
    return run_web_desktop(browser_only=args.browser)


if __name__ == "__main__":
    raise SystemExit(main())
