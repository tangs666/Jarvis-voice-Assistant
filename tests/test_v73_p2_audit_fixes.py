"""Targeted regression tests for Batch 3 P2 audit fixes (A4-1, G23-1)."""

from __future__ import annotations

import asyncio
import ctypes
import struct
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.env_check import PLATFORM_CAPABILITY_MATRIX, ensure_gui_platform_supported
from jarvis.gui_agent.executor.action_executor import ActionExecutor
from jarvis.gui_agent.models import ActionType, GUIAction, PlatformNotSupportedError, WindowMeta
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.os_control.desktop import (
    CF_UNICODETEXT,
    GMEM_MOVEABLE,
    _open_clipboard_retry,
    _win32_get_clipboard,
    _win32_restore_clipboard_formats,
    _win32_set_clipboard,
    _win32_snapshot_clipboard_formats,
)
from jarvis.os_control.hotkey import Win32GlobalHotkeyThread

CF_DIB = 8


# ---- A4-1: Post-paste settle delay before clipboard restoration ----
def test_a4_type_waits_before_clipboard_restore() -> None:
    events: list[str] = []
    clip_state = ["OLD_USER_TEXT"]

    def _get_clip() -> str | None:
        return clip_state[0]

    def _set_clip(val: str) -> bool:
        events.append(f"set:{val}")
        clip_state[0] = val
        return True

    async def _fake_sleep(secs: float, token=None) -> bool:
        # While sleeping, the NEW text must STILL be on the clipboard!
        events.append(f"sleep:{secs}:clip={clip_state[0]}")
        return True

    desktop = MagicMock()
    desktop.send_hotkey.side_effect = lambda k: (events.append(f"hk:{k}"), (True, "ok"))[1]
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1, title="记事本", process="notepad.exe")
    sensor.check_sensitive_block.return_value = (False, "")

    ex = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=MagicMock(),
        chat=MagicMock(),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["记事本", "notepad"]),
        emergency_stop=EmergencyStopController(),
    )
    with (
        patch("jarvis.gui_agent.executor.action_executor._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.action_executor._win32_set_clipboard", side_effect=_set_clip),
        patch("jarvis.gui_agent.executor.action_executor.cancellable_sleep", side_effect=_fake_sleep),
    ):
        res = asyncio.run(ex.execute(GUIAction(action=ActionType.TYPE, text="你好世界")))

    assert res.ok
    assert events == [
        "set:你好世界",
        "hk:ctrl+v",
        "sleep:0.18:clip=你好世界",
        "set:OLD_USER_TEXT",
    ]
    assert clip_state[0] == "OLD_USER_TEXT"


# ---- A4-1: Real Win32 non-text (CF_DIB) clipboard snapshot & restore ----
@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only clipboard format test")
def test_a4_real_win32_non_text_clipboard_dib_roundtrip() -> None:
    orig_text = _win32_get_clipboard()
    orig_formats = _win32_snapshot_clipboard_formats() if orig_text is None else []

    # Minimal 2x2 24-bit BI_RGB BITMAPINFOHEADER + pixels (valid CF_DIB)
    header = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 16, 0, 0, 0, 0)
    pixels = b"\x11\x22\x33\x44\x55\x66\x00\x00\x77\x88\x99\xaa\xbb\xcc\x00\x00"
    dib_bytes = header + pixels

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        assert _win32_restore_clipboard_formats([(CF_DIB, dib_bytes)])
        assert _win32_get_clipboard() is None

        snap = _win32_snapshot_clipboard_formats()
        assert any(fmt == CF_DIB and raw == dib_bytes for fmt, raw in snap)

        # Overwrite with temporary unicode text
        assert _win32_set_clipboard("临时粘贴文字")
        assert _win32_get_clipboard() == "临时粘贴文字"

        # Restore original non-text CF_DIB formats
        assert _win32_restore_clipboard_formats(snap)
        assert _win32_get_clipboard() is None
        assert _open_clipboard_retry()
        try:
            user32.GetClipboardData.restype = ctypes.c_void_p
            kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
            kernel32.GlobalSize.restype = ctypes.c_size_t
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            h = user32.GetClipboardData(CF_DIB)
            assert h
            ptr = kernel32.GlobalLock(h)
            assert ptr
            try:
                got = ctypes.string_at(ptr, len(dib_bytes))
            finally:
                kernel32.GlobalUnlock(h)
            assert got == dib_bytes
        finally:
            user32.CloseClipboard()
    finally:
        if orig_text is not None:
            _win32_set_clipboard(orig_text)
        elif orig_formats:
            _win32_restore_clipboard_formats(orig_formats)


# ---- A4-1: Real Win32 clipboard paste 5 times preserves user's clipboard ----
@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only live clipboard paste test")
def test_a4_real_tk_edit_paste_5_times_preserves_clipboard() -> None:
    try:
        import tkinter as tk
    except ImportError:
        pytest.skip("tkinter not available")

    orig_text = _win32_get_clipboard()
    orig_formats = _win32_snapshot_clipboard_formats() if orig_text is None else []

    from jarvis.os_control.desktop import DesktopController

    root = tk.Tk()
    try:
        root.title("JarvisP2ClipboardTest")
        root.geometry("360x120+100+100")
        root.attributes("-topmost", True)
        entry = tk.Entry(root)
        entry.pack(fill="x", padx=12, pady=24)
        root.update()
        entry.focus_force()
        root.update()
        hwnd = int(root.winfo_id())
        top_hwnd = int(ctypes.windll.user32.GetAncestor(hwnd, 2) or hwnd)
        d = DesktopController()
        ok_f, _ = d.focus_window("JarvisP2ClipboardTest")
        root.update()
        entry.focus_force()
        root.update()
        if not ok_f or int(ctypes.windll.user32.GetForegroundWindow()) != top_hwnd:
            pytest.skip("Windows foreground lock prevented focusing temporary Tk window")

        assert _win32_set_clipboard("USER_ORIGINAL_CLIP")
        import threading

        for idx in range(5):
            entry.delete(0, tk.END)
            root.update()
            sample = f"你好世界_{idx}"
            if int(ctypes.windll.user32.GetForegroundWindow()) != top_hwnd:
                pytest.skip("Foreground window changed during live paste test")
            outcome: list[tuple[bool, str]] = []
            t = threading.Thread(target=lambda s=sample: outcome.append(d.type_text(s)), daemon=True)
            t.start()
            # Pump Tk event loop while type_text sleeps 0.18s (mirrors real multi-process WM_PASTE!)
            while t.is_alive():
                root.update()
                time.sleep(0.015)
            t.join(timeout=2.0)
            ok, msg = outcome[0]
            assert ok, msg
            deadline = time.monotonic() + 0.25
            while time.monotonic() < deadline:
                root.update()
                time.sleep(0.015)
            assert entry.get() == sample, f"iter {idx}: got {entry.get()!r}"
            assert _win32_get_clipboard() == "USER_ORIGINAL_CLIP"
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        if orig_text is not None:
            _win32_set_clipboard(orig_text)
        elif orig_formats:
            _win32_restore_clipboard_formats(orig_formats)


# ---- G23-1: Explicit cross-platform PlatformNotSupportedError & non-silent hotkey degradation ----
@pytest.mark.parametrize("fake_plat,extra_env", [("darwin", {}), ("linux", {"WAYLAND_DISPLAY": "wayland-0"})])
def test_g23_non_windows_raises_platform_not_supported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_plat: str,
    extra_env: dict[str, str],
) -> None:
    assert set(PLATFORM_CAPABILITY_MATRIX) == {"win32", "darwin", "linux"}
    for k, v in extra_env.items():
        monkeypatch.setenv(k, v)

    with (
        patch("jarvis.gui_agent.env_check.sys.platform", fake_plat),
        patch("jarvis.os_control.hotkey.sys.platform", fake_plat),
    ):
        with pytest.raises(PlatformNotSupportedError):
            ensure_gui_platform_supported("open_app")

        ex = ActionExecutor(
            desktop=MagicMock(),
            sensor=MagicMock(),
            browser=MagicMock(),
            chat=MagicMock(),
            video=MagicMock(),
            files=MagicMock(),
            whitelist=AppWhitelistGuard(["微信"]),
            emergency_stop=EmergencyStopController(),
        )
        with pytest.raises(PlatformNotSupportedError):
            asyncio.run(ex.execute(GUIAction(action=ActionType.OPEN_APP, target="微信")))

        # SPEAK & ASK_USER remain usable even on non-Windows platforms
        r_speak = asyncio.run(ex.execute(GUIAction(action=ActionType.SPEAK, text="测试")))
        assert r_speak.ok

        # GUITaskManager catches PlatformNotSupportedError and returns clear message with 0 retries
        cfg = AppConfig()
        cfg.gui_agent.log_dir = str(tmp_path / "logs")
        cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
        mgr = GUITaskManager(cfg, events=EventBus(), state_machine=StateMachine())
        mgr.sensor.observe = MagicMock(return_value=None)  # type: ignore[method-assign]
        out = asyncio.run(mgr.run_goal("打开记事本"))
        assert "暂不支持桌面 GUI 动作" in out

        # Win32GlobalHotkeyThread emits explicit Chinese warning instead of failing silently
        warns: list[str] = []
        hk = Win32GlobalHotkeyThread(on_warning=warns.append)
        hk.add("Ctrl+Alt+Q", lambda: None)
        assert hk.start() == []
        assert len(warns) == 1 and "不支持 Win32 全局热键" in warns[0]
        assert hk.last_warning == warns[0]


def test_daily_browser_cold_launch_never_uses_about_blank(tmp_path: Path) -> None:
    from jarvis.gui_agent.executor import browser_adapter as ba_mod
    from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter
    from jarvis.os_control.desktop import WindowInfo

    assert not hasattr(ba_mod, "webbrowser")
    fake_edge = tmp_path / "msedge.exe"
    fake_edge.write_bytes(b"MZ" + b"\x00" * 64)

    desktop = MagicMock()
    edge_win = WindowInfo(hwnd=777, title="vivo - 哔哩哔哩", process="msedge.exe", pid=777, rect=(0, 0, 1280, 800))
    # First call: no browser running; second call after launch: Edge window appeared
    desktop.list_windows.side_effect = [[], [edge_win]]
    desktop.find_window.return_value = None
    desktop.focus_window.return_value = (True, "ok")

    adapter = BrowserAdapter(desktop, MagicMock(), MagicMock())
    target_url = "https://search.bilibili.com/all?keyword=vivo"
    with (
        patch("jarvis.gui_agent.executor.browser_adapter._find_edge_exe", return_value=str(fake_edge)),
        patch("jarvis.gui_agent.executor.browser_adapter.subprocess.Popen") as popen_mock,
    ):
        ok, msg = asyncio.run(adapter.ensure_daily_browser_focused(initial_url=target_url))

    assert ok, msg
    popen_mock.assert_called_once_with([str(fake_edge.resolve()), target_url], shell=False)
    assert adapter._last_cold_launched_url == target_url

