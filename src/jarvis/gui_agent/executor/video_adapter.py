"""Short-video adapter for 抖音 / 快手 / B站 using keyboard navigation (NO mouse dragging) & pixel-diff verification."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.executor._wait import cancellable_sleep
from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter
from jarvis.gui_agent.models import StepExecutionResult
from jarvis.gui_agent.sensing.screen_sensor import ScreenSensor, compute_region_pixel_diff
from jarvis.os_control.desktop import DesktopController
from jarvis.os_control.windows import AppLauncher

_VIDEO_OR_BROWSER_TOKENS = (
    "抖音",
    "douyin",
    "快手",
    "kuaishou",
    "b站",
    "bilibili",
    "哔哩哔哩",
    "msedge",
    "edge",
    "chrome",
    "firefox",
    "浏览器",
)

_PLATFORM_WEB_ALIAS = {
    "抖音": "抖音",
    "douyin": "抖音",
    "快手": "快手",
    "kuaishou": "快手",
    "b站": "b站",
    "bilibili": "b站",
    "哔哩哔哩": "b站",
}


class VideoAdapter:
    """Controls short-video playback & swiping cleanly via keys with pixel-diff verification."""

    def __init__(
        self,
        desktop: DesktopController,
        launcher: AppLauncher,
        browser: BrowserAdapter,
        sensor: ScreenSensor,
        *,
        pixel_diff_threshold: float = 0.015,
    ) -> None:
        self.desktop = desktop
        self.launcher = launcher
        self.browser = browser
        self.sensor = sensor
        self.pixel_diff_threshold = float(pixel_diff_threshold)

    async def open_and_search(
        self,
        platform: str,
        query: str = "",
        *,
        mode: str = "daily",
        token: CancellationToken | None = None,
    ) -> StepExecutionResult:
        plat = _PLATFORM_WEB_ALIAS.get((platform or "抖音").strip().lower(), "抖音")
        # If desktop client is already open, focus it; otherwise open web version in daily browser (zero setup)
        win = self.desktop.find_window(plat)
        if win is not None and not query:
            ok, msg = self.desktop.focus_window(plat)
            return StepExecutionResult(ok=ok, action="open_app", method_used="focus_window", summary=msg if ok else "", error="" if ok else msg)

        if win is not None and query:
            # Desktop app search via focus + Ctrl+F / search box
            ok_f, _ = self.desktop.focus_window(plat)
            if ok_f:
                await asyncio.sleep(0.25)
                res = await self.browser.open_url(plat, search_query=query, mode=mode, token=token)
                res.data["platform"] = plat
                return res

        res = await self.browser.open_url(plat, search_query=query, mode=mode, token=token)
        res.data["platform"] = plat
        if res.ok and query:
            res.summary = f"{plat}已搜索{query}"
        return res

    def _is_video_or_browser_foreground(self) -> bool:
        active = self.sensor.get_active_window_meta()
        hay = f"{active.title or ''} {active.process or ''}".lower()
        return any(tok in hay for tok in _VIDEO_OR_BROWSER_TOKENS)

    async def swipe(
        self,
        direction: str = "down",
        count: int = 1,
        *,
        token: CancellationToken | None = None,
    ) -> StepExecutionResult:
        """Swipe videos via Down/Up keys (NEVER mouse drag), verifying foreground & pixel diff."""
        t0 = time.perf_counter()
        d = (direction or "down").strip().lower()
        n = max(1, min(int(count or 1), 10))
        key = "up" if d in ("up", "prev", "previous") else "down"

        blocked, b_reason = self.sensor.check_sensitive_block()
        if blocked:
            return StepExecutionResult(ok=False, action="video_swipe", sensitive_blocked=True, error=b_reason or "这个页面我不碰")

        if not self._is_video_or_browser_foreground():
            return StepExecutionResult(
                ok=False,
                action="video_swipe",
                method_used="fg_guard",
                error="当前前台不是短视频或浏览器窗口，已拒绝发送翻页按键",
            )

        active = self.sensor.get_active_window_meta()
        region = active.rect if (active.rect and active.rect[2] > active.rect[0] + 100) else None

        diffs: list[float] = []
        consecutive_unchanged = 0
        swiped = 0
        for _ in range(n):
            if token is not None and token.is_cancelled:
                return StepExecutionResult(ok=False, action="video_swipe", paused=True, error="已暂停", data={"diffs": diffs, "swiped": swiped})
            before = None
            try:
                before = self.sensor.capture_screen_pil(region=region)
            except Exception:
                pass
            self.desktop.send_hotkey(key)
            if not await cancellable_sleep(0.65, token=token):
                return StepExecutionResult(ok=False, action="video_swipe", paused=True, error="已暂停", data={"diffs": diffs, "swiped": swiped})
            after = None
            try:
                after = self.sensor.capture_screen_pil(region=region)
            except Exception:
                pass
            diff = compute_region_pixel_diff(before, after) if (before is not None and after is not None) else 0.0
            diffs.append(round(diff, 4))
            swiped += 1
            if diff < self.pixel_diff_threshold:
                consecutive_unchanged += 1
                if consecutive_unchanged >= 2:
                    return StepExecutionResult(
                        ok=False,
                        action="video_swipe",
                        method_used=f"key_{key}",
                        error="滑不动了，可能是页面变了",
                        data={"swiped": swiped, "diffs": diffs, "unchanged_streak": consecutive_unchanged},
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                    )
            else:
                consecutive_unchanged = 0

        return StepExecutionResult(
            ok=True,
            action="video_swipe",
            method_used=f"key_{key}",
            summary=f"已{'上' if key == 'up' else '下'}滑{swiped}个视频",
            data={"swiped": swiped, "diffs": diffs, "direction": key},
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )

    def toggle_play_pause(self) -> StepExecutionResult:
        if not self._is_video_or_browser_foreground():
            return StepExecutionResult(ok=False, action="hotkey", error="当前前台不是短视频或浏览器窗口，已拒绝发送空格键")
        ok, _ = self.desktop.send_hotkey("space")
        return StepExecutionResult(
            ok=ok,
            action="hotkey",
            method_used="space_toggle",
            summary="已切换播放状态" if ok else "",
            error="" if ok else "切换播放状态失败",
        )
