"""Windows hardware/media control, NVIDIA GPU telemetry, processes, clipboard, and fuzzy app launcher."""

from __future__ import annotations

import ctypes
import difflib
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

_VK_MAP = {
    "volume_mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next": 0xB0,
    "media_prev": 0xB1,
    "media_play_pause": 0xB3,
}

_BUILTIN_APPS: dict[str, str] = {
    "计算器": "calc.exe",
    "calculator": "calc.exe",
    "记事本": "notepad.exe",
    "notepad": "notepad.exe",
    "资源管理器": "explorer.exe",
    "文件管理器": "explorer.exe",
    "explorer": "explorer.exe",
    "终端": "wt.exe",
    "terminal": "wt.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "画图": "mspaint.exe",
    "任务管理器": "taskmgr.exe",
    "设置": "ms-settings:",
    "settings": "ms-settings:",
    "edge": "msedge.exe",
    "浏览器": "msedge.exe",
    "chrome": "chrome.exe",
    "vscode": "code",
    "vs code": "code",
    "代码编辑器": "code",
}


@dataclass(frozen=True)
class GPUStats:
    name: str
    utilization_percent: float
    memory_used_mb: float
    memory_total_mb: float
    temperature_c: float

    @property
    def memory_percent(self) -> float:
        return (self.memory_used_mb / self.memory_total_mb * 100.0) if self.memory_total_mb > 0 else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "utilization_percent": self.utilization_percent,
            "memory_used_mb": self.memory_used_mb,
            "memory_total_mb": self.memory_total_mb,
            "memory_percent": round(self.memory_percent, 1),
            "temperature_c": self.temperature_c,
        }


def control_media_or_volume(action: str, *, steps: int = 3) -> tuple[bool, str]:
    """Send Windows media/volume virtual keys."""
    key = action.strip().lower()
    vk = _VK_MAP.get(key)
    if vk is None:
        return False, f"不支持的控制动作: {action}（支持 {', '.join(_VK_MAP)}）"
    if sys.platform != "win32":
        return False, "仅在 Windows 系统上支持硬件按键控制。"
    count = max(1, min(steps, 15)) if key in ("volume_up", "volume_down") else 1
    user32 = ctypes.windll.user32
    for _ in range(count):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
    return True, f"已执行硬件控制：{key}" + (f" ×{count}" if count > 1 else "")


def lock_workstation() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "仅在 Windows 系统上支持锁屏。"
    ctypes.windll.user32.LockWorkStation()
    return True, "已锁定工作站屏幕。"


def get_gpu_stats() -> GPUStats | None:
    """Query NVIDIA GPU telemetry via nvidia-smi without blocking."""
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            return None
        return GPUStats(
            name=parts[0],
            utilization_percent=float(parts[1]),
            memory_used_mb=float(parts[2]),
            memory_total_mb=float(parts[3]),
            temperature_c=float(parts[4]),
        )
    except Exception:
        return None


def get_top_processes(limit: int = 8) -> list[dict[str, Any]]:
    procs: list[dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = p.info
            procs.append(
                {
                    "pid": int(info.get("pid") or 0),
                    "name": str(info.get("name") or ""),
                    "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                    "memory_percent": round(float(info.get("memory_percent") or 0.0), 1),
                }
            )
        except Exception:
            continue
    procs.sort(key=lambda x: (x["memory_percent"], x["cpu_percent"]), reverse=True)
    return procs[:limit]


def terminate_process(pid: int) -> tuple[bool, str]:
    try:
        proc = psutil.Process(int(pid))
        name = proc.name()
        proc.terminate()
        return True, f"已向进程 {name} (PID {pid}) 发送终止信号。"
    except Exception as exc:
        return False, f"终止进程 {pid} 失败: {exc}"


def get_clipboard_text() -> str:
    try:
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None and app.clipboard() is not None:
            return str(app.clipboard().text() or "")
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


def set_clipboard_text(text: str) -> bool:
    try:
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None and app.clipboard() is not None:
            app.clipboard().setText(text)
            return True
    except Exception:
        pass
    return False


class AppLauncher:
    """Indexes Windows Start Menu shortcuts and built-in aliases for fuzzy voice launching."""

    def __init__(self) -> None:
        self._index: dict[str, str] = dict(_BUILTIN_APPS)
        self._indexed = False

    def refresh_index(self) -> int:
        self._index = dict(_BUILTIN_APPS)
        if sys.platform == "win32":
            roots = [
                Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
                Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
            ]
            for root in roots:
                try:
                    if not root.is_dir():
                        continue
                    for lnk in root.rglob("*.lnk"):
                        name = lnk.stem.strip().lower()
                        if name and name not in self._index:
                            self._index[name] = str(lnk)
                except Exception:
                    continue
        self._indexed = True
        return len(self._index)

    def find(self, query: str) -> tuple[str, str] | None:
        if not self._indexed:
            self.refresh_index()
        q = query.strip().lower()
        if not q:
            return None
        if q in self._index:
            return q, self._index[q]
        for k, v in self._index.items():
            if q in k:
                return k, v
        matches = difflib.get_close_matches(q, list(self._index.keys()), n=1, cutoff=0.5)
        if matches:
            return matches[0], self._index[matches[0]]
        return None

    def launch(self, query: str) -> tuple[bool, str]:
        hit = self.find(query)
        if hit is None:
            return False, f"未在开始菜单或内置索引中找到应用「{query}」。"
        name, target = hit
        try:
            if sys.platform == "win32" and (target.endswith(".lnk") or target.startswith("ms-")):
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(target, shell=False)
            return True, f"已启动应用：{name}"
        except Exception as exc:
            return False, f"启动「{name}」失败: {exc}"
