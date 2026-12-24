"""Screen vision capture and Win32 foreground active window awareness."""

from __future__ import annotations

import base64
import ctypes
import datetime
import io
import sys
from dataclasses import dataclass
from pathlib import Path

import psutil

from jarvis.config import PROJECT_ROOT


@dataclass(frozen=True)
class WindowContext:
    title: str = ""
    process_name: str = ""
    pid: int = 0
    rect: tuple[int, int, int, int] | None = None

    def to_summary(self) -> str:
        if not self.title and not self.process_name:
            return "未知前台窗口"
        parts = [p for p in (self.process_name, self.title) if p]
        return " — ".join(parts)

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "process_name": self.process_name,
            "pid": self.pid,
            "rect": list(self.rect) if self.rect else None,
        }


@dataclass(frozen=True)
class ScreenCapture:
    path: str
    width: int
    height: int
    b64_png: str
    window: WindowContext

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "width": self.width,
            "height": self.height,
            "window": self.window.to_dict(),
        }


def get_active_window_context() -> WindowContext:
    """Read active foreground window title, process name, PID, and bounds on Windows."""
    if sys.platform != "win32":
        return WindowContext()
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return WindowContext()
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            try:
                proc_name = psutil.Process(pid.value).name()
            except Exception:
                proc_name = ""

        rect_obj = (ctypes.c_long * 4)()
        rect = None
        if user32.GetWindowRect(hwnd, rect_obj):
            left, top, right, bottom = int(rect_obj[0]), int(rect_obj[1]), int(rect_obj[2]), int(rect_obj[3])
            if right > left and bottom > top:
                rect = (left, top, right, bottom)
        return WindowContext(title=title, process_name=proc_name, pid=int(pid.value), rect=rect)
    except Exception:
        return WindowContext()


def capture_screen(
    mode: str = "fullscreen",
    *,
    max_dim: int = 1280,
    save_dir: Path | None = None,
) -> ScreenCapture:
    """Capture fullscreen or active window via Pillow ImageGrab and encode base64 PNG."""
    from PIL import ImageGrab

    win = get_active_window_context()
    # Hard sensitive-window gate: NEVER screenshot password/payment/banking pages via /vision either!
    try:
        import ctypes as _ctypes
        from jarvis.gui_agent.safety import is_forbidden_sensitive_window
        from jarvis.gui_agent.sensing.screen_sensor import (
            check_focused_is_password,
            enable_dpi_awareness,
            inspect_window_sensitive_hints,
        )

        enable_dpi_awareness()
        fg_hwnd = int(_ctypes.windll.user32.GetForegroundWindow()) if sys.platform == "win32" else 0
        focused_pw = check_focused_is_password()
        child_pw, url_hint = inspect_window_sensitive_hints(fg_hwnd) if (fg_hwnd and not focused_pw) else (False, "")
        blocked, reason = is_forbidden_sensitive_window(
            win.title,
            win.process_name,
            focused_is_password=(focused_pw or child_pw),
            url=url_hint,
        )
        if blocked:
            raise PermissionError(f"这个页面我不碰（{reason}）")
    except PermissionError:
        raise
    except Exception:
        pass

    bbox = win.rect if (mode == "active_window" and win.rect) else None
    img = ImageGrab.grab(bbox=bbox, all_screens=False)

    w, h = img.size
    if max(w, h) > max_dim:
        scale = max_dim / float(max(w, h))
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
        w, h = img.size

    target_dir = save_dir or (PROJECT_ROOT / "data" / "captures")
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = target_dir / f"vision_{ts}.png"
    img.save(path, format="PNG")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return ScreenCapture(path=str(path), width=w, height=h, b64_png=b64, window=win)
