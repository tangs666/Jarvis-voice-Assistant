"""Dual-mode browser adapter: Daily browser (default, zero-extension) + on-demand Managed CDP."""

from __future__ import annotations

import asyncio
import ctypes
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from PIL import Image

from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.executor._wait import (
    DEFAULT_WAIT_TIMEOUT_S,
    cancellable_sleep,
    capture_timeout_screenshot,
    wait_for_condition,
)
from jarvis.gui_agent.models import StepExecutionResult
from jarvis.gui_agent.sensing.screen_sensor import (
    ScreenSensor,
    is_viewport_non_blank,
    read_browser_address_url,
)
from jarvis.os_control.browser_cdp import EdgeCDPController, _find_edge_exe, resolve_browser_target
from jarvis.os_control.sky_context import ocr_pil_image
from jarvis.os_control.windows import resolve_app_executable

OPEN_URL_WAIT_TIMEOUT_S: float = 20.0

_PAGE_BLOCKED_RE = re.compile(
    r"(captcha|verify|verification|slider|滑块|安全验证|人机|验证码|"
    r"请登录|扫码登录|账号登录|登录后|login|passport|access\s*denied|\b403\b|"
    r"forbidden|blocked|风控|waf|访问受限|拦截)",
    re.IGNORECASE,
)


def classify_load_timeout_reason(
    observed_url: str,
    title: str,
    *,
    uia_texts: list[str] | tuple[str, ...] = (),
    ocr_texts: list[str] | tuple[str, ...] = (),
    content_ok: bool = False,
) -> tuple[str, str]:
    """Distinguish between '页面被拦' (anti-bot/login/captcha/403) and '页面慢' (blank/slow load)."""
    for candidate in (observed_url, title, *uia_texts, *ocr_texts):
        s = str(candidate or "").strip()
        if not s:
            continue
        m = _PAGE_BLOCKED_RE.search(s)
        if m:
            return "页面被拦", f"检测到验证/登录或访问拦截（{m.group(0)}）"
    if not content_ok:
        return "页面慢", "网页加载超过20秒仍为空白页面"
    return "页面慢", "页面在限定时间内未完成渲染"
from jarvis.os_control.desktop import (
    DesktopController,
    _win32_get_clipboard,
    _win32_restore_clipboard_formats,
    _win32_set_clipboard,
    _win32_snapshot_clipboard_formats,
)

_NOISE_LINE_RE = re.compile(
    r"^(首页|番剧|直播|游戏中心|会员购|漫画|赛事|下载客户端|登录|注册|大会员|消息|动态|收藏|历史|创作中心|投稿|"
    r"综合|视频|用户|专栏|直播|全部|筛选|综合排序|最多播放|最新发布|最多弹幕|最多收藏|"
    r"上一页|下一页|刷新|返回|搜索|广告|赞助|跳转至|确定|取消|更多|展开|收起|"
    r"加载中\.{0,3}|正在加载\.{0,3}|loading\.{0,3}|请稍候\.{0,3}|新标签页|about:blank|"
    r"[\d:：\-万播放点赞评论·\s]+)$",
    re.IGNORECASE,
)


def parse_top_titles_from_text(raw_text: str, *, query: str = "", count: int = 3) -> list[str]:
    """Extract top N likely result titles from Ctrl+A/Ctrl+C copied page text (zero OCR)."""
    if not raw_text:
        return []
    q_low = (query or "").strip().lower()
    seen: set[str] = set()
    candidates: list[str] = []
    for raw_line in raw_text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip(" \t\r\n·|•-—")
        if len(line) < 6 or len(line) > 72:
            continue
        if _NOISE_LINE_RE.match(line):
            continue
        if line.startswith(("http://", "https://", "www.", "©", "Copyright", "ICP")):
            continue
        # Skip timestamp / pure stats lines
        if re.fullmatch(r"[\d.]+万?[\s·播放观看弹幕评论点赞前小时天月年\-:]+", line):
            continue
        low = line.lower()
        if low in seen:
            continue
        seen.add(low)
        candidates.append(line)

    if q_low:
        matched = [c for c in candidates if q_low in c.lower()]
        rest = [c for c in candidates if q_low not in c.lower()]
        candidates = matched + rest
    return candidates[: max(1, int(count))]


class BrowserAdapter:
    """Browser automation prioritizing the user's daily logged-in Edge/Chrome with zero setup.

    Managed CDP mode is strictly ON-DEMAND: never started automatically in daily mode.
    """

    def __init__(
        self,
        desktop: DesktopController,
        cdp: EdgeCDPController,
        sensor: ScreenSensor,
        *,
        default_mode: str = "daily",
        on_announce: Callable[[str], Any] | None = None,
    ) -> None:
        self.desktop = desktop
        self.cdp = cdp
        self.sensor = sensor
        self.default_mode = "managed" if default_mode == "managed" else "daily"
        self._on_announce = on_announce
        self._last_cold_launched_url: str = ""

    def _find_daily_browser(self) -> Any:
        browser_procs = ("msedge.exe", "chrome.exe", "firefox.exe", "msedge", "chrome", "firefox")
        try:
            windows = self.desktop.list_windows(60)
        except Exception:
            windows = []
        candidates: list[Any] = []
        for w in windows:
            pl = (w.process or "").lower()
            tl = (w.title or "").lower()
            if any(tag in tl for tag in ("j.a.r.v.i.s.", "mark xcix")):
                continue
            if pl in browser_procs:
                candidates.append(w)
        if candidates:
            candidates.sort(key=lambda w: (1 if getattr(w, "minimized", False) else 0, -getattr(w, "area", 0)))
            return candidates[0]
        for name in ("msedge", "edge", "chrome", "浏览器"):
            win = self.desktop.find_window(name)
            if win is not None:
                return win
        return None

    def _launch_daily_browser_process(self, initial_url: str = "") -> tuple[bool, str]:
        """Launch the user's normal daily browser via resolved absolute .exe path (NO about:blank / NO webbrowser.open)."""
        raw = (initial_url or "").strip()
        start_url = raw if raw.startswith(("http://", "https://")) else "https://www.bing.com"
        exe = _find_edge_exe()
        if not exe:
            resolved = (
                resolve_app_executable("edge")
                or resolve_app_executable("chrome")
                or resolve_app_executable("firefox")
            )
            exe = str(resolved) if resolved is not None else None
        if not exe or not Path(exe).is_file():
            return False, "没找到浏览器，请告诉我安装路径"
        try:
            subprocess.Popen([str(Path(exe).resolve()), start_url], shell=False)
            self._last_cold_launched_url = start_url
            return True, exe
        except Exception as exc:
            return False, f"启动浏览器失败：{exc}"

    async def ensure_daily_browser_focused(
        self,
        *,
        initial_url: str = "",
        allow_cold_launch: bool = True,
        token: CancellationToken | None = None,
    ) -> tuple[bool, str]:
        self._last_cold_launched_url = ""
        win = self._find_daily_browser()
        if win is None:
            if not allow_cold_launch:
                return False, "未检测到已打开的浏览器窗口，已禁止冷启动"
            ok_l, msg_l = self._launch_daily_browser_process(initial_url)
            if not ok_l:
                return False, msg_l
            found_box: list[Any] = [None]

            def _has_browser() -> bool:
                w = self._find_daily_browser()
                if w is not None:
                    found_box[0] = w
                    return True
                return False

            ok_wait = await wait_for_condition(
                _has_browser,
                timeout_s=DEFAULT_WAIT_TIMEOUT_S,
                interval_s=0.25,
                token=token,
            )
            if token is not None and token.is_cancelled:
                return False, "操作已取消"
            if not ok_wait or found_box[0] is None:
                shot = capture_timeout_screenshot(self.sensor, "browser_window")
                suffix = f"（截图：{Path(shot).name}）" if shot else ""
                return False, f"等待超时（{DEFAULT_WAIT_TIMEOUT_S:.1f}s）：未检测到已打开的浏览器窗口{suffix}"
            win = found_box[0]
        ok, msg = self.desktop.focus_window(win.process or win.title)
        if not ok:
            ok, msg = self.desktop.focus_window("浏览器")
        return ok, msg if not ok else f"浏览器已置前：{win.title}"

    def _use_managed(self, requested_mode: str = "") -> bool:
        mode = (requested_mode or self.default_mode).strip().lower()
        return mode == "managed"

    async def open_url(
        self,
        target: str,
        *,
        search_query: str = "",
        mode: str = "",
        token: CancellationToken | None = None,
    ) -> StepExecutionResult:
        t0 = time.perf_counter()
        url = resolve_browser_target(target, search_query=search_query)

        if self._use_managed(mode):
            if self._on_announce is not None:
                self._on_announce("现在切到托管浏览器")
            snap = await self.cdp.open_page(target, search_query=search_query, token=token)
            ok = bool(snap.get("ok"))
            return StepExecutionResult(
                ok=ok,
                action="open_url",
                method_used="cdp_managed",
                summary=f"已打开：{snap.get('title') or url}" if ok else "",
                error=str(snap.get("error") or "") if not ok else "",
                data=snap,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            )

        # Daily mode (DEFAULT): reuse existing browser, Ctrl+L -> clipboard paste URL -> Enter -> wait for condition
        ok_f, msg_f = await self.ensure_daily_browser_focused(
            initial_url=url,
            allow_cold_launch=True,
            token=token,
        )
        if not ok_f:
            return StepExecutionResult(
                ok=False,
                action="open_url",
                method_used="daily_ctrl_l",
                error=msg_f,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            )

        cold_launched = self._last_cold_launched_url == url
        initial_title = (self.sensor.get_active_window_meta().title or "").strip()
        if not cold_launched:
            prev_clip = _win32_get_clipboard()
            prev_formats = _win32_snapshot_clipboard_formats() if prev_clip is None else []
            try:
                self.desktop.send_hotkey("ctrl+l")
                if not await cancellable_sleep(0.15, token=token):
                    return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")
                if not _win32_set_clipboard(url):
                    return StepExecutionResult(ok=False, action="open_url", method_used="daily_ctrl_l", error="写入剪贴板失败")
                self.desktop.send_hotkey("ctrl+v")
                if not await cancellable_sleep(0.18, token=token):
                    return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")
                self.desktop.send_hotkey("enter")
                if not await cancellable_sleep(0.25, token=token):
                    return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")
            finally:
                if prev_clip is not None:
                    _win32_set_clipboard(prev_clip)
                elif prev_formats:
                    _win32_restore_clipboard_formats(prev_formats)

        def _is_real_hwnd(hwnd: int) -> bool:
            if sys.platform != "win32" or not hwnd:
                return False
            try:
                return bool(ctypes.windll.user32.IsWindow(int(hwnd)))
            except Exception:
                return False

        parsed_exp = urlparse(url)
        raw_host = parsed_exp.netloc.lower()
        for sub_prefix in ("www.", "search.", "s.", "m.", "so."):
            if raw_host.startswith(sub_prefix):
                raw_host = raw_host[len(sub_prefix) :]
        expected_host = raw_host
        host_stem = expected_host.split(".")[0] if expected_host else ""
        q_hint = (search_query or "").strip().lower()
        last_checks: dict[str, Any] = {
            "url_ok": False,
            "title_ok": False,
            "content_ok": False,
            "observed_url": "",
            "observed_title": "",
            "non_bg_ratio": 0.0,
            "uia_named_count": 0,
        }

        refocus_attempts = [0]
        browser_proc_set = {"msedge.exe", "chrome.exe", "firefox.exe", "msedge", "chrome", "firefox"}

        def _page_ready() -> bool:
            active_now = self.sensor.get_active_window_meta()
            proc_low = (active_now.process or "").strip().lower()
            if proc_low and proc_low not in browser_proc_set and refocus_attempts[0] < 2:
                bwin = self._find_daily_browser()
                if bwin is not None:
                    refocus_attempts[0] += 1
                    self.desktop.focus_window(bwin.process or bwin.title)
                    active_now = self.sensor.get_active_window_meta()
            cur_t = (active_now.title or "").strip()
            cur_t_low = cur_t.lower()
            real_win = _is_real_hwnd(int(active_now.hwnd or 0))

            # 1) URL condition
            obs_url = ""
            if real_win:
                obs_url = read_browser_address_url(int(active_now.hwnd or 0))
            if obs_url:
                obs_url_low = unquote(obs_url).lower()
                url_ok = (expected_host in obs_url_low) if expected_host else bool(obs_url_low.startswith(("http://", "https://")))
            elif real_win:
                url_ok = bool((expected_host and expected_host in cur_t_low) or (host_stem and host_stem in cur_t_low))
            else:
                url_ok = url.startswith(("http://", "https://"))

            # 2) Title condition
            bad_titles = ("about:blank", "新标签页", "loading", "加载中...", "加载中", "无标题")
            title_ok = bool(
                cur_t
                and cur_t_low not in bad_titles
                and (
                    cold_launched
                    or cur_t != initial_title
                    or (q_hint and q_hint in cur_t_low)
                    or (host_stem and host_stem in cur_t_low)
                )
            )

            # 3) Rendered non-blank content condition (prevents blank white page false success!)
            non_bg_ratio = 0.0
            uia_named_count = 0
            raw_img = None
            try:
                raw_img = self.sensor.capture_screen_pil(region=active_now.rect)
            except Exception:
                raw_img = None

            if isinstance(raw_img, Image.Image):
                non_blank, non_bg_ratio = is_viewport_non_blank(raw_img)
                if real_win:
                    try:
                        ctrls = self.sensor.read_uia_controls(hwnd=int(active_now.hwnd or 0), max_controls=35, max_depth=4)
                        uia_named_count = sum(1 for c in ctrls if (getattr(c, "name", "") or "").strip() and not getattr(c, "is_password", False))
                    except Exception:
                        uia_named_count = 0
                    content_ok = bool(non_blank and non_bg_ratio >= 0.08)
                else:
                    content_ok = non_blank
            else:
                content_ok = not real_win

            last_checks.update(
                {
                    "url_ok": url_ok,
                    "title_ok": title_ok,
                    "content_ok": content_ok,
                    "observed_url": obs_url,
                    "observed_title": cur_t,
                    "non_bg_ratio": non_bg_ratio,
                    "uia_named_count": uia_named_count,
                }
            )
            return url_ok and title_ok and content_ok

        page_timeout = DEFAULT_WAIT_TIMEOUT_S if DEFAULT_WAIT_TIMEOUT_S != 15.0 else OPEN_URL_WAIT_TIMEOUT_S
        ok_ready = await wait_for_condition(
            _page_ready,
            timeout_s=page_timeout,
            interval_s=0.35,
            token=token,
        )
        if token is not None and token.is_cancelled:
            return StepExecutionResult(ok=False, action="open_url", paused=True, error="已暂停")

        active = self.sensor.get_active_window_meta()
        if not ok_ready:
            missing_parts = [
                label
                for key, label in (("url_ok", "URL"), ("title_ok", "标签标题"), ("content_ok", "非空白渲染内容"))
                if not last_checks.get(key)
            ]
            uia_texts: list[str] = []
            ocr_texts: list[str] = []
            if _is_real_hwnd(int(active.hwnd or 0)):
                try:
                    ctrls = self.sensor.read_uia_controls(hwnd=int(active.hwnd or 0), max_controls=35, max_depth=4)
                    uia_texts = [str(getattr(c, "name", "") or "") for c in ctrls if getattr(c, "name", "")]
                except Exception:
                    uia_texts = []
                if float(last_checks.get("non_bg_ratio") or 0.0) >= 0.02 and active.rect:
                    try:
                        snap_img = self.sensor.capture_screen_pil(region=active.rect)
                        if isinstance(snap_img, Image.Image):
                            ocr_texts = [ln.text for ln in ocr_pil_image(snap_img, upscale=1.2, timeout=2.5)]
                    except Exception:
                        ocr_texts = []
            timeout_category, timeout_detail = classify_load_timeout_reason(
                str(last_checks.get("observed_url", "")),
                str(active.title or ""),
                uia_texts=uia_texts,
                ocr_texts=ocr_texts,
                content_ok=bool(last_checks.get("content_ok")),
            )
            shot = capture_timeout_screenshot(self.sensor, f"open_url_{host_stem or 'page'}")
            suffix = f"（截图：{Path(shot).name}）" if shot else ""
            return StepExecutionResult(
                ok=False,
                action="open_url",
                method_used="daily_ctrl_l",
                error=f"等待超时（{page_timeout:.1f}s）：【{timeout_category}】（{timeout_detail}），未满足 {'/'.join(missing_parts)}{suffix}",
                data={
                    "url": url,
                    "observed_url": last_checks.get("observed_url", ""),
                    "title": active.title,
                    "checks": dict(last_checks),
                    "timeout_category": timeout_category,
                    "timeout_detail": timeout_detail,
                    "timeout_s": page_timeout,
                    "screenshot_path": shot or "",
                    "mode": "daily",
                },
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            )

        return StepExecutionResult(
            ok=True,
            action="open_url",
            method_used="daily_ctrl_l",
            summary=f"已打开网页：{active.title or url}",
            data={
                "url": url,
                "observed_url": last_checks.get("observed_url", ""),
                "title": active.title,
                "query": search_query,
                "checks": dict(last_checks),
                "mode": "daily",
            },
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )

    async def read_top_results(
        self,
        *,
        query: str = "",
        count: int = 3,
        mode: str = "",
        allow_cold_launch: bool = False,
        token: CancellationToken | None = None,
    ) -> StepExecutionResult:
        t0 = time.perf_counter()
        if self._use_managed(mode):
            res = await self.cdp.extract_top_titles(count=count, token=token)
            titles = list(res.get("titles") or [])
            return StepExecutionResult(
                ok=bool(titles),
                action="browser_read_top",
                method_used="cdp_dom",
                summary="；".join(titles[:count]) if titles else "",
                error="" if titles else str(res.get("error") or "未提取到结果标题"),
                data={"titles": titles, "query": query},
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            )

        # Daily mode priority: Ctrl+A -> Ctrl+C -> parse clipboard text (restore prior clipboard!)
        ok_f, msg_f = await self.ensure_daily_browser_focused(
            allow_cold_launch=allow_cold_launch,
            token=token,
        )
        if not ok_f:
            return StepExecutionResult(ok=False, action="browser_read_top", method_used="daily_clipboard", error=msg_f)

        blocked, b_reason = self.sensor.check_sensitive_block()
        if blocked:
            return StepExecutionResult(
                ok=False,
                action="browser_read_top",
                method_used="blocked",
                sensitive_blocked=True,
                error=b_reason or "这个页面我不碰",
            )

        # Poll Ctrl+A -> Ctrl+C -> parse clipboard text so slow pages finish loading (never return '加载中...').
        prev_clip = _win32_get_clipboard()
        prev_formats = _win32_snapshot_clipboard_formats() if prev_clip is None else []
        copied = ""
        titles: list[str] = []
        method = "daily_clipboard"
        deadline = time.monotonic() + 5.5
        try:
            for attempt in range(9):
                if token is not None and token.is_cancelled:
                    return StepExecutionResult(ok=False, action="browser_read_top", paused=True, error="已暂停")
                self.desktop.send_hotkey("ctrl+a")
                if not await cancellable_sleep(0.12, token=token):
                    return StepExecutionResult(ok=False, action="browser_read_top", paused=True, error="已暂停")
                self.desktop.send_hotkey("ctrl+c")
                if not await cancellable_sleep(0.2, token=token):
                    return StepExecutionResult(ok=False, action="browser_read_top", paused=True, error="已暂停")
                copied = _win32_get_clipboard() or ""
                self.desktop.send_hotkey("esc")
                titles = parse_top_titles_from_text(copied, query=query, count=count)
                if titles:
                    break
                if time.monotonic() >= deadline or attempt >= 8:
                    break
                if not await cancellable_sleep(0.5, token=token):
                    return StepExecutionResult(ok=False, action="browser_read_top", paused=True, error="已暂停")
        finally:
            if prev_clip is not None:
                _win32_set_clipboard(prev_clip)
            elif prev_formats:
                _win32_restore_clipboard_formats(prev_formats)

        # Fallback to WinRT OCR ONLY when clipboard copy produced no usable titles after polling
        if not titles:
            method = "winrt_ocr_fallback"
            obs = self.sensor.observe(capture_screenshot=True, include_controls=False, include_ocr=True)
            if obs.sensitive_blocked:
                return StepExecutionResult(
                    ok=False,
                    action="browser_read_top",
                    sensitive_blocked=True,
                    error=obs.block_reason or "这个页面我不碰",
                )
            ocr_text = "\n".join(str(it.get("text") or "") for it in obs.ocr_lines)
            titles = parse_top_titles_from_text(ocr_text, query=query, count=count)

        shot_path = ""
        if not titles:
            shot = capture_timeout_screenshot(self.sensor, "browser_results")
            shot_path = shot or ""
        return StepExecutionResult(
            ok=bool(titles),
            action="browser_read_top",
            method_used=method,
            summary="；".join(titles[:count]) if titles else "",
            error="" if titles else "页面没加载出来或未读到结果标题",
            data={"titles": titles, "query": query, "copied_chars": len(copied), "screenshot_path": shot_path},
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )

    async def tab_action(self, op: str, *, target: str = "", mode: str = "", token: CancellationToken | None = None) -> StepExecutionResult:
        operation = (op or "new").strip().lower()
        if self._use_managed(mode):
            if operation == "new":
                res = await self.cdp.new_tab(target or "about:blank", token=token)
            elif operation == "switch":
                idx = int(target) if target.isdigit() else 0
                res = await self.cdp.switch_tab(idx, token=token)
            elif operation == "close":
                res = await self.cdp.close_tab(token=token)
            elif operation == "refresh":
                res = await self.cdp.refresh(token=token)
            elif operation == "back":
                res = await self.cdp.go_back(token=token)
            else:
                return StepExecutionResult(ok=False, action="browser_tab", error=f"不支持的标签页操作：{operation}")
            ok = bool(res.get("ok"))
            return StepExecutionResult(ok=ok, action="browser_tab", method_used="cdp_managed", summary=f"标签页已执行：{operation}" if ok else "", error=str(res.get("error") or ""), data=res)

        ok_f, msg_f = await self.ensure_daily_browser_focused(token=token)
        if not ok_f:
            return StepExecutionResult(ok=False, action="browser_tab", method_used="daily_hotkey", error=msg_f)

        hotkey_map = {
            "new": "ctrl+t",
            "switch": "ctrl+tab",
            "close": "ctrl+w",
            "refresh": "f5",
            "back": "alt+left",
        }
        hk = hotkey_map.get(operation)
        if not hk:
            return StepExecutionResult(ok=False, action="browser_tab", error=f"不支持的标签页操作：{operation}")
        if operation == "switch" and target.isdigit() and 1 <= int(target) <= 9:
            hk = f"ctrl+{int(target)}"
        ok, msg = self.desktop.send_hotkey(hk)
        return StepExecutionResult(ok=ok, action="browser_tab", method_used="daily_hotkey", summary=msg if ok else "", error="" if ok else msg)

    async def scroll(self, direction: str = "down", amount: int = 1, *, mode: str = "", token: CancellationToken | None = None) -> StepExecutionResult:
        d = (direction or "down").strip().lower()
        steps = max(1, min(int(amount or 1), 10))
        if self._use_managed(mode):
            res = await self.cdp.scroll(direction=d, amount=650 * steps, token=token)
            return StepExecutionResult(ok=bool(res.get("ok")), action="scroll", method_used="cdp_managed", summary=f"已向{d}滚动", data=res)

        ok_f, msg_f = await self.ensure_daily_browser_focused(token=token)
        if not ok_f:
            return StepExecutionResult(ok=False, action="scroll", method_used="daily_key", error=msg_f)
        key_map = {"down": "page_down", "up": "page_up", "bottom": "end", "top": "home"}
        key = key_map.get(d, "page_down")
        count = 1 if d in ("top", "bottom") else steps
        for _ in range(count):
            self.desktop.send_hotkey(key)
            await asyncio.sleep(0.18)
        return StepExecutionResult(ok=True, action="scroll", method_used="daily_key", summary=f"已向{d}滚动{count}屏")
