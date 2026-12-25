"""Coexistence helpers for third-party topmost floating tools (e.g. fly-island.exe).

Strict rules:
- NEVER kill, close, or uninstall third-party overlay tools.
- Only temporarily hide an occluding overlay after explicit user approval, and always restore it.
- Default Orb docking avoids top-center / notch areas and yields z-order to avoid always-on-top flicker.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_KNOWN_CONFLICT_OVERLAYS: tuple[str, ...] = (
    "fly-island.exe",
    "focusd-island.exe",
    "AntigravityAura.exe",
    "NVIDIA Overlay.exe",
)

_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_HWND_TOP = 0
_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SW_HIDE = 0
_SW_SHOWNOACTIVATE = 4
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True)
class OverlayWindowInfo:
    hwnd: int
    process: str
    title: str
    rect: tuple[int, int, int, int]
    is_topmost: bool
    is_known_conflict: bool
    occupies_top_edge: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnd": self.hwnd,
            "process": self.process,
            "title": self.title,
            "rect": list(self.rect),
            "is_topmost": self.is_topmost,
            "is_known_conflict": self.is_known_conflict,
            "occupies_top_edge": self.occupies_top_edge,
        }


def _resolve_process_basename(pid: int) -> str:
    if pid <= 0:
        return ""
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        handle = None
        try:
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if handle:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return Path(buf.value).name
        except Exception:
            pass
        finally:
            if handle:
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
    try:
        import psutil

        return Path(psutil.Process(int(pid)).name()).name
    except Exception:
        return ""


def get_window_process_name(hwnd: int) -> str:
    """Return the executable basename owning `hwnd` (best-effort)."""
    if sys.platform != "win32" or not hwnd:
        return ""
    try:
        pid = wintypes.DWORD(0)
        ctypes.windll.user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        return _resolve_process_basename(int(pid.value))
    except Exception:
        return ""


def scan_topmost_overlays(
    known_conflicts: list[str] | tuple[str, ...] | None = None,
    *,
    ignore_pids: set[int] | None = None,
) -> list[OverlayWindowInfo]:
    """Enumerate visible topmost / known-conflict overlay windows on Windows (read-only)."""
    if sys.platform != "win32":
        return []
    known_set = {p.strip().lower() for p in (known_conflicts or DEFAULT_KNOWN_CONFLICT_OVERLAYS) if p.strip()}
    skip_pids = {os.getpid()}
    if ignore_pids:
        skip_pids.update(int(p) for p in ignore_pids)

    user32 = ctypes.windll.user32
    found: list[OverlayWindowInfo] = []
    seen_hwnds: set[int] = set()

    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            h = int(hwnd)
            if not h or h in seen_hwnds:
                return True
            if not user32.IsWindowVisible(h) or user32.IsIconic(h):
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(h, ctypes.byref(rect)):
                return True
            w = int(rect.right - rect.left)
            ht = int(rect.bottom - rect.top)
            if w < 20 or ht < 16:
                return True

            ex_style = int(user32.GetWindowLongW(h, _GWL_EXSTYLE))
            is_topmost = bool(ex_style & _WS_EX_TOPMOST)

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            pid_val = int(pid.value)
            if pid_val in skip_pids:
                return True

            proc_name = _resolve_process_basename(pid_val)
            is_known = proc_name.lower() in known_set if proc_name else False
            if not is_topmost and not is_known:
                return True

            length = int(user32.GetWindowTextLengthW(h))
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(h, buf, length + 1)
                title = buf.value.strip()

            top = int(rect.top)
            bottom = int(rect.bottom)
            occupies_top = top <= 80 and bottom <= 520
            seen_hwnds.add(h)
            found.append(
                OverlayWindowInfo(
                    hwnd=h,
                    process=proc_name or f"pid:{pid_val}",
                    title=title,
                    rect=(int(rect.left), top, int(rect.right), bottom),
                    is_topmost=is_topmost,
                    is_known_conflict=is_known,
                    occupies_top_edge=occupies_top,
                )
            )
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(enum_proc_t(_cb), 0)
    except Exception:
        return found

    found.sort(key=lambda o: (0 if o.is_known_conflict else 1, 0 if o.occupies_top_edge else 1, o.process.lower()))
    return found


def format_overlay_scan_report(overlays: list[OverlayWindowInfo]) -> str:
    """Format a concise Chinese startup report of detected floating/topmost tools."""
    if not overlays:
        return "[悬浮窗检测] 未发现正在运行的置顶悬浮工具。"
    lines = [f"[悬浮窗检测] 发现 {len(overlays)} 个置顶/已知悬浮窗（仅检测避让，绝不关闭或卸载）："]
    for o in overlays:
        tag = " [已知冲突浮窗]" if o.is_known_conflict else ""
        top_tag = " [顶部区域]" if o.occupies_top_edge else ""
        title_s = o.title or "(无标题)"
        lines.append(f"  - {o.process} | {title_s} | rect={o.rect}{tag}{top_tag}")
    return "\n".join(lines)


def _extract_rect(item: OverlayWindowInfo | tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if isinstance(item, OverlayWindowInfo):
        return item.rect
    return (int(item[0]), int(item[1]), int(item[2]), int(item[3]))


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int], pad: int = 0) -> bool:
    return not (
        a[2] <= b[0] - pad
        or a[0] >= b[2] + pad
        or a[3] <= b[1] - pad
        or a[1] >= b[3] + pad
    )


def compute_safe_dock_position(
    screen_rect: tuple[int, int, int, int],
    orb_size: tuple[int, int],
    overlays: list[OverlayWindowInfo] | list[tuple[int, int, int, int]] | tuple[Any, ...] = (),
    *,
    saved_pos: tuple[int, int] | None = None,
    coexist_mode: bool = True,
    margin: int = 16,
) -> tuple[int, int, str]:
    """Compute a safe dock position for the Orb avoiding top-center and any occupied overlays.

    Priority (never top-center / notch):
    right_middle -> bottom_right -> left_middle -> bottom_left -> top_right -> top_left.
    """
    sl, st, sr, sb = (int(v) for v in screen_rect)
    screen_area = max(1, (sr - sl) * (sb - st))
    ow, oh = max(1, int(orb_size[0])), max(1, int(orb_size[1]))
    # Ignore full-screen transparent overlay layers (>= 85% screen area) so they don't block all corners
    occ_rects: list[tuple[int, int, int, int]] = []
    for o in overlays:
        r = _extract_rect(o)
        r_area = max(0, r[2] - r[0]) * max(0, r[3] - r[1])
        if r_area >= screen_area * 0.85:
            continue
        occ_rects.append(r)
    pad = 12 if coexist_mode else 0

    def _is_clear(x: int, y: int) -> bool:
        box = (x, y, x + ow, y + oh)
        return not any(_rects_overlap(box, r, pad=pad) for r in occ_rects)

    if saved_pos is not None:
        sx, sy = int(saved_pos[0]), int(saved_pos[1])
        if sl <= sx and sy >= st and sx + ow <= sr and sy + oh <= sb and _is_clear(sx, sy):
            return (sx, sy, "saved")

    mid_y = st + max(margin, (sb - st - oh) // 2)
    taskbar_pad = 48
    candidates: list[tuple[str, int, int]] = [
        ("right_middle", sr - ow - margin, mid_y),
        ("bottom_right", sr - ow - margin, max(st + margin, sb - oh - margin - taskbar_pad)),
        ("left_middle", sl + margin, mid_y),
        ("bottom_left", sl + margin, max(st + margin, sb - oh - margin - taskbar_pad)),
        ("top_right", sr - ow - margin, st + margin),
        ("top_left", sl + margin, st + margin),
    ]

    for label, cx, cy in candidates:
        cx_clamped = max(sl, min(cx, sr - ow))
        cy_clamped = max(st, min(cy, sb - oh))
        if _is_clear(cx_clamped, cy_clamped):
            return (cx_clamped, cy_clamped, label)

    # Ultimate fallback: bottom-right corner
    return (max(sl, sr - ow - margin), max(st, sb - oh - margin - taskbar_pad), "bottom_right")


def apply_non_competing_zorder(
    hwnd: int,
    *,
    conflict_hwnds: list[int] | None = None,
    coexist_mode: bool = True,
) -> bool:
    """Keep our floating window below known conflict overlays so always-on-top windows never flicker."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        h = int(hwnd)
        if not user32.IsWindow(h):
            return False

        # Tool-window style prevents cluttering taskbar / Alt-Tab
        ex_style = int(user32.GetWindowLongW(h, _GWL_EXSTYLE))
        if not (ex_style & _WS_EX_TOOLWINDOW):
            user32.SetWindowLongW(h, _GWL_EXSTYLE, ex_style | _WS_EX_TOOLWINDOW)

        flags = _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED
        if coexist_mode:
            valid_conflicts = []
            for ch in (conflict_hwnds or []):
                ci = int(ch)
                if ci and ci != h and user32.IsWindow(ci):
                    c_ex = int(user32.GetWindowLongW(ci, _GWL_EXSTYLE))
                    if c_ex & _WS_EX_TOPMOST:
                        valid_conflicts.append(ci)
            if valid_conflicts:
                # Place directly below the lowest topmost conflict overlay (stays ABOVE normal apps, BELOW fly-island!)
                insert_after = valid_conflicts[-1]
                return bool(user32.SetWindowPos(h, insert_after, 0, 0, 0, 0, flags))
            # No topmost conflict HWND -> stay topmost without stealing focus
            return bool(user32.SetWindowPos(h, _HWND_TOPMOST, 0, 0, 0, 0, flags))
        return bool(user32.SetWindowPos(h, _HWND_TOPMOST, 0, 0, 0, 0, flags))
    except Exception:
        return False


class OverlayTempHideGuard:
    """Temporarily hides user-approved third-party overlays and GUARANTEES restoration."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hidden: list[tuple[int, str]] = []

    @property
    def hidden_count(self) -> int:
        with self._lock:
            return len(self._hidden)

    def hide_overlay(self, hwnd: int, process_name: str) -> bool:
        """Hide `hwnd` via SW_HIDE ONLY after explicit user consent. Records it for auto-restore."""
        h = int(hwnd or 0)
        if not h:
            return False
        if sys.platform == "win32":
            try:
                user32 = ctypes.windll.user32
                if not user32.IsWindow(h):
                    return False
                user32.ShowWindow(h, _SW_HIDE)
            except Exception:
                return False
        with self._lock:
            if not any(existing_h == h for existing_h, _ in self._hidden):
                self._hidden.append((h, str(process_name or "")))
        return True

    def restore_all(self) -> list[str]:
        """Restore every hidden overlay via SW_SHOWNOACTIVATE in reverse order."""
        with self._lock:
            items = list(reversed(self._hidden))
            self._hidden.clear()
        restored: list[str] = []
        for h, proc in items:
            if sys.platform == "win32":
                try:
                    user32 = ctypes.windll.user32
                    if user32.IsWindow(h):
                        user32.ShowWindow(h, _SW_SHOWNOACTIVATE)
                except Exception:
                    continue
            restored.append(proc or f"hwnd={h}")
        return restored
