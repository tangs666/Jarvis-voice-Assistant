"""Multi-monitor DPI-aware ScreenSensor with 4-tier lazy perception and hard sensitive-window gate."""

from __future__ import annotations

import ctypes
import datetime
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from jarvis.config import PROJECT_ROOT
from jarvis.gui_agent.env_check import detect_perception_backends
from jarvis.gui_agent.models import (
    MonitorInfo,
    PlatformNotSupportedError,
    ScreenObservation,
    UIElementInfo,
    WindowMeta,
)
from jarvis.gui_agent.safety import (
    is_chat_app_window,
    is_forbidden_sensitive_window,
    match_sensitive_input_keyword,
)
from jarvis.os_control.desktop import DesktopController, _win32_get_clipboard
from jarvis.os_control.sky_context import ocr_pil_image
from jarvis.vision.screen import get_active_window_context

_dpi_awareness_done = False
_dpi_awareness_lock = threading.Lock()


def enable_dpi_awareness() -> bool:
    """Enable Per-Monitor V2 DPI awareness on Windows so coordinates match across 125%/150% displays."""
    global _dpi_awareness_done
    if sys.platform != "win32":
        return False
    with _dpi_awareness_lock:
        if _dpi_awareness_done:
            return True
        try:
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            _dpi_awareness_done = True
            return True
        except Exception:
            pass
        try:
            # PROCESS_PER_MONITOR_DPI_AWARE = 2
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            _dpi_awareness_done = True
            return True
        except Exception:
            pass
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _dpi_awareness_done = True
            return True
        except Exception:
            return False


def get_monitors() -> list[MonitorInfo]:
    """Enumerate all connected monitors with geometry and per-monitor DPI scale."""
    if sys.platform != "win32":
        raise PlatformNotSupportedError("当前平台暂不支持多屏 DPI 枚举。")
    enable_dpi_awareness()
    monitors: list[MonitorInfo] = []
    try:
        user32 = ctypes.windll.user32
        shcore = ctypes.windll.shcore

        class _MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32),
            ]

        enum_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def _cb(hmon: int, _hdc: int, _lprect: Any, _data: int) -> bool:
            info = _MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            user32.GetMonitorInfoW(hmon, ctypes.byref(info))
            r = info.rcMonitor
            dx, dy = ctypes.c_uint(96), ctypes.c_uint(96)
            try:
                # MDT_EFFECTIVE_DPI = 0
                shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy))
            except Exception:
                pass
            monitors.append(
                MonitorInfo(
                    index=len(monitors),
                    left=int(r.left),
                    top=int(r.top),
                    width=max(1, int(r.right - r.left)),
                    height=max(1, int(r.bottom - r.top)),
                    dpi_x=int(dx.value or 96),
                    dpi_y=int(dy.value or 96),
                    scale_x=round(float(dx.value or 96) / 96.0, 3),
                    scale_y=round(float(dy.value or 96) / 96.0, 3),
                    is_primary=bool(info.dwFlags & 1),
                )
            )
            return True

        user32.EnumDisplayMonitors(None, None, enum_t(_cb), 0)
    except Exception:
        pass

    if not monitors:
        try:
            import mss

            with mss.mss() as sct:
                for idx, mon in enumerate(sct.monitors[1:]):
                    monitors.append(
                        MonitorInfo(
                            index=idx,
                            left=int(mon["left"]),
                            top=int(mon["top"]),
                            width=max(1, int(mon["width"])),
                            height=max(1, int(mon["height"])),
                            is_primary=(idx == 0),
                        )
                    )
        except Exception:
            pass
    return monitors


def _monitor_for_point(x: int, y: int, monitors: list[MonitorInfo]) -> MonitorInfo | None:
    for m in monitors:
        if m.left <= x < m.left + m.width and m.top <= y < m.top + m.height:
            return m
    for m in monitors:
        if m.is_primary:
            return m
    return monitors[0] if monitors else None


def logical_to_physical(x: float, y: float, monitors: list[MonitorInfo] | None = None) -> tuple[int, int]:
    """Convert logical screen coords to physical pixel coords.

    When `monitors` is None and the process is already Per-Monitor V2 DPI-aware on Windows,
    GetWindowRect/UIA/mss/SetCursorPos all share physical coordinates (1:1), so avoid double-scaling.
    """
    if monitors is None and sys.platform == "win32" and _dpi_awareness_done:
        return int(round(x)), int(round(y))
    mons = monitors if monitors is not None else (get_monitors() if sys.platform == "win32" else [])
    mon = _monitor_for_point(int(round(x)), int(round(y)), mons)
    if mon is None:
        return int(round(x)), int(round(y))
    px = mon.left + (x - mon.left) * mon.scale_x
    py = mon.top + (y - mon.top) * mon.scale_y
    return int(round(px)), int(round(py))


def physical_to_logical(x: float, y: float, monitors: list[MonitorInfo] | None = None) -> tuple[int, int]:
    """Convert physical pixel coords back to logical desktop coords."""
    if monitors is None and sys.platform == "win32" and _dpi_awareness_done:
        return int(round(x)), int(round(y))
    mons = monitors if monitors is not None else (get_monitors() if sys.platform == "win32" else [])
    mon = _monitor_for_point(int(round(x)), int(round(y)), mons)
    if mon is None:
        return int(round(x)), int(round(y))
    lx = mon.left + (x - mon.left) / max(0.5, mon.scale_x)
    ly = mon.top + (y - mon.top) / max(0.5, mon.scale_y)
    return int(round(lx)), int(round(ly))


def inspect_window_sensitive_hints(hwnd: int) -> tuple[bool, str]:
    """Scan a real Win32 window's UIA tree for any password control or browser address-bar URL."""
    if sys.platform != "win32" or not hwnd:
        return False, ""
    try:
        if not ctypes.windll.user32.IsWindow(int(hwnd)):
            return False, ""
        import uiautomation as auto

        root = auto.ControlFromHandle(int(hwnd))
        if root is None:
            return False, ""
        has_pw = False
        url_val = ""
        stack: list[tuple[Any, int]] = [(root, 0)]
        visited = 0
        while stack and visited < 35:
            ctrl, depth = stack.pop(0)
            visited += 1
            try:
                if bool(getattr(ctrl, "IsPassword", False)):
                    return True, url_val
                ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
                if not url_val and ctype == "EditControl":
                    name = str(getattr(ctrl, "Name", "") or "").lower()
                    aid = str(getattr(ctrl, "AutomationId", "") or "").lower()
                    if any(k in name or k in aid for k in ("address", "地址栏", "搜索或输入网址", "url")):
                        try:
                            vp = ctrl.GetValuePattern()
                            if vp is not None and vp.Value:
                                url_val = str(vp.Value)[:300]
                        except Exception:
                            pass
                if depth < 4:
                    for child in ctrl.GetChildren()[:16]:
                        stack.append((child, depth + 1))
            except Exception:
                continue
        return has_pw, url_val
    except Exception:
        return False, ""


def check_focused_is_password() -> bool:
    """Inspect Windows UIA focused element to detect password fields WITHOUT taking any screenshot."""
    if sys.platform != "win32":
        return False
    try:
        import uiautomation as auto

        ctrl = auto.GetFocusedControl()
        if ctrl is None:
            return False
        if bool(getattr(ctrl, "IsPassword", False)):
            return True
        name = str(getattr(ctrl, "Name", "") or "").lower()
        aid = str(getattr(ctrl, "AutomationId", "") or "").lower()
        if any(k in name or k in aid for k in ("password", "passwd", "密码")):
            return True
    except Exception:
        pass
    return False


def read_browser_address_url(hwnd: int) -> str:
    """Best-effort UIA read of the browser address bar URL (returns '' on non-real hwnd)."""
    if sys.platform != "win32" or not hwnd:
        return ""
    try:
        if not ctypes.windll.user32.IsWindow(int(hwnd)):
            return ""
    except Exception:
        return ""
    _, url_val = inspect_window_sensitive_hints(hwnd)
    return (url_val or "").strip()


def is_viewport_non_blank(img: Image.Image) -> tuple[bool, float]:
    """Detect whether a captured browser viewport has rendered real visual content (not blank white/black)."""
    if img is None:
        return False, 0.0
    w, h = img.size
    if w < 16 or h < 16:
        return False, 0.0
    # DPI-safe interior body crop: excludes browser tab/address bar, top-center dynamic island, and taskbar
    left_crop = int(w * 0.08) if w > 320 else 0
    right_crop = int(w * 0.92) if w > 320 else w
    if h > 240:
        top_crop = min(h - 20, max(140, int(h * 0.22)))
        bottom_crop = max(top_crop + 16, int(h * 0.90))
    else:
        top_crop, bottom_crop = 0, h
    body = img.crop((left_crop, top_crop, right_crop, bottom_crop)).convert("RGB").resize((160, 90))
    arr = np.asarray(body, dtype=np.float32)
    std = float(np.std(arr))
    med = np.median(arr, axis=(0, 1))
    non_bg_ratio = float(np.mean(np.max(np.abs(arr - med), axis=-1) > 18.0))
    return bool(std >= 12.0 or non_bg_ratio >= 0.06), round(non_bg_ratio, 4)


def compute_region_pixel_diff(
    img_a: Image.Image | None,
    img_b: Image.Image | None,
    region: tuple[int, int, int, int] | None = None,
) -> float:
    """Compute normalized mean absolute difference [0.0, 1.0] between two images (for video swipe check)."""
    if img_a is None or img_b is None:
        return 0.0
    a = img_a.crop(region) if region else img_a
    b = img_b.crop(region) if region else img_b
    # Downsample for fast, noise-tolerant diff computation
    size = (160, 90)
    arr_a = np.asarray(a.convert("RGB").resize(size), dtype=np.float32)
    arr_b = np.asarray(b.convert("RGB").resize(size), dtype=np.float32)
    if arr_a.shape != arr_b.shape or arr_a.size == 0:
        return 0.0
    return float(np.mean(np.abs(arr_a - arr_b)) / 255.0)


def _lazy_paddle_ocr(img: Image.Image) -> list[dict[str, Any]]:
    """Tier-4 optional PaddleOCR backend (lazy-imported ONLY when called and installed)."""
    try:
        from paddleocr import PaddleOCR  # type: ignore[import-not-found]
    except ImportError:
        return []
    try:
        engine = PaddleOCR(use_angle_cls=False, lang="ch", show_log=False)
        res = engine.ocr(np.asarray(img.convert("RGB")), cls=False)
        lines: list[dict[str, Any]] = []
        for page in res or []:
            for entry in page or []:
                if len(entry) >= 2 and isinstance(entry[1], (list, tuple)):
                    box, (txt, _score) = entry[0], entry[1]
                    xs = [p[0] for p in box]
                    ys = [p[1] for p in box]
                    lines.append(
                        {
                            "text": str(txt),
                            "x": int(min(xs)),
                            "y": int(min(ys)),
                            "w": int(max(xs) - min(xs)),
                            "h": int(max(ys) - min(ys)),
                        }
                    )
        return lines
    except Exception:
        return []


def _lazy_pytesseract_ocr(img: Image.Image) -> list[dict[str, Any]]:
    """Tier-4 optional pytesseract backend (lazy-imported ONLY when called)."""
    try:
        import pytesseract  # type: ignore[import-not-found]
    except ImportError:
        return []
    try:
        text = str(pytesseract.image_to_string(img.convert("RGB"), lang="chi_sim+eng") or "")
        return [{"text": ln.strip(), "x": 0, "y": 0, "w": 0, "h": 0} for ln in text.splitlines() if ln.strip()]
    except Exception:
        return []


class ScreenSensor:
    """Perception layer coordinating sensitive-window gating, DPI monitors, UIA tree, clipboard, and OCR."""

    def __init__(
        self,
        *,
        desktop: DesktopController | None = None,
        screenshot_dir: Path | None = None,
        preferred_backends: list[str] | None = None,
    ) -> None:
        self.desktop = desktop or DesktopController()
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else (PROJECT_ROOT / "data" / "gui_screenshots")
        self.preferred_backends = preferred_backends or ["uia", "clipboard", "winrt", "paddleocr"]

    def get_active_window_meta(self) -> WindowMeta:
        if sys.platform != "win32":
            raise PlatformNotSupportedError("当前平台暂不支持前台窗口感知。")
        ctx = get_active_window_context()
        hwnd = 0
        try:
            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        except Exception:
            hwnd = 0
        return WindowMeta(
            hwnd=hwnd,
            title=ctx.title,
            process=ctx.process_name,
            pid=ctx.pid,
            rect=ctx.rect,
            is_foreground=True,
        )

    def check_sensitive_block(self, active: WindowMeta | None = None) -> tuple[bool, str]:
        """Hard pre-capture gate: checks focused password, any child password control, and browser URL."""
        if sys.platform != "win32":
            return False, ""
        win = active or self.get_active_window_meta()
        is_pw = check_focused_is_password()
        child_pw = False
        extracted_url = ""
        if not is_pw and win.hwnd:
            child_pw, extracted_url = inspect_window_sensitive_hints(win.hwnd)
        return is_forbidden_sensitive_window(
            win.title,
            win.process,
            focused_is_password=(is_pw or child_pw),
            url=extracted_url,
        )

    def check_sensitive_input_context(
        self,
        *,
        active: WindowMeta | None = None,
        target_hint: str = "",
    ) -> tuple[bool, str]:
        """Default-deny pre-input guard: inspects target, title, URL, focused control, sibling labels, and custom UI OCR."""
        win = active or self.get_active_window_meta()
        blocked, reason = self.check_sensitive_block(win)
        if blocked:
            return True, reason

        for raw_txt in (target_hint, win.title, win.process):
            kw = match_sensitive_input_keyword(raw_txt or "")
            if kw:
                return True, f"检测到敏感输入区域（{kw}），请手动输入，程序不碰"

        if sys.platform != "win32" or not win.hwnd:
            return False, ""
        try:
            is_real = bool(ctypes.windll.user32.IsWindow(int(win.hwnd)))
        except Exception:
            is_real = False
        if not is_real:
            return False, ""

        addr_url = read_browser_address_url(int(win.hwnd))
        if addr_url:
            kw_url = match_sensitive_input_keyword(addr_url)
            if kw_url:
                return True, f"检测到敏感输入页面（{kw_url}），请手动输入，程序不碰"

        # Inspect focused UIA control, parent, and up to 12 sibling labels (周边文案)
        foc_name = ""
        named_ctrl_count = 0
        try:
            import uiautomation as auto

            ctrl = auto.GetFocusedControl()
            if ctrl is not None:
                if bool(getattr(ctrl, "IsPassword", False)):
                    return True, "检测到密码输入框，请手动输入，程序不碰"
                foc_name = str(getattr(ctrl, "Name", "") or "")
                candidates_txt = [
                    foc_name,
                    str(getattr(ctrl, "AutomationId", "") or ""),
                    str(getattr(ctrl, "HelpText", "") or ""),
                ]
                parent = None
                try:
                    parent = ctrl.GetParentControl()
                except Exception:
                    parent = None
                if parent is not None:
                    candidates_txt.append(str(getattr(parent, "Name", "") or ""))
                    try:
                        for sib in (parent.GetChildren() or [])[:12]:
                            sn = str(getattr(sib, "Name", "") or "").strip()
                            if sn:
                                named_ctrl_count += 1
                                candidates_txt.append(sn)
                            if bool(getattr(sib, "IsPassword", False)):
                                return True, "检测到周边密码输入框，请手动输入，程序不碰"
                    except Exception:
                        pass
                for txt in candidates_txt:
                    kw_c = match_sensitive_input_keyword(txt)
                    if kw_c:
                        return True, f"检测到敏感输入区域（{kw_c}），请手动输入，程序不碰"
        except Exception:
            pass

        # Self-drawn UI fallback (e.g. Tkinter / WPF / Canvas login dialogs) when UIA only exposes generic wrappers / OS chrome
        generic_uia_names = {
            "",
            "pane",
            "custom",
            "tkchild",
            "tk",
            "client",
            "window",
            "root",
            "desktop",
            "系统",
            "system",
            "最小化",
            "minimize",
            "最大化",
            "maximize",
            "还原",
            "restore",
            "关闭",
            "close",
        }
        if not foc_name.strip() and not is_chat_app_window(win.title, win.process):
            win_area = 0
            if win.rect:
                win_area = max(0, win.rect[2] - win.rect[0]) * max(0, win.rect[3] - win.rect[1])
            if named_ctrl_count < 3 and (win_area == 0 or win_area <= 900_000):
                try:
                    ctrls = self.read_uia_controls(hwnd=int(win.hwnd), max_controls=20, max_depth=3)
                    meaningful_labels = 0
                    win_title_norm = (win.title or "").strip().lower()
                    for c in ctrls:
                        if c.is_password:
                            return True, "检测到密码输入框，请手动输入，程序不碰"
                        cname = (c.name or "").strip()
                        cname_low = cname.lower()
                        if cname_low not in generic_uia_names and cname_low != win_title_norm:
                            meaningful_labels += 1
                        kw_u = match_sensitive_input_keyword(cname)
                        if kw_u:
                            return True, f"检测到敏感输入区域（{kw_u}），请手动输入，程序不碰"
                    if meaningful_labels == 0 and win.rect:
                        img = self.capture_screen_pil(region=win.rect)
                        if img is not None:
                            for ln in ocr_pil_image(img, upscale=1.8, timeout=4.0):
                                kw_o = match_sensitive_input_keyword(ln.text)
                                if kw_o:
                                    return True, f"检测到敏感输入区域（{kw_o}），请手动输入，程序不碰"
                except Exception:
                    pass
        return False, ""

    def capture_screen_pil(self, region: tuple[int, int, int, int] | None = None) -> Image.Image:
        """Capture full virtual screen or (left, top, right, bottom) box via mss."""
        if sys.platform != "win32":
            raise PlatformNotSupportedError("当前平台暂不支持屏幕截图。")
        enable_dpi_awareness()
        import mss

        with mss.mss() as sct:
            if region is not None:
                left, top, right, bottom = region
                mon = {
                    "left": int(left),
                    "top": int(top),
                    "width": max(1, int(right - left)),
                    "height": max(1, int(bottom - top)),
                }
            else:
                mon = sct.monitors[0]  # Virtual screen across all monitors
            raw = sct.grab(mon)
            return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    def read_uia_controls(self, hwnd: int = 0, *, max_controls: int = 45, max_depth: int = 4) -> list[UIElementInfo]:
        """Tier-1 perception: read accessible UIAutomation control tree (bounded for speed)."""
        if sys.platform != "win32":
            raise PlatformNotSupportedError("当前平台暂不支持 UIAutomation 控件树读取。")
        results: list[UIElementInfo] = []
        try:
            import uiautomation as auto

            root = auto.ControlFromHandle(int(hwnd)) if hwnd else auto.GetForegroundControl()
            if root is None:
                return []

            stack: list[tuple[Any, int]] = [(root, 0)]
            while stack and len(results) < max_controls:
                ctrl, depth = stack.pop(0)
                try:
                    is_pw = bool(getattr(ctrl, "IsPassword", False))
                    if is_pw:
                        results.append(
                            UIElementInfo(
                                name="[PASSWORD_MASKED]",
                                control_type=str(getattr(ctrl, "ControlTypeName", "") or ""),
                                is_password=True,
                            )
                        )
                        continue
                    rect_obj = getattr(ctrl, "BoundingRectangle", None)
                    rect = None
                    if rect_obj is not None and rect_obj.right > rect_obj.left and rect_obj.bottom > rect_obj.top:
                        rect = (int(rect_obj.left), int(rect_obj.top), int(rect_obj.right), int(rect_obj.bottom))
                    name = str(getattr(ctrl, "Name", "") or "").strip()
                    ctype = str(getattr(ctrl, "ControlTypeName", "") or "").strip()
                    aid = str(getattr(ctrl, "AutomationId", "") or "").strip()
                    cls_name = str(getattr(ctrl, "ClassName", "") or "").strip()
                    if name or ctype in ("EditControl", "DocumentControl", "ButtonControl"):
                        val = ""
                        if ctype in ("EditControl", "DocumentControl"):
                            try:
                                vp = ctrl.GetValuePattern()
                                if vp is not None:
                                    val = str(vp.Value or "")[:120]
                            except Exception:
                                pass
                        results.append(
                            UIElementInfo(
                                name=name[:80],
                                control_type=ctype,
                                automation_id=aid[:60],
                                class_name=cls_name[:60],
                                rect=rect,
                                is_password=False,
                                is_enabled=bool(getattr(ctrl, "IsEnabled", True)),
                                value=val,
                            )
                        )
                    if depth < max_depth:
                        for child in ctrl.GetChildren()[:24]:
                            stack.append((child, depth + 1))
                except Exception:
                    continue
        except Exception:
            return []
        return results

    def find_uia_element(self, query: str, *, hwnd: int = 0, control_types: tuple[str, ...] = ()) -> UIElementInfo | None:
        """Find best matching UIAutomation element by name/automation_id substring."""
        q = (query or "").strip().lower()
        if not q:
            return None
        controls = self.read_uia_controls(hwnd=hwnd, max_controls=80, max_depth=5)
        for c in controls:
            if c.is_password or not c.rect:
                continue
            if control_types and c.control_type not in control_types:
                continue
            if q == c.name.lower() or q == c.automation_id.lower():
                return c
        for c in controls:
            if c.is_password or not c.rect:
                continue
            if control_types and c.control_type not in control_types:
                continue
            if q in c.name.lower() or q in c.automation_id.lower():
                return c
        return None

    def run_ocr_cascade(self, img: Image.Image) -> tuple[str, list[dict[str, Any]]]:
        """Run OCR fallback cascade: WinRT -> PaddleOCR (lazy) -> pytesseract (lazy)."""
        probe = detect_perception_backends(self.preferred_backends)
        for backend in probe["chain"]:
            if backend == "winrt":
                lines = ocr_pil_image(img)
                if lines:
                    return "winrt", [
                        {"text": ln.text, "x": ln.x, "y": ln.y, "w": ln.w, "h": ln.h} for ln in lines
                    ]
            elif backend == "paddleocr":
                lines_p = _lazy_paddle_ocr(img)
                if lines_p:
                    return "paddleocr", lines_p
            elif backend == "pytesseract":
                lines_t = _lazy_pytesseract_ocr(img)
                if lines_t:
                    return "pytesseract", lines_t
        return "none", []

    def observe(
        self,
        *,
        capture_screenshot: bool = True,
        save_screenshot: bool = False,
        save_path: Path | None = None,
        include_controls: bool = True,
        include_ocr: bool = False,
        include_clipboard: bool = False,
    ) -> ScreenObservation:
        """Observe current desktop state; HARD-BLOCKS before any capture if window is sensitive."""
        if sys.platform != "win32":
            raise PlatformNotSupportedError("当前平台暂不支持屏幕感知（仅支持 Windows）。")

        enable_dpi_awareness()
        active = self.get_active_window_meta()

        # HARD GATE: never screenshot, never read controls/OCR/clipboard on password/payment/banking windows!
        blocked, reason = self.check_sensitive_block(active)
        if blocked:
            return ScreenObservation(
                timestamp=time.time(),
                backend_used="blocked",
                active_window=active,
                sensitive_blocked=True,
                block_reason=reason or "这个页面我不碰",
                screenshot_path=None,
                controls=[],
                ocr_lines=[],
                clipboard_text="",
            )

        windows = [
            WindowMeta(
                hwnd=w.hwnd,
                title=w.title,
                process=w.process,
                pid=w.pid,
                minimized=w.minimized,
                maximized=w.maximized,
                is_foreground=(w.hwnd == active.hwnd),
            )
            for w in self.desktop.list_windows(limit=30)
        ]
        monitors = get_monitors()

        controls: list[UIElementInfo] = []
        used_backends: list[str] = []
        if include_controls:
            controls = self.read_uia_controls(hwnd=active.hwnd)
            if controls:
                used_backends.append("uia")

        clip_txt = ""
        if include_clipboard:
            clip_txt = _win32_get_clipboard() or ""
            if clip_txt:
                used_backends.append("clipboard")

        shot_path: str | None = None
        ocr_lines: list[dict[str, Any]] = []
        if capture_screenshot or include_ocr or save_screenshot:
            region = active.rect if (active.rect and active.rect[2] > active.rect[0] + 40) else None
            img = self.capture_screen_pil(region=region)
            if save_screenshot or save_path is not None:
                if save_path is not None:
                    dest = Path(save_path)
                else:
                    self.screenshot_dir.mkdir(parents=True, exist_ok=True)
                    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                    dest = self.screenshot_dir / f"obs_{ts}.png"
                dest.parent.mkdir(parents=True, exist_ok=True)
                img.save(dest, format="PNG")
                shot_path = str(dest)
            if include_ocr:
                ocr_backend, ocr_lines = self.run_ocr_cascade(img)
                if ocr_backend != "none":
                    used_backends.append(ocr_backend)

        return ScreenObservation(
            timestamp=time.time(),
            backend_used="+".join(used_backends) if used_backends else "window_only",
            active_window=active,
            windows=windows,
            monitors=monitors,
            controls=controls,
            ocr_lines=ocr_lines,
            clipboard_text=clip_txt,
            screenshot_path=shot_path,
            sensitive_blocked=False,
        )
