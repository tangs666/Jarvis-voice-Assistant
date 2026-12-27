"""One-click Stark automation protocols (Morning Briefing, Focus, Dossier, Diagnostics)."""

from __future__ import annotations

import datetime
from typing import Any

import psutil

from jarvis.os_control.windows import get_gpu_stats
from jarvis.web.researcher import KeenableResearcher


async def run_morning_briefing(researcher: KeenableResearcher) -> tuple[str, list[dict[str, Any]]]:
    now = datetime.datetime.now().astimezone()
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    mem = psutil.virtual_memory()
    cpu = psutil.cpu_percent(interval=0.1)
    gpu = get_gpu_stats()

    gpu_line = (
        f" · GPU {gpu.name} {gpu.utilization_percent:.0f}% / {gpu.temperature_c:.0f}°C"
        if gpu
        else ""
    )
    lines = [
        f"## ◈ STARK 每日战术简报 — {now.strftime('%Y-%m-%d %H:%M')} {weekdays[now.weekday()]}",
        "",
        f"**本机状态**：CPU `{cpu:.0f}%` · 内存 `{mem.percent:.0f}%` ({mem.used / (1024**3):.1f} GB){gpu_line}",
        "",
    ]

    sources: list[dict[str, Any]] = []
    try:
        news = await researcher.quick_search("今日 AI 人工智能 科技重大新闻", mode="pro", max_results=5)
        lines.append("### Keenable 全球科技前沿")
        for i, r in enumerate(news.results, 1):
            lines.append(f"{i}. [{r.title or r.url}]({r.url})")
            if r.best_snippet:
                lines.append(f"   > {r.best_snippet[:150]}")
            sources.append(
                {
                    "title": r.title or r.url,
                    "url": r.url,
                    "snippet": r.best_snippet[:200],
                    "published_at": r.published_at,
                    "fetched": False,
                }
            )
    except Exception as exc:
        lines.append(f"*(Keenable 热点抓取暂不可用: {exc})*")

    lines.append("")
    if researcher.client.is_authenticated:
        try:
            monitors = await researcher.client.list_monitors(status="active")
            if monitors:
                lines.append(f"### 哨兵监控 ({len(monitors)} 项运行中)")
                for m in monitors[:5]:
                    lines.append(f"- `{m.name}`（关键词：`{m.query}`）")
        except Exception:
            pass

    return "\n".join(lines), sources


def build_combat_diagnostics() -> str:
    cpu = psutil.cpu_percent(interval=0.1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    gpu = get_gpu_stats()
    bat = psutil.sensors_battery()
    bat_str = f"{bat.percent:.0f}% ({'充电中' if bat.power_plugged else '电池供电'})" if bat else "桌面直供电"

    lines = [
        "## ◈ 全舰硬件体检报告 (Combat Diagnostics)",
        "",
        f"- **CPU 负载**：`{cpu:.1f}%`（{psutil.cpu_count(logical=True)} 逻辑核心）",
        f"- **内存占用**：`{mem.percent:.1f}%`（{mem.used / (1024**3):.2f} / {mem.total / (1024**3):.2f} GB）",
        f"- **主磁盘空间**：`{disk.percent:.1f}%`（剩余 {disk.free / (1024**3):.1f} GB）",
        f"- **电源状态**：{bat_str}",
    ]
    if gpu:
        lines.append(
            f"- **NVIDIA GPU**：`{gpu.name}` | 利用率 `{gpu.utilization_percent:.0f}%` | "
            f"显存 `{gpu.memory_used_mb:.0f}/{gpu.memory_total_mb:.0f} MB` | 温度 `{gpu.temperature_c:.0f}°C`"
        )
    else:
        lines.append("- **GPU**：未检测到 NVIDIA `nvidia-smi` 设备")

    proc_mem: list[tuple[int, str, int]] = []
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            info = proc.info
            mem_info = info.get("memory_info")
            if mem_info is None:
                continue
            rss = int(getattr(mem_info, "rss", 0) or 0)
            if rss <= 0:
                continue
            name = str(info.get("name") or "unknown")
            proc_mem.append((rss, name, int(proc.pid)))
        except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
            continue
    proc_mem.sort(key=lambda item: item[0], reverse=True)
    top5 = proc_mem[:5]
    lines.append("")
    if top5:
        top5_text = "；".join(f"{name} ({pid}): {rss / (1024**2):.0f} MB" for rss, name, pid in top5)
    else:
        top5_text = "暂无数据"
    lines.append(f"- **内存占用 Top 5 进程**：{top5_text}")

    if mem.percent > 85:
        top1_name = top5[0][1] if top5 else "未知进程"
        lines.append(
            f"- **优化建议**：内存占用偏高（{mem.percent:.0f}%），建议关闭暂时不用的大型软件或多余浏览器标签（当前占用最高：{top1_name}）。"
        )
    return "\n".join(lines)
