"""Sky-class desktop context awareness using zero-bloat Windows 11 built-in WinRT OCR (zh-Hans-CN)."""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageGrab, ImageOps

_OCR_SCRIPT_PATH = Path(__file__).resolve().parent / "_winrt_ocr.ps1"
_CJK_SPACE_RE = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
_CJK_PUNCT_SPACE_RE = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[，。！？：；（）、（）])|(?<=[，。！？：；（）、（）])\s+(?=[\u4e00-\u9fff])")
_SEND_BTN_RE = re.compile(r"发送(?:\s*\(\s*S\s*\))?|Send", re.IGNORECASE)
_CHROME_NOISE_RE = re.compile(
    r"^(qq|微信|wechat|weixin|搜索|消息|联系人|动态|频道|发现|设置|最小化|最大化|关闭|[\d:\-\/\.\s]+)$",
    re.IGNORECASE,
)
_OWN_WINDOW_TAGS = ("j.a.r.v.i.s.", "mark xcix", "糖果 (candy)")


@dataclass(frozen=True)
class OCRLine:
    text: str
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class ChatWindowContext:
    app: str
    hwnd: int
    rect: tuple[int, int, int, int]
    chat_partner: str = ""
    has_open_chat: bool = False
    send_button_xy: tuple[int, int] | None = None
    input_box_xy: tuple[int, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "hwnd": self.hwnd,
            "rect": list(self.rect),
            "chat_partner": self.chat_partner,
            "has_open_chat": self.has_open_chat,
            "send_button_xy": list(self.send_button_xy) if self.send_button_xy else None,
            "input_box_xy": list(self.input_box_xy) if self.input_box_xy else None,
        }


def _clean_ocr_text(text: str) -> str:
    s = (text or "").strip()
    s = _CJK_SPACE_RE.sub("", s)
    s = _CJK_PUNCT_SPACE_RE.sub("", s)
    return s.strip()


def _get_dpi_scale() -> tuple[float, float]:
    """Compute live DPI scale without stale pre-awareness caching."""
    if sys.platform != "win32":
        return 1.0, 1.0
    try:
        from jarvis.gui_agent.sensing.screen_sensor import enable_dpi_awareness

        enable_dpi_awareness()
    except Exception:
        pass
    try:
        user32 = ctypes.windll.user32
        log_w = max(1, int(user32.GetSystemMetrics(0)))
        log_h = max(1, int(user32.GetSystemMetrics(1)))
        full = ImageGrab.grab()
        phys_w, phys_h = full.size
        sx = phys_w / log_w if phys_w > 0 else 1.0
        sy = phys_h / log_h if phys_h > 0 else 1.0
        if 0.5 <= sx <= 4.0 and 0.5 <= sy <= 4.0:
            return sx, sy
    except Exception:
        pass
    return 1.0, 1.0


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if sys.platform != "win32" or not hwnd:
        return None
    rect = wintypes.RECT()
    if not ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
        return None
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return None
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def ocr_pil_image(
    img: Image.Image,
    *,
    upscale: float | None = None,
    timeout: float = 12.0,
    token: Any = None,
) -> list[OCRLine]:
    """Run Windows 11 built-in WinRT Chinese OCR with cancellable Popen polling."""
    if sys.platform != "win32" or not _OCR_SCRIPT_PATH.is_file():
        return []
    work = img.convert("RGB")
    factor = upscale if upscale is not None else (1.8 if work.height < 120 else 1.0)
    if factor > 1.01:
        work = work.resize((max(1, int(work.width * factor)), max(1, int(work.height * factor))), Image.Resampling.LANCZOS)

    fd, tmp_name = tempfile.mkstemp(prefix="jarvis_ocr_", suffix=".png")
    tmp_path = Path(tmp_name)
    proc: subprocess.Popen[str] | None = None
    try:
        import os

        os.close(fd)
        work.save(tmp_path, format="PNG")
        proc = subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(_OCR_SCRIPT_PATH),
                "-ImgPath",
                str(tmp_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        deadline = time.monotonic() + max(0.5, float(timeout))
        while proc.poll() is None:
            if (token is not None and getattr(token, "is_cancelled", False)) or time.monotonic() >= deadline:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
                return []
            time.sleep(0.08)
        stdout_txt, _ = proc.communicate(timeout=1.0)
        raw = (stdout_txt or "").strip()
        if proc.returncode != 0 or not raw:
            return []
        # Pick the last JSON line in case PowerShell prints a warning banner
        json_line = ""
        for line in reversed(raw.splitlines()):
            s = line.strip()
            if s.startswith("[") or s.startswith("{"):
                json_line = s
                break
        if not json_line:
            return []
        data = json.loads(json_line)
        items = data if isinstance(data, list) else [data]
        results: list[OCRLine] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            txt = _clean_ocr_text(str(it.get("text") or ""))
            if not txt:
                continue
            results.append(
                OCRLine(
                    text=txt,
                    x=int(round(float(it.get("x", 0)) / factor)),
                    y=int(round(float(it.get("y", 0)) / factor)),
                    w=int(round(float(it.get("w", 0)) / factor)),
                    h=int(round(float(it.get("h", 0)) / factor)),
                )
            )
        return results
    except Exception:
        return []
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _parse_chat_context_from_ocr(
    app_label: str,
    hwnd: int,
    rect: tuple[int, int, int, int],
    bottom_lines: list[OCRLine],
    bottom_origin: tuple[int, int],
    header_lines: list[OCRLine],
    scale: tuple[float, float] = (1.0, 1.0),
) -> ChatWindowContext:
    """Pure coordinate/partner parser separated for fast unit testing."""
    left, top, right, bottom = rect
    w = max(1, right - left)
    sx, sy = scale
    bx0, by0 = bottom_origin

    send_xy: tuple[int, int] | None = None
    input_xy: tuple[int, int] | None = None
    has_open_chat = False

    # Prefer the lowest/rightmost "发送" / "发送(S)" button
    send_candidates = [ln for ln in bottom_lines if _SEND_BTN_RE.search(ln.text)]
    if send_candidates:
        send_candidates.sort(key=lambda ln: (ln.y, ln.x), reverse=True)
        btn = send_candidates[0]
        btn_cx = bx0 + int(round((btn.x + btn.w / 2.0) / sx))
        btn_cy = by0 + int(round((btn.y + btn.h / 2.0) / sy))
        send_xy = (btn_cx, btn_cy)
        h = max(1, bottom - top)
        offset_x = max(80, int(w * 0.18))
        offset_y = max(36, int(h * 0.068))
        ix = int(max(left + w * 0.40, btn_cx - offset_x))
        iy = int(max(top + 120, btn_cy - offset_y))
        input_xy = (min(right - 30, ix), min(bottom - 35, iy))
        has_open_chat = True

    partner = ""
    if header_lines:
        # Pick the top-most meaningful non-chrome header text
        sorted_hdr = sorted(header_lines, key=lambda ln: (ln.y, ln.x))
        for ln in sorted_hdr:
            cleaned = ln.text.strip(" ·|—_-()（）")
            if len(cleaned) < 1 or _CHROME_NOISE_RE.match(cleaned):
                continue
            partner = cleaned[:30]
            break

    return ChatWindowContext(
        app=app_label,
        hwnd=hwnd,
        rect=rect,
        chat_partner=partner,
        has_open_chat=has_open_chat,
        send_button_xy=send_xy,
        input_box_xy=input_xy,
    )


def capture_window_image(hwnd: int) -> tuple[Image.Image | None, tuple[int, int, int, int], tuple[float, float]]:
    """Capture a window's real pixels using PrintWindow(PW_RENDERFULLCONTENT=2), falling back to ImageGrab."""
    rect = _get_window_rect(hwnd)
    if rect is None:
        return None, (0, 0, 0, 0), (1.0, 1.0)
    left, top, right, bottom = rect
    lw, lh = right - left, bottom - top
    sx, sy = _get_dpi_scale()
    pw, ph = max(1, int(round(lw * sx))), max(1, int(round(lh * sy)))

    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hwnd_dc = 0
        mfc_dc = 0
        bmp = 0
        old = 0
        try:
            hwnd_dc = user32.GetWindowDC(int(hwnd))
            if hwnd_dc:
                mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
                bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, pw, ph)
                if mfc_dc and bmp:
                    old = gdi32.SelectObject(mfc_dc, bmp)
                    ok_pw = user32.PrintWindow(int(hwnd), mfc_dc, 2)  # PW_RENDERFULLCONTENT = 2
                    if ok_pw:
                        class _BITMAPINFOHEADER(ctypes.Structure):
                            _fields_ = [
                                ("biSize", wintypes.DWORD),
                                ("biWidth", wintypes.LONG),
                                ("biHeight", wintypes.LONG),
                                ("biPlanes", wintypes.WORD),
                                ("biBitCount", wintypes.WORD),
                                ("biCompression", wintypes.DWORD),
                                ("biSizeImage", wintypes.DWORD),
                                ("biXPelsPerMeter", wintypes.LONG),
                                ("biYPelsPerMeter", wintypes.LONG),
                                ("biClrUsed", wintypes.DWORD),
                                ("biClrImportant", wintypes.DWORD),
                            ]

                        bmi = _BITMAPINFOHEADER()
                        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
                        bmi.biWidth = pw
                        bmi.biHeight = -ph  # top-down DIB
                        bmi.biPlanes = 1
                        bmi.biBitCount = 32
                        buf = ctypes.create_string_buffer(pw * ph * 4)
                        rows = gdi32.GetDIBits(mfc_dc, bmp, 0, ph, buf, ctypes.byref(bmi), 0)
                        if rows == ph:
                            img = Image.frombuffer("RGB", (pw, ph), buf, "raw", "BGRX", 0, 1).copy()
                            # Reject completely blank/black buffers
                            sample = img.resize((32, 32)).convert("L")
                            px = list(sample.getdata())
                            if px and (sum(px) / len(px)) > 2.0:
                                return img, rect, (sx, sy)
        except Exception:
            pass
        finally:
            try:
                if old and mfc_dc:
                    gdi32.SelectObject(mfc_dc, old)
                if bmp:
                    gdi32.DeleteObject(bmp)
                if mfc_dc:
                    gdi32.DeleteDC(mfc_dc)
                if hwnd_dc:
                    user32.ReleaseDC(int(hwnd), hwnd_dc)
            except Exception:
                pass

    try:
        box = (int(left * sx), int(top * sy), int(right * sx), int(bottom * sy))
        if box[2] > box[0] + 20 and box[3] > box[1] + 20:
            return ImageGrab.grab(bbox=box, all_screens=True), rect, (sx, sy)
    except Exception:
        pass
    return None, rect, (sx, sy)


def inspect_chat_window(hwnd: int, app_label: str = "QQ") -> ChatWindowContext:
    """Capture bottom & header crops of a QQ/WeChat window and locate the real chat input box."""
    win_img, rect, (sx, sy) = capture_window_image(hwnd)
    if win_img is None or rect == (0, 0, 0, 0):
        return ChatWindowContext(app=app_label, hwnd=hwnd, rect=rect)

    left, top, right, bottom = rect
    w = max(1, right - left)
    pw, ph = win_img.size

    # Bottom crop (Send button area: 28%..100% width, bottom 200 logical px)
    bx0_log = left + int(w * 0.28)
    by0_log = max(top, bottom - 200)
    bx0_px = max(0, int(round((bx0_log - left) * sx)))
    by0_px = max(0, int(round((by0_log - top) * sy)))
    bottom_lines: list[OCRLine] = []
    if pw - bx0_px > 20 and ph - by0_px > 20:
        b_img = win_img.crop((bx0_px, by0_px, pw, ph))
        bottom_lines = ocr_pil_image(b_img, upscale=2.0)
        if not any(_SEND_BTN_RE.search(ln.text) for ln in bottom_lines):
            # Retry inverted for white-on-blue QQNT "发送" button or dark theme
            inv_lines = ocr_pil_image(ImageOps.invert(b_img.convert("RGB")), upscale=2.0)
            if any(_SEND_BTN_RE.search(ln.text) for ln in inv_lines):
                bottom_lines = inv_lines

    # Header crop (Active chat partner name)
    hx0_px = max(0, int(round(pw * 0.28)))
    hx1_px = max(hx0_px + 40, int(round(pw * 0.88)))
    hy1_px = min(ph, max(24, int(round(85 * sy))))
    header_lines: list[OCRLine] = []
    if hx1_px - hx0_px > 20 and hy1_px > 16:
        h_img = win_img.crop((hx0_px, 0, hx1_px, hy1_px))
        header_lines = ocr_pil_image(h_img, upscale=1.8)

    return _parse_chat_context_from_ocr(
        app_label,
        hwnd,
        rect,
        bottom_lines,
        (bx0_log, by0_log),
        header_lines,
        scale=(sx, sy),
    )


def text_matches_expected(observed: str, expected: str) -> bool:
    """Fuzzy anchor check tolerant to minor OCR noise on Chinese/English text."""
    obs = re.sub(r"\s+", "", (observed or "").lower())
    exp = re.sub(r"\s+", "", (expected or "").lower())
    if not obs or not exp:
        return False
    if exp in obs or obs in exp:
        return True
    # Check any 2-char sliding window (or 1-char for single-char messages)
    if len(exp) == 1:
        return exp in obs
    hits = sum(1 for i in range(len(exp) - 1) if exp[i : i + 2] in obs)
    needed = 1 if len(exp) <= 4 else max(2, (len(exp) - 1) // 3)
    return hits >= needed


def verify_input_box_contains(
    hwnd: int,
    input_xy: tuple[int, int],
    expected_text: str,
) -> tuple[bool, str]:
    """Re-capture the input box band via PrintWindow/ImageGrab and OCR-verify expected_text landed."""
    win_img, rect, (sx, sy) = capture_window_image(hwnd)
    if win_img is None or rect == (0, 0, 0, 0):
        return False, ""
    left, top, right, bottom = rect
    w = max(1, right - left)
    pw, ph = win_img.size
    _ix, iy = input_xy
    x0_px = max(0, int(round(pw * 0.28)))
    x1_px = max(x0_px + 40, pw - int(round(16 * sx)))
    y0_px = max(0, int(round((max(top, iy - 55) - top) * sy)))
    y1_px = min(ph, int(round((min(bottom, iy + 65) - top) * sy)))
    if x1_px <= x0_px + 20 or y1_px <= y0_px + 16:
        return False, ""
    try:
        crop = win_img.crop((x0_px, y0_px, x1_px, y1_px))
        lines = ocr_pil_image(crop, upscale=2.0)
        if not lines:
            lines = ocr_pil_image(ImageOps.invert(crop.convert("RGB")), upscale=2.0)
        observed = " ".join(ln.text for ln in lines).strip()
        if not text_matches_expected(observed, expected_text):
            inv_lines = ocr_pil_image(ImageOps.invert(crop.convert("RGB")), upscale=2.0)
            obs_inv = " ".join(ln.text for ln in inv_lines).strip()
            if text_matches_expected(obs_inv, expected_text):
                return True, obs_inv
        return text_matches_expected(observed, expected_text), observed
    except Exception:
        return False, ""


class LastExternalWindowTracker:
    """Tracks the most recently active non-Jarvis desktop window (Sky-style context memory)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: dict[str, Any] | None = None

    def record(self, title: str, process: str, hwnd: int = 0) -> None:
        t = (title or "").strip()
        p = (process or "").strip()
        if not t and not p:
            return
        low = t.lower()
        if any(tag in low for tag in _OWN_WINDOW_TAGS):
            return
        with self._lock:
            self._last = {"title": t, "process": p, "hwnd": int(hwnd)}

    def latest(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._last) if self._last is not None else None
