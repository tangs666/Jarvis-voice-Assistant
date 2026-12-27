"""Background JarvisSentinel: hardware anomaly alerts, Keenable Monitor polling, and auto-memory."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any

import psutil

from jarvis.config import SentinelConfig
from jarvis.web.keenable_client import KeenableClient

_FACT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("profile", re.compile(r"(?:我的名字是|你可以叫我|我叫(?!你|您|他|她|它|们|大家|人|了|着|醒|停|一声|别))\s*([^\s，。！？,!.]{1,16})")),
    ("preference", re.compile(r"(?:我喜欢|我偏好|我习惯|我常用)\s*([^，。！？.!]{2,40})")),
    ("project", re.compile(r"(?:我正在做|我在开发|我的项目是)\s*([^，。！？.!]{2,50})")),
]


def extract_candidate_facts(user_text: str) -> list[tuple[str, str]]:
    """Lightweight deterministic extractor for memorable user facts/preferences."""
    text = user_text.strip()
    if len(text) < 4 or len(text) > 160 or text.startswith("/"):
        return []
    found: list[tuple[str, str]] = []
    for cat, pat in _FACT_PATTERNS:
        m = pat.search(text)
        if m:
            found.append((cat, f"{m.group(0).strip()}"))
    return found


class JarvisSentinel:
    """Periodic watchdog monitoring hardware thresholds and Keenable Monitors v2 deliveries."""

    def __init__(
        self,
        config: SentinelConfig,
        keenable: KeenableClient,
        *,
        on_alert: Callable[[str, str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config
        self.keenable = keenable
        self._on_alert = on_alert
        self._seen_results: set[str] = set()
        self._last_ram_alert = False
        self._last_bat_alert = False
        self._task: asyncio.Task[None] | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if not self.config.enabled:
            return
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._run_loop())

    def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            self._task = None

    async def check_once(self) -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        # 1. Hardware RAM / Battery check
        try:
            mem = psutil.virtual_memory()
            if mem.percent >= self.config.ram_alert_percent and not self._last_ram_alert:
                self._last_ram_alert = True
                alert = {"kind": "hardware", "message": f"警告：内存占用已达 {mem.percent:.0f}%，建议清理高负载进程。"}
                alerts.append(alert)
                if self._on_alert:
                    self._on_alert("alert", alert["message"], alert)
            elif mem.percent < self.config.ram_alert_percent - 8:
                self._last_ram_alert = False

            bat = psutil.sensors_battery()
            if bat and not bat.power_plugged and bat.percent <= self.config.battery_alert_percent and not self._last_bat_alert:
                self._last_bat_alert = True
                alert = {"kind": "battery", "message": f"电量提醒：剩余电量仅 {bat.percent:.0f}%，请接通电源。"}
                alerts.append(alert)
                if self._on_alert:
                    self._on_alert("alert", alert["message"], alert)
            elif bat and (bat.power_plugged or bat.percent > self.config.battery_alert_percent + 10):
                self._last_bat_alert = False
        except Exception:
            pass

        # 2. Keenable Monitors v2 polling (only when authenticated)
        if self.keenable.is_authenticated:
            try:
                monitors = await self.keenable.list_monitors(status="active")
                for mon in monitors[:5]:
                    deliveries = await self.keenable.get_monitor_deliveries(mon.id, limit=2)
                    for dlv in deliveries:
                        for item in dlv.results:
                            if item.id in self._seen_results:
                                continue
                            self._seen_results.add(item.id)
                            if item.importance in ("major", "notable"):
                                msg = f"[{item.importance.upper()}] 监控「{mon.name}」发现动态：{item.title}"
                                payload = {
                                    "kind": "monitor",
                                    "monitor_id": mon.id,
                                    "monitor_name": mon.name,
                                    "importance": item.importance,
                                    "title": item.title,
                                    "url": item.url,
                                    "snippet": item.snippet[:240],
                                }
                                alerts.append(payload)
                                if self._on_alert:
                                    self._on_alert("monitor", msg, payload)
            except Exception:
                pass
        return alerts

    async def _run_loop(self) -> None:
        # Initial gentle delay so boot sequence stays crisp
        await asyncio.sleep(25.0)
        while True:
            try:
                await self.check_once()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(max(30, self.config.monitor_poll_seconds))
