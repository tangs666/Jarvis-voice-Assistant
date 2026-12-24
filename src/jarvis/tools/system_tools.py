"""Local system tools: telemetry, time, browser open, and async reminders."""

from __future__ import annotations

import asyncio
import datetime
import subprocess
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import psutil

from jarvis.core.cancellation import CancellationToken
from jarvis.os_control.windows import resolve_app_executable
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


def register_system_tools(
    registry: ToolRegistry,
    *,
    on_reminder: Callable[[str], None] | None = None,
) -> None:
    """Register local desktop utility tools."""

    async def _get_system_status(_: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        cpu = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        battery = psutil.sensors_battery()
        bat_str = f"{battery.percent:.0f}% ({'充电中' if battery.power_plugged else '电池供电'})" if battery else "桌面电源"
        summary = (
            f"系统状态：CPU {cpu:.1f}%，内存 {mem.percent:.1f}% "
            f"({mem.used / (1024**3):.1f}/{mem.total / (1024**3):.1f} GB)，"
            f"磁盘 {disk.percent:.1f}%，电源 {bat_str}。"
        )
        return ToolResult(
            name="get_system_status",
            ok=True,
            summary=summary,
            data={"cpu": cpu, "memory_percent": mem.percent, "disk_percent": disk.percent},
        )

    async def _get_current_time(_: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        now = datetime.datetime.now().astimezone()
        weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
        summary = f"当前时间：{now.strftime('%Y-%m-%d %H:%M:%S')}（{weekdays[now.weekday()]}，时区 {now.tzname()}）。"
        return ToolResult(name="get_current_time", ok=True, summary=summary)

    async def _open_url(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        url = str(args.get("url", "")).strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return ToolResult(name="open_url", ok=False, summary="仅支持打开合法的 http/https 链接。")
        exe = resolve_app_executable("浏览器")
        if exe is None:
            return ToolResult(name="open_url", ok=False, summary="没找到浏览器，请告诉我安装路径")
        subprocess.Popen([str(exe), url], shell=False)
        return ToolResult(name="open_url", ok=True, summary=f"已在浏览器中打开: {url}")

    async def _set_reminder(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        message = str(args.get("message", "")).strip()
        seconds = float(args.get("seconds", 60))
        if not message:
            return ToolResult(name="set_reminder", ok=False, summary="请提供提醒内容 message。")
        seconds = max(1.0, min(seconds, 86400.0))

        async def _timer() -> None:
            await asyncio.sleep(seconds)
            if on_reminder is not None:
                on_reminder(message)

        asyncio.create_task(_timer())
        return ToolResult(
            name="set_reminder",
            ok=True,
            summary=f"已设定提醒：{seconds:.0f} 秒后提醒你「{message}」。",
        )

    registry.register(
        ToolSpec(
            name="get_system_status",
            description="获取本机实时 CPU、内存、磁盘与电池状态。",
            parameters={"type": "object", "properties": {}},
            handler=_get_system_status,
        )
    )
    registry.register(
        ToolSpec(
            name="get_current_time",
            description="获取当前本地日期、星期与时间。",
            parameters={"type": "object", "properties": {}},
            handler=_get_current_time,
        )
    )
    registry.register(
        ToolSpec(
            name="open_url",
            description="在用户默认浏览器中打开指定网页 URL。",
            parameters={
                "type": "object",
                "properties": {"url": {"type": "string", "description": "要打开的 http/https URL"}},
                "required": ["url"],
            },
            handler=_open_url,
        )
    )
    registry.register(
        ToolSpec(
            name="set_reminder",
            description="设置一个倒计时提醒，到点后语音与 HUD 弹窗提醒用户。",
            parameters={
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "提醒内容"},
                    "seconds": {"type": "number", "description": "多少秒后提醒"},
                },
                "required": ["message", "seconds"],
            },
            handler=_set_reminder,
        )
    )
