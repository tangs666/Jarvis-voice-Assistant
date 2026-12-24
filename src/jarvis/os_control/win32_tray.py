"""Lightweight pure-Win32 system tray icon for resident mode (zero Qt dependency)."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

_WM_USER = 0x0400
_WM_TRAY = _WM_USER + 20
_WM_DESTROY = 0x0002
_WM_COMMAND = 0x0111
_WM_QUIT = 0x0012
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205

_NIM_ADD = 0x00000000
_NIM_DELETE = 0x00000002
_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004

_IDI_APPLICATION = 32512
_TPM_LEFTALIGN = 0x0000
_TPM_BOTTOMALIGN = 0x0020
_TPM_NONOTIFY = 0x0080
_TPM_RETURNCMD = 0x0100

_CMD_SHOW = 1001
_CMD_EXIT = 1002

_LRESULT = ctypes.c_ssize_t


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class Win32TrayIcon:
    """Runs a hidden Win32 window + Shell_NotifyIconW tray icon in a daemon thread."""

    def __init__(
        self,
        tooltip: str = "糖果 (Candy) · 贾维斯常驻模式",
        *,
        on_show: Callable[[], None] | None = None,
        on_exit: Callable[[], None] | None = None,
    ) -> None:
        self.tooltip = (tooltip or "Jarvis")[:120]
        self._on_show = on_show
        self._on_exit = on_exit
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._hwnd: int = 0
        self._ready = threading.Event()
        self._started = False
        self._running = False
        self._wndproc_ref: Any = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(self, timeout: float = 2.0) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._running:
                return True
            self._running = True
            self._started = False
            self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="JarvisWin32Tray")
        self._thread.start()
        self._ready.wait(timeout=timeout)
        return self._started

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            hwnd = self._hwnd
            tid = self._thread_id
        if sys.platform == "win32":
            try:
                if hwnd:
                    ctypes.windll.user32.PostMessageW(hwnd, _WM_DESTROY, 0, 0)
                if tid:
                    ctypes.windll.user32.PostThreadMessageW(tid, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        with self._lock:
            self._hwnd = 0
            self._thread_id = 0
            self._started = False

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = _LRESULT
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        user32.RegisterClassW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        user32.LoadIconW.restype = wintypes.HICON
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyMenu.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = wintypes.INT

        self._thread_id = int(kernel32.GetCurrentThreadId())
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"JarvisTrayClass_{self._thread_id}"

        def _invoke(cb: Callable[[], None] | None) -> None:
            if cb is not None:
                threading.Thread(target=cb, daemon=True).start()

        def _show_menu(hwnd: int) -> None:
            menu = user32.CreatePopupMenu()
            if not menu:
                return
            try:
                user32.AppendMenuW(menu, 0, _CMD_SHOW, "显示主界面")
                user32.AppendMenuW(menu, 0, _CMD_EXIT, "退出程序")
                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd)
                cmd = int(
                    user32.TrackPopupMenu(
                        menu,
                        _TPM_LEFTALIGN | _TPM_BOTTOMALIGN | _TPM_NONOTIFY | _TPM_RETURNCMD,
                        pt.x,
                        pt.y,
                        0,
                        hwnd,
                        None,
                    )
                )
                if cmd == _CMD_SHOW:
                    _invoke(self._on_show)
                elif cmd == _CMD_EXIT:
                    _invoke(self._on_exit)
            finally:
                user32.DestroyMenu(menu)

        wndproc_t = ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == _WM_TRAY:
                ev = lparam & 0xFFFF
                if ev == _WM_LBUTTONDBLCLK:
                    _invoke(self._on_show)
                    return 0
                if ev == _WM_RBUTTONUP:
                    _show_menu(hwnd)
                    return 0
            elif msg == _WM_COMMAND:
                cmd = wparam & 0xFFFF
                if cmd == _CMD_SHOW:
                    _invoke(self._on_show)
                    return 0
                if cmd == _CMD_EXIT:
                    _invoke(self._on_exit)
                    return 0
            elif msg == _WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = wndproc_t(_wnd_proc)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = int(user32.CreateWindowExW(0, cls_name, "JarvisTrayHost", 0, 0, 0, 0, 0, None, None, hinst, None) or 0)
        if not hwnd:
            with self._lock:
                self._started = False
                self._running = False
            self._ready.set()
            return

        with self._lock:
            self._hwnd = hwnd

        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        nid.uCallbackMessage = _WM_TRAY
        nid.hIcon = user32.LoadIconW(None, ctypes.cast(ctypes.c_void_p(_IDI_APPLICATION), wintypes.LPCWSTR))
        nid.szTip = self.tooltip
        added = bool(shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)))

        with self._lock:
            self._started = added
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while True:
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
            try:
                user32.DestroyWindow(hwnd)
            except Exception:
                pass
            try:
                user32.UnregisterClassW(cls_name, hinst)
            except Exception:
                pass
