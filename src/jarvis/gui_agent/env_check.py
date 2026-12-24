"""Startup desktop session, OS permission, and lazy-probed perception/OCR backend self-check."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jarvis.config import AppConfig
from jarvis.gui_agent.models import PlatformNotSupportedError
from jarvis.gui_agent.overlay_coexist import format_overlay_scan_report, scan_topmost_overlays
from jarvis.os_control.hotkey import probe_hotkey_conflicts

PLATFORM_CAPABILITY_MATRIX: dict[str, dict[str, str]] = {
    "win32": {
        "perception": "uiautomation + 剪贴板 + WinRT OCR（可选 PaddleOCR）",
        "execution": "完整支持（Win32 SendInput / UIA / 剪贴板 / CDP）",
        "hotkeys": "RegisterHotKey 独立线程（默认 Ctrl+Alt+Q）",
        "degradation": "无",
    },
    "darwin": {
        "perception": "仅基础会话探测（缺少 Quartz/AXAPI 执行链路）",
        "execution": "占位实现，调用 GUI 动作抛出 PlatformNotSupportedError",
        "hotkeys": "不支持 Win32 RegisterHotKey（显式日志告警）",
        "degradation": "自动保留语音对话、记忆与联网搜索",
    },
    "linux": {
        "perception": "仅 X11/Wayland 会话探测（缺少 AT-SPI/xdotool 执行链路）",
        "execution": "占位实现，调用 GUI 动作抛出 PlatformNotSupportedError",
        "hotkeys": "不支持 Win32 RegisterHotKey（显式日志告警）",
        "degradation": "Wayland 会话额外提示切 X11；保留语音对话与联网搜索",
    },
}


def ensure_gui_platform_supported(action_name: str = "") -> None:
    """Raise PlatformNotSupportedError with clear Chinese guidance on non-Windows OSes."""
    plat = sys.platform
    if plat == "win32":
        return
    label = action_name or "gui"
    if plat == "darwin":
        raise PlatformNotSupportedError(
            f"当前平台（macOS）暂不支持桌面 GUI 动作「{label}」：缺少 Quartz/AXAPI 执行后端，已显式降级为语音对话与联网搜索。"
        )
    wayland = bool(os.environ.get("WAYLAND_DISPLAY", "").strip())
    plat_label = "Linux/Wayland" if wayland else "Linux"
    raise PlatformNotSupportedError(
        f"当前平台（{plat_label}）暂不支持桌面 GUI 动作「{label}」：缺少 X11/AT-SPI/xdotool 执行后端，已显式降级为语音对话与联网搜索。"
    )

_WINRT_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "os_control" / "_winrt_ocr.ps1"


@dataclass
class EnvCheckReport:
    platform: str
    has_gui_session: bool
    session_message: str
    platform_supported: bool
    active_ocr_backend: str
    perception_chain: list[str]
    is_admin: bool = False
    backends: dict[str, bool] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    permission_hints: list[str] = field(default_factory=list)
    detected_overlays: list[dict[str, Any]] = field(default_factory=list)
    hotkey_conflicts: list[dict[str, Any]] = field(default_factory=list)
    summary_line: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "has_gui_session": self.has_gui_session,
            "session_message": self.session_message,
            "platform_supported": self.platform_supported,
            "active_ocr_backend": self.active_ocr_backend,
            "perception_chain": list(self.perception_chain),
            "is_admin": self.is_admin,
            "backends": dict(self.backends),
            "warnings": list(self.warnings),
            "permission_hints": list(self.permission_hints),
            "detected_overlays": list(self.detected_overlays),
            "hotkey_conflicts": list(self.hotkey_conflicts),
            "summary_line": self.summary_line,
        }


def _module_available(module_name: str) -> bool:
    """Check if a package is installed WITHOUT importing heavy modules at startup."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


def has_graphical_session() -> tuple[bool, str]:
    """Return (ok, message). Rejects pure SSH / headless environments clearly."""
    plat = sys.platform
    if plat == "win32":
        try:
            # Explicit SSH session without interactive desktop check
            has_ssh = bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))
            user32 = ctypes.windll.user32
            desktop = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
            if desktop:
                user32.CloseDesktop(desktop)
                return True, "Windows 图形桌面会话已就绪"
            if has_ssh:
                return False, "当前没有桌面会话，无法执行GUI操作"
            # Fallback check: visible screen metrics exist (some sandboxed shells block OpenInputDesktop)
            w = int(user32.GetSystemMetrics(0))
            h = int(user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return True, "Windows 图形桌面会话已就绪（基础检测）"
            return False, "当前没有桌面会话，无法执行GUI操作"
        except Exception as exc:
            return False, f"当前没有桌面会话，无法执行GUI操作（{exc}）"

    if plat == "darwin":
        if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
            if not os.environ.get("DISPLAY") and not os.environ.get("TERM_PROGRAM"):
                return False, "当前没有桌面会话，无法执行GUI操作"
        return True, "macOS 桌面环境已检测到（当前平台 GUI 执行层仅占位）"

    # Linux / Unix
    display = os.environ.get("DISPLAY", "").strip()
    wayland = os.environ.get("WAYLAND_DISPLAY", "").strip()
    if not display and not wayland:
        return False, "当前没有桌面会话，无法执行GUI操作"
    if wayland and not display:
        return True, "检测到 Wayland 会话（pyautogui 基本不可用，建议切换 X11 或使用 xdotool）"
    return True, f"检测到 X11 桌面会话 (DISPLAY={display})"


def detect_perception_backends(preferred_order: list[str] | None = None) -> dict[str, Any]:
    """Probe perception/OCR tiers lazily without importing heavy optional libraries."""
    plat = sys.platform
    order = preferred_order or ["uia", "clipboard", "winrt", "paddleocr", "pytesseract"]

    uia_ok = plat == "win32" and _module_available("uiautomation")
    clipboard_ok = plat == "win32" and _module_available("win32clipboard")
    winrt_ok = plat == "win32" and _WINRT_SCRIPT_PATH.is_file()
    paddle_ok = _module_available("paddleocr")
    tesseract_ok = _module_available("pytesseract")
    mss_ok = _module_available("mss")
    pyautogui_ok = _module_available("pyautogui")
    websockets_ok = _module_available("websockets")

    availability: dict[str, bool] = {
        "uia": uia_ok,
        "clipboard": clipboard_ok,
        "winrt": winrt_ok,
        "paddleocr": paddle_ok,
        "pytesseract": tesseract_ok,
        "mss": mss_ok,
        "pyautogui": pyautogui_ok,
        "websockets": websockets_ok,
    }

    chain: list[str] = []
    for name in order:
        key = name.strip().lower()
        if availability.get(key) and key not in chain:
            chain.append(key)
    for fallback_key in ("uia", "clipboard", "winrt", "paddleocr", "pytesseract"):
        if availability.get(fallback_key) and fallback_key not in chain:
            chain.append(fallback_key)

    ocr_only = [k for k in chain if k in ("winrt", "paddleocr", "pytesseract")]
    active_ocr = ocr_only[0] if ocr_only else "none"

    label_map = {
        "uia": "uiautomation 控件树",
        "clipboard": "剪贴板复制文本",
        "winrt": "WinRT 内置 OCR",
        "paddleocr": "PaddleOCR (可选)",
        "pytesseract": "pytesseract (可选)",
    }
    chain_label = " -> ".join(label_map.get(c, c) for c in chain) if chain else "无可用感知后端"
    summary = (
        f"当前启用感知链路：{chain_label} | "
        f"实际 OCR 后端：{label_map.get(active_ocr, '不可用')} | "
        f"多屏截图(mss)：{'可用' if mss_ok else '缺失'} | "
        f"可选兜底(pyautogui)：{'已安装' if pyautogui_ok else '未安装'}"
    )
    return {
        "backends": availability,
        "chain": chain,
        "active_ocr": active_ocr,
        "summary": summary,
    }


def _is_windows_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def check_platform_permissions() -> tuple[bool, list[str], list[str]]:
    """Return (platform_supported, warnings, permission_hints)."""
    plat = sys.platform
    warnings: list[str] = []
    hints: list[str] = []

    if plat == "win32":
        if not _is_windows_admin():
            warnings.append("当前为普通用户权限：如无法切换或输入管理员权限窗口，请右键「以管理员身份运行」。")
        hints.append("Windows 开启路径：① 若杀毒/安全软件拦截键盘模拟，请放行本程序；② 若目标窗口以管理员身份运行，请右键启动脚本选择「以管理员身份运行」；③ 多屏/缩放请在 系统 -> 显示 中确认缩放比例。")
        return True, warnings, hints

    if plat == "darwin":
        warnings.append("当前平台（macOS）GUI 自动执行层为占位实现，尚未启用。")
        hints.append("macOS 开启路径：系统设置 -> 隐私与安全性 -> 「屏幕录制」与「辅助功能」，勾选终端/Python。")
        return False, warnings, hints

    warnings.append("当前平台（Linux）GUI 自动执行层为占位实现，尚未启用。")
    wayland = os.environ.get("WAYLAND_DISPLAY", "").strip()
    if wayland:
        warnings.append("检测到 Wayland 会话：pyautogui 基本不可用，请切换到 X11 会话或改用 xdotool。")
    hints.append("Linux 开启路径：登录界面齿轮图标选择「X11 / Xorg」会话，并安装 xdotool、wmctrl 与 AT-SPI 依赖。")
    return False, warnings, hints


def run_startup_self_check(config: AppConfig | None = None) -> EnvCheckReport:
    """Run startup desktop session, permission, and lazy OCR/perception self-check."""
    has_gui, session_msg = has_graphical_session()
    preferred = list(config.gui_agent.ocr_backends) if config is not None else None
    probe = detect_perception_backends(preferred_order=preferred)
    supported, warnings, hints = check_platform_permissions()
    is_admin = _is_windows_admin()

    if not has_gui:
        warnings.insert(0, session_msg)

    overlays = scan_topmost_overlays(
        config.gui_agent.known_conflict_overlays if config is not None else None
    )
    overlay_dicts = [o.to_dict() for o in overlays]
    overlay_report = format_overlay_scan_report(overlays)

    hotkey_conflicts: list[dict[str, Any]] = []
    if config is not None:
        hk_map = {
            "急停热键": config.gui_agent.emergency_stop_hotkey,
            "唤起热键": config.ui.global_hotkey,
            "开关界面热键": config.gui_agent.toggle_ui_hotkey,
        }
        hotkey_conflicts = probe_hotkey_conflicts(hk_map)
        for hc in hotkey_conflicts:
            if not hc.get("available") and hc.get("message"):
                warnings.append(str(hc["message"]))

    summary_parts = [f"[环境自检] {session_msg}", probe["summary"], overlay_report]
    if warnings:
        summary_parts.extend(f"[提示] {w}" for w in warnings)

    return EnvCheckReport(
        platform=sys.platform,
        has_gui_session=has_gui,
        session_message=session_msg,
        platform_supported=supported,
        active_ocr_backend=probe["active_ocr"],
        perception_chain=probe["chain"],
        is_admin=is_admin,
        backends=probe["backends"],
        warnings=warnings,
        permission_hints=hints,
        detected_overlays=overlay_dicts,
        hotkey_conflicts=hotkey_conflicts,
        summary_line="\n".join(summary_parts),
    )
