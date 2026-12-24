"""Windows global hotkey (`Ctrl+Shift+J`) via Win32 RegisterHotKey + Qt native event filter."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_HOTKEY_ID = 0x4A52  # "JR"


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse strings like 'Ctrl+Shift+J' into (win32_mods, vk_code)."""
    parts = [p.strip().upper() for p in spec.split("+") if p.strip()]
    mods = 0
    vk = ord("J")
    for p in parts:
        if p in ("CTRL", "CONTROL"):
            mods |= _MOD_CONTROL
        elif p == "SHIFT":
            mods |= _MOD_SHIFT
        elif p == "ALT":
            mods |= _MOD_ALT
        elif p in ("WIN", "SUPER", "META"):
            mods |= _MOD_WIN
        elif len(p) == 1 and p.isalnum():
            vk = ord(p)
        elif p.startswith("F") and p[1:].isdigit():
            vk = 0x6F + int(p[1:])
    return mods, vk


_GLOBAL_HOTKEY_MANAGER_CLS: type | None = None


def _get_global_hotkey_manager_cls() -> type:
    """Lazy-load legacy PyQt6 GlobalHotkeyManager so PySide6 v2 mode never loads PyQt6 DLLs."""
    global _GLOBAL_HOTKEY_MANAGER_CLS
    if _GLOBAL_HOTKEY_MANAGER_CLS is not None:
        return _GLOBAL_HOTKEY_MANAGER_CLS

    from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, pyqtSignal

    class _Win32HotkeyFilter(QAbstractNativeEventFilter):
        def __init__(self, hotkey_id: int, callback: Callable[[], None]) -> None:
            super().__init__()
            self._hotkey_id = hotkey_id
            self._callback = callback

        def nativeEventFilter(self, event_type: object, message: object) -> tuple[bool, int]:
            try:
                if sys.platform == "win32" and message is not None:
                    msg = wintypes.MSG.from_address(int(message))  # type: ignore[arg-type]
                    if msg.message == _WM_HOTKEY and msg.wParam == self._hotkey_id:
                        self._callback()
                        return True, 0
            except Exception:
                pass
            return False, 0

    class GlobalHotkeyManager(QObject):
        """Registers and unregisters a system-wide summon hotkey cleanly (legacy PyQt6 HUD)."""

        triggered = pyqtSignal()

        def __init__(self, hotkey: str = "Ctrl+Shift+J", parent: QObject | None = None) -> None:
            super().__init__(parent)
            self.hotkey = hotkey
            self._registered = False
            self._filter: _Win32HotkeyFilter | None = None

        @property
        def is_registered(self) -> bool:
            return self._registered

        def register(self) -> bool:
            if sys.platform != "win32" or self._registered:
                return False
            try:
                from PyQt6.QtWidgets import QApplication

                app = QApplication.instance()
                if app is None or app.platformName().lower() == "offscreen":
                    return False
                mods, vk = parse_hotkey(self.hotkey)
                ok = bool(ctypes.windll.user32.RegisterHotKey(None, _HOTKEY_ID, mods, vk))
                if ok:
                    self._filter = _Win32HotkeyFilter(_HOTKEY_ID, self.triggered.emit)
                    app.installNativeEventFilter(self._filter)
                    self._registered = True
                return ok
            except Exception:
                return False

        def unregister(self) -> None:
            if not self._registered:
                return
            try:
                from PyQt6.QtWidgets import QApplication

                app = QApplication.instance()
                if app is not None and self._filter is not None:
                    app.removeNativeEventFilter(self._filter)
                if sys.platform == "win32":
                    ctypes.windll.user32.UnregisterHotKey(None, _HOTKEY_ID)
            except Exception:
                pass
            self._registered = False
            self._filter = None

    _GLOBAL_HOTKEY_MANAGER_CLS = GlobalHotkeyManager
    return GlobalHotkeyManager


def __getattr__(name: str) -> object:
    if name == "GlobalHotkeyManager":
        return _get_global_hotkey_manager_cls()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def probe_hotkey_conflicts(hotkey_specs: dict[str, str]) -> list[dict[str, object]]:
    """Probe each configured hotkey for OS-level occupation WITHOUT leaving any hotkey registered."""
    results: list[dict[str, object]] = []
    if sys.platform != "win32":
        for label, spec in hotkey_specs.items():
            s = (spec or "").strip()
            if not s:
                continue
            results.append({
                "label": label,
                "spec": s,
                "available": False,
                "message": f"{s} 在当前平台（{sys.platform}）不支持 Win32 全局热键注册",
            })
        return results

    user32 = ctypes.windll.user32
    test_id = 0x5F00
    for idx, (label, spec) in enumerate(hotkey_specs.items()):
        s = (spec or "").strip()
        if not s:
            continue
        mods, vk = parse_hotkey(s)
        hid = test_id + idx
        ok = False
        try:
            if user32.RegisterHotKey(None, hid, mods | 0x4000, vk):
                ok = True
                user32.UnregisterHotKey(None, hid)
            elif user32.RegisterHotKey(None, hid, mods, vk):
                ok = True
                user32.UnregisterHotKey(None, hid)
        except Exception:
            ok = False
        results.append({
            "label": label,
            "spec": s,
            "available": ok,
            "message": "" if ok else f"{s} 快捷键已被其他程序占用，请换一个",
        })
    return results


class Win32GlobalHotkeyThread:
    """Framework-agnostic Win32 global hotkey listener running in its own message-loop thread.

    Supports registering multiple simultaneous hotkeys (e.g. Ctrl+Shift+J summon & Ctrl+Alt+Q stop)
    in both WebView2 and PyQt6 modes.
    """

    def __init__(self, *, on_warning: Callable[[str], None] | None = None) -> None:
        self._specs: dict[int, tuple[str, int, int, Callable[[], None]]] = {}
        self._next_id = 0x5100
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._ready = threading.Event()
        self._registered_ids: set[int] = set()
        self._failed_specs: list[str] = []
        self._running = False
        self._on_warning = on_warning
        self.last_warning: str = ""

    def add(self, spec: str, callback: Callable[[], None]) -> int:
        mods, vk = parse_hotkey(spec)
        with self._lock:
            hid = self._next_id
            self._next_id += 1
            self._specs[hid] = (spec, mods, vk, callback)
        return hid

    @property
    def registered_specs(self) -> list[str]:
        with self._lock:
            return [self._specs[hid][0] for hid in self._registered_ids if hid in self._specs]

    @property
    def failed_specs(self) -> list[str]:
        with self._lock:
            return list(self._failed_specs)

    def _emit_warning(self, message: str) -> None:
        self.last_warning = message
        if self._on_warning is not None:
            try:
                self._on_warning(message)
            except Exception:
                pass

    def start(self, timeout: float = 2.0) -> list[str]:
        if sys.platform != "win32":
            self._emit_warning(
                f"当前平台（{sys.platform}）不支持 Win32 全局热键（RegisterHotKey），"
                "急停与全局唤起热键不可用，请使用界面急停按钮或语音说“停”。"
            )
            return []
        with self._lock:
            if self._running:
                return [self._specs[hid][0] for hid in self._registered_ids if hid in self._specs]
            self._running = True
            self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="JarvisGlobalHotkeys")
        self._thread.start()
        self._ready.wait(timeout=timeout)
        registered = self.registered_specs
        failed = self.failed_specs
        if failed:
            msgs = [f"{spec} 快捷键已被其他程序占用，请换一个" for spec in failed]
            for msg in msgs:
                self._emit_warning(msg)
        elif self._specs and not registered:
            self._emit_warning("全局热键注册失败（可能与其他软件热键冲突），请在设置中更换热键或使用界面急停按钮。")
        return registered

    def stop(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            tid = self._thread_id
        if sys.platform == "win32" and tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._thread_id = 0
        with self._lock:
            self._registered_ids.clear()
            self._failed_specs.clear()

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        # Force creation of a thread message queue
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        with self._lock:
            specs = list(self._specs.items())

        reg_ok: set[int] = set()
        failed: list[str] = []
        for hid, (spec_name, mods, vk, _cb) in specs:
            try:
                # 0x4000 = MOD_NOREPEAT to avoid repeated emergency-stop firing while key held
                if user32.RegisterHotKey(None, hid, mods | 0x4000, vk):
                    reg_ok.add(hid)
                elif user32.RegisterHotKey(None, hid, mods, vk):
                    reg_ok.add(hid)
                else:
                    failed.append(spec_name)
            except Exception:
                failed.append(spec_name)

        with self._lock:
            self._registered_ids = reg_ok
            self._failed_specs = failed
        self._ready.set()

        try:
            while True:
                res = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                if msg.message == _WM_HOTKEY:
                    hid = int(msg.wParam)
                    with self._lock:
                        entry = self._specs.get(hid)
                    if entry is not None:
                        try:
                            entry[3]()
                        except Exception:
                            pass
        finally:
            for hid in list(reg_ok):
                try:
                    user32.UnregisterHotKey(None, hid)
                except Exception:
                    pass
