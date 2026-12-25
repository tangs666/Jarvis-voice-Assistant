"""Short-video adapter for 抖音 / 快手 / B站 using keyboard navigation (NO mouse dragging) & pixel-diff verification."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from urllib.parse import urlparse

from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.executor._wait import cancellable_sleep, capture_timeout_screenshot, wait_for_condition
from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter
from jarvis.gui_agent.models import StepExecutionResult
from jarvis.gui_agent.sensing.screen_sensor import (
    ScreenSensor,
    compute_region_pixel_diff,
    read_browser_address_url,
)
from jarvis.os_control.desktop import (
    ADMIN_ELEVATION_ERROR,
    DesktopController,
    _win32_get_clipboard,
    _win32_restore_clipboard_formats,
    _win32_set_clipboard,
    _win32_snapshot_clipboard_formats,
    is_window_elevated_above_current,
)
from jarvis.os_control.sky_context import ocr_pil_image
from jarvis.os_control.windows import AppLauncher, resolve_app_executable

_BROWSER_PROCS = ("msedge.exe", "chrome.exe", "firefox.exe", "msedge", "chrome", "firefox")
_SINGLE_VIDEO_HOSTS = ("v.qq.com", "iqiyi.com", "youku.com", "acfun.cn", "mgtv.com")


def classify_video_scene(
    title: str,
    process: str,
    *,
    url: str = "",
    controls: list[Any] | None = None,
) -> tuple[str, str]:
    """Classify whether the current window is a vertical short-video feed.

    Returns (scene, reason) where scene is:
      - "short_video_feed": safe to swipe with Up/Down keys
      - "single_video_page": single/long-form video player (Down key adjusts volume!)
      - "unknown": uncertain (refuse to swipe!)
    """
    t = (title or "").strip().lower()
    p = (process or "").strip().lower()
    u = (url or "").strip().lower()
    parsed = urlparse(u) if u.startswith(("http://", "https://")) else None
    host = parsed.netloc.removeprefix("www.") if parsed else ""
    path = parsed.path if parsed else ""

    # Block login / captcha / settings pages immediately
    if any(k in t for k in ("登录", "验证码", "安全验证", "captcha", "设置")):
        return "unknown", "当前为登录/验证/设置页面"

    # 1. Explicitly reject single long-video pages (Bilibili video, YouTube watch, Tencent/iQIYI/Youku)
    if "bilibili.com/video/" in u or "b23.tv/" in u or "youtube.com/watch" in u:
        return "single_video_page", "单视频播放页（方向下键会调音量而非切视频）"
    if any(h in host or h in u for h in _SINGLE_VIDEO_HOSTS):
        return "single_video_page", "长视频播放站点"
    if any(k in t for k in ("哔哩哔哩", "bilibili")) and "/shorts/" not in u:
        return "single_video_page", "B站页面不支持方向键切短视频"

    # 2. Native desktop short-video clients
    if p in ("douyin.exe", "kuaishou.exe", "douyin", "kuaishou"):
        if "搜索" in t:
            return "unknown", "当前为客户端搜索结果页，不确定是否为短视频流"
        return "short_video_feed", f"原生短视频客户端（{process}）"

    # 3. Browser short-video feeds (require explicit feed URL or unambiguous feed title)
    if p in _BROWSER_PROCS:
        if u:
            if "youtube.com/shorts/" in u:
                return "short_video_feed", "YouTube Shorts 短视频流"
            if "kuaishou.com/short-video" in u or "kuaishou.com/brilliant" in u:
                return "short_video_feed", "快手短视频流"
            if "douyin.com" in host or "douyin.com" in u:
                if "/search/" in path or "/search?" in u:
                    return "unknown", "抖音搜索结果网格页，不确定是否处于单列短视频流"
                if path in ("", "/") or any(path.startswith(pref) for pref in ("/discover", "/follow", "/jingxuan", "/recommend", "/video/", "/user/")):
                    return "short_video_feed", "抖音短视频流"
                return "unknown", f"抖音子页面（{path}）不确定是否为短视频流"
            return "unknown", "当前网页不是已知短视频流"
        # No URL available (e.g. non-UIA browser or test) -> require explicit Douyin/Kuaishou non-search title
        if any(k in t for k in ("抖音", "douyin", "快手", "kuaishou")) and "搜索" not in t and "/search/" not in t:
            return "short_video_feed", "窗口标题匹配短视频平台"
        return "unknown", "未获取到网页 URL 且标题不能确认是短视频流"

    return "unknown", "当前前台不是短视频客户端或浏览器"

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

    async def open_platform(
        self,
        platform: str,
        *,
        mode: str = "daily",
        token: CancellationToken | None = None,
        timeout_s: float = 10.0,
    ) -> StepExecutionResult:
        """Open 抖音/快手 cleanly: focus existing -> launch native exe & wait -> fallback to web browser."""
        plat = _PLATFORM_WEB_ALIAS.get((platform or "抖音").strip().lower(), "抖音")
        aliases = ("抖音", "douyin") if plat == "抖音" else ("快手", "kuaishou") if plat == "快手" else (plat,)

        for alias in aliases:
            win = self.desktop.find_window(alias)
            if win is not None:
                ok_f, msg_f = self.desktop.focus_window(alias)
                if ok_f:
                    return StepExecutionResult(
                        ok=True,
                        action="open_app",
                        method_used="focus_existing",
                        summary=f"{plat}已打开",
                        data={"platform": plat},
                    )
                if ADMIN_ELEVATION_ERROR in msg_f or is_window_elevated_above_current(getattr(win, "hwnd", 0)):
                    return StepExecutionResult(ok=False, action="open_app", method_used="uipi_guard", error=ADMIN_ELEVATION_ERROR)

        # Prefer installed native client when available, waiting until its real window appears
        exe = resolve_app_executable(plat)
        if exe is not None:
            ok, msg = self.launcher.launch(plat)
            if ok:
                matched_alias = [plat]

                def _client_ready() -> bool:
                    for a in aliases:
                        if self.desktop.find_window(a) is not None:
                            matched_alias[0] = a
                            return True
                    return False

                ready = await wait_for_condition(_client_ready, timeout_s=max(1.0, float(timeout_s)), interval_s=0.35, token=token)
                if ready:
                    try:
                        self.desktop.focus_window(matched_alias[0])
                    except Exception:
                        pass
                    return StepExecutionResult(
                        ok=True,
                        action="open_app",
                        method_used="native_video_client",
                        summary=f"{plat}已打开",
                        data={"platform": plat, "detail": msg},
                    )
                if token is not None and token.is_cancelled:
                    return StepExecutionResult(ok=False, action="open_app", paused=True, error="已暂停")
                # Native client failed to show a window within timeout -> fall back to web version with screenshot diagnostic
                capture_timeout_screenshot(self.sensor, label=f"open_video_{plat}")

        res = await self.browser.open_url(plat, mode=mode, token=token)
        res.data["platform"] = plat
        if res.ok:
            res.method_used = "browser_fallback"
            res.summary = f"已在浏览器打开{plat}"
        return res

    def _locate_native_search_bar(self, win: Any) -> tuple[int, int] | None:
        """Find the search input inside native Douyin/Kuaishou desktop window (UIA -> OCR -> top-bar anchor)."""
        hwnd = int(getattr(win, "hwnd", 0) or 0)
        rect = getattr(win, "rect", None)
        if not rect or len(rect) != 4:
            try:
                active = self.sensor.get_active_window_meta()
                if active is not None and active.rect and len(active.rect) == 4:
                    rect = active.rect
            except Exception:
                rect = None
        if not rect or rect[2] <= rect[0] + 200 or rect[3] <= rect[1] + 200:
            return None
        left, top, right, bottom = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
        win_w, win_h = right - left, bottom - top

        # 1. UIA top search box
        try:
            controls = self.sensor.read_uia_controls(hwnd=hwnd, max_controls=80, max_depth=6)
            for c in controls:
                if c.is_password or not c.rect:
                    continue
                cy = (c.rect[1] + c.rect[3]) / 2.0
                if (cy - top) / max(1, win_h) > 0.22:
                    continue
                if c.control_type in ("SearchBoxControl", "EditControl", "ComboBoxControl") or (
                    "搜索" in (c.name or "") and (c.rect[2] - c.rect[0]) >= 60
                ):
                    return ((c.rect[0] + c.rect[2]) // 2, (c.rect[1] + c.rect[3]) // 2)
        except Exception:
            pass

        # 2. OCR top strip (Electron/Chromium apps like Douyin expose search hint visually)
        try:
            strip_h = max(72, min(140, int(win_h * 0.16)))
            strip_img = self.sensor.capture_screen_pil(region=(left, top, right, top + strip_h))
            if strip_img is not None:
                lines = ocr_pil_image(strip_img, upscale=1.5, timeout=6.0)
                for ln in lines:
                    txt = (ln.text or "").strip()
                    if not txt:
                        continue
                    cx = left + ln.x + ln.w // 2
                    cy = top + ln.y + ln.h // 2
                    if "搜索你感兴趣" in txt or ("搜" in txt and len(txt) >= 3):
                        return (cx, cy)
                for ln in lines:
                    txt = (ln.text or "").strip()
                    if txt in ("搜索", "Search"):
                        target_x = max(left + int(win_w * 0.25), left + ln.x - 120)
                        return (target_x, top + ln.y + ln.h // 2)
        except Exception:
            pass

        # 3. Safe relative top-bar anchor for native Douyin desktop client
        return (left + int(win_w * 0.44), top + min(52, max(24, int(win_h * 0.045))))

    async def open_and_search(
        self,
        platform: str,
        query: str = "",
        *,
        mode: str = "daily",
        prefer_native: bool = True,
        token: CancellationToken | None = None,
    ) -> StepExecutionResult:
        plat = _PLATFORM_WEB_ALIAS.get((platform or "抖音").strip().lower(), "抖音")
        aliases = ("抖音", "douyin") if plat == "抖音" else ("快手", "kuaishou") if plat == "快手" else (plat,)
        q = (query or "").strip()

        has_native_running = any(self.desktop.find_window(a) is not None for a in aliases)
        has_native_exe = resolve_app_executable(plat) is not None

        if prefer_native and (has_native_running or has_native_exe):
            open_res = await self.open_platform(plat, mode=mode, token=token)
            if not open_res.ok:
                return open_res
            if open_res.method_used == "browser_fallback":
                if q:
                    res = await self.browser.open_url(plat, search_query=q, mode=mode, token=token)
                    res.data["platform"] = plat
                    if res.ok:
                        res.summary = f"{plat}已搜索{q}"
                    return res
                return open_res
            if not q:
                return open_res

            # Allow native Electron UI to finish rendering search bar
            if not await cancellable_sleep(0.85, token=token):
                return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")

            win = None
            for a in aliases:
                w = self.desktop.find_window(a)
                if w is not None:
                    win = w
                    self.desktop.focus_window(a)
                    break
            search_xy = self._locate_native_search_bar(win) if win is not None else None
            if search_xy is None:
                return StepExecutionResult(
                    ok=False,
                    action="open_url",
                    method_used="native_video_search",
                    error=f"未定位到{plat}搜索框",
                    data={"platform": plat, "query": q},
                )

            prev_clip = _win32_get_clipboard()
            prev_formats = _win32_snapshot_clipboard_formats() if prev_clip is None else []
            try:
                self.desktop.mouse_action("click", x=search_xy[0], y=search_xy[1])
                if not await cancellable_sleep(0.25, token=token):
                    return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")
                if not _win32_set_clipboard(q):
                    return StepExecutionResult(ok=False, action="open_url", error="写入剪贴板失败")
                self.desktop.send_hotkey("ctrl+a")
                self.desktop.send_hotkey("ctrl+v")
                if not await cancellable_sleep(0.2, token=token):
                    return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")
                self.desktop.send_hotkey("enter")
                if not await cancellable_sleep(0.25, token=token):
                    return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")
            finally:
                if prev_clip is not None:
                    _win32_set_clipboard(prev_clip)
                elif prev_formats:
                    _win32_restore_clipboard_formats(prev_formats)

            await cancellable_sleep(0.9, token=token)
            return StepExecutionResult(
                ok=True,
                action="open_url",
                method_used="native_video_search",
                summary=f"{plat}已搜索{q}",
                data={"platform": plat, "query": q, "search_xy": list(search_xy)},
            )

        res = await self.browser.open_url(plat, search_query=q, mode=mode, token=token)
        res.data["platform"] = plat
        if res.ok and q:
            res.summary = f"{plat}已搜索{q}"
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
        cur_url = ""
        if (active.process or "").strip().lower() in _BROWSER_PROCS and active.hwnd:
            try:
                cur_url = read_browser_address_url(int(active.hwnd))
            except Exception:
                cur_url = ""
        scene, scene_reason = classify_video_scene(active.title, active.process, url=cur_url)
        if scene != "short_video_feed":
            return StepExecutionResult(
                ok=False,
                action="video_swipe",
                method_used="scene_guard",
                error="当前不确定是不是短视频流",
                data={"scene": scene, "reason": scene_reason, "url": cur_url, "title": active.title},
            )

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
