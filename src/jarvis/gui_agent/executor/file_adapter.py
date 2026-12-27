"""Desktop, app, folder, file, clipboard, and screenshot adapter with strict safety blocks."""

from __future__ import annotations

import datetime
import re
from pathlib import Path

from jarvis.config import PROJECT_ROOT
from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.executor._wait import capture_timeout_screenshot, wait_for_condition
from jarvis.gui_agent.models import StepExecutionResult
from jarvis.gui_agent.sensing.screen_sensor import ScreenSensor
from jarvis.os_control.desktop import (
    ADMIN_ELEVATION_ERROR,
    DesktopController,
    QQ_TRAY_HIDDEN_ERROR,
    WindowInfo,
    _win32_get_clipboard,
    _win32_set_clipboard,
    is_window_elevated_above_current,
)
from jarvis.os_control.windows import AppLauncher

_SYSTEM_PROTECTED_RE = re.compile(r"(c:\\windows|c:\\program files|system32|syswow64)", re.IGNORECASE)
_TRAY_WAKE_APPS = frozenset({"微信", "wechat", "weixin", "qq", "钉钉", "dingtalk", "飞书", "feishu", "企业微信", "wxwork"})
_APP_FIND_ALIASES: dict[str, tuple[str, ...]] = {
    "抖音": ("抖音", "douyin"),
    "douyin": ("抖音", "douyin"),
    "快手": ("快手", "kuaishou"),
    "kuaishou": ("快手", "kuaishou"),
    "微信": ("微信", "wechat", "weixin"),
    "qq": ("qq",),
    "钉钉": ("钉钉", "dingtalk"),
    "飞书": ("飞书", "feishu", "lark"),
    "企业微信": ("企业微信", "wxwork"),
    "记事本": ("记事本", "notepad"),
    "计算器": ("计算器", "calc", "calculator"),
    "画图": ("画图", "mspaint", "paint"),
    "任务管理器": ("任务管理器", "taskmgr"),
}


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

    def _find_window_by_aliases(self, name: str):
        candidates = _APP_FIND_ALIASES.get(name.strip().lower(), (name,))
        for alias in candidates:
            win = self.desktop.find_window(alias)
            if win is not None:
                return win, alias
        return None, name

    async def open_app_async(
        self,
        target: str,
        *,
        token: CancellationToken | None = None,
        timeout_s: float = 10.0,
    ) -> StepExecutionResult:
        """Launch an app strictly by resolved exe path and wait until its window actually appears."""
        name = (target or "").strip()
        if not name:
            return StepExecutionResult(ok=False, action="open_app", error="未指定应用名")
        existing, matched = self._find_window_by_aliases(name)
        if existing is not None:
            ok_f, msg_f = self.desktop.focus_window(matched)
            if ok_f:
                return StepExecutionResult(ok=True, action="open_app", method_used="focus_existing", summary=f"{name}已打开")
            if ADMIN_ELEVATION_ERROR in msg_f or is_window_elevated_above_current(getattr(existing, "hwnd", 0)):
                return StepExecutionResult(ok=False, action="open_app", method_used="uipi_guard", error=ADMIN_ELEVATION_ERROR)
            if name.lower() not in _TRAY_WAKE_APPS:
                return StepExecutionResult(
                    ok=False,
                    action="open_app",
                    method_used="focus_existing",
                    error=f"{name}已在运行但无法置顶（可能以管理员权限运行）：{msg_f}",
                )

        if existing is None and name.lower() in ("qq", "qqnt", "腾讯qq") and hasattr(self.desktop, "find_hidden_qq_main_window"):
            hidden_qq = self.desktop.find_hidden_qq_main_window()
            if isinstance(hidden_qq, WindowInfo) or (isinstance(getattr(hidden_qq, "hwnd", None), int) and hidden_qq.hwnd > 0):
                return StepExecutionResult(
                    ok=False,
                    action="open_app",
                    method_used="tray_guard",
                    error=QQ_TRAY_HIDDEN_ERROR,
                    data={"tray_hidden": True, "no_retry": True},
                )

        ok, msg = self.launcher.launch(name)
        if not ok:
            return StepExecutionResult(ok=False, action="open_app", method_used="system_launcher", error=msg)

        # Wait for the real app window to appear (Electron/desktop apps like Douyin need 1-6s!)
        found_alias = [name]

        def _window_ready() -> bool:
            w, a = self._find_window_by_aliases(name)
            if w is not None:
                found_alias[0] = a
                return True
            return False

        ready = await wait_for_condition(
            _window_ready,
            timeout_s=max(1.0, float(timeout_s)),
            interval_s=0.35,
            token=token,
        )
        if not ready:
            if token is not None and token.is_cancelled:
                return StepExecutionResult(ok=False, action="open_app", paused=True, error="已暂停")
            shot = capture_timeout_screenshot(self.sensor, label=f"open_app_{name}")
            return StepExecutionResult(
                ok=False,
                action="open_app",
                method_used="system_launcher",
                error=f"启动{name}后等待超时，未检测到窗口",
                data={"detail": msg, "screenshot_path": shot},
            )
        try:
            self.desktop.focus_window(found_alias[0])
        except Exception:
            pass
        return StepExecutionResult(
            ok=True,
            action="open_app",
            method_used="system_launcher",
            summary=f"{name}已打开",
            data={"detail": msg},
        )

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
        if existing is None and name.lower() in ("qq", "qqnt", "腾讯qq") and hasattr(self.desktop, "find_hidden_qq_main_window"):
            hidden_qq = self.desktop.find_hidden_qq_main_window()
            if isinstance(hidden_qq, WindowInfo) or (isinstance(getattr(hidden_qq, "hwnd", None), int) and hidden_qq.hwnd > 0):
                return StepExecutionResult(
                    ok=False,
                    action="open_app",
                    method_used="tray_guard",
                    error=QQ_TRAY_HIDDEN_ERROR,
                    data={"tray_hidden": True, "no_retry": True},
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
