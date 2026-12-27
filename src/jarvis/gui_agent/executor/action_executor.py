"""Unified ActionExecutor entrypoint enforcing priority order, safety gates & wait_until conditions."""

from __future__ import annotations

import asyncio
import ctypes
import sys
import time
import uuid
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.env_check import ensure_gui_platform_supported
from jarvis.gui_agent.executor._wait import (
    DEFAULT_WAIT_TIMEOUT_S,
    cancellable_sleep,
    capture_timeout_screenshot,
)
from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter
from jarvis.gui_agent.executor.chat_adapter import ChatAdapter, format_chat_confirm_prompt
from jarvis.gui_agent.executor.file_adapter import FileDesktopAdapter
from jarvis.gui_agent.executor.video_adapter import VideoAdapter
from jarvis.gui_agent.input_ledger import InputLedger, classify_input_verification
from jarvis.gui_agent.models import ActionType, GUIAction, StepExecutionResult
from jarvis.gui_agent.overlay_coexist import DEFAULT_KNOWN_CONFLICT_OVERLAYS, get_window_process_name
from jarvis.gui_agent.safety import (
    AppWhitelistGuard,
    EmergencyStopController,
    MouseTakeoverMonitor,
    is_chat_app_window,
    is_high_risk_action,
)
from jarvis.gui_agent.sensing.screen_sensor import ScreenSensor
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


_BROWSER_PROCESS_NAMES = frozenset(
    {"msedge.exe", "chrome.exe", "firefox.exe", "msedge", "chrome", "firefox", "brave.exe", "opera.exe"}
)
_NATIVE_FLOW_METHODS = frozenset({"native_video_search", "native_video_client", "focus_existing"})


@dataclass
class ExecutionContext:
    token: CancellationToken | None = None
    browser_mode: str = "daily"
    approved_high_risk: bool = False
    confirm_before_send: bool = True
    approved_apps: set[str] = field(default_factory=set)
    on_speak: Callable[[str], Any] | None = None
    attempt: int = 1


class ActionExecutor:
    """Single `execute(action, ctx)` entrypoint for the GUI Agent execution layer.

    Priority order: System API/CLI/CDP > UIAutomation > Clipboard paste > Key/Mouse simulation.
    """

    def __init__(
        self,
        *,
        desktop: DesktopController,
        sensor: ScreenSensor,
        browser: BrowserAdapter,
        chat: ChatAdapter,
        video: VideoAdapter,
        files: FileDesktopAdapter,
        whitelist: AppWhitelistGuard,
        emergency_stop: EmergencyStopController,
        mouse_monitor: MouseTakeoverMonitor | None = None,
        known_conflict_overlays: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self.desktop = desktop
        self.sensor = sensor
        self.browser = browser
        self.chat = chat
        self.video = video
        self.files = files
        self.whitelist = whitelist
        self.emergency_stop = emergency_stop
        self.mouse_monitor = mouse_monitor
        self.input_ledger = InputLedger()
        self._last_active_win: Any = None
        self._last_success_method_used: str = ""
        self._last_occlusion: tuple[bool, int, str, str] = (False, 0, "", "")
        self.known_conflict_overlays: set[str] = {
            p.strip().lower()
            for p in (known_conflict_overlays if known_conflict_overlays is not None else DEFAULT_KNOWN_CONFLICT_OVERLAYS)
            if p.strip()
        }

        if self.mouse_monitor is not None:
            self.desktop.on_programmatic_move = self.mouse_monitor.mark_programmatic_move

    def reset_task_state(self) -> None:
        """Reset per-task state so a prior task's method_used never leaks into a new task."""
        self._last_success_method_used = ""
        self._last_occlusion = (False, 0, "", "")

    def _check_aborted(self, ctx: ExecutionContext) -> StepExecutionResult | None:
        from jarvis.gui_agent.task_manager import format_pause_reason

        if self.emergency_stop.is_stopped:
            reason = format_pause_reason(self.emergency_stop.reason or "已暂停")
            return StepExecutionResult(ok=False, action="aborted", paused=True, error=reason, data={"paused_reason": reason})
        if self.mouse_monitor is not None and self.mouse_monitor.was_triggered:
            reason = format_pause_reason("mouse_takeover")
            return StepExecutionResult(ok=False, action="aborted", paused=True, error=reason, data={"paused_reason": reason})
        if ctx.token is not None and ctx.token.is_cancelled:
            reason = format_pause_reason(ctx.token.reason or "已暂停")
            return StepExecutionResult(ok=False, action="aborted", paused=True, error=reason, data={"paused_reason": reason})
        return None

    async def execute(self, action: GUIAction, ctx: ExecutionContext | None = None) -> StepExecutionResult:
        context = ctx or ExecutionContext()
        aborted = self._check_aborted(context)
        if aborted is not None:
            return aborted

        if action.action not in (ActionType.SPEAK, ActionType.ASK_USER):
            ensure_gui_platform_supported(action.action.value)

        # Hard sensitive-window check before any GUI observation or input (except explicit speak/ask/open_folder)
        active_win = None
        if action.action not in (ActionType.SPEAK, ActionType.ASK_USER, ActionType.OPEN_FOLDER, ActionType.OPEN_FILE):
            try:
                active_win = self.sensor.get_active_window_meta()
            except Exception:
                active_win = None
            blocked, reason = self.sensor.check_sensitive_block()
            if blocked:
                return StepExecutionResult(
                    ok=False,
                    action=action.action.value,
                    sensitive_blocked=True,
                    error=reason or "这个页面我不碰",
                )

        # Admin-elevation (UIPI) guard: report immediately without silent failure or retries!
        if action.action in (
            ActionType.CLICK,
            ActionType.TYPE,
            ActionType.HOTKEY,
            ActionType.SCROLL,
            ActionType.FOCUS_WINDOW,
            ActionType.CLOSE_WINDOW,
            ActionType.WINDOW_CONTROL,
        ):
            check_hwnd = int(getattr(active_win, "hwnd", 0) or 0) if active_win is not None else 0
            if action.action in (ActionType.FOCUS_WINDOW, ActionType.CLOSE_WINDOW, ActionType.WINDOW_CONTROL):
                tgt_w = (action.match or action.target or "").strip()
                if tgt_w and (action.operation or "").lower() not in ("list", "minimize_all"):
                    found_w = self.desktop.find_window(tgt_w)
                    check_hwnd = int(getattr(found_w, "hwnd", 0) or 0) if found_w is not None else 0
            if check_hwnd and is_window_elevated_above_current(check_hwnd):
                return StepExecutionResult(
                    ok=False,
                    action=action.action.value,
                    method_used="uipi_guard",
                    error=ADMIN_ELEVATION_ERROR,
                )

        # Default-deny sensitive input context guard (Item 4): keywords in target/focused control/siblings/OCR
        if action.action == ActionType.TYPE or (action.action == ActionType.CLICK and isinstance(action.value, str)):
            hint = str(action.value or action.target or "") if action.action == ActionType.CLICK else ""
            if hasattr(self.sensor, "check_sensitive_input_context"):
                in_res = self.sensor.check_sensitive_input_context(active=active_win, target_hint=hint)
                if isinstance(in_res, tuple) and len(in_res) == 2 and bool(in_res[0]):
                    return StepExecutionResult(
                        ok=False,
                        action=action.action.value,
                        sensitive_blocked=True,
                        error=str(in_res[1]) or "检测到敏感输入区域，请手动输入，程序不碰",
                    )

        # Software whitelist check across app/window/input actions (skip Jarvis host processes)
        app_target = (
            action.app
            or (action.target if action.action == ActionType.OPEN_APP else "")
            or ((action.match or action.target) if action.action in (ActionType.FOCUS_WINDOW, ActionType.CLOSE_WINDOW) else "")
            or (
                (action.target or action.match)
                if action.action == ActionType.WINDOW_CONTROL and (action.operation or "").lower() not in ("list", "minimize_all")
                else ""
            )
        )
        if not app_target and action.action in (ActionType.CLICK, ActionType.TYPE, ActionType.HOTKEY, ActionType.SCROLL):
            proc = str(getattr(active_win, "process", "") or "").strip()
            if proc and proc.lower() not in ("python.exe", "pythonw.exe", "msedgewebview2.exe"):
                app_target = proc
        if app_target and not self.whitelist.is_allowed(app_target) and app_target.lower() not in context.approved_apps:
            return StepExecutionResult(
                ok=False,
                action=action.action.value,
                needs_confirm=True,
                confirm_prompt=f"软件「{app_target}」不在白名单内，允许操作吗？",
                confirm_options=["允许", "取消"],
                error=f"白名单拦截：{app_target}",
            )

        # High-risk action gate (chat_send, delete, pay, uninstall, close window, chat Enter, etc.)
        high_risk, risk_reason = is_high_risk_action(
            action,
            active_window=active_win,
            confirm_before_send=context.confirm_before_send,
        )
        if high_risk and not context.approved_high_risk:
            prompt = action.question or f"即将执行高危操作（{risk_reason}），确认继续吗？"
            if action.action == ActionType.CHAT_SEND:
                draft = self.chat.active_draft
                if draft is not None:
                    prompt = format_chat_confirm_prompt(draft.app_label, draft.contact, draft.text)
            return StepExecutionResult(
                ok=False,
                action=action.action.value,
                needs_confirm=True,
                confirm_prompt=prompt,
                confirm_options=["确认", "取消"],
                error=f"等待高危确认：{risk_reason}",
            )

        self._last_active_win = active_win
        t0 = time.perf_counter()
        res = await self._dispatch(action, context)
        if res.ok:
            self._last_success_method_used = str(res.method_used or "")
        if not res.latency_ms:
            res.latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return res

    async def _dispatch(self, action: GUIAction, ctx: ExecutionContext) -> StepExecutionResult:
        act = action.action

        if act == ActionType.OPEN_APP:
            tgt = (action.target or action.app or "").strip()
            if tgt.lower() in ("抖音", "douyin", "快手", "kuaishou"):
                return await self.video.open_platform(tgt, mode=ctx.browser_mode, token=ctx.token)
            if hasattr(self.files, "open_app_async"):
                return await self.files.open_app_async(tgt, token=ctx.token)
            return self.files.open_app(tgt)

        if act == ActionType.FOCUS_WINDOW:
            target = action.match or action.target or action.app
            ok, msg = self.desktop.focus_window(target)
            return StepExecutionResult(ok=ok, action=act.value, method_used="win32_focus", summary=msg if ok else "", error="" if ok else msg)

        if act == ActionType.OPEN_URL:
            target = action.url or action.target
            query = str(action.value or action.text or "")
            if (target or "").strip().lower() in ("抖音", "douyin", "快手", "kuaishou") and action.meta.get("prefer_native", True):
                return await self.video.open_and_search(
                    target,
                    query=query,
                    mode=ctx.browser_mode,
                    prefer_native=True,
                    token=ctx.token,
                )
            return await self.browser.open_url(target, search_query=query, mode=ctx.browser_mode, token=ctx.token)

        if act == ActionType.BROWSER_TAB:
            return await self.browser.tab_action(action.operation or "new", target=action.target, mode=ctx.browser_mode, token=ctx.token)

        if act == ActionType.BROWSER_READ_TOP:
            if self._last_success_method_used in _NATIVE_FLOW_METHODS:
                fg = None
                try:
                    fg = self.sensor.get_active_window_meta()
                except Exception:
                    fg = self._last_active_win
                if fg is None:
                    fg = self._last_active_win
                fg_proc = str(getattr(fg, "process", "") or "").strip().lower()
                if fg_proc not in _BROWSER_PROCESS_NAMES:
                    return StepExecutionResult(
                        ok=True,
                        action=act.value,
                        method_used="skipped_native_flow",
                        summary="",
                    )
            count = int(action.amount or 3)
            query = str(action.value or action.text or "")
            return await self.browser.read_top_results(
                query=query,
                count=count,
                mode=ctx.browser_mode,
                allow_cold_launch=False,
                token=ctx.token,
            )

        if act == ActionType.CHAT_DRAFT:
            if ctx.attempt > 1:
                try:
                    return await self.chat.draft_message(
                        action.app,
                        action.contact,
                        action.text,
                        token=ctx.token,
                        is_retry=True,
                    )
                except TypeError:
                    pass
            return await self.chat.draft_message(action.app, action.contact, action.text, token=ctx.token)

        if act == ActionType.CHAT_SEND:
            res = await self.chat.confirm_send(token=ctx.token)
            if res.ok:
                self.input_ledger.mark_committed()
            return res

        if act == ActionType.CHAT_CLEAR:
            res = await self.chat.clear_and_retype(new_text=action.text, token=ctx.token)
            if res.ok:
                self.input_ledger.clear()
            return res

        if act == ActionType.CHAT_READ_DRAFT:
            return self.chat.read_draft()

        if act == ActionType.VIDEO_SWIPE:
            return await self.video.swipe(direction=action.direction, count=action.amount, token=ctx.token)

        if act == ActionType.OPEN_FOLDER:
            return self.files.open_folder(action.path or action.target)

        if act == ActionType.CLOSE_WINDOW:
            target = action.target or action.match
            ok, msg = self.desktop.window_action("close", target=target)
            return StepExecutionResult(ok=ok, action=act.value, method_used="win32_close", summary=msg if ok else "", error="" if ok else msg)

        if act == ActionType.WINDOW_CONTROL:
            op = (action.operation or "list").strip().lower()
            target = action.target or action.match
            ok, msg = self.desktop.window_action(op, target=target)
            return StepExecutionResult(ok=ok, action=act.value, method_used="win32_window", summary=msg if ok else "", error="" if ok else msg)

        if act == ActionType.OPEN_FILE:
            return self.files.open_file(action.path or action.target)

        if act == ActionType.CLIPBOARD:
            return self.files.clipboard_op(action.operation or "get", text=action.text)

        if act == ActionType.SCREENSHOT:
            return self.files.take_screenshot(save_path=action.path)

        if act == ActionType.TYPE:
            return await self._exec_type(action, ctx, self._last_active_win)

        if act == ActionType.HOTKEY:
            combo = "+".join(action.keys) if action.keys else action.target
            ok, msg = self.desktop.send_hotkey(combo)
            return StepExecutionResult(ok=ok, action=act.value, method_used="win32_sendinput", summary=msg if ok else "", error="" if ok else msg)

        if act == ActionType.SCROLL:
            return await self.browser.scroll(direction=action.direction, amount=action.amount, mode=ctx.browser_mode, token=ctx.token)

        if act == ActionType.CLICK:
            return await self._exec_click(action, ctx)

        if act == ActionType.WAIT:
            return await self._exec_wait(action, ctx)

        if act == ActionType.SPEAK:
            if ctx.on_speak is not None and action.text:
                ctx.on_speak(action.text)
            return StepExecutionResult(ok=True, action=act.value, method_used="tts_narrator", summary=action.text)

        if act == ActionType.ASK_USER:
            return StepExecutionResult(
                ok=True,
                action=act.value,
                method_used="ask_user",
                needs_confirm=True,
                confirm_prompt=action.question or action.text,
                confirm_options=list(action.options or ["确认", "取消"]),
                summary=action.question or action.text,
            )

        return StepExecutionResult(ok=False, action=act.value, error=f"不支持的动作：{act.value}")

    @staticmethod
    def _is_real_win32_window(active_win: Any) -> bool:
        if sys.platform != "win32" or active_win is None:
            return False
        hwnd = int(getattr(active_win, "hwnd", 0) or 0)
        if not hwnd:
            return False
        try:
            return bool(ctypes.windll.user32.IsWindow(hwnd))
        except Exception:
            return False

    def _type_target_key(self, action: GUIAction, active_win: Any) -> str:
        if action.target.strip():
            return action.target.strip().lower()
        if action.anchor.strip():
            return action.anchor.strip().lower()
        proc = str(getattr(active_win, "process", "") or "window").strip().lower()
        hwnd = int(getattr(active_win, "hwnd", 0) or 0)
        return f"{proc}:{hwnd}"

    def _uia_control_matches_window(self, ctrl: Any, active_win: Any) -> bool:
        """Verify that a UIA focused control belongs to the target active window/process."""
        if ctrl is None or active_win is None:
            return False
        target_hwnd = int(getattr(active_win, "hwnd", 0) or 0)
        target_pid = int(getattr(active_win, "pid", 0) or 0)
        ctrl_pid = int(getattr(ctrl, "ProcessId", 0) or 0)
        ctrl_hwnd = int(getattr(ctrl, "NativeWindowHandle", 0) or 0)

        if ctrl_hwnd == 0:
            cur = ctrl
            for _ in range(16):
                try:
                    parent = cur.GetParentControl()
                except Exception:
                    parent = None
                if parent is None:
                    break
                cur = parent
                ph = int(getattr(cur, "NativeWindowHandle", 0) or 0)
                if ph:
                    ctrl_hwnd = ph
                    break

        root_hwnd = ctrl_hwnd
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            if target_pid == 0 and target_hwnd > 0:
                try:
                    pid_buf = wintypes.DWORD(0)
                    user32.GetWindowThreadProcessId(target_hwnd, ctypes.byref(pid_buf))
                    target_pid = int(pid_buf.value or 0)
                except Exception:
                    pass
            if ctrl_hwnd > 0:
                try:
                    user32.GetAncestor.restype = wintypes.HWND
                    anc = user32.GetAncestor(ctrl_hwnd, 2)  # GA_ROOT = 2
                    if anc:
                        root_hwnd = int(anc)
                except Exception:
                    pass

        if target_hwnd > 0 and root_hwnd > 0:
            if root_hwnd != target_hwnd:
                return False
            if target_pid > 0 and ctrl_pid > 0 and ctrl_pid != target_pid:
                return False
            return True
        if target_pid > 0 and ctrl_pid > 0:
            return ctrl_pid == target_pid
        return False

    def _get_focused_control_rect(self, active_win: Any) -> tuple[int, int, int, int] | None:
        if not self._is_real_win32_window(active_win):
            return None
        try:
            import uiautomation as auto

            ctrl = auto.GetFocusedControl()
            if ctrl is None or bool(getattr(ctrl, "IsPassword", False)):
                return None
            if not self._uia_control_matches_window(ctrl, active_win):
                return None
            br = getattr(ctrl, "BoundingRectangle", None)
            if br is None:
                return None
            left = int(getattr(br, "left", 0))
            top = int(getattr(br, "top", 0))
            right = int(getattr(br, "right", 0))
            bottom = int(getattr(br, "bottom", 0))
            if (right - left) <= 4 or (bottom - top) <= 4:
                return None
            return (left, top, right, bottom)
        except Exception:
            return None

    def _read_uia_input_value(self, active_win: Any) -> str | None:
        if not self._is_real_win32_window(active_win):
            return None
        try:
            import uiautomation as auto

            ctrl = auto.GetFocusedControl()
            if ctrl is None or bool(getattr(ctrl, "IsPassword", False)):
                return None
            if not self._uia_control_matches_window(ctrl, active_win):
                return None
            vp = ctrl.GetValuePattern()
            if vp is None:
                return None
            val = vp.Value
            return None if val is None else str(val)
        except Exception:
            return None

    async def _read_clipboard_input_value(self, active_win: Any, *, ctx: ExecutionContext) -> str | None:
        if not self._is_real_win32_window(active_win):
            return None
        prev = _win32_get_clipboard()
        prev_formats = _win32_snapshot_clipboard_formats() if prev is None else []
        sentinel = f"__JARVIS_CLIP_PROBE_{uuid.uuid4().hex}__"
        try:
            if not _win32_set_clipboard(sentinel):
                return None
            ok_a, _ = self.desktop.send_hotkey("ctrl+a")
            if not ok_a:
                return None
            ok_c, _ = self.desktop.send_hotkey("ctrl+c")
            if not ok_c:
                return None
            await cancellable_sleep(0.08, token=ctx.token)
            val = _win32_get_clipboard()
            if val is None or val == sentinel or (prev is not None and val == prev):
                return None
            return str(val)
        except Exception:
            return None
        finally:
            if prev is not None:
                _win32_set_clipboard(prev)
            elif prev_formats:
                _win32_restore_clipboard_formats(prev_formats)

    def _read_ocr_input_value(self, active_win: Any) -> str | None:
        if not self._is_real_win32_window(active_win):
            return None
        rect = self._get_focused_control_rect(active_win)
        if rect is None:
            # Never compare whole-screen OCR against an input box; degrade to uncertain instead.
            return None
        left, top, right, bottom = rect
        try:
            cropped = self.sensor.capture_screen_pil(region=rect)
            if cropped is not None:
                lines = ocr_pil_image(cropped)
                if lines:
                    joined = "".join(
                        str(it.get("text", "") if isinstance(it, dict) else getattr(it, "text", ""))
                        for it in lines
                    ).strip()
                    if joined:
                        return joined[:20]
        except Exception:
            pass

        try:
            obs = self.sensor.observe(capture_screenshot=True, save_screenshot=False, include_controls=False, include_ocr=True)
            if obs is None or obs.sensitive_blocked or not obs.ocr_lines:
                return None
            obs_rect = getattr(getattr(obs, "active_window", None), "rect", None)
            off_x = int(obs_rect[0]) if isinstance(obs_rect, (tuple, list)) and len(obs_rect) == 4 and obs_rect[2] > obs_rect[0] + 40 else 0
            off_y = int(obs_rect[1]) if isinstance(obs_rect, (tuple, list)) and len(obs_rect) == 4 and obs_rect[2] > obs_rect[0] + 40 else 0
            tol = 4
            matched: list[str] = []
            for it in obs.ocr_lines:
                if not isinstance(it, dict):
                    continue
                txt = str(it.get("text", "") or "").strip()
                if not txt:
                    continue
                bbox = it.get("bbox")
                if isinstance(bbox, (tuple, list)) and len(bbox) == 4:
                    bx1, by1, bx2, by2 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
                    cx, cy = (bx1 + bx2) / 2.0, (by1 + by2) / 2.0
                elif all(k in it for k in ("x", "y", "w", "h")):
                    cx = off_x + float(it["x"]) + float(it["w"]) / 2.0
                    cy = off_y + float(it["y"]) + float(it["h"]) / 2.0
                else:
                    continue
                if (left - tol) <= cx <= (right + tol) and (top - tol) <= cy <= (bottom + tol):
                    matched.append(txt)
            joined = "".join(matched).strip()
            return joined[:20] if joined else None
        except Exception:
            return None

    async def _read_input_text(
        self,
        active_win: Any,
        *,
        ctx: ExecutionContext,
        include_ocr: bool = False,
    ) -> tuple[str | None, str]:
        if not self._is_real_win32_window(active_win):
            return None, "none"
        uia_val = self._read_uia_input_value(active_win)
        if uia_val is not None:
            return uia_val, "uia"
        clip_val = await self._read_clipboard_input_value(active_win, ctx=ctx)
        if clip_val is not None:
            return clip_val, "clipboard"
        if include_ocr:
            ocr_val = self._read_ocr_input_value(active_win)
            if ocr_val is not None:
                return ocr_val, "ocr"
        return None, "none"

    async def _exec_type(self, action: GUIAction, ctx: ExecutionContext, active_win: Any = None) -> StepExecutionResult:
        """Clipboard-paste rewrite with InputLedger protection and Skydive-aligned 3-state verification."""
        text = (action.text or action.value or "").strip()
        if not text:
            return StepExecutionResult(
                ok=False,
                action=ActionType.TYPE.value,
                error="没有听清要输入的文字，请再说一遍",
                method_used="empty_input_guard",
                data={"no_retry": True},
            )

        target_key = self._type_target_key(action, active_win)
        pre_text, _pre_method = await self._read_input_text(active_win, ctx=ctx, include_ocr=False)
        prev_expected = self.input_ledger.expect(target_key)
        pre_stripped = (pre_text or "").strip()
        exp_stripped = (prev_expected or "").strip()

        if (
            pre_stripped
            and pre_stripped != exp_stripped
            and not ctx.approved_high_risk
            and not action.meta.get("allow_replace_foreign", False)
        ):
            return StepExecutionResult(
                ok=False,
                action=ActionType.TYPE.value,
                method_used="input_ledger_guard",
                needs_confirm=True,
                confirm_prompt="输入框里有你自己打的内容，要我替换吗？",
                confirm_options=["替换", "取消"],
                error="检测到用户自打内容，等待替换确认",
                data={"existing_text": pre_text[:80], "target": target_key},
            )

        need_select_all = bool(
            pre_stripped
            or exp_stripped
            or ctx.approved_high_risk
            or action.meta.get("replace", False)
        )
        last_post_text: str | None = None
        last_method = "none"

        for attempt in range(2):
            prev = _win32_get_clipboard()
            prev_formats = _win32_snapshot_clipboard_formats() if prev is None else []
            try:
                if need_select_all:
                    ok_sel, msg_sel = self.desktop.send_hotkey("ctrl+a")
                    if not ok_sel:
                        return StepExecutionResult(ok=False, action=ActionType.TYPE.value, error=msg_sel)
                if not _win32_set_clipboard(text):
                    return StepExecutionResult(ok=False, action=ActionType.TYPE.value, error="写入剪贴板失败")
                ok, msg = self.desktop.send_hotkey("ctrl+v")
                # Wait for async target apps to consume WM_PASTE BEFORE restoring prior clipboard
                if ok:
                    await cancellable_sleep(0.18, token=ctx.token)
            finally:
                if prev is not None:
                    _win32_set_clipboard(prev)
                elif prev_formats:
                    _win32_restore_clipboard_formats(prev_formats)

            if not ok:
                return StepExecutionResult(ok=False, action=ActionType.TYPE.value, error=msg)

            post_text, post_method = await self._read_input_text(active_win, ctx=ctx, include_ocr=True)
            last_post_text = post_text
            last_method = post_method
            state = classify_input_verification(text, post_text, method=post_method)

            if state == "complete":
                self.input_ledger.record(target_key, text, committed=False)
                return StepExecutionResult(
                    ok=True,
                    action=ActionType.TYPE.value,
                    method_used="clipboard_paste",
                    summary="已输入文字",
                    data={"verify_state": "complete", "verify_method": post_method, "target": target_key},
                )

            if state == "partial":
                self.input_ledger.record(target_key, post_text or "", committed=False)
                return StepExecutionResult(
                    ok=False,
                    action=ActionType.TYPE.value,
                    method_used="clipboard_paste",
                    needs_confirm=True,
                    confirm_prompt="输入框只落入部分前缀，要我补全吗？",
                    confirm_options=["补全", "取消"],
                    error="输入不完整，等待补全确认",
                    data={
                        "verify_state": "partial",
                        "verify_method": post_method,
                        "observed": (post_text or "")[:80],
                        "target": target_key,
                    },
                )

            if state == "uncertain":
                self.input_ledger.record(target_key, text, committed=False)
                return StepExecutionResult(
                    ok=True,
                    action=ActionType.TYPE.value,
                    method_used="clipboard_paste",
                    summary="已输入文字",
                    data={"verify_state": "uncertain", "degraded": True, "verify_method": post_method, "target": target_key},
                )

            # mismatch -> retry once with explicit select-all rewrite
            need_select_all = True
            if attempt == 0:
                continue

        return StepExecutionResult(
            ok=False,
            action=ActionType.TYPE.value,
            method_used="clipboard_paste",
            error="输入校验不一致（已重试1次仍不匹配）",
            data={
                "verify_state": "mismatch",
                "verify_method": last_method,
                "observed": (last_post_text or "")[:80],
                "target": target_key,
            },
        )

    def inspect_point_occlusion(self, x: int, y: int, expected_hwnd: int) -> tuple[bool, int, str, str]:
        """Return (occluded, root_hwnd, process_name, title) for the window covering (x, y)."""
        if sys.platform != "win32" or not expected_hwnd:
            return False, 0, "", ""
        try:
            user32 = ctypes.windll.user32
            if not user32.IsWindow(int(expected_hwnd)):
                return False, 0, "", ""
            pt = wintypes.POINT(int(x), int(y))
            user32.WindowFromPoint.restype = wintypes.HWND
            user32.GetAncestor.restype = wintypes.HWND
            h_pt = user32.WindowFromPoint(pt)
            if not h_pt:
                return False, 0, "", ""
            root = int(user32.GetAncestor(h_pt, 2) or h_pt)  # GA_ROOT = 2
            if root and root != int(expected_hwnd):
                length = user32.GetWindowTextLengthW(root)
                buf = ctypes.create_unicode_buffer(length + 1)
                if length > 0:
                    user32.GetWindowTextW(root, buf, length + 1)
                other_title = buf.value.strip() or f"hwnd={root}"
                other_proc = get_window_process_name(root)
                return True, root, other_proc, other_title
        except Exception:
            pass
        return False, 0, "", ""

    def is_point_occluded(self, x: int, y: int, expected_hwnd: int) -> tuple[bool, str]:
        """Detect if another window (e.g. popup ad / modal) sits on top of the target click point."""
        occluded, root, proc, other_title = self.inspect_point_occlusion(x, y, expected_hwnd)
        self._last_occlusion = (occluded, root, proc, other_title)
        if occluded:
            return True, f"目标位置被窗口「{other_title}」遮挡，已取消点击"
        return False, ""

    def _check_click_occlusion(self, x: int, y: int, expected_hwnd: int) -> tuple[bool, int, str, str, str]:
        self._last_occlusion = (False, 0, "", "")
        occluded, occ_reason = self.is_point_occluded(x, y, expected_hwnd)
        if not occluded:
            return False, 0, "", "", ""
        lo_occ, lo_hwnd, lo_proc, lo_title = self._last_occlusion
        if lo_occ:
            return True, lo_hwnd, lo_proc, lo_title, occ_reason
        return True, 0, "", "", occ_reason

    def _handle_occlusion_result(
        self,
        occ_hwnd: int,
        occ_proc: str,
        occ_title: str,
        fallback_reason: str = "",
    ) -> StepExecutionResult:
        label = occ_proc or occ_title or f"hwnd={occ_hwnd}"
        if occ_proc and occ_proc.lower() in self.known_conflict_overlays:
            return StepExecutionResult(
                ok=False,
                action="click",
                method_used="overlay_occlusion_confirm",
                needs_confirm=True,
                confirm_prompt=f"目标被 {occ_proc} 挡住了，要不要我临时隐藏它？",
                confirm_options=["临时隐藏", "取消"],
                error=f"浮窗遮挡：{occ_proc}",
                data={
                    "occluding_hwnd": occ_hwnd,
                    "occluding_process": occ_proc,
                    "occluding_title": occ_title,
                },
            )
        return StepExecutionResult(
            ok=False,
            action="click",
            method_used="occlusion_guard",
            error=fallback_reason or f"目标位置被窗口「{occ_title or label}」遮挡，已取消点击",
        )

    async def _exec_click(self, action: GUIAction, ctx: ExecutionContext) -> StepExecutionResult:
        by = (action.by or "auto").lower()
        val = action.value
        active_hwnd = 0
        active_title = ""
        active_proc = ""
        try:
            active_meta = self.sensor.get_active_window_meta()
            active_hwnd = int(active_meta.hwnd or 0)
            active_title = str(active_meta.title or "")
            active_proc = str(active_meta.process or "")
        except Exception:
            active_hwnd = 0

        # Priority 1: UIAutomation element by name (with overlay/popup occlusion guard!)
        if by in ("auto", "uia", "text") and isinstance(val, str) and val.strip():
            el = self.sensor.find_uia_element(val.strip())
            if el is not None and el.rect is not None:
                cx = (el.rect[0] + el.rect[2]) // 2
                cy = (el.rect[1] + el.rect[3]) // 2
                occluded, occ_hwnd, occ_proc, occ_title, occ_reason = self._check_click_occlusion(cx, cy, active_hwnd)
                if occluded and occ_proc and occ_proc.lower() in self.known_conflict_overlays and not is_chat_app_window(active_title, active_proc):
                    # Try scrolling target out from under the floating overlay first
                    self.desktop.mouse_action("scroll", delta=-360)
                    await cancellable_sleep(0.25, token=ctx.token)
                    el2 = self.sensor.find_uia_element(val.strip())
                    if el2 is not None and el2.rect is not None:
                        cx = (el2.rect[0] + el2.rect[2]) // 2
                        cy = (el2.rect[1] + el2.rect[3]) // 2
                        occluded, occ_hwnd, occ_proc, occ_title, occ_reason = self._check_click_occlusion(cx, cy, active_hwnd)
                if occluded:
                    return self._handle_occlusion_result(occ_hwnd, occ_proc, occ_title, occ_reason)
                ok, msg = self.desktop.mouse_action("click", x=cx, y=cy)
                return StepExecutionResult(ok=ok, action="click", method_used="uia_click", summary=f"已点击{val}" if ok else "", error="" if ok else msg)

        # Priority 2: Explicit coordinate click (multi-monitor virtual screen + occlusion guard)
        if by == "coord" and isinstance(val, (list, tuple)) and len(val) == 2:
            cx, cy = int(val[0]), int(val[1])
            occluded, occ_hwnd, occ_proc, occ_title, occ_reason = self._check_click_occlusion(cx, cy, active_hwnd)
            if occluded:
                return self._handle_occlusion_result(occ_hwnd, occ_proc, occ_title, occ_reason)
            ok, msg = self.desktop.mouse_action("click", x=cx, y=cy)
            return StepExecutionResult(ok=ok, action="click", method_used="coord_click", summary="已点击目标位置" if ok else "", error="" if ok else msg)

        # Priority 3: OCR text click fallback (with occlusion guard)
        if by in ("auto", "text") and isinstance(val, str) and val.strip():
            obs = self.sensor.observe(capture_screenshot=True, include_controls=False, include_ocr=True)
            if obs.sensitive_blocked:
                return StepExecutionResult(ok=False, action="click", sensitive_blocked=True, error=obs.block_reason or "这个页面我不碰")
            rect_base = obs.active_window.rect or (0, 0, 0, 0)
            q = val.strip().lower()
            for ln in obs.ocr_lines:
                if q in str(ln.get("text", "")).lower():
                    cx = rect_base[0] + int(ln.get("x", 0)) + int(ln.get("w", 0)) // 2
                    cy = rect_base[1] + int(ln.get("y", 0)) + int(ln.get("h", 0)) // 2
                    occluded, occ_hwnd, occ_proc, occ_title, occ_reason = self._check_click_occlusion(cx, cy, int(obs.active_window.hwnd or 0))
                    if occluded:
                        return self._handle_occlusion_result(occ_hwnd, occ_proc, occ_title, occ_reason)
                    ok, msg = self.desktop.mouse_action("click", x=cx, y=cy)
                    return StepExecutionResult(ok=ok, action="click", method_used="ocr_click", summary=f"已点击{val}" if ok else "", error="" if ok else msg)

        return StepExecutionResult(ok=False, action="click", method_used=by, error=f"找不到点击目标：{val}")

    async def _exec_wait(self, action: GUIAction, ctx: ExecutionContext) -> StepExecutionResult:
        until = (action.until or "").strip().lower()
        target = str(action.value or action.target or "")
        timeout = max(0.2, min(float(action.timeout_s or DEFAULT_WAIT_TIMEOUT_S), 120.0))
        deadline = time.monotonic() + timeout
        prev_img = None

        while time.monotonic() < deadline:
            aborted = self._check_aborted(ctx)
            if aborted is not None:
                return aborted
            if not until:
                if not await cancellable_sleep(min(timeout, 0.5), token=ctx.token):
                    return self._check_aborted(ctx) or StepExecutionResult(ok=False, action="wait", paused=True, error="已暂停")
                return StepExecutionResult(ok=True, action="wait", method_used="sleep", summary="等待完成")
            if until in ("window_title_contains", "window_exists"):
                win = self.desktop.find_window(target)
                if win is not None and (until == "window_exists" or target.lower() in win.title.lower()):
                    return StepExecutionResult(ok=True, action="wait", method_used="window_poll", summary=f"窗口已出现：{win.title}")
            elif until == "element_exists":
                if self.sensor.find_uia_element(target) is not None:
                    return StepExecutionResult(ok=True, action="wait", method_used="uia_poll", summary=f"控件已出现：{target}")
            elif until == "screen_stable":
                try:
                    cur_img = self.sensor.capture_screen_pil(region=None)
                    if prev_img is not None and cur_img is not None:
                        from jarvis.gui_agent.sensing.screen_sensor import compute_region_pixel_diff

                        if compute_region_pixel_diff(prev_img, cur_img) < 0.01:
                            return StepExecutionResult(ok=True, action="wait", method_used="screen_stable", summary="画面已稳定")
                    prev_img = cur_img
                except Exception:
                    pass
            if not await cancellable_sleep(0.2, token=ctx.token):
                return self._check_aborted(ctx) or StepExecutionResult(ok=False, action="wait", paused=True, error="已暂停")

        shot = capture_timeout_screenshot(self.sensor, f"wait_{until or 'cond'}")
        return StepExecutionResult(
            ok=False,
            action="wait",
            method_used=until or "timeout",
            error=f"等待超时（{timeout:.1f}s）：{until}={target}",
            data={"timeout_s": timeout, "screenshot_path": shot or ""},
        )
