"""Unified chat adapter for 微信, QQ, 钉钉, 飞书, 企业微信 — strictly draft-only until user confirms."""

from __future__ import annotations

import asyncio
import ctypes
import difflib
import inspect
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis.config import PROJECT_ROOT
from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.executor._wait import (
    DEFAULT_WAIT_TIMEOUT_S,
    cancellable_sleep,
    capture_timeout_screenshot,
    wait_for_condition,
)
from jarvis.gui_agent.models import StepExecutionResult
from jarvis.gui_agent.safety import is_chat_app_window
from jarvis.gui_agent.sensing.screen_sensor import ScreenSensor
from jarvis.os_control.desktop import (
    DesktopController,
    QQ_TRAY_HIDDEN_ERROR,
    WindowInfo,
    _win32_get_clipboard,
    _win32_restore_clipboard_formats,
    _win32_set_clipboard,
    _win32_snapshot_clipboard_formats,
)
from jarvis.os_control.sky_context import (
    _crop_input_box_band,
    capture_window_image,
    find_chat_search_box_ocr,
    find_sidebar_contact_ocr,
    inspect_chat_window,
    ocr_pil_image,
    save_input_box_crop,
    verify_input_box_contains,
)
from jarvis.os_control.windows import AppLauncher


@dataclass(frozen=True)
class ChatAppSpec:
    canonical: str
    label: str
    aliases: tuple[str, ...]
    search_hotkey: str = "ctrl+f"
    send_hotkey: str = "enter"


CHAT_APP_SPECS: dict[str, ChatAppSpec] = {
    "微信": ChatAppSpec("微信", "微信", ("微信", "wechat", "weixin")),
    "qq": ChatAppSpec("qq", "QQ", ("qq", "qqnt")),
    "钉钉": ChatAppSpec("钉钉", "钉钉", ("钉钉", "dingtalk")),
    "飞书": ChatAppSpec("飞书", "飞书", ("飞书", "feishu", "lark")),
    "企业微信": ChatAppSpec("企业微信", "企业微信", ("企业微信", "wxwork", "wecom")),
}


def normalize_chat_app(name: str) -> ChatAppSpec:
    low = (name or "").strip().lower()
    for spec in CHAT_APP_SPECS.values():
        if low == spec.canonical.lower() or low in spec.aliases:
            return spec
    for spec in CHAT_APP_SPECS.values():
        if any(a in low for a in spec.aliases):
            return spec
    return CHAT_APP_SPECS["微信"]


def format_chat_confirm_prompt(
    app_label: str,
    contact: str,
    content: str,
    *,
    retyped: bool = False,
) -> str:
    """Format a concise confirmation prompt without mutating or truncating draft content."""
    c = (content or "").strip()
    preview = c if len(c) <= 30 else c[:30] + "…"
    who = (contact or "").strip() or "当前聊天框"
    base = f"给{app_label}的{who}发送「{preview}」，确认发送吗？"
    return f"已重新填入，{base}" if retyped else base


@dataclass
class ActiveDraft:
    app: str
    app_label: str
    contact: str
    text: str
    hwnd: int = 0
    input_xy: tuple[int, int] | None = None
    created_at: float = 0.0

    def is_expired(self, ttl_s: float = 300.0) -> bool:
        return (time.monotonic() - self.created_at) > ttl_s


_REMARK_MARKER_CHARS = ("(", ")", "（", "）", "[", "]", "【", "】")


def _is_remark_free(name: str, query_low: str) -> bool:
    s = (name or "").strip()
    if any(ch in s for ch in _REMARK_MARKER_CHARS):
        return False
    if "-" in s and s.lower() != query_low:
        return False
    return True


def match_contact_strict(query: str, candidates: list[str]) -> tuple[str | None, list[str]]:
    """Strictly match a contact without guessing when multiple ambiguous results appear.

    Rule:
    1) Single exact match -> return it.
    2) Substring matches: single hit -> return it; multiple hits -> pick unique remark-free hit
       (e.g. '我的电脑' over '我的电脑（备注）'), otherwise return (None, ambiguous[:5]).
    3) Fuzzy difflib fallback only if unique.
    """
    q = (query or "").strip().lower()
    if not q or not candidates:
        return None, []
    dedup: list[str] = []
    seen_low: set[str] = set()
    for c in candidates:
        cs = (c or "").strip()
        if not cs:
            continue
        cl = cs.lower()
        if cl not in seen_low:
            seen_low.add(cl)
            dedup.append(cs)

    exact = [c for c in dedup if c.lower() == q]
    if len(exact) == 1:
        return exact[0], exact
    if len(exact) > 1:
        return None, exact[:5]

    subs = [c for c in dedup if q in c.lower()]
    if len(subs) == 1:
        return subs[0], subs
    if len(subs) > 1:
        clean = [c for c in subs if _is_remark_free(c, q)]
        if len(clean) == 1:
            return clean[0], subs[:5]
        return None, subs[:5]

    best = difflib.get_close_matches(q, [c.lower() for c in dedup], n=2, cutoff=0.55)
    if len(best) == 1:
        for c in dedup:
            if c.lower() == best[0]:
                return c, [c]
    if len(best) > 1:
        hits = [c for c in dedup if c.lower() in set(best)]
        return None, hits[:5]
    return None, []


def fuzzy_match_contact(query: str, candidates: list[str]) -> str | None:
    """Match '张三' to '张三（同事）' etc. cleanly."""
    hit, _ambig = match_contact_strict(query, candidates)
    if hit is not None:
        return hit
    q = (query or "").strip().lower()
    if not q or not candidates:
        return None
    subs = [c for c in candidates if q in c.lower()]
    if subs:
        subs.sort(key=len)
        return subs[0]
    best = difflib.get_close_matches(q, [c.lower() for c in candidates], n=1, cutoff=0.55)
    if best:
        for c in candidates:
            if c.lower() == best[0]:
                return c
    return None


def _login_window_error(spec: ChatAppSpec) -> str:
    return f"{spec.label} 停在登录窗口，还没进到已登录的聊天界面"


def _is_real_hidden_window(obj: Any) -> bool:
    if isinstance(obj, WindowInfo):
        return bool(obj.hwnd)
    hwnd = getattr(obj, "hwnd", None)
    return isinstance(hwnd, int) and hwnd > 0


def _is_login_ctx(ctx: Any) -> bool:
    return getattr(ctx, "is_login_window", False) is True


def _partner_matches_target(observed_partner: str, target_query: str, matched_label: str = "") -> bool:
    """Verify the active chat header actually switched to the intended contact (e.g. '我的Pad' != '我的手机')."""
    obs = (observed_partner or "").strip()
    if not obs:
        return False
    if match_contact_strict(target_query, [obs])[0] is not None:
        return True
    if matched_label and match_contact_strict(matched_label, [obs])[0] is not None:
        return True
    target_low = (matched_label or target_query or "").strip().lower()
    if len(obs) >= 3 and target_low and obs.lower() in target_low:
        return True
    return False


def _token_pause_reason(token: CancellationToken | None) -> str:
    r = str(getattr(token, "reason", "") or "").strip() if token is not None else ""
    return r or "已暂停"


def _paused_result(action_name: str, token: CancellationToken | None) -> StepExecutionResult:
    reason = _token_pause_reason(token)
    return StepExecutionResult(
        ok=False,
        action=action_name,
        paused=True,
        error=reason,
        data={"paused_reason": reason},
    )


class ChatAdapter:
    """Drives all 5 supported chat apps via one unified flow.

    HARD SAFETY CONTRACT:
    - `draft_message()` NEVER presses Enter or clicks Send.
    - `confirm_send()` executes ONLY after explicit user confirmation.
    - Blocks unrequested auto file/image sending, add-friend, create-group, recall.
    """

    def __init__(
        self,
        desktop: DesktopController,
        launcher: AppLauncher,
        sensor: ScreenSensor,
        *,
        screenshot_dir: Path | None = None,
    ) -> None:
        self.desktop = desktop
        self.launcher = launcher
        self.sensor = sensor
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else (PROJECT_ROOT / "data" / "gui_screenshots")
        self.active_draft: ActiveDraft | None = None
        self._last_unverified_paste: tuple[int, str, float] | None = None

    async def _ensure_focused(self, spec: ChatAppSpec, token: CancellationToken | None = None) -> tuple[Any, str]:
        win = self.desktop.find_window(spec.canonical)
        if win is None:
            if spec.canonical == "qq" and hasattr(self.desktop, "find_hidden_qq_main_window"):
                hidden_qq = self.desktop.find_hidden_qq_main_window()
                if _is_real_hidden_window(hidden_qq):
                    # NEVER Popen(QQ.exe) or ShowWindow on a hidden tray QQNT window!
                    return None, QQ_TRAY_HIDDEN_ERROR
            ok_l, msg_l = self.launcher.launch(spec.canonical)
            if not ok_l:
                return None, msg_l if "请告诉我安装路径" in msg_l else f"没找到{spec.label}，请告诉我安装路径"
            found_box: list[Any] = [None]

            def _has_chat_win() -> bool:
                w = self.desktop.find_window(spec.canonical)
                if w is not None:
                    found_box[0] = w
                    return True
                return False

            ok_wait = await wait_for_condition(
                _has_chat_win,
                timeout_s=DEFAULT_WAIT_TIMEOUT_S,
                interval_s=0.25,
                token=token,
            )
            if token is not None and token.is_cancelled:
                return None, _token_pause_reason(token)
            if not ok_wait or found_box[0] is None:
                shot = capture_timeout_screenshot(self.sensor, f"chat_{spec.canonical}")
                suffix = f"（截图：{Path(shot).name}）" if shot else ""
                return None, f"等待超时（{DEFAULT_WAIT_TIMEOUT_S:.1f}s）：未检测到 {spec.label} 窗口{suffix}"
            win = found_box[0]
        ok_f, msg_f = self.desktop.focus_window(spec.canonical)
        if not ok_f:
            return None, f"无法置顶 {spec.label}：{msg_f}"
        await cancellable_sleep(0.25, token=token)
        return win, ""

    def _find_input_via_uia(self, hwnd: int) -> tuple[int, int] | None:
        controls = self.sensor.read_uia_controls(hwnd=hwnd, max_controls=60, max_depth=5)
        # Prefer EditControl / DocumentControl located in the lower half (NEVER top search bar!)
        win_top = 0
        win_h = 0
        if self._is_real_hwnd(hwnd):
            try:
                from ctypes import wintypes

                rect = wintypes.RECT()
                if ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
                    win_top = int(rect.top)
                    win_h = max(1, int(rect.bottom - rect.top))
            except Exception:
                win_h = 0
        edits = []
        for c in controls:
            if c.is_password or c.rect is None or c.control_type not in ("EditControl", "DocumentControl"):
                continue
            if win_h > 0:
                cy = (c.rect[1] + c.rect[3]) / 2.0
                if (cy - win_top) / win_h < 0.45:
                    continue
            edits.append(c)
        if not edits:
            return None
        edits.sort(key=lambda c: c.rect[1] if c.rect else 0, reverse=True)
        r = edits[0].rect
        assert r is not None
        return ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)

    def _select_contact_uia(self, hwnd: int, contact: str) -> tuple[str | None, list[str]]:
        controls = self.sensor.read_uia_controls(hwnd=hwnd, max_controls=60, max_depth=5)
        names = [c.name for c in controls if c.name and not c.is_password and c.rect is not None]
        hit, ambiguous = match_contact_strict(contact, names)
        if not hit:
            return None, ambiguous if len(ambiguous) > 1 else []
        for c in controls:
            if c.name == hit and c.rect is not None:
                cx = (c.rect[0] + c.rect[2]) // 2
                cy = (c.rect[1] + c.rect[3]) // 2
                self.desktop.mouse_action("click", x=cx, y=cy)
                return hit, []
        return None, []

    def _is_electron_opaque_uia(self, hwnd: int) -> bool:
        """True when an Electron chat client (e.g. QQNT) exposes <=4 UIA nodes and zero EditControls."""
        if not self._is_real_hwnd(hwnd):
            return False
        controls = self.sensor.read_uia_controls(hwnd=hwnd, max_controls=24, max_depth=4)
        if len(controls) > 4:
            return False
        return not any(c.control_type in ("EditControl", "DocumentControl", "SearchBoxControl") for c in controls)

    async def _select_contact_opaque_uia(
        self,
        win: Any,
        spec: ChatAppSpec,
        contact_q: str,
        *,
        token: CancellationToken | None = None,
    ) -> tuple[bool, str | None, list[str], str]:
        """Safe 3-stage contact selection for opaque-UIA Electron apps (QQNT):
        Stage 0: active chat header already matches contact_q -> no search needed!
        Stage 1: left sidebar OCR click if contact is already visible.
        Stage 2: click OCR'd top-left '搜索' box -> paste -> OCR dropdown -> click exact match (never blind Enter!).

        Returns (selected, matched_name, ambiguous_candidates, error_msg).
        """
        # Stage 0: Already chatting with target contact?
        self._last_stage0_ctx = None
        ctx0 = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
        if _is_login_ctx(ctx0):
            return False, None, [], _login_window_error(spec)
        if getattr(ctx0, "chat_partner", ""):
            hit0, _ = match_contact_strict(contact_q, [ctx0.chat_partner])
            if hit0 is not None:
                self._last_stage0_ctx = ctx0
                return True, hit0, [], ""

        # Stage 1: Visible left sidebar contact list (zero typing!) + post-click verification
        sidebar_items = await asyncio.to_thread(find_sidebar_contact_ocr, win.hwnd)
        if sidebar_items:
            names = [txt for txt, _xy in sidebar_items]
            hit1, ambig1 = match_contact_strict(contact_q, names)
            if ambig1 and len(ambig1) > 1 and not hit1:
                return False, None, ambig1, "联系人匹配不唯一"
            if hit1 is not None:
                xy = next(xy for txt, xy in sidebar_items if txt == hit1)
                self.desktop.mouse_action("click", x=xy[0], y=xy[1])
                if not await cancellable_sleep(0.45, token=token):
                    return False, None, [], _token_pause_reason(token)
                ctx1 = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
                if _is_login_ctx(ctx1):
                    return False, None, [], _login_window_error(spec)
                if _partner_matches_target(getattr(ctx1, "chat_partner", ""), contact_q, hit1):
                    self._last_stage0_ctx = ctx1
                    return True, hit1, [], ""
                # Retry click once (re-focusing if foreground drifted)
                if self._is_real_hwnd(win.hwnd) and int(ctypes.windll.user32.GetForegroundWindow()) != int(win.hwnd):
                    self.desktop.focus_window(spec.canonical)
                    await cancellable_sleep(0.2, token=token)
                self.desktop.mouse_action("click", x=xy[0], y=xy[1])
                if not await cancellable_sleep(0.55, token=token):
                    return False, None, [], _token_pause_reason(token)
                ctx1_r = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
                if _is_login_ctx(ctx1_r):
                    return False, None, [], _login_window_error(spec)
                if _partner_matches_target(getattr(ctx1_r, "chat_partner", ""), contact_q, hit1):
                    self._last_stage0_ctx = ctx1_r
                    return True, hit1, [], ""
                if self._find_detached_chat_window(spec, contact_q) is not None:
                    return True, hit1, [], ""
                return False, None, [], f"点了联系人「{hit1}」但会话没切换过去"

        # Stage 2: Click top-left OCR'd '搜索' box -> paste -> OCR dropdown -> click unique match + verify
        search_xy = await asyncio.to_thread(find_chat_search_box_ocr, win.hwnd)
        if search_xy is None:
            return False, None, [], f"未定位到{spec.label}顶部搜索框"
        self.desktop.mouse_action("click", x=search_xy[0], y=search_xy[1])
        if not await cancellable_sleep(0.3, token=token):
            return False, None, [], _token_pause_reason(token)
        self.desktop.send_hotkey("ctrl+a")
        self._clip_modified = True
        if not _win32_set_clipboard(contact_q):
            return False, None, [], "写入剪贴板失败"
        self.desktop.send_hotkey("ctrl+v")
        if not await cancellable_sleep(0.85, token=token):
            return False, None, [], _token_pause_reason(token)

        dd_items = await asyncio.to_thread(
            find_sidebar_contact_ocr,
            win.hwnd,
            width_ratio=0.44,
            y_start_ratio=0.10,
            y_end_ratio=0.75,
        )
        dd_names = [txt for txt, _xy in dd_items]
        hit2, ambig2 = match_contact_strict(contact_q, dd_names)
        if ambig2 and len(ambig2) > 1 and not hit2:
            self.desktop.send_hotkey("escape")
            return False, None, ambig2, "联系人匹配不唯一"
        if hit2 is not None:
            xy2 = next(xy for txt, xy in dd_items if txt == hit2)
            self.desktop.mouse_action("click", x=xy2[0], y=xy2[1])
            if not await cancellable_sleep(0.5, token=token):
                return False, None, [], _token_pause_reason(token)
            ctx2 = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
            if _is_login_ctx(ctx2):
                return False, None, [], _login_window_error(spec)
            if _partner_matches_target(getattr(ctx2, "chat_partner", ""), contact_q, hit2):
                self._last_stage0_ctx = ctx2
                return True, hit2, [], ""
            # Retry dropdown click once
            self.desktop.mouse_action("click", x=xy2[0], y=xy2[1])
            if not await cancellable_sleep(0.55, token=token):
                return False, None, [], _token_pause_reason(token)
            ctx2_r = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
            if _is_login_ctx(ctx2_r):
                return False, None, [], _login_window_error(spec)
            if _partner_matches_target(getattr(ctx2_r, "chat_partner", ""), contact_q, hit2):
                self._last_stage0_ctx = ctx2_r
                return True, hit2, [], ""
            if self._find_detached_chat_window(spec, contact_q) is not None:
                return True, hit2, [], ""
            return False, None, [], f"点了联系人「{hit2}」但会话没切换过去"

        self.desktop.send_hotkey("escape")
        return False, None, [], f"在{spec.label}搜索结果中未找到「{contact_q}」"

    def _is_real_hwnd(self, hwnd: int) -> bool:
        return bool(sys.platform == "win32" and hwnd and ctypes.windll.user32.IsWindow(int(hwnd)))

    def _verify_search_box_focused(self, hwnd: int) -> tuple[bool, str]:
        """Verify Ctrl+F actually placed focus in an upper-half search input, NOT the chat composer."""
        if not self._is_real_hwnd(hwnd):
            return True, "non_real_hwnd"
        if int(ctypes.windll.user32.GetForegroundWindow()) != int(hwnd):
            return False, "聊天窗口不在前台，已取消搜索避免误发"
        try:
            import uiautomation as auto
            from ctypes import wintypes

            rect = wintypes.RECT()
            ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect))
            win_h = max(1, int(rect.bottom - rect.top))
            ctrl = auto.GetFocusedControl()
            if ctrl is None:
                return False, "未检测到搜索框焦点，已取消粘贴和回车"
            if bool(getattr(ctrl, "IsPassword", False)):
                return False, "焦点在密码框内，已拒绝操作"
            ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
            crect = getattr(ctrl, "BoundingRectangle", None)
            if crect is not None and crect.bottom > crect.top:
                rel_y = ((crect.top + crect.bottom) / 2.0 - rect.top) / win_h
                if rel_y > 0.50:
                    return False, "焦点仍在下方聊天输入框（Ctrl+F未唤起搜索框），已取消操作避免误发"
            if ctype in ("EditControl", "ComboBoxControl", "SearchBoxControl", "DocumentControl"):
                return True, "ok"
            return False, f"焦点不在搜索框（当前控件：{ctype or '未知'}），已取消操作"
        except Exception as exc:
            return False, f"无法校验搜索框焦点（{exc}），已取消操作避免误发"

    def _read_focused_edit_value(self) -> str | None:
        if sys.platform != "win32":
            return None
        try:
            import uiautomation as auto

            ctrl = auto.GetFocusedControl()
            if ctrl is None or bool(getattr(ctrl, "IsPassword", False)):
                return None
            vp = ctrl.GetValuePattern()
            if vp is not None:
                return str(vp.Value or "")
        except Exception:
            pass
        return None

    def _verify_composer_focused(self, hwnd: int) -> tuple[bool, str]:
        """Verify click actually landed in a non-password composer edit control (not top search bar)."""
        if not self._is_real_hwnd(hwnd):
            return True, "non_real_hwnd"
        if int(ctypes.windll.user32.GetForegroundWindow()) != int(hwnd):
            return False, "聊天窗口不在前台，已取消粘贴"
        try:
            import uiautomation as auto
            from ctypes import wintypes

            rect = wintypes.RECT()
            ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect))
            win_h = max(1, int(rect.bottom - rect.top))
            ctrl = auto.GetFocusedControl()
            if ctrl is None:
                return True, "no_uia_focus_info"
            if bool(getattr(ctrl, "IsPassword", False)):
                return False, "焦点在密码框内，已拒绝输入"
            crect = getattr(ctrl, "BoundingRectangle", None)
            if crect is not None and crect.bottom > crect.top:
                rel_top = (crect.top - rect.top) / win_h
                if rel_top < 0.25:
                    return False, "焦点仍在顶部搜索栏，未落入聊天输入框"
            return True, "ok"
        except Exception:
            return True, "uia_unavailable"

    def _find_detached_chat_window(self, spec: ChatAppSpec, contact_q: str) -> Any:
        """Find an already-open detached chat window belonging to `spec` whose title matches `contact_q`."""
        cq = (contact_q or "").strip()
        if not cq:
            return None
        try:
            windows = self.desktop.list_windows(50)
        except Exception:
            return None
        spec_terms = tuple(a.lower() for a in (spec.canonical,) + spec.aliases)
        main_titles = {spec.label.lower(), spec.canonical.lower()} | set(spec_terms)
        matches: list[Any] = []
        for w in windows:
            tl = (w.title or "").strip()
            if not tl or tl.lower() in main_titles:
                continue
            pl = (w.process or "").lower()
            if not any(term in pl or term in tl.lower() for term in spec_terms):
                continue
            matches.append(w)
        if not matches:
            return None
        hit_title, _ambig = match_contact_strict(cq, [m.title for m in matches])
        if not hit_title:
            return None
        for m in matches:
            if m.title == hit_title:
                return m
        return None

    def _resolve_active_chat_app(self) -> str:
        """Auto-detect the open chat app when the user omits the app name ('在当前聊天页面输入...')."""
        try:
            active = self.sensor.get_active_window_meta()
            hay = f"{active.title or ''} {active.process or ''}".lower()
            for spec in CHAT_APP_SPECS.values():
                if any(a in hay for a in spec.aliases):
                    return spec.canonical
        except Exception:
            pass
        for cand in ("qq", "微信", "钉钉", "飞书", "企业微信"):
            try:
                if self.desktop.find_window(cand) is not None:
                    return cand
            except Exception:
                continue
        return "qq"

    async def draft_message(
        self,
        app: str,
        contact: str,
        text: str,
        *,
        token: CancellationToken | None = None,
        is_retry: bool = False,
    ) -> StepExecutionResult:
        """Open chat app, select contact (fuzzy), paste text via clipboard, and ALWAYS STOP without sending."""
        t0 = time.perf_counter()
        resolved_app = (app or "").strip() or self._resolve_active_chat_app()
        spec = normalize_chat_app(resolved_app)
        content = str(text or "")
        contact_q = (contact or "").strip()
        if not content:
            return StepExecutionResult(ok=False, action="chat_draft", error="消息内容不能为空")

        # Hard sensitive gate before touching window
        blocked, reason = self.sensor.check_sensitive_block()
        if blocked:
            return StepExecutionResult(ok=False, action="chat_draft", sensitive_blocked=True, error=reason or "这个页面我不碰")

        # B5-1: Prefer already-open detached chat window matching contact directly (skip Ctrl+F)
        detached_win = self._find_detached_chat_window(spec, contact_q) if contact_q else None
        used_detached = False
        if detached_win is not None:
            ok_df, _ = self.desktop.focus_window(detached_win.title)
            if ok_df:
                win = detached_win
                used_detached = True
                await cancellable_sleep(0.25, token=token)
            else:
                win, err = await self._ensure_focused(spec, token=token)
        else:
            win, err = await self._ensure_focused(spec, token=token)
        if win is None:
            if token is not None and token.is_cancelled:
                return _paused_result("chat_draft", token)
            is_tray = err == QQ_TRAY_HIDDEN_ERROR or "收在托盘里" in (err or "")
            return StepExecutionResult(
                ok=False,
                action="chat_draft",
                error=err,
                data={"app": spec.label, "tray_hidden": is_tray, "no_retry": is_tray, "sent": False, "verified": False},
            )

        prev_clip = _win32_get_clipboard()
        prev_formats = _win32_snapshot_clipboard_formats() if prev_clip is None else []
        clip_modified = False
        self._clip_modified = False
        matched_contact = win.title if used_detached else contact_q
        method_used = "uia_clipboard"
        input_xy: tuple[int, int] | None = None
        self._last_stage0_ctx = None
        verified = False
        try:
            if contact_q and not used_detached:
                # Stage 0 / opaque-UIA visual flow (handles Electron QQNT exposing only WindowControl+PaneControl!)
                if self._is_electron_opaque_uia(win.hwnd):
                    method_used = "ocr_clipboard"
                    sel_ok, hit_name, ambiguous, sel_err = await self._select_contact_opaque_uia(
                        win,
                        spec,
                        contact_q,
                        token=token,
                    )
                    if ambiguous:
                        return StepExecutionResult(
                            ok=False,
                            action="chat_draft",
                            needs_confirm=True,
                            confirm_prompt=f"找到多个匹配联系人：{'、'.join(ambiguous[:4])}，请问要选哪一个？",
                            confirm_options=ambiguous[:4] + ["取消"],
                            error="联系人匹配不唯一",
                            data={"app": spec.label, "candidates": ambiguous[:5], "sent": False},
                        )
                    if not sel_ok:
                        if token is not None and token.is_cancelled:
                            return _paused_result("chat_draft", token)
                        is_no_retry = any(k in (sel_err or "") for k in ("停在登录窗口", "会话没切换过去"))
                        return StepExecutionResult(
                            ok=False,
                            action="chat_draft",
                            method_used=method_used,
                            error=sel_err or f"未能在{spec.label}选中「{contact_q}」",
                            data={
                                "app": spec.label,
                                "contact": contact_q,
                                "login_window": "停在登录窗口" in (sel_err or ""),
                                "no_retry": is_no_retry,
                                "sent": False,
                                "verified": False,
                            },
                        )
                    matched_contact = hit_name or contact_q
                else:
                    self.desktop.send_hotkey(spec.search_hotkey)
                    if not await cancellable_sleep(0.35, token=token):
                        return _paused_result("chat_draft", token)
                    # HARD SAFETY CHECK (A2-1): verify focus is in search box BEFORE pasting or pressing Enter!
                    ok_sb, sb_err = self._verify_search_box_focused(win.hwnd)
                    if not ok_sb:
                        return StepExecutionResult(ok=False, action="chat_draft", error=sb_err, data={"sent": False, "verified": False})
                    self.desktop.send_hotkey("ctrl+a")
                    clip_modified = True
                    if not _win32_set_clipboard(contact_q):
                        return StepExecutionResult(ok=False, action="chat_draft", error="写入剪贴板失败")
                    self.desktop.send_hotkey("ctrl+v")
                    if not await cancellable_sleep(0.8, token=token):
                        return _paused_result("chat_draft", token)
                    hit_name, ambiguous = self._select_contact_uia(win.hwnd, contact_q)
                    if ambiguous:
                        return StepExecutionResult(
                            ok=False,
                            action="chat_draft",
                            needs_confirm=True,
                            confirm_prompt=f"找到多个匹配联系人：{'、'.join(ambiguous[:4])}，请问要选哪一个？",
                            confirm_options=ambiguous[:4] + ["取消"],
                            error="联系人匹配不唯一",
                            data={"app": spec.label, "candidates": ambiguous[:5], "sent": False},
                        )
                    if hit_name:
                        matched_contact = hit_name
                    else:
                        # Never press Enter inside draft_message(): avoid accidentally sending into chat!
                        self.desktop.send_hotkey("escape")
                        return StepExecutionResult(
                            ok=False,
                            action="chat_draft",
                            method_used=method_used,
                            error=f"在{spec.label}搜索结果中未找到「{contact_q}」，已取消（不使用回车）",
                            data={"app": spec.label, "contact": contact_q, "sent": False, "verified": False},
                        )
                    if not await cancellable_sleep(0.55, token=token):
                        return _paused_result("chat_draft", token)
                # Refresh window handle in case a detached chat window opened
                new_win = self.desktop.find_window(matched_contact) or self.desktop.find_window(spec.canonical)
                if new_win is not None:
                    win = new_win

            # Locate composer input box: reuse Stage 0 context if valid, else UIA first, then WinRT OCR / pill anchor
            cached_ctx = getattr(self, "_last_stage0_ctx", None)
            self._last_stage0_ctx = None
            if cached_ctx is not None and cached_ctx.hwnd == win.hwnd and cached_ctx.input_box_xy is not None:
                input_xy = cached_ctx.input_box_xy
                if not matched_contact and cached_ctx.chat_partner:
                    matched_contact = cached_ctx.chat_partner
            else:
                input_xy = self._find_input_via_uia(win.hwnd)
                if input_xy is None:
                    method_used = "ocr_clipboard"
                    ctx = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
                    if _is_login_ctx(ctx):
                        return StepExecutionResult(
                            ok=False,
                            action="chat_draft",
                            method_used=method_used,
                            error=_login_window_error(spec),
                            data={
                                "app": spec.label,
                                "contact": matched_contact,
                                "login_window": True,
                                "no_retry": True,
                                "sent": False,
                                "verified": False,
                            },
                        )
                    if ctx.input_box_xy is not None:
                        input_xy = ctx.input_box_xy
                    if not matched_contact and ctx.chat_partner:
                        matched_contact = ctx.chat_partner

            if input_xy is None:
                return StepExecutionResult(
                    ok=False,
                    action="chat_draft",
                    method_used=method_used,
                    error=f"未定位到{spec.label}聊天输入框（可能未打开具体会话）",
                    data={"app": spec.label, "contact": matched_contact, "sent": False, "verified": False},
                )

            # Retry safety: before pasting again, re-inspect & check whether target text is already in box!
            last_unv = getattr(self, "_last_unverified_paste", None)
            check_existing = bool(
                is_retry
                or (
                    last_unv is not None
                    and last_unv[0] == int(win.hwnd)
                    and last_unv[1] == content
                    and (time.monotonic() - last_unv[2]) <= 20.0
                )
            )
            if check_existing:
                ctx_re = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
                if getattr(ctx_re, "input_box_xy", None) is not None:
                    input_xy = ctx_re.input_box_xy
                existing_uia = self._read_focused_edit_value()
                already_present = bool(existing_uia is not None and content in existing_uia)
                if not already_present and input_xy is not None:
                    already_present, _ = await asyncio.to_thread(verify_input_box_contains, win.hwnd, input_xy, content)
                if already_present:
                    self._last_unverified_paste = None
                    self.active_draft = ActiveDraft(
                        app=spec.canonical,
                        app_label=spec.label,
                        contact=matched_contact,
                        text=content,
                        hwnd=win.hwnd,
                        input_xy=input_xy,
                        created_at=time.monotonic(),
                    )
                    return StepExecutionResult(
                        ok=True,
                        action="chat_draft",
                        method_used=method_used,
                        summary=f"已填好：{content}",
                        needs_confirm=True,
                        confirm_prompt=format_chat_confirm_prompt(spec.label, matched_contact, content),
                        confirm_options=["发送", "清空", "先念一遍", "取消"],
                        data={
                            "app": spec.label,
                            "contact": matched_contact,
                            "text": content,
                            "sent": False,
                            "verified": True,
                            "reused_existing_input": True,
                        },
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                    )

            # Re-assert foreground right before clicking (OCR calls take ~1s during which focus may drift)
            if self._is_real_hwnd(win.hwnd) and int(ctypes.windll.user32.GetForegroundWindow()) != int(win.hwnd):
                self.desktop.focus_window(spec.canonical)
                await cancellable_sleep(0.2, token=token)

            self.desktop.mouse_action("click", x=input_xy[0], y=input_xy[1])
            if not await cancellable_sleep(0.22, token=token):
                return _paused_result("chat_draft", token)

            ok_cf, cf_err = self._verify_composer_focused(win.hwnd)
            if not ok_cf and self._is_real_hwnd(win.hwnd):
                # Retry focus + click once if another window briefly stole foreground
                self.desktop.focus_window(spec.canonical)
                await cancellable_sleep(0.25, token=token)
                self.desktop.mouse_action("click", x=input_xy[0], y=input_xy[1])
                await cancellable_sleep(0.2, token=token)
                ok_cf, cf_err = self._verify_composer_focused(win.hwnd)
            if not ok_cf:
                return StepExecutionResult(ok=False, action="chat_draft", error=cf_err, data={"sent": False, "verified": False})

            if hasattr(self.sensor, "check_sensitive_input_context"):
                in_res = self.sensor.check_sensitive_input_context()
                if isinstance(in_res, tuple) and len(in_res) == 2 and bool(in_res[0]):
                    return StepExecutionResult(
                        ok=False,
                        action="chat_draft",
                        sensitive_blocked=True,
                        error=str(in_res[1]) or "检测到敏感输入区域，请手动输入，程序不碰",
                    )

            clip_modified = True
            if not _win32_set_clipboard(content):
                return StepExecutionResult(ok=False, action="chat_draft", error="写入剪贴板失败")
            self.desktop.send_hotkey("ctrl+v")
            if not await cancellable_sleep(0.3, token=token):
                return _paused_result("chat_draft", token)

            # Strict verification (UIA ValuePattern first, then OCR box check). NEVER press Enter!
            obs_text = ""
            uia_val = self._read_focused_edit_value()
            if uia_val is not None and content in uia_val:
                verified = True
                obs_text = uia_val
            else:
                verified, obs_text = await asyncio.to_thread(verify_input_box_contains, win.hwnd, input_xy, content)
                if not verified:
                    # Wait briefly for Electron/QQNT to finish compositing newly pasted glyphs and re-check once.
                    if not await cancellable_sleep(0.25, token=token):
                        return _paused_result("chat_draft", token)
                    verified, obs_retry = await asyncio.to_thread(verify_input_box_contains, win.hwnd, input_xy, content)
                    if obs_retry:
                        obs_text = obs_retry
        finally:
            if clip_modified or getattr(self, "_clip_modified", False):
                self._clip_modified = False
                if prev_clip is not None:
                    _win32_set_clipboard(prev_clip)
                elif prev_formats:
                    _win32_restore_clipboard_formats(prev_formats)

        if not verified:
            self._last_unverified_paste = (int(win.hwnd), content, time.monotonic())
            crop_path = ""
            sens_blocked = False
            try:
                sens_blocked = bool(self.sensor.check_sensitive_block()[0])
            except Exception:
                sens_blocked = False
            if not sens_blocked and input_xy is not None:
                crop_name = f"chat_verify_fail_{int(time.time() * 1000)}.png"
                crop_path = await asyncio.to_thread(
                    save_input_box_crop,
                    win.hwnd,
                    input_xy,
                    self.screenshot_dir / crop_name,
                )
            fail_data: dict[str, Any] = {
                "app": spec.label,
                "contact": matched_contact,
                "text": content,
                "sent": False,
                "verified": False,
                "ocr_observed": (obs_text or "")[:120],
            }
            if crop_path:
                fail_data["crop_screenshot_path"] = crop_path
                fail_data["screenshot_path"] = crop_path
            return StepExecutionResult(
                ok=False,
                action="chat_draft",
                method_used=method_used,
                error=f"屏幕校验未检测到文字落入{spec.label}输入框",
                data=fail_data,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            )

        self._last_unverified_paste = None

        self.active_draft = ActiveDraft(
            app=spec.canonical,
            app_label=spec.label,
            contact=matched_contact,
            text=content,
            hwnd=win.hwnd,
            input_xy=input_xy,
            created_at=time.monotonic(),
        )
        confirm_prompt = format_chat_confirm_prompt(spec.label, matched_contact, content)
        return StepExecutionResult(
            ok=True,
            action="chat_draft",
            method_used=method_used,
            summary=f"已填好：{content}",
            needs_confirm=True,
            confirm_prompt=confirm_prompt,
            confirm_options=["发送", "清空", "先念一遍", "取消"],
            data={
                "app": spec.label,
                "contact": matched_contact,
                "text": content,
                "sent": False,
                "verified": True,
            },
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )

    async def confirm_send(self, *, token: CancellationToken | None = None) -> StepExecutionResult:
        """Send the currently held draft ONLY after explicit user confirmation, verifying input cleared."""
        draft = self.active_draft
        if draft is None or draft.is_expired():
            return StepExecutionResult(ok=False, action="chat_send", error="没有待发送的草稿")
        spec = normalize_chat_app(draft.app)
        win, err = await self._ensure_focused(spec, token=token)
        if win is None:
            return StepExecutionResult(ok=False, action="chat_send", error=err)
        self.desktop.send_hotkey(spec.send_hotkey)
        await cancellable_sleep(0.3, token=token)
        sent_text = draft.text
        target = draft.contact or "当前聊天框"

        # On real Win32 windows, verify the message actually left the input box!
        if self._is_real_hwnd(win.hwnd):
            uia_after = self._read_focused_edit_value()
            still_in_box = False
            if uia_after is not None:
                still_in_box = sent_text in uia_after
            elif draft.input_xy is not None:
                still_in_box, _ = await asyncio.to_thread(verify_input_box_contains, win.hwnd, draft.input_xy, sent_text)
            if still_in_box:
                ctx = await asyncio.to_thread(inspect_chat_window, win.hwnd, spec.label)
                if ctx.send_button_xy is not None:
                    self.desktop.mouse_action("click", x=ctx.send_button_xy[0], y=ctx.send_button_xy[1])
                    await cancellable_sleep(0.35, token=token)
                uia_retry = self._read_focused_edit_value()
                still_retry = False
                if uia_retry is not None:
                    still_retry = sent_text in uia_retry
                elif draft.input_xy is not None:
                    still_retry, _ = await asyncio.to_thread(verify_input_box_contains, win.hwnd, draft.input_xy, sent_text)
                if still_retry:
                    return StepExecutionResult(
                        ok=False,
                        action="chat_send",
                        error="按下回车和点击发送按钮后消息仍在输入框，请手动确认",
                    )

        self.active_draft = None
        return StepExecutionResult(
            ok=True,
            action="chat_send",
            method_used="confirmed_hotkey",
            summary=f"已发送给{target}",
            data={"app": spec.label, "contact": target, "text": sent_text, "sent": True},
        )

    async def _read_composer_text(
        self,
        hwnd: int,
        input_xy: tuple[int, int] | None = None,
        *,
        token: CancellationToken | None = None,
    ) -> tuple[bool, str]:
        """Read back current chat composer text via UIA -> sentinel clipboard copy -> OCR fallback."""
        # Pathway A: UIA ValuePattern (non-password)
        uia_val = self._read_focused_edit_value()
        if uia_val is not None:
            return True, str(uia_val)

        # Pathway B: Temporary clipboard copy with unique sentinel (restores original clipboard)
        sentinel = f"__JARVIS_CLEAR_CHK_{uuid.uuid4().hex}__"
        prev_clip = _win32_get_clipboard()
        prev_formats = _win32_snapshot_clipboard_formats() if prev_clip is None else []
        clip_touched = False
        try:
            if _win32_set_clipboard(sentinel):
                clip_touched = True
                self.desktop.send_hotkey("ctrl+a")
                await cancellable_sleep(0.08, token=token)
                self.desktop.send_hotkey("ctrl+c")
                await cancellable_sleep(0.15, token=token)
                copied = _win32_get_clipboard()
                if copied is not None and copied != sentinel:
                    return True, str(copied)
        except Exception:
            pass
        finally:
            if clip_touched:
                if prev_clip is not None:
                    _win32_set_clipboard(prev_clip)
                elif prev_formats:
                    _win32_restore_clipboard_formats(prev_formats)

        # Pathway C: OCR input-box band (normal + inverted), filtering button/placeholder labels
        if input_xy is not None:
            try:
                from PIL import ImageOps

                win_img, rect, scale = await asyncio.to_thread(capture_window_image, hwnd)
                if win_img is not None and rect != (0, 0, 0, 0):
                    crop = _crop_input_box_band(win_img, rect, scale, input_xy)
                    if crop is not None:
                        lines_a = await asyncio.to_thread(ocr_pil_image, crop, 2.0)
                        lines_b = await asyncio.to_thread(
                            ocr_pil_image,
                            ImageOps.invert(crop.convert("RGB")),
                            2.0,
                        )
                        placeholders = (
                            "发送",
                            "输入消息",
                            "输入文字",
                            "说点什么",
                            "按enter发送",
                            "enter发送",
                            "send",
                        )
                        kept: list[str] = []
                        seen_txt: set[str] = set()
                        for ln in list(lines_a or []) + list(lines_b or []):
                            txt = str(getattr(ln, "text", "") or "").strip()
                            if not txt:
                                continue
                            low = txt.lower().replace(" ", "")
                            if any(low == ph or low in ph for ph in placeholders):
                                continue
                            if txt not in seen_txt:
                                seen_txt.add(txt)
                                kept.append(txt)
                        if not kept:
                            return True, ""
                        return True, " ".join(kept)
            except Exception:
                return False, ""
        return False, ""

    async def clear_and_retype(self, new_text: str = "", *, token: CancellationToken | None = None) -> StepExecutionResult:
        """Clear the active chat input box ONLY when the chat window is verified foreground, with read-back verification."""
        draft = self.active_draft
        win_hwnd = 0
        input_xy: tuple[int, int] | None = None
        spec_label = "聊天软件"

        if draft is not None and not draft.is_expired():
            spec = normalize_chat_app(draft.app)
            spec_label = spec.label
            win, err = await self._ensure_focused(spec, token=token)
            if win is None:
                return StepExecutionResult(ok=False, action="chat_clear", error=f"无法切换到{spec.label}窗口，已取消清空避免误删其他内容：{err}")
            win_hwnd = int(getattr(win, "hwnd", 0) or draft.hwnd or 0)
            input_xy = draft.input_xy
            if input_xy is not None:
                self.desktop.mouse_action("click", x=int(input_xy[0]), y=int(input_xy[1]))
                await cancellable_sleep(0.15, token=token)
        else:
            # No active draft -> refuse to send ANY hotkeys unless foreground IS a chat app!
            active = self.sensor.get_active_window_meta()
            if not is_chat_app_window(active.title, active.process):
                return StepExecutionResult(ok=False, action="chat_clear", error="当前前台不是聊天软件窗口，已拒绝执行清空")
            win_hwnd = int(getattr(active, "hwnd", 0) or 0)
            spec_label = normalize_chat_app(active.title or active.process).label

        # Password / sensitive input protection before any deletion
        if hasattr(self.sensor, "check_sensitive_input_context"):
            in_res = self.sensor.check_sensitive_input_context()
            if isinstance(in_res, tuple) and len(in_res) == 2 and bool(in_res[0]):
                return StepExecutionResult(
                    ok=False,
                    action="chat_clear",
                    sensitive_blocked=True,
                    error=str(in_res[1]) or "检测到敏感输入区域，已拒绝清空",
                )

        is_real = self._is_real_hwnd(win_hwnd)

        def _focus_input_once() -> tuple[bool, str]:
            if input_xy is not None:
                self.desktop.mouse_action("click", x=int(input_xy[0]), y=int(input_xy[1]))
            return self._verify_composer_focused(win_hwnd)

        if is_real:
            # Locate composer coordinates when missing
            if input_xy is None:
                try:
                    input_xy = self._find_input_via_uia(win_hwnd)
                except Exception:
                    input_xy = None
            if input_xy is None:
                try:
                    ctx = await asyncio.to_thread(inspect_chat_window, win_hwnd, spec_label)
                    input_xy = getattr(ctx, "input_box_xy", None)
                except Exception:
                    input_xy = None

            if input_xy is not None:
                self.desktop.mouse_action("click", x=int(input_xy[0]), y=int(input_xy[1]))
                await cancellable_sleep(0.15, token=token)

            ok_cf, cf_err = self._verify_composer_focused(win_hwnd)
            if not ok_cf and "顶部搜索栏" in (cf_err or ""):
                # Retry focus using UIA or lower-half composer fallback once
                retry_xy = None
                try:
                    retry_xy = self._find_input_via_uia(win_hwnd)
                except Exception:
                    retry_xy = None
                if retry_xy is None:
                    try:
                        from ctypes import wintypes

                        rect = wintypes.RECT()
                        if ctypes.windll.user32.GetWindowRect(int(win_hwnd), ctypes.byref(rect)):
                            w_w = max(1, int(rect.right - rect.left))
                            w_h = max(1, int(rect.bottom - rect.top))
                            retry_xy = (int(rect.left + w_w * 0.55), int(rect.top + w_h * 0.84))
                    except Exception:
                        retry_xy = None
                if retry_xy is not None:
                    input_xy = retry_xy
                    self.desktop.mouse_action("click", x=int(input_xy[0]), y=int(input_xy[1]))
                    await cancellable_sleep(0.15, token=token)
                    ok_cf, cf_err = self._verify_composer_focused(win_hwnd)
                if not ok_cf:
                    return StepExecutionResult(
                        ok=False,
                        action="chat_clear",
                        method_used="composer_focus_guard",
                        summary="清空已取消",
                        error="焦点不在聊天输入框内（可能在顶部搜索栏），已取消清空以防误删搜索词",
                        data={"cleared": False, "verified": False, "no_retry": True},
                    )
            elif not ok_cf:
                return StepExecutionResult(
                    ok=False,
                    action="chat_clear",
                    method_used="composer_focus_guard",
                    summary="清空已取消",
                    error=cf_err or "焦点不在聊天输入框内，已取消清空",
                    data={"cleared": False, "verified": False, "no_retry": True},
                )

        # Round 1: single-positional-arg send_hotkey("ctrl+a") + send_hotkey("backspace") (compat with mock tests!)
        self.desktop.send_hotkey("ctrl+a")
        await cancellable_sleep(0.15, token=token)
        self.desktop.send_hotkey("backspace")
        await cancellable_sleep(0.2, token=token)

        async def _check_remaining() -> tuple[bool, str]:
            res_read = self._read_composer_text(win_hwnd, input_xy, token=token)
            if inspect.isawaitable(res_read):
                return await res_read
            return res_read

        cleared_verified = False
        clear_method = "hotkey_clear"
        can_read = False
        remaining = ""

        if not is_real:
            cleared_verified = True
            clear_method = "hotkey_clear"
        else:
            can_read, remaining = await _check_remaining()
            if can_read and remaining.strip() == "":
                cleared_verified = True
                clear_method = "verified_hotkey_clear"
            else:
                # Round 2: re-focus + Ctrl+A + double Backspace (spaced) + Delete
                if input_xy is not None:
                    self.desktop.mouse_action("click", x=int(input_xy[0]), y=int(input_xy[1]))
                    await cancellable_sleep(0.15, token=token)
                ok_cf2, _ = self._verify_composer_focused(win_hwnd)
                if ok_cf2:
                    self.desktop.send_hotkey("ctrl+a")
                    await cancellable_sleep(0.15, token=token)
                    self.desktop.send_hotkey("backspace")
                    await cancellable_sleep(0.15, token=token)
                    self.desktop.send_hotkey("backspace")
                    await cancellable_sleep(0.15, token=token)
                    self.desktop.send_hotkey("delete")
                    await cancellable_sleep(0.2, token=token)
                    can_read, remaining = await _check_remaining()
                    if can_read and remaining.strip() == "":
                        cleared_verified = True
                        clear_method = "verified_hotkey_clear_r2"

                # Round 3: Ctrl+X cut fallback (restores user clipboard) + Backspace
                if not cleared_verified and ok_cf2:
                    prev_cut_clip = _win32_get_clipboard()
                    prev_cut_formats = _win32_snapshot_clipboard_formats() if prev_cut_clip is None else []
                    try:
                        self.desktop.send_hotkey("ctrl+a")
                        await cancellable_sleep(0.12, token=token)
                        self.desktop.send_hotkey("ctrl+x")
                        await cancellable_sleep(0.2, token=token)
                    finally:
                        if prev_cut_clip is not None:
                            _win32_set_clipboard(prev_cut_clip)
                        elif prev_cut_formats:
                            _win32_restore_clipboard_formats(prev_cut_formats)
                    self.desktop.send_hotkey("backspace")
                    await cancellable_sleep(0.15, token=token)
                    can_read, remaining = await _check_remaining()
                    if can_read and remaining.strip() == "":
                        cleared_verified = True
                        clear_method = "verified_cut_clear_r3"

        if not cleared_verified:
            if can_read and remaining.strip():
                rem_clean = remaining.strip()
                return StepExecutionResult(
                    ok=False,
                    action="chat_clear",
                    method_used="verified_clear_failed",
                    summary="清空未成功",
                    error=(
                        f"试了3次还没删掉，输入框里还剩「{rem_clean[:12]}」，"
                        "我没有点发送，请你手动按一下 Delete 或重新选中后重试"
                    ),
                    data={"cleared": False, "verified": False, "no_retry": True, "remaining": rem_clean[:40]},
                )
            return StepExecutionResult(
                ok=False,
                action="chat_clear",
                method_used="verified_clear_unconfirmed",
                summary="清空结果未确认",
                error="已经发送清空按键，但没能读回输入框确认结果，我不敢保证删干净了，请你瞄一眼输入框",
                data={"cleared": False, "verified": False, "no_retry": True},
            )

        replacement = (new_text or "").strip()
        if not replacement:
            self._last_unverified_paste = None
            if draft is not None:
                draft.text = ""
            return StepExecutionResult(
                ok=True,
                action="chat_clear",
                method_used=clear_method,
                summary="输入框已清空",
                data={"cleared": True, "verified": True, "text": ""},
            )

        if hasattr(self.sensor, "check_sensitive_input_context"):
            in_res = self.sensor.check_sensitive_input_context()
            if isinstance(in_res, tuple) and len(in_res) == 2 and bool(in_res[0]):
                return StepExecutionResult(
                    ok=False,
                    action="chat_clear",
                    sensitive_blocked=True,
                    error=str(in_res[1]) or "检测到敏感输入区域，请手动输入，程序不碰",
                )

        prev_clip = _win32_get_clipboard()
        prev_formats = _win32_snapshot_clipboard_formats() if prev_clip is None else []
        clip_modified = False
        try:
            clip_modified = True
            if not _win32_set_clipboard(replacement):
                return StepExecutionResult(ok=False, action="chat_clear", error="写入剪贴板失败")
            self.desktop.send_hotkey("ctrl+v")
            await asyncio.sleep(0.2)
        finally:
            if clip_modified or getattr(self, "_clip_modified", False):
                self._clip_modified = False
                if prev_clip is not None:
                    _win32_set_clipboard(prev_clip)
                elif prev_formats:
                    _win32_restore_clipboard_formats(prev_formats)

        if draft is not None:
            draft.text = replacement
            draft.created_at = time.monotonic()
            prompt = format_chat_confirm_prompt(draft.app_label, draft.contact, replacement, retyped=True)
        else:
            preview = replacement if len(replacement) <= 30 else replacement[:30] + "…"
            prompt = f"已重新填入「{preview}」，确认发送吗？"
        return StepExecutionResult(
            ok=True,
            action="chat_clear",
            method_used="clipboard_retype",
            summary="已重新填好",
            needs_confirm=True,
            confirm_prompt=prompt,
            confirm_options=["发送", "清空", "先念一遍", "取消"],
            data={"cleared": True, "text": replacement, "sent": False},
        )

    def read_draft(self) -> StepExecutionResult:
        draft = self.active_draft
        if draft is None or draft.is_expired() or not draft.text:
            return StepExecutionResult(ok=False, action="chat_read_draft", error="当前没有待确认的草稿")
        target_desc = draft.contact or "当前聊天框"
        return StepExecutionResult(
            ok=True,
            action="chat_read_draft",
            method_used="memory",
            summary=draft.text,
            needs_confirm=True,
            confirm_prompt=f"当前准备发给{draft.app_label}的{target_desc}：{draft.text}，要发送吗？",
            confirm_options=["发送", "清空", "取消"],
            data={"app": draft.app_label, "contact": target_desc, "text": draft.text},
        )
