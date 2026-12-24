"""Desktop, app, folder, file, clipboard, and screenshot adapter with strict safety blocks."""

from __future__ import annotations

import datetime
import re
from pathlib import Path

from jarvis.config import PROJECT_ROOT
from jarvis.gui_agent.models import StepExecutionResult
from jarvis.gui_agent.sensing.screen_sensor import ScreenSensor
from jarvis.os_control.desktop import (
    ADMIN_ELEVATION_ERROR,
    DesktopController,
    _win32_get_clipboard,
    _win32_set_clipboard,
    is_window_elevated_above_current,
)
from jarvis.os_control.windows import AppLauncher

_SYSTEM_PROTECTED_RE = re.compile(r"(c:\\windows|c:\\program files|system32|syswow64)", re.IGNORECASE)
_TRAY_WAKE_APPS = frozenset({"微信", "wechat", "weixin", "qq", "钉钉", "dingtalk", "飞书", "feishu", "企业微信", "wxwork"})


class FileDesktopAdapter:
    """Safe app launcher, file/folder opener, window manager, clipboard, and screenshot utilities."""

    def __init__(
        self,
        desktop: DesktopController,
        launcher: AppLauncher,
        sensor: ScreenSensor,
        *,
        screenshot_dir: Path | None = None,
    ) -> None:
        self.desktop = desktop
        self.launcher = launcher
        self.sensor = sensor
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else (PROJECT_ROOT / "data" / "gui_screenshots")

    def open_app(self, target: str) -> StepExecutionResult:
        name = (target or "").strip()
        if not name:
            return StepExecutionResult(ok=False, action="open_app", error="未指定应用名")
        existing = self.desktop.find_window(name)
        if existing is not None:
            ok_f, msg_f = self.desktop.focus_window(name)
            if ok_f:
                return StepExecutionResult(ok=True, action="open_app", method_used="focus_existing", summary=f"{name}已打开")
            if ADMIN_ELEVATION_ERROR in msg_f or is_window_elevated_above_current(getattr(existing, "hwnd", 0)):
                return StepExecutionResult(
                    ok=False,
                    action="open_app",
                    method_used="uipi_guard",
                    error=ADMIN_ELEVATION_ERROR,
                )
            if name.lower() not in _TRAY_WAKE_APPS:
                return StepExecutionResult(
                    ok=False,
                    action="open_app",
                    method_used="focus_existing",
                    error=f"{name}已在运行但无法置顶（可能以管理员权限运行）：{msg_f}",
                )
        ok, msg = self.launcher.launch(name)
        if ok:
            return StepExecutionResult(ok=True, action="open_app", method_used="system_launcher", summary=f"已启动{name}", data={"detail": msg})
        return StepExecutionResult(ok=False, action="open_app", method_used="system_launcher", error=msg)

    def open_folder(self, path_or_alias: str) -> StepExecutionResult:
        raw = (path_or_alias or "").strip()
        if not raw:
            return StepExecutionResult(ok=False, action="open_folder", error="未指定文件夹路径")
        ok, msg = self.desktop.open_folder(raw)
        return StepExecutionResult(
            ok=ok,
            action="open_folder",
            method_used="explorer_exe",
            summary=msg if ok else "",
            error="" if ok else msg,
        )

    def open_file(self, path: str) -> StepExecutionResult:
        raw = (path or "").strip()
        if not raw:
            return StepExecutionResult(ok=False, action="open_file", error="未指定文件路径")
        if _SYSTEM_PROTECTED_RE.search(raw):
            return StepExecutionResult(ok=False, action="open_file", error="安全拦截：不允许直接改动或操作受保护的系统目录文件")
        ok, msg = self.desktop.open_file(raw)
        return StepExecutionResult(
            ok=ok,
            action="open_file",
            method_used="subprocess_exe",
            summary=msg if ok else "",
            error="" if ok else msg,
        )

    def clipboard_op(self, op: str, text: str = "") -> StepExecutionResult:
        operation = (op or "get").strip().lower()
        if operation == "copy":
            ok, msg = self.desktop.send_hotkey("ctrl+c")
            return StepExecutionResult(ok=ok, action="clipboard", method_used="hotkey_copy", summary="已复制选中内容" if ok else "", error="" if ok else msg)
        if operation == "set":
            ok = _win32_set_clipboard(text)
            return StepExecutionResult(ok=ok, action="clipboard", method_used="win32_clipboard", summary="已写入剪贴板" if ok else "", error="" if ok else "写入剪贴板失败")
        val = _win32_get_clipboard() or ""
        return StepExecutionResult(ok=True, action="clipboard", method_used="win32_clipboard", summary=val[:80], data={"text": val})

    def take_screenshot(self, save_path: str = "") -> StepExecutionResult:
        blocked, reason = self.sensor.check_sensitive_block()
        if blocked:
            return StepExecutionResult(ok=False, action="screenshot", sensitive_blocked=True, error=reason or "这个页面我不碰")
        if save_path:
            dest = Path(save_path)
        else:
            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            dest = self.screenshot_dir / f"shot_{ts}.png"
        try:
            img = self.sensor.capture_screen_pil(region=None)
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, format="PNG")
            return StepExecutionResult(
                ok=True,
                action="screenshot",
                method_used="mss",
                summary=f"截图已保存：{dest.name}",
                data={"path": str(dest), "size": list(img.size)},
            )
        except Exception as exc:
            return StepExecutionResult(ok=False, action="screenshot", method_used="mss", error=f"截图失败：{exc}")
