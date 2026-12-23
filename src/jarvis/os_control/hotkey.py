"""Windows global hotkey (`Ctrl+Shift+J`) via Win32 RegisterHotKey + Qt native event filter."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable

from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, pyqtSignal

_WM_HOTKEY = 0x0312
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


class _Win32HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback: Callable[[], None]) -> None:
        super().__init__()
        self._hotkey_id = hotkey_id
        self._callback = callback

    def nativeEventFilter(self, event_type: object, message: object) -> tuple[bool, int]:
        try:
            if sys.platform == "win32" and message is not None:
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))  # type: ignore[arg-type]
                if msg.message == _WM_HOTKEY and msg.wParam == self._hotkey_id:
                    self._callback()
                    return True, 0
        except Exception:
            pass
        return False, 0


class GlobalHotkeyManager(QObject):
    """Registers and unregisters a system-wide summon hotkey cleanly."""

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
