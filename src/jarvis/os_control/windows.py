"""Windows hardware/media control, NVIDIA GPU telemetry, processes, clipboard, and fuzzy app launcher."""

from __future__ import annotations

import ctypes
import difflib
import os
import re
import shutil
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

# Only real Windows PATH executables or URI schemes belong here.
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
}

_APP_SEARCH_ALIASES: dict[str, tuple[str, ...]] = {
    "微信": ("微信", "weixin", "wechat"),
    "wechat": ("微信", "weixin", "wechat"),
    "weixin": ("微信", "weixin", "wechat"),
    "qq": ("qq",),
    "酷狗": ("酷狗音乐", "kugou"),
    "酷狗音乐": ("酷狗音乐", "kugou"),
    "kugou": ("酷狗音乐", "kugou"),
    "网易云": ("网易云音乐", "cloudmusic"),
    "网易云音乐": ("网易云音乐", "cloudmusic"),
    "波点": ("波点音乐",),
    "波点音乐": ("波点音乐",),
    "抖音": ("抖音", "douyin"),
    "douyin": ("抖音", "douyin"),
    "学习通": ("学习通",),
    "chrome": ("google chrome", "chrome"),
    "谷歌浏览器": ("google chrome", "chrome"),
    "edge": ("microsoft edge", "edge", "msedge"),
    "浏览器": ("microsoft edge", "edge", "msedge"),
    "vscode": ("visual studio code", "code"),
    "vs code": ("visual studio code", "code"),
    "代码编辑器": ("visual studio code", "code"),
    "word": ("word",),
    "excel": ("excel",),
    "ppt": ("powerpoint", "ppt"),
    "powerpoint": ("powerpoint", "ppt"),
    "wps": ("wps",),
    "剪映": ("剪映", "jianyingpro"),
    "uu加速器": ("uu加速器",),
    "uu": ("uu加速器",),
    "vlc": ("vlc",),
}

_COMMON_EXE_CANDIDATES: dict[str, list[str]] = {
    "microsoft edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "微信": [
        r"C:\Program Files\Tencent\Weixin\Weixin.exe",
        r"C:\Program Files\Tencent\WeChat\WeChat.exe",
        r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
        r"D:\Tencent\WeChat\WeChat.exe",
        r"D:\WeChat\WeChat.exe",
    ],
    "qq": [
        r"D:\qq\QQ.exe",
        r"D:\qq\Bin\QQ.exe",
        r"C:\Program Files\Tencent\QQNT\QQ.exe",
        r"C:\Program Files (x86)\Tencent\QQ\Bin\QQ.exe",
    ],
    "酷狗音乐": [
        r"D:\KuGou\KGMusic\KuGou.exe",
        r"C:\Program Files (x86)\KuGou\KGMusic\KuGou.exe",
    ],
    "vlc": [
        r"D:\VLC\vlc.exe",
        r"C:\Program Files\VideoLAN\VLC\vlc.exe",
    ],
}

_FOLDER_PREFIX_STRIP_RE = re.compile(r"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?(?:打开|进入|浏览|查看)\s*(?:一下)?\s*")
_FOLDER_SUFFIX_STRIP_RE = re.compile(r"(?:这个|那个)?(?:文件夹|目录)?[吧啊呀哦呢。！!？?\s]*$")
_APP_FILLER_RE = re.compile(r"^(?:帮我|请|给我)?(?:打开|启动)\s*(?:一下)?\s*(?:桌面上的)?|(?:\s*(?:软件|应用|客户端|程序|吧|啊|呀|。|！|!)+)$")
_SCOPE_PREFIX_RE = re.compile(r"^(桌面|下载|文档|图片|音乐|视频|c盘|d盘)(?:(?:上|里|中)?(?:的)?)?(.*)$", re.IGNORECASE)


def _scope_root(scope: str) -> Path | None:
    home = Path.home()
    mapping: dict[str, Path] = {
        "桌面": home / "Desktop",
        "desktop": home / "Desktop",
        "下载": home / "Downloads",
        "downloads": home / "Downloads",
        "文档": home / "Documents",
        "documents": home / "Documents",
        "图片": home / "Pictures",
        "pictures": home / "Pictures",
        "音乐": home / "Music",
        "music": home / "Music",
        "视频": home / "Videos",
        "videos": home / "Videos",
        "c盘": Path("C:\\"),
        "c:": Path("C:\\"),
        "d盘": Path("D:\\"),
        "d:": Path("D:\\"),
    }
    p = mapping.get(scope.strip().lower())
    return p if (p is not None and p.exists()) else None


def _match_subdir(root: Path, query: str, *, max_depth: int = 1) -> Path | None:
    q = query.strip().lower()
    if not q or not root.is_dir():
        return None
    dirs: list[Path] = []
    try:
        for entry in root.iterdir():
            if entry.is_dir():
                dirs.append(entry)
                if max_depth >= 2:
                    try:
                        for sub in entry.iterdir():
                            if sub.is_dir():
                                dirs.append(sub)
                    except OSError:
                        continue
    except OSError:
        return None
    if not dirs:
        return None

    # Exact match
    for d in dirs:
        if d.name.strip().lower() == q:
            return d
    # Substring match (either direction when >= 2 chars), preferring shallowest & closest length
    subs = [d for d in dirs if q in d.name.lower() or (len(d.name.strip()) >= 2 and d.name.strip().lower() in q)]
    if subs:
        subs.sort(key=lambda d: (len(d.parts), abs(len(d.name) - len(q))))
        return subs[0]
    # Fuzzy match
    names_map = {d.name.strip().lower(): d for d in dirs}
    matches = difflib.get_close_matches(q, list(names_map.keys()), n=1, cutoff=0.55)
    if matches:
        return names_map[matches[0]]
    return None


def list_desktop_folders(limit: int = 20) -> list[str]:
    """Return sorted directory names on the user's Desktop for honest fallback hints."""
    desk = Path.home() / "Desktop"
    if not desk.is_dir():
        return []
    try:
        names = [e.name for e in desk.iterdir() if e.is_dir()]
    except OSError:
        return []
    names.sort()
    return names[:limit]


def resolve_known_folder(name: str) -> Path | None:
    """Resolve Chinese/English folder aliases, spoken Desktop subfolders, or existing local paths."""
    raw = (name or "").strip().strip('"').strip("'")
    if not raw:
        return None
    direct = Path(raw)
    if direct.exists() and direct.is_dir():
        return direct

    cleaned = _FOLDER_PREFIX_STRIP_RE.sub("", raw).strip()
    cleaned = _FOLDER_SUFFIX_STRIP_RE.sub("", cleaned).strip()
    cleaned = cleaned.strip('"').strip("'").strip()
    if not cleaned:
        return None

    # Check exact root alias first (e.g. "桌面", "下载", "d盘")
    root_exact = _scope_root(cleaned)
    if root_exact is not None:
        return root_exact

    # Check scoped subfolder phrasing (e.g. "桌面上的重要文件", "桌面上的停止系统自动更新文件")
    m = _SCOPE_PREFIX_RE.match(cleaned)
    if m:
        scope_name, rest = m.group(1), m.group(2).strip(" /\\的")
        root = _scope_root(scope_name)
        if root is not None:
            if not rest:
                return root
            depth = 2 if scope_name.lower() in ("桌面", "desktop") else 1
            hit = _match_subdir(root, rest, max_depth=depth)
            if hit is not None:
                return hit
            return None

    # Unscoped subfolder search across common user directories
    home = Path.home()
    for base, depth in ((home / "Desktop", 2), (home / "Downloads", 1), (home / "Documents", 1), (Path("D:\\"), 1)):
        if base.is_dir():
            hit = _match_subdir(base, cleaned, max_depth=depth)
            if hit is not None:
                return hit
    return None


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
    """Indexes Windows Start Menu shortcuts, Desktop shortcuts, and built-in executables."""

    def __init__(self) -> None:
        self._index: dict[str, str] = dict(_BUILTIN_APPS)
        self._indexed = False

    def refresh_index(self) -> int:
        self._index = dict(_BUILTIN_APPS)
        if sys.platform == "win32":
            # 1. Scan Start Menu and Desktop for real .lnk and .url shortcuts (skip uninstallers!)
            roots = [
                Path(os.environ.get("ProgramData", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
                Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
                Path.home() / "Desktop",
            ]
            for root in roots:
                try:
                    if not root.is_dir():
                        continue
                    for ext in ("*.lnk", "*.url"):
                        for sc in root.rglob(ext):
                            stem = sc.stem.strip()
                            low = stem.lower()
                            if not low or "卸载" in low or "uninstall" in low:
                                continue
                            if low not in self._index:
                                self._index[low] = str(sc)
                except Exception:
                    continue
            # 2. Fill common direct executable paths when not already indexed
            for alias, candidates in _COMMON_EXE_CANDIDATES.items():
                if alias in self._index:
                    continue
                for cand in candidates:
                    if Path(cand).is_file():
                        self._index[alias] = cand
                        break
        self._indexed = True
        return len(self._index)

    def find(self, query: str) -> tuple[str, str] | None:
        if not self._indexed:
            self.refresh_index()
        q = _APP_FILLER_RE.sub("", (query or "").strip()).strip().lower()
        if not q:
            return None
        # Direct exact match
        if q in self._index:
            return q, self._index[q]
        # Canonical alias stems
        for stem in _APP_SEARCH_ALIASES.get(q, ()):
            if stem in self._index:
                return stem, self._index[stem]
        # Substring match preferring shortest stem
        sub_hits = [(k, v) for k, v in self._index.items() if q in k]
        if sub_hits:
            sub_hits.sort(key=lambda kv: len(kv[0]))
            return sub_hits[0]
        matches = difflib.get_close_matches(q, list(self._index.keys()), n=1, cutoff=0.6)
        if matches:
            return matches[0], self._index[matches[0]]
        return None

    def launch(self, query: str) -> tuple[bool, str]:
        hit = self.find(query)
        if hit is None:
            return False, f"未在开始菜单、桌面或内置索引中找到应用「{query}」。"
        name, target = hit
        try:
            is_uri = target.startswith(("ms-", "http://", "https://"))
            is_file = Path(target).is_file()
            in_path = shutil.which(target) is not None
            if not (is_uri or is_file or in_path):
                return False, f"找到索引「{name}」但目标不存在：{target}"
            if sys.platform == "win32" and (is_uri or target.lower().endswith((".lnk", ".url")) or is_file):
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(target, shell=False)
            return True, f"已启动应用：{name}"
        except Exception as exc:
            return False, f"启动「{name}」失败: {exc}"
