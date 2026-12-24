"""Expanded Mark LXXXV tools: Keenable Monitors v2, Vision, OS control, App Launcher, Python sandbox."""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.os_control.guard import ActionGuard, RiskLevel
from jarvis.os_control.windows import (
    AppLauncher,
    control_media_or_volume,
    get_gpu_stats,
    get_top_processes,
    terminate_process,
)
from jarvis.protocols import build_combat_diagnostics, run_morning_briefing
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec
from jarvis.vision.documents import read_local_document
from jarvis.vision.screen import capture_screen, get_active_window_context
from jarvis.web.researcher import KeenableResearcher


def register_extended_tools(
    registry: ToolRegistry,
    researcher: KeenableResearcher,
    guard: ActionGuard,
    launcher: AppLauncher,
    *,
    on_screen_captured: Any = None,
) -> None:
    """Register Mark LXXXV advanced Keenable, Vision, OS, and Protocol tools."""

    # ---- Keenable Monitors v2 & Time Compare ----
    async def _monitor_create(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolResult(name="keenable_monitor_create", ok=False, summary="缺少 query 参数。")
        interval = str(args.get("interval", "1h"))
        importance = str(args.get("min_importance", "notable"))
        if importance not in ("regular", "notable", "major"):
            importance = "notable"
        mon = await researcher.client.create_monitor(
            query,
            name=str(args.get("name") or query),
            interval=interval,
            min_importance=importance,  # type: ignore[arg-type]
            token=token,
        )
        return ToolResult(
            name="keenable_monitor_create",
            ok=True,
            summary=f"已创建 Keenable 哨兵监控 `{mon.name}` (ID: `{mon.id}`，周期: `{interval}`，阈值: `{importance}`)。",
            data=mon.model_dump(),
        )

    async def _monitor_list(_: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        mons = await researcher.client.list_monitors(status="active", token=token)
        if not mons:
            return ToolResult(name="keenable_monitor_list", ok=True, summary="当前没有运行中的 Keenable 监控任务。")
        lines = [f"- `{m.id}` | **{m.name}** | 关键词: `{m.query}` | 重要度: `{m.min_importance}`" for m in mons]
        return ToolResult(name="keenable_monitor_list", ok=True, summary="\n".join(lines))

    async def _time_compare(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        target = str(args.get("target", "")).strip()
        da = str(args.get("date_a", "")).strip()
        db = str(args.get("date_b", "")).strip()
        if not (target and da and db):
            return ToolResult(name="keenable_time_compare", ok=False, summary="需要 target, date_a, date_b 三个参数。")
        diff = await researcher.compare_across_time(target, da, db, token=token)
        if diff.get("is_url"):
            summary = f"### 时空对比：{target}\n\n#### {da}\n{str(diff['content_a'])[:2500]}\n\n#### {db}\n{str(diff['content_b'])[:2500]}"
        else:
            ra = "\n".join(f"- [{r['title']}]({r['url']})" for r in diff.get("results_a", []))  # type: ignore[union-attr]
            rb = "\n".join(f"- [{r['title']}]({r['url']})" for r in diff.get("results_b", []))  # type: ignore[union-attr]
            summary = f"### 时空对比：{target}\n\n#### {da}\n{ra or '无结果'}\n\n#### {db}\n{rb or '无结果'}"
        return ToolResult(name="keenable_time_compare", ok=True, summary=summary, data=diff)

    # ---- Vision & Local Documents ----
    async def _capture_vision(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        mode = str(args.get("mode", "fullscreen"))
        cap = capture_screen(mode=mode)
        if on_screen_captured:
            on_screen_captured(cap)
        return ToolResult(
            name="capture_screen_vision",
            ok=True,
            summary=f"已捕获屏幕（{cap.width}×{cap.height}），前台窗口：{cap.window.to_summary()}，截图路径：`{cap.path}`。",
            data=cap.to_dict(),
        )

    async def _active_window(_: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        win = get_active_window_context()
        return ToolResult(name="get_active_window", ok=True, summary=f"当前前台窗口：{win.to_summary()}", data=win.to_dict())

    async def _read_doc(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        path = str(args.get("path", "")).strip()
        if not path:
            return ToolResult(name="read_document", ok=False, summary="缺少文件路径 path。")
        doc = read_local_document(path)
        return ToolResult(
            name="read_document",
            ok=True,
            summary=f"已解析文件 `{doc.filename}` ({doc.kind})：\n\n{doc.text[:6000]}",
        )

    # ---- Windows OS Control ----
    async def _media_vol(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        action = str(args.get("action", "volume_up"))
        steps = int(args.get("steps", 3))
        ok, msg = control_media_or_volume(action, steps=steps)
        return ToolResult(name="control_media_volume", ok=ok, summary=msg)

    async def _launch_app(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        name = str(args.get("name", "")).strip()
        if not name:
            return ToolResult(name="launch_app", ok=False, summary="请提供应用名称 name。")
        # Smart focus: only return early if the existing window is ACTUALLY brought to foreground
        from jarvis.os_control.desktop import DesktopController

        dc = DesktopController()
        existing = dc.find_window(name)
        if existing is not None:
            ok_f, msg_f = dc.focus_window(name)
            if ok_f:
                return ToolResult(name="launch_app", ok=True, summary=f"应用已运行，{msg_f}")
        ok, msg = launcher.launch(name)
        if ok:
            await asyncio.sleep(0.35)
            dc.focus_window(name)
        return ToolResult(name="launch_app", ok=ok, summary=msg)

    async def _top_procs(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        limit = int(args.get("limit", 8))
        procs = get_top_processes(limit=max(1, min(limit, 20)))
        gpu = get_gpu_stats()
        lines = [f"- `{p['pid']}` {p['name']} — RAM {p['memory_percent']}% / CPU {p['cpu_percent']}%" for p in procs]
        if gpu:
            lines.insert(0, f"GPU: {gpu.name} ({gpu.utilization_percent:.0f}%, {gpu.temperature_c:.0f}°C)")
        return ToolResult(name="list_top_processes", ok=True, summary="\n".join(lines), data=procs)

    async def _kill_proc(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        pid = int(args.get("pid", 0))
        if pid <= 0:
            return ToolResult(name="terminate_process", ok=False, summary="PID 无效。")
        approved = await guard.request_approval(
            f"终止进程 PID {pid}",
            f"确认向进程 PID `{pid}` 发送终止信号？",
            risk=RiskLevel.HIGH,
        )
        if not approved:
            return ToolResult(name="terminate_process", ok=False, summary="用户已拒绝终止该进程。")
        ok, msg = terminate_process(pid)
        return ToolResult(name="terminate_process", ok=ok, summary=msg)

    async def _run_python(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        code = str(args.get("code", "")).strip()
        if not code:
            return ToolResult(name="run_python_sandbox", ok=False, summary="缺少 Python 代码 code。")
        approved = await guard.request_approval(
            "执行 Python 代码",
            code[:600],
            risk=RiskLevel.MEDIUM,
        )
        if not approved:
            return ToolResult(name="run_python_sandbox", ok=False, summary="用户已拒绝执行该脚本。")
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            code,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        except TimeoutError:
            proc.kill()
            return ToolResult(name="run_python_sandbox", ok=False, summary="脚本执行超时（>15s）。")
        out = (stdout.decode("utf-8", errors="ignore") + stderr.decode("utf-8", errors="ignore")).strip()
        return ToolResult(
            name="run_python_sandbox",
            ok=proc.returncode == 0,
            summary=f"退出码 {proc.returncode}\n```\n{out[:3000]}\n```",
        )

    async def _run_protocol(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        name = str(args.get("name", "diagnostics")).strip().lower()
        if name in ("briefing", "morning_briefing"):
            text, srcs = await run_morning_briefing(researcher)
            return ToolResult(name="run_protocol", ok=True, summary=text, sources=srcs)
        return ToolResult(name="run_protocol", ok=True, summary=build_combat_diagnostics())

    registry.register(
        ToolSpec(
            name="keenable_monitor_create",
            description="创建 Keenable Monitors v2 主动监控哨兵，持续追踪全网某个主题或动态。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "监控查询词"},
                    "name": {"type": "string", "description": "可选：监控名称"},
                    "interval": {"type": "string", "description": "周期，如 10m / 1h / 6h / 1d"},
                    "min_importance": {"type": "string", "enum": ["regular", "notable", "major"]},
                },
                "required": ["query"],
            },
            handler=_monitor_create,
            is_research=True,
        )
    )
    registry.register(
        ToolSpec(
            name="keenable_monitor_list",
            description="列出当前所有运行中的 Keenable 监控任务。",
            parameters={"type": "object", "properties": {}},
            handler=_monitor_list,
            is_research=True,
        )
    )
    registry.register(
        ToolSpec(
            name="keenable_time_compare",
            description="使用 Keenable 时光机对比某个网页或话题在两个不同历史日期的变化。",
            parameters={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "URL 或关键词"},
                    "date_a": {"type": "string", "description": "较早日期 YYYY-MM-DD"},
                    "date_b": {"type": "string", "description": "较晚日期 YYYY-MM-DD"},
                },
                "required": ["target", "date_a", "date_b"],
            },
            handler=_time_compare,
            is_research=True,
        )
    )
    registry.register(
        ToolSpec(
            name="capture_screen_vision",
            description="截取当前全屏或活动窗口画面，感知用户屏幕上的内容。",
            parameters={
                "type": "object",
                "properties": {"mode": {"type": "string", "enum": ["fullscreen", "active_window"]}},
            },
            handler=_capture_vision,
        )
    )
    registry.register(
        ToolSpec(
            name="get_active_window",
            description="读取用户当前正在使用的前台应用与窗口标题。",
            parameters={"type": "object", "properties": {}},
            handler=_active_window,
        )
    )
    registry.register(
        ToolSpec(
            name="read_document",
            description="读取本地 PDF、Word (.docx)、代码或文本文件内容。",
            parameters={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "本地文件路径"}},
                "required": ["path"],
            },
            handler=_read_doc,
        )
    )
    registry.register(
        ToolSpec(
            name="control_media_volume",
            description="控制 Windows 系统音量与媒体播放（volume_up/down/mute, media_play_pause/next/prev）。",
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "动作名"},
                    "steps": {"type": "integer", "description": "音量调节步数"},
                },
                "required": ["action"],
            },
            handler=_media_vol,
        )
    )
    registry.register(
        ToolSpec(
            name="launch_app",
            description="模糊匹配并启动本机已安装应用（如 Chrome、VS Code、计算器、记事本、终端等）。",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string", "description": "应用名称"}},
                "required": ["name"],
            },
            handler=_launch_app,
        )
    )
    registry.register(
        ToolSpec(
            name="list_top_processes",
            description="列出本机内存/CPU 占用最高的进程与 GPU 信息。",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer"}},
            },
            handler=_top_procs,
        )
    )
    registry.register(
        ToolSpec(
            name="terminate_process",
            description="终止指定 PID 进程（高风险操作，需用户在 HUD 点击批准）。",
            parameters={
                "type": "object",
                "properties": {"pid": {"type": "integer"}},
                "required": ["pid"],
            },
            handler=_kill_proc,
        )
    )
    registry.register(
        ToolSpec(
            name="run_python_sandbox",
            description="运行 Python 代码进行计算或数据处理（中风险操作，需用户在 HUD 批准）。",
            parameters={
                "type": "object",
                "properties": {"code": {"type": "string"}},
                "required": ["code"],
            },
            handler=_run_python,
        )
    )
    registry.register(
        ToolSpec(
            name="run_protocol",
            description="执行斯塔克快捷协议（briefing 早间简报 / diagnostics 全舰体检）。",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string", "enum": ["briefing", "diagnostics"]}},
            },
            handler=_run_protocol,
        )
    )
