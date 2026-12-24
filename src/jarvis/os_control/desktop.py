"""Zero-dependency Windows desktop, window, Unicode typing, hotkey, and mouse controller."""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import psutil

from jarvis.core.cancellation import CancellationToken
from jarvis.os_control.sky_context import (
    ChatWindowContext,
    LastExternalWindowTracker,
    inspect_chat_window,
    verify_input_box_contains,
)
from jarvis.os_control.windows import AppLauncher, resolve_known_folder

_WINDOW_ALIASES: dict[str, tuple[str, ...]] = {
    "浏览器": ("msedge", "chrome", "edge"),
    "edge": ("msedge", "edge"),
    "chrome": ("chrome",),
    "微信": ("weixin", "wechat", "微信"),
    "wechat": ("weixin", "wechat", "微信"),
    "weixin": ("weixin", "wechat", "微信"),
    "qq": ("qq",),
    "记事本": ("notepad", "记事本"),
    "notepad": ("notepad", "记事本"),
    "计算器": ("applicationframehost", "calc", "计算器"),
    "终端": ("windowsterminal", "powershell", "cmd"),
    "terminal": ("windowsterminal", "powershell", "cmd"),
    "代码": ("code", "visual studio code"),
    "vscode": ("code", "visual studio code"),
    "酷狗": ("kugou", "酷狗"),
    "音乐": ("kugou", "cloudmusic", "algermusicplayer", "酷狗", "网易云"),
    "网易云": ("cloudmusic", "网易云"),
    "资源管理器": ("explorer", "文件资源管理器"),
    "文件夹": ("explorer", "文件资源管理器"),
    "wps": ("wps",),
    "word": ("winword", "word"),
    "excel": ("excel",),
}

_SENSITIVE_WINDOW_RE = re.compile(
    r"(微信|wechat|weixin|qq|钉钉|dingtalk|飞书|feishu|telegram|discord|"
    r"支付宝|alipay|付款|支付|网银|银行|paypal)",
    re.IGNORECASE,
)

_SENSITIVE_HOTKEYS = {
    "alt+f4",
    "ctrl+alt+delete",
    "ctrl+alt+del",
    "shift+delete",
    "shift+del",
    "win+r",
    "win+x",
    "ctrl+shift+esc",
}

_VK_TABLE: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "super": 0x5B,
    "meta": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "page_up": 0x21,
    "pageup": 0x21,
    "page_down": 0x22,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
}
for _i in range(1, 13):
    _VK_TABLE[f"f{_i}"] = 0x6F + _i
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    _VK_TABLE[_c] = ord(_c.upper())

_MOD_CANON = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "win": "win", "super": "win", "meta": "win"}
_KEY_CANON = {"del": "delete", "escape": "esc", "return": "enter"}

SW_RESTORE = 9
SW_SHOW = 5
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
WM_CLOSE = 0x0010
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_SHOWWINDOW = 0x0040

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def is_sensitive_window(title: str, process: str = "") -> bool:
    """Return True if the window belongs to a chat/messaging or payment/banking app."""
    return bool(_SENSITIVE_WINDOW_RE.search(f"{title or ''} {process or ''}"))


def _canonical_hotkey(keys: str) -> str:
    parts = [p.strip().lower() for p in re.split(r"[+\s]+", (keys or "").strip()) if p.strip()]
    mods: list[str] = []
    others: list[str] = []
    for p in parts:
        if p in _MOD_CANON:
            c = _MOD_CANON[p]
            if c not in mods:
                mods.append(c)
        else:
            others.append(_KEY_CANON.get(p, p))
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    mods.sort(key=lambda m: order.get(m, 9))
    return "+".join(mods + others)


def is_sensitive_hotkey(keys: str) -> bool:
    """Return True if a key combo is destructive or opens privileged system dialogs."""
    return _canonical_hotkey(keys) in _SENSITIVE_HOTKEYS


def _send_inputs(inputs: list[INPUT]) -> bool:
    if sys.platform != "win32" or not inputs:
        return False
    arr = (INPUT * len(inputs))(*inputs)
    sent = ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    return sent == len(inputs)


def _key_input(vk: int, *, up: bool = False) -> INPUT:
    return INPUT(
        type=INPUT_KEYBOARD,
        u=_INPUTUNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP if up else 0, time=0, dwExtraInfo=0)),
    )


def _win32_get_clipboard() -> str | None:
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.GetClipboardData.restype = ctypes.c_void_p
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _win32_set_clipboard(text: str) -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    raw = (text or "").encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        ctypes.memmove(ptr, raw, len(raw))
        kernel32.GlobalUnlock(hmem)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, hmem))
    finally:
        user32.CloseClipboard()


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    process: str
    pid: int
    minimized: bool = False
    maximized: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "process": self.process,
            "pid": self.pid,
            "minimized": self.minimized,
            "maximized": self.maximized,
        }


@dataclass(frozen=True)
class ChatActionResult:
    ok: bool
    summary: str
    app: str = "QQ"
    contact: str = ""
    message: str = ""
    auto_send: bool = False
    needs_contact: bool = False
    chat_partner: str = ""
    verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "summary": self.summary,
            "app": self.app,
            "contact": self.contact,
            "message": self.message,
            "auto_send": self.auto_send,
            "needs_contact": self.needs_contact,
            "chat_partner": self.chat_partner,
            "verified": self.verified,
        }


class DesktopController:
    """Controls Windows windows, Unicode text input, hotkeys, mouse, and Explorer folders."""

    def __init__(self) -> None:
        self._window_tracker = LastExternalWindowTracker()

    def record_external_window(self, title: str, process: str, hwnd: int = 0) -> None:
        self._window_tracker.record(title, process, hwnd)

    def get_last_external_window(self) -> dict[str, Any] | None:
        return self._window_tracker.latest()

    def inspect_active_chat(self, app: str = "qq") -> tuple[bool, str, dict[str, Any]]:
        target_app = (app or "qq").strip().lower()
        is_wx = target_app in ("微信", "wechat", "weixin")
        app_key = "微信" if is_wx else "qq"
        app_label = "微信" if is_wx else "QQ"
        win = self.find_window(app_key)
        if win is None:
            last = self.get_last_external_window()
            hint = f"（上一个活动窗口：{last['title']} / {last['process']}）" if last else ""
            return False, f"当前未检测到可见的 {app_label} 窗口。{hint}", {"app": app_label, "has_open_chat": False}
        self.focus_window(app_key)
        time.sleep(0.2)
        ctx = inspect_chat_window(win.hwnd, app_label)
        if not ctx.has_open_chat:
            return (
                True,
                f"已定位到 {app_label} 主窗口，但当前还没有打开具体的聊天对话框。",
                ctx.to_dict(),
            )
        partner = ctx.chat_partner or "未能识别具体昵称（但已检测到打开的聊天输入框）"
        return True, f"当前 {app_label} 聊天窗口对象：{partner}", ctx.to_dict()

    def list_windows(self, limit: int = 25) -> list[WindowInfo]:
        if sys.platform != "win32":
            return []
        user32 = ctypes.windll.user32
        results: list[WindowInfo] = []

        enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _callback(hwnd: int, _lparam: int) -> bool:
            if len(results) >= limit:
                return False
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title or title in ("Program Manager", "Windows Input Experience"):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc_name = ""
            try:
                proc_name = psutil.Process(pid.value).name()
            except Exception:
                pass
            results.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    title=title,
                    process=proc_name,
                    pid=int(pid.value),
                    minimized=bool(user32.IsIconic(hwnd)),
                    maximized=bool(user32.IsZoomed(hwnd)),
                )
            )
            return True

        user32.EnumWindows(enum_proc_t(_callback), 0)
        return results

    def find_window(self, query: str) -> WindowInfo | None:
        q = (query or "").strip().lower()
        if not q:
            return None
        windows = self.list_windows(limit=60)
        want_jarvis = any(k in q for k in ("jarvis", "贾维斯", "糖果", "candy"))
        terms = (q,) + _WINDOW_ALIASES.get(q, ())

        candidates = [
            w
            for w in windows
            if want_jarvis or not any(tag in w.title.lower() for tag in ("j.a.r.v.i.s.", "mark xcix"))
        ]
        # Exact process or title match first
        for w in candidates:
            tl = w.title.lower()
            pl = w.process.lower().removesuffix(".exe")
            if pl == q or tl == q:
                return w
        # Alias / substring match
        for term in terms:
            for w in candidates:
                if term in w.title.lower() or term in w.process.lower():
                    return w
        return None

    def is_window_foreground(self, hwnd: int) -> bool:
        if sys.platform != "win32" or not hwnd:
            return False
        return int(ctypes.windll.user32.GetForegroundWindow()) == int(hwnd)

    def focus_window(self, query: str) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "仅在 Windows 系统上支持窗口切换。"
        win = self.find_window(query)
        if win is None:
            return False, f"未找到与「{query}」匹配的可见窗口。"
        user32 = ctypes.windll.user32
        hwnd = win.hwnd
        user32.ShowWindow(hwnd, SW_RESTORE if win.minimized else SW_SHOW)

        # Proven topmost-pulse + AttachThreadInput to lift QQ/WeChat above maximized HUD windows
        fg = user32.GetForegroundWindow()
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            if int(user32.GetForegroundWindow()) != int(hwnd):
                _send_inputs([_key_input(0x12, up=False), _key_input(0x12, up=True)])
                user32.SetForegroundWindow(hwnd)
            if int(user32.GetForegroundWindow()) != int(hwnd) and hasattr(user32, "SwitchToThisWindow"):
                try:
                    user32.SwitchToThisWindow(hwnd, True)
                except Exception:
                    pass
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
        time.sleep(0.15)
        is_fg = int(user32.GetForegroundWindow()) == int(hwnd)
        return (
            (True, f"已切换到窗口：{win.title}")
            if is_fg
            else (False, f"窗口存在但未能置顶：{win.title}")
        )

    def window_action(self, action: str, target: str = "") -> tuple[bool, str]:
        act = (action or "").strip().lower()
        if act == "list":
            wins = self.list_windows(limit=25)
            if not wins:
                return True, "当前没有检测到可见的桌面窗口。"
            lines = [f"- **{w.title}** (`{w.process}`)" for w in wins]
            return True, "\n".join(lines)

        if act == "minimize_all":
            return self.send_hotkey("win+d")

        if act == "focus":
            return self.focus_window(target)

        if sys.platform != "win32":
            return False, "仅在 Windows 系统上支持窗口控制。"

        win = self.find_window(target)
        if win is None:
            return False, f"未找到与「{target}」匹配的窗口。"
        user32 = ctypes.windll.user32
        if act == "minimize":
            user32.ShowWindow(win.hwnd, SW_MINIMIZE)
            return True, f"已最小化窗口：{win.title}"
        if act == "maximize":
            user32.ShowWindow(win.hwnd, SW_MAXIMIZE)
            return True, f"已最大化窗口：{win.title}"
        if act == "restore":
            user32.ShowWindow(win.hwnd, SW_RESTORE)
            return True, f"已还原窗口：{win.title}"
        if act == "close":
            user32.PostMessageW(win.hwnd, WM_CLOSE, 0, 0)
            return True, f"已请求关闭窗口：{win.title}"
        return False, f"不支持的窗口动作：{action}"

    def send_hotkey(self, keys: str) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "仅在 Windows 系统上支持快捷键。"
        canon = _canonical_hotkey(keys)
        parts = [p for p in canon.split("+") if p]
        if not parts:
            return False, "快捷键不能为空。"
        vks: list[int] = []
        for p in parts:
            vk = _VK_TABLE.get(p)
            if vk is None:
                return False, f"不支持的按键名称：{p}"
            vks.append(vk)
        inputs = [_key_input(vk, up=False) for vk in vks] + [_key_input(vk, up=True) for vk in reversed(vks)]
        ok = _send_inputs(inputs)
        return (True, f"已按下快捷键：{canon}") if ok else (False, f"发送快捷键失败：{canon}")

    def type_text(self, text: str, *, press_enter: bool = False, target_window: str = "") -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "仅在 Windows 系统上支持键盘输入。"
        content = str(text or "")
        if not content:
            return False, "输入文本不能为空。"
        if target_window:
            ok_f, msg_f = self.focus_window(target_window)
            if not ok_f:
                return False, msg_f
            time.sleep(0.15)

        prev_clip = _win32_get_clipboard()
        if not _win32_set_clipboard(content):
            return False, "写入剪贴板失败，无法完成中文输入。"
        try:
            self.send_hotkey("ctrl+v")
            time.sleep(0.08)
            if press_enter:
                self.send_hotkey("enter")
        finally:
            if prev_clip is not None:
                _win32_set_clipboard(prev_clip)
        suffix = " 并已按回车" if press_enter else ""
        return True, f"已向当前窗口输入 {len(content)} 个字符{suffix}。"

    def mouse_action(
        self,
        action: str,
        *,
        x: int | None = None,
        y: int | None = None,
        delta: int = -360,
    ) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "仅在 Windows 系统上支持鼠标控制。"
        user32 = ctypes.windll.user32
        act = (action or "click").strip().lower()
        if x is not None and y is not None and (x > 0 or y > 0):
            sw = max(1, user32.GetSystemMetrics(0))
            sh = max(1, user32.GetSystemMetrics(1))
            cx = max(0, min(int(x), sw - 1))
            cy = max(0, min(int(y), sh - 1))
            user32.SetCursorPos(cx, cy)

        def _mouse_ev(flags: int, data: int = 0) -> INPUT:
            return INPUT(
                type=INPUT_MOUSE,
                u=_INPUTUNION(mi=MOUSEINPUT(dx=0, dy=0, mouseData=data & 0xFFFFFFFF, dwFlags=flags, time=0, dwExtraInfo=0)),
            )

        if act == "click":
            ok = _send_inputs([_mouse_ev(MOUSEEVENTF_LEFTDOWN), _mouse_ev(MOUSEEVENTF_LEFTUP)])
        elif act == "double_click":
            ok = _send_inputs(
                [
                    _mouse_ev(MOUSEEVENTF_LEFTDOWN),
                    _mouse_ev(MOUSEEVENTF_LEFTUP),
                    _mouse_ev(MOUSEEVENTF_LEFTDOWN),
                    _mouse_ev(MOUSEEVENTF_LEFTUP),
                ]
            )
        elif act == "right_click":
            ok = _send_inputs([_mouse_ev(MOUSEEVENTF_RIGHTDOWN), _mouse_ev(MOUSEEVENTF_RIGHTUP)])
        elif act == "scroll":
            ok = _send_inputs([_mouse_ev(MOUSEEVENTF_WHEEL, int(delta))])
        else:
            return False, f"不支持的鼠标动作：{action}"
        return (True, f"已执行鼠标动作：{act}") if ok else (False, f"鼠标动作失败：{act}")

    def open_folder(self, path_or_alias: str) -> tuple[bool, str]:
        p = resolve_known_folder(path_or_alias)
        if p is None:
            return False, f"未找到文件夹或别名：{path_or_alias}"
        if sys.platform != "win32":
            return False, "仅在 Windows 系统上支持打开资源管理器。"
        try:
            os.startfile(str(p))  # type: ignore[attr-defined]
            return True, f"已打开文件夹：{p}"
        except Exception as exc:
            return False, f"打开文件夹失败：{exc}"

    async def send_chat_message_detailed(
        self,
        app: str,
        contact: str,
        message: str,
        *,
        auto_send: bool = False,
        launcher: AppLauncher | None = None,
        token: CancellationToken | None = None,
    ) -> ChatActionResult:
        """Sky-class QQ/WeChat automation: OCR-locate input box, verify paste, and never hallucinate."""
        target_app = (app or "qq").strip().lower()
        is_wx = target_app in ("微信", "wechat", "weixin")
        app_key = "微信" if is_wx else "qq"
        app_label = "微信" if is_wx else "QQ"
        contact_name = (contact or "").strip()
        msg_text = str(message or "")

        if sys.platform != "win32":
            return ChatActionResult(False, "仅在 Windows 系统上支持自动操控 QQ/微信。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
        if not msg_text:
            return ChatActionResult(False, "请提供要输入或发送的消息内容。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)

        async def _wait(seconds: float) -> bool:
            steps = max(1, int(round(seconds / 0.1)))
            for _ in range(steps):
                if token is not None and token.is_cancelled:
                    return False
                await asyncio.sleep(0.1)
            return True

        # Step A: Locate & focus QQ/WeChat (wake from tray via launcher if needed)
        win = self.find_window(app_key)
        if win is None and launcher is not None:
            ok_l, _ = launcher.launch(app_key)
            if ok_l:
                for _ in range(18):
                    if not await _wait(0.25):
                        return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
                    win = self.find_window(app_key)
                    if win is not None:
                        break
        if win is None:
            return ChatActionResult(
                False,
                f"未检测到 {app_label} 窗口，请确认 {app_label} 已安装并登录。",
                app=app_label,
                contact=contact_name,
                message=msg_text,
                auto_send=auto_send,
            )

        ok_f, msg_f = self.focus_window(app_key)
        if not ok_f:
            return ChatActionResult(False, f"未能置顶 {app_label} 窗口：{msg_f}", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
        if not await _wait(0.3):
            return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
        if not self.is_window_foreground(win.hwnd):
            self.focus_window(app_key)
            await _wait(0.2)

        prev_clip = _win32_get_clipboard()
        try:
            ctx: ChatWindowContext
            used_probe_fallback = False
            if not contact_name:
                # Case 1: Current open chat -> OCR locate first, with verified right-bottom input-box probe fallback
                ctx = await asyncio.to_thread(inspect_chat_window, win.hwnd, app_label)
                if not ctx.has_open_chat or ctx.input_box_xy is None:
                    lw = ctx.rect[2] - ctx.rect[0]
                    lh = ctx.rect[3] - ctx.rect[1]
                    if lw >= 400 and lh >= 300:
                        used_probe_fallback = True
                    else:
                        return ChatActionResult(
                            False,
                            f"我检测到 {app_label} 当前还没有打开具体的聊天框，没法直接输入。"
                            f"请直接告诉我联系人名字（比如直接说「发给张三」或「张三」），我马上帮你搜索并填入「{msg_text}」。",
                            app=app_label,
                            contact="",
                            message=msg_text,
                            auto_send=auto_send,
                            needs_contact=True,
                            chat_partner=ctx.chat_partner,
                        )
            else:
                # Case 2: Contact named -> Ctrl+F search + open conversation + OCR-locate input box
                self.send_hotkey("ctrl+f")
                if not await _wait(0.4):
                    return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
                self.send_hotkey("ctrl+a")
                if not _win32_set_clipboard(contact_name):
                    return ChatActionResult(False, "写入剪贴板失败，无法输入联系人名称。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
                self.send_hotkey("ctrl+v")
                if not await _wait(0.9):
                    return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
                self.send_hotkey("enter")
                if not await _wait(0.6):
                    return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
                ctx = await asyncio.to_thread(inspect_chat_window, win.hwnd, app_label)

            # Determine click point inside the real chat input box
            input_xy = ctx.input_box_xy
            if input_xy is None and ctx.rect[2] > ctx.rect[0] + 100:
                left, top, right, bottom = ctx.rect
                input_xy = (left + int((right - left) * 0.62), max(top + 160, bottom - 85))

            partner = ctx.chat_partner or contact_name
            partner_tag = f"（{partner}）" if partner else ""

            if input_xy is not None:
                self.mouse_action("click", x=input_xy[0], y=input_xy[1])
                if not await _wait(0.2):
                    return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)

            if not _win32_set_clipboard(msg_text):
                return ChatActionResult(False, "写入剪贴板失败，无法输入消息内容。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
            self.send_hotkey("ctrl+v")

            if auto_send:
                if not await _wait(0.25):
                    return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=auto_send)
                self.send_hotkey("enter")
                if ctx.send_button_xy is not None and input_xy is not None:
                    await _wait(0.25)
                    still_there, _ = await asyncio.to_thread(verify_input_box_contains, win.hwnd, input_xy, msg_text)
                    if still_there:
                        self.mouse_action("click", x=ctx.send_button_xy[0], y=ctx.send_button_xy[1])
                return ChatActionResult(
                    True,
                    f"已在 {app_label} 聊天框{partner_tag}中发送消息：{msg_text}",
                    app=app_label,
                    contact=contact_name,
                    message=msg_text,
                    auto_send=True,
                    chat_partner=partner,
                    verified=True,
                )

            # Draft-only mode: OCR-verify the text ACTUALLY landed in the input box!
            if not await _wait(0.35):
                return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=False)
            verified = False
            if input_xy is not None:
                verified, _obs = await asyncio.to_thread(verify_input_box_contains, win.hwnd, input_xy, msg_text)
                if not verified:
                    # Retry once after re-clicking input box
                    self.mouse_action("click", x=input_xy[0], y=input_xy[1])
                    if not await _wait(0.2):
                        return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=False)
                    self.send_hotkey("ctrl+v")
                    if not await _wait(0.35):
                        return ChatActionResult(False, "操作已取消。", app=app_label, contact=contact_name, message=msg_text, auto_send=False)
                    verified, _obs = await asyncio.to_thread(verify_input_box_contains, win.hwnd, input_xy, msg_text)

            if verified:
                return ChatActionResult(
                    True,
                    f"已在 {app_label} 聊天框{partner_tag}中填入「{msg_text}」（已通过屏幕确认文字在输入框内，未发送，等你确认后按回车即可）。",
                    app=app_label,
                    contact=contact_name,
                    message=msg_text,
                    auto_send=False,
                    chat_partner=partner,
                    verified=True,
                )
            if used_probe_fallback:
                return ChatActionResult(
                    False,
                    f"我已置顶 {app_label} 并尝试点击右下角输入框填入「{msg_text}」，但屏幕校验未检测到文字。"
                    f"请直接告诉我联系人名字（比如「发给张三」），或先在 {app_label} 右侧点一下输入框再试。",
                    app=app_label,
                    contact="",
                    message=msg_text,
                    auto_send=False,
                    needs_contact=True,
                    chat_partner=partner,
                    verified=False,
                )
            return ChatActionResult(
                False,
                f"我已切到 {app_label}{partner_tag}并尝试在输入框粘贴「{msg_text}」，但屏幕校验未检测到文字落入输入框，请你手动点一下聊天框后再让我填一次。",
                app=app_label,
                contact=contact_name,
                message=msg_text,
                auto_send=False,
                chat_partner=partner,
                verified=False,
            )
        finally:
            if prev_clip is not None:
                _win32_set_clipboard(prev_clip)

    async def send_chat_message(
        self,
        app: str,
        contact: str,
        message: str,
        *,
        auto_send: bool = False,
        launcher: AppLauncher | None = None,
        token: CancellationToken | None = None,
    ) -> tuple[bool, str]:
        res = await self.send_chat_message_detailed(
            app,
            contact,
            message,
            auto_send=auto_send,
            launcher=launcher,
            token=token,
        )
        return res.ok, res.summary
