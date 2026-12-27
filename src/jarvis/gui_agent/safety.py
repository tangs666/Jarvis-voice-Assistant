"""Safety layer: sensitive-window zero-capture gate, app whitelist, high-risk rules, emergency stop & mouse takeover."""

from __future__ import annotations

import ctypes
import math
import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from jarvis.gui_agent.models import ActionType, GUIAction

# FORBIDDEN sensitive windows (password / payment / banking) -> ZERO screenshot, ZERO read, ZERO action.
_FORBIDDEN_SENSITIVE_RE = re.compile(
    r"(支付宝|alipay|微信支付|wechat\s*pay|收银台|收银|付款|支付密码|确认支付|立即支付|"
    r"网银|网上银行|个人网上银行|企业网银|手机银行|netbank|银行卡|卡号|身份证|paypal|checkout|credit\s*card|bank\b|"
    r"密码|password|passwd|pin\s*code|1password|bitwarden|keepass|lastpass|"
    r"登录密码|安全登录|安全键盘|u盾|usbkey|验证码|otp\b|two[- ]factor|2fa\b)",
    re.IGNORECASE,
)

# Default-deny sensitive input context keywords (Item 4): better false positive than mistyping!
_SENSITIVE_INPUT_KEYWORDS_RE = re.compile(
    r"(密码|passwd|password|登录|验证|支付|卡号|验证码|身份证)",
    re.IGNORECASE,
)


def match_sensitive_input_keyword(text: str) -> str | None:
    """Return the first sensitive input keyword found in text (or None)."""
    m = _SENSITIVE_INPUT_KEYWORDS_RE.search(text or "")
    return m.group(0) if m else None

_SYSTEM_SETTINGS_TARGETS = frozenset(
    {"设置", "settings", "ms-settings:", "regedit", "注册表", "control", "控制面板", "cmd_admin"}
)

# Chat messaging apps (allowed to operate, but ALWAYS draft-only until explicit user send confirmation).
_CHAT_APP_RE = re.compile(
    r"(微信|weixin|wechat|qq\.exe|\bqq\b|钉钉|dingtalk|飞书|feishu|lark|企业微信|wxwork|wecom)",
    re.IGNORECASE,
)

_HIGH_RISK_TEXT_RE = re.compile(
    r"(删除|永久删除|清空回收站|卸载|uninstall|支付|付款|下单|转账|发布|提交订单|修改系统设置|注册表|regedit)",
    re.IGNORECASE,
)

_FORBIDDEN_FILE_OP_RE = re.compile(
    r"(rm\s+-rf|del\s+/|format\s+[a-z]:|remove-item|shutil\.rmtree|os\.remove|os\.unlink|rename\s+c:\\windows)",
    re.IGNORECASE,
)

_APP_WHITELIST_ALIASES: dict[str, set[str]] = {
    "edge": {"edge", "msedge", "msedge.exe", "microsoft edge", "浏览器"},
    "chrome": {"chrome", "chrome.exe", "google chrome", "浏览器"},
    "浏览器": {"edge", "msedge", "msedge.exe", "chrome", "chrome.exe", "firefox", "firefox.exe", "浏览器"},
    "qq": {"qq", "qq.exe", "qqnt"},
    "微信": {"微信", "weixin", "weixin.exe", "wechat", "wechat.exe"},
    "钉钉": {"钉钉", "dingtalk", "dingtalk.exe"},
    "飞书": {"飞书", "feishu", "feishu.exe", "lark", "lark.exe"},
    "企业微信": {"企业微信", "wxwork", "wxwork.exe", "wecom"},
    "抖音": {"抖音", "douyin", "douyin.exe"},
    "快手": {"快手", "kuaishou", "kuaishou.exe"},
    "b站": {"b站", "bilibili", "哔哩哔哩"},
    "哔哩哔哩": {"b站", "bilibili", "哔哩哔哩"},
    "资源管理器": {"资源管理器", "文件资源管理器", "explorer", "explorer.exe"},
    "访达": {"访达", "finder"},
    "记事本": {"记事本", "notepad", "notepad.exe"},
    "计算器": {"计算器", "calc", "calc.exe", "applicationframehost"},
}


def is_forbidden_sensitive_window(
    title: str,
    process: str = "",
    *,
    focused_is_password: bool = False,
    url: str = "",
) -> tuple[bool, str]:
    """Return (True, reason) for password boxes, payment pages, or online banking windows.

    NOTE: Ordinary chat windows (WeChat / QQ / DingTalk / Feishu / WeCom) are NOT forbidden here;
    they are guarded separately by `is_chat_app_window` + draft-only confirmation.
    """
    if focused_is_password:
        return True, "检测到密码输入框"
    combined = f"{title or ''} {process or ''} {url or ''}"
    m = _FORBIDDEN_SENSITIVE_RE.search(combined)
    if m:
        return True, f"检测到敏感页面（{m.group(0)}）"
    return False, ""


def is_chat_app_window(title: str, process: str = "") -> bool:
    """Return True if window belongs to one of the 5 supported chat apps (QQ/微信/钉钉/飞书/企业微信)."""
    return bool(_CHAT_APP_RE.search(f"{title or ''} {process or ''}"))


def is_high_risk_action(
    action: GUIAction,
    *,
    active_window: Any = None,
    confirm_before_send: bool = True,
) -> tuple[bool, str]:
    """Identify actions that require explicit user confirmation before executing."""
    act = action.action
    if act == ActionType.CHAT_SEND:
        if confirm_before_send:
            return True, "发送消息"
        return False, ""
    if act == ActionType.CLOSE_WINDOW:
        return True, "关闭窗口"
    if action.meta.get("send_file") or action.operation in ("send_file", "delete", "uninstall", "publish", "pay", "close_window"):
        return True, action.operation or "高危操作"
    if act == ActionType.OPEN_APP or act == ActionType.OPEN_URL:
        tgt = (action.target or action.url or "").strip().lower()
        if tgt in _SYSTEM_SETTINGS_TARGETS or tgt.startswith("ms-settings:"):
            return True, f"打开或修改系统设置（{tgt}）"
    if act == ActionType.HOTKEY:
        combo = "+".join(k.lower().strip() for k in action.keys) if action.keys else action.target.lower().strip()
        if combo in ("alt+f4", "shift+delete", "shift+del", "ctrl+alt+delete", "ctrl+alt+del", "delete", "del"):
            return True, f"高危快捷键 {combo}"
        w_title = str(getattr(active_window, "title", "") or "")
        w_proc = str(getattr(active_window, "process", "") or "")
        if combo in ("enter", "return", "ctrl+enter", "ctrl+return", "alt+s") and is_chat_app_window(w_title, w_proc):
            if confirm_before_send:
                return True, f"聊天窗口发送热键 {combo}"
    if act == ActionType.CLICK:
        target_text = str(action.value or action.target or "")
        m = _HIGH_RISK_TEXT_RE.search(target_text)
        if m:
            return True, f"高危点击（{m.group(0)}）"
    if act == ActionType.TYPE and _FORBIDDEN_FILE_OP_RE.search(action.text or ""):
        return True, "危险命令输入"
    if act == ActionType.OPEN_FILE and _FORBIDDEN_FILE_OP_RE.search(action.path or ""):
        return True, "危险文件操作"
    return False, ""


class AppWhitelistGuard:
    """Checks whether target app/process is permitted without extra confirmation."""

    def __init__(self, allowed_apps: list[str]) -> None:
        self.raw_allowed = [a.strip() for a in allowed_apps if a.strip()]
        self._normalized: set[str] = set()
        self.update(self.raw_allowed)

    def update(self, allowed_apps: list[str]) -> None:
        self.raw_allowed = [a.strip() for a in allowed_apps if a.strip()]
        expanded: set[str] = set()
        for item in self.raw_allowed:
            low = item.lower()
            expanded.add(low)
            expanded.add(low.removesuffix(".exe"))
            for alias_key, group in _APP_WHITELIST_ALIASES.items():
                if low == alias_key or low in group:
                    expanded.update(group)
                    expanded.add(alias_key)
        self._normalized = expanded

    def is_allowed(self, app_or_process: str) -> bool:
        """Strictly match app name, executable stem, or 'Title (proc.exe)' against whitelist."""
        raw = (app_or_process or "").strip().lower()
        if not raw:
            return True
        candidates: list[str] = [raw]
        m = re.match(r"^(.+?)\s*[（(]([^()（）]+)[)）]\s*$", raw)
        if m:
            candidates.append(m.group(1).strip())
            candidates.append(m.group(2).strip())
        for cand in candidates:
            if not cand:
                continue
            base = Path(cand.replace("\\", "/")).name.lower()
            stem = base.removesuffix(".exe")
            if cand in self._normalized or base in self._normalized or stem in self._normalized:
                return True
        return False


def _get_cursor_pos() -> tuple[int, int] | None:
    if sys.platform != "win32":
        return None
    try:
        class _POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


class MouseTakeoverMonitor:
    """Detects human mouse movement during automation and immediately hands control back."""

    def __init__(
        self,
        *,
        threshold_px: int = 80,
        poll_interval_s: float = 0.05,
        min_sustained_polls: int = 2,
        on_takeover: Callable[[str], None] | None = None,
        cursor_pos_fn: Callable[[], tuple[int, int] | None] | None = None,
        foreground_hwnd_fn: Callable[[], int] | None = None,
    ) -> None:
        self.threshold_px = max(6, int(threshold_px))
        self.poll_interval_s = max(0.02, float(poll_interval_s))
        self.min_sustained_polls = max(2, int(min_sustained_polls))
        self._on_takeover = on_takeover
        self._cursor_pos_fn = cursor_pos_fn or _get_cursor_pos
        self._foreground_hwnd_fn = foreground_hwnd_fn

        self._lock = threading.Lock()
        self._running = False
        self._triggered = False
        self._suppress_until = 0.0
        self._last_pos: tuple[int, int] | None = None
        self._last_poll_ts: float = 0.0
        self._last_fg_hwnd: int = 0
        self._fast_move_streak: int = 0
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def was_triggered(self) -> bool:
        with self._lock:
            return self._triggered

    def mark_programmatic_move(self, duration_s: float = 0.45) -> None:
        """Suppress takeover detection briefly while automation moves the cursor."""
        with self._lock:
            self._suppress_until = max(self._suppress_until, time.monotonic() + max(0.05, duration_s))
            self._fast_move_streak = 0
            pos = self._cursor_pos_fn()
            if pos is not None:
                self._last_pos = pos
            self._last_poll_ts = time.monotonic()

    def _read_fg_hwnd(self) -> int:
        if self._foreground_hwnd_fn is None:
            return 0
        try:
            return int(self._foreground_hwnd_fn() or 0)
        except Exception:
            return 0

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._triggered = False
            self._fast_move_streak = 0
            self._last_pos = self._cursor_pos_fn()
            self._last_poll_ts = time.monotonic()
            self._last_fg_hwnd = self._read_fg_hwnd()
            self._suppress_until = time.monotonic() + 0.25
        self._thread = threading.Thread(target=self._loop, daemon=True, name="JarvisMouseTakeover")
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None

    def check_once(self) -> bool:
        """Single poll step (exposed cleanly for deterministic unit testing)."""
        pos = self._cursor_pos_fn()
        if pos is None:
            return False
        fg_hwnd = self._read_fg_hwnd()
        now = time.monotonic()
        with self._lock:
            if self._triggered:
                return True
            if self._foreground_hwnd_fn is not None:
                if self._last_fg_hwnd and fg_hwnd and fg_hwnd != self._last_fg_hwnd:
                    # User switched to another window to inspect; suppress takeover briefly.
                    self._last_fg_hwnd = fg_hwnd
                    self._last_pos = pos
                    self._last_poll_ts = now
                    self._fast_move_streak = 0
                    self._suppress_until = max(self._suppress_until, now + 0.55)
                    return False
                if fg_hwnd:
                    self._last_fg_hwnd = fg_hwnd
            if now < self._suppress_until or self._last_pos is None:
                self._last_pos = pos
                self._last_poll_ts = now
                self._fast_move_streak = 0
                return False
            dx = pos[0] - self._last_pos[0]
            dy = pos[1] - self._last_pos[1]
            dist = math.hypot(dx, dy)
            dt = now - self._last_poll_ts if self._last_poll_ts > 0 else self.poll_interval_s
            self._last_pos = pos
            self._last_poll_ts = now
            if dist >= self.threshold_px:
                max_fast_dt = max(0.15, self.poll_interval_s * 3.0)
                max_streak_dt = max(0.25, self.poll_interval_s * 5.0)
                if dt > max_streak_dt:
                    self._fast_move_streak = 0
                    return False
                self._fast_move_streak += 1
                flick_mult = 2.5 if self.min_sustained_polls >= 3 else 1.5
                is_fast_flick = (dist >= self.threshold_px * flick_mult) and (dt <= max_fast_dt)
                is_sustained_fast = (self._fast_move_streak >= self.min_sustained_polls) and (dt <= max_streak_dt)
                if is_fast_flick or is_sustained_fast:
                    self._triggered = True
                    self._running = False
                    cb = self._on_takeover
                else:
                    return False
            else:
                self._fast_move_streak = 0
                return False
        if cb is not None:
            try:
                cb("已暂停，你接管了")
            except Exception:
                pass
        return True

    def _loop(self) -> None:
        while True:
            with self._lock:
                if not self._running:
                    break
            if self.check_once():
                break
            time.sleep(self.poll_interval_s)


class EmergencyStopController:
    """Thread-safe emergency stop flag & callbacks shared across hotkeys, UI, and executor."""

    def __init__(self, on_stop: Callable[[str], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._reason = ""
        self._on_stop = on_stop
        self._listeners: list[Callable[[str], None]] = []

    @property
    def is_stopped(self) -> bool:
        return self._stopped.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def subscribe(self, cb: Callable[[str], None]) -> None:
        with self._lock:
            self._listeners.append(cb)

    def trigger(self, reason: str = "已暂停") -> None:
        with self._lock:
            self._reason = reason
            self._stopped.set()
            cb = self._on_stop
            listeners = list(self._listeners)
        if cb is not None:
            try:
                cb(reason)
            except Exception:
                pass
        for fn in listeners:
            try:
                fn(reason)
            except Exception:
                pass

    def reset(self) -> None:
        with self._lock:
            self._reason = ""
            self._stopped.clear()

    def status(self) -> dict[str, Any]:
        return {"stopped": self.is_stopped, "reason": self.reason}
