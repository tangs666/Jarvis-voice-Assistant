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

# Only real executable names belong here — NO URI schemes like ms-settings: and NO bare shell aliases!
_BUILTIN_APPS: dict[str, str] = {}

_URI_PREFIXES = ("ms-", "about:", "shell:", "http://", "https://", "file://", "ftp://")

_APP_EXE_CANDIDATES: dict[str, tuple[str, ...]] = {
    "edge": ("msedge.exe",),
    "msedge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "浏览器": ("msedge.exe", "chrome.exe", "firefox.exe"),
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "谷歌浏览器": ("chrome.exe",),
    "firefox": ("firefox.exe",),
    "火狐": ("firefox.exe",),
    "微信": ("Weixin.exe", "WeChat.exe"),
    "wechat": ("Weixin.exe", "WeChat.exe"),
    "weixin": ("Weixin.exe", "WeChat.exe"),
    "qq": ("QQ.exe",),
    "qqnt": ("QQ.exe",),
    "钉钉": ("DingTalkLauncher.exe", "DingTalk.exe"),
    "dingtalk": ("DingTalkLauncher.exe", "DingTalk.exe"),
    "飞书": ("Feishu.exe", "Lark.exe"),
    "feishu": ("Feishu.exe", "Lark.exe"),
    "lark": ("Feishu.exe", "Lark.exe"),
    "企业微信": ("WXWork.exe",),
    "wxwork": ("WXWork.exe",),
    "wecom": ("WXWork.exe",),
    "抖音": ("douyin.exe",),
    "douyin": ("douyin.exe",),
    "快手": ("kuaishou.exe",),
    "kuaishou": ("kuaishou.exe",),
    "记事本": ("notepad.exe",),
    "notepad": ("notepad.exe",),
    "计算器": ("calc.exe",),
    "calculator": ("calc.exe",),
    "calc": ("calc.exe",),
    "资源管理器": ("explorer.exe",),
    "文件管理器": ("explorer.exe",),
    "explorer": ("explorer.exe",),
    "画图": ("mspaint.exe",),
    "mspaint": ("mspaint.exe",),
    "任务管理器": ("taskmgr.exe",),
    "taskmgr": ("taskmgr.exe",),
    "终端": ("wt.exe", "powershell.exe"),
    "terminal": ("wt.exe", "powershell.exe"),
    "wt": ("wt.exe",),
    "cmd": ("cmd.exe",),
    "powershell": ("powershell.exe",),
    "vscode": ("Code.exe",),
    "vs code": ("Code.exe",),
    "代码编辑器": ("Code.exe",),
    "code": ("Code.exe",),
    "wps": ("wps.exe", "ksolaunch.exe"),
    "酷狗": ("KuGou.exe",),
    "酷狗音乐": ("KuGou.exe",),
    "kugou": ("KuGou.exe",),
    "网易云": ("cloudmusic.exe",),
    "网易云音乐": ("cloudmusic.exe",),
    "cloudmusic": ("cloudmusic.exe",),
    "剪映": ("JianyingPro.exe",),
    "jianyingpro": ("JianyingPro.exe",),
    "vlc": ("vlc.exe",),
}

_COMMON_INSTALL_WHITELIST: dict[str, tuple[str, ...]] = {
    "msedge.exe": (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe",
    ),
    "chrome.exe": (
        r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ),
    "firefox.exe": (
        r"C:\Program Files\Mozilla Firefox\firefox.exe",
        r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
    ),
    "weixin.exe": (
        r"D:\Program Files\Tencent\Weixin\Weixin.exe",
        r"C:\Program Files\Tencent\Weixin\Weixin.exe",
        r"C:\Program Files (x86)\Tencent\Weixin\Weixin.exe",
        r"D:\Tencent\Weixin\Weixin.exe",
    ),
    "wechat.exe": (
        r"C:\Program Files\Tencent\WeChat\WeChat.exe",
        r"C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
        r"D:\Program Files\Tencent\WeChat\WeChat.exe",
        r"D:\Tencent\WeChat\WeChat.exe",
        r"D:\WeChat\WeChat.exe",
    ),
    "qq.exe": (
        r"D:\qq\QQ.exe",
        r"D:\qq\Bin\QQ.exe",
        r"C:\Program Files\Tencent\QQNT\QQ.exe",
        r"C:\Program Files (x86)\Tencent\QQ\Bin\QQ.exe",
        r"D:\Program Files\Tencent\QQNT\QQ.exe",
    ),
    "douyin.exe": (
        r"D:\soft\douyin\douyin.exe",
        r"%LOCALAPPDATA%\Programs\douyin\douyin.exe",
        r"C:\Program Files\ByteDance\douyin\douyin.exe",
        r"D:\Program Files\ByteDance\douyin\douyin.exe",
    ),
    "dingtalklauncher.exe": (
        r"C:\Program Files (x86)\DingDing\DingtalkLauncher.exe",
        r"C:\Program Files\DingDing\DingtalkLauncher.exe",
        r"D:\Program Files (x86)\DingDing\DingtalkLauncher.exe",
    ),
    "dingtalk.exe": (
        r"C:\Program Files (x86)\DingDing\main\current\DingTalk.exe",
        r"C:\Program Files\DingDing\main\current\DingTalk.exe",
    ),
    "feishu.exe": (
        r"%LOCALAPPDATA%\Feishu\Feishu.exe",
        r"C:\Program Files\Feishu\Feishu.exe",
        r"D:\Program Files\Feishu\Feishu.exe",
    ),
    "lark.exe": (
        r"%LOCALAPPDATA%\Lark\Lark.exe",
        r"C:\Program Files\Lark\Lark.exe",
    ),
    "wxwork.exe": (
        r"C:\Program Files (x86)\WXWork\WXWork.exe",
        r"C:\Program Files\WXWork\WXWork.exe",
        r"D:\Program Files (x86)\WXWork\WXWork.exe",
    ),
    "kuaishou.exe": (
        r"%LOCALAPPDATA%\Programs\kuaishou\kuaishou.exe",
        r"C:\Program Files\kuaishou\kuaishou.exe",
        r"D:\soft\kuaishou\kuaishou.exe",
    ),
    "notepad.exe": (
        r"C:\Windows\System32\notepad.exe",
        r"C:\Windows\notepad.exe",
    ),
    "calc.exe": (
        r"C:\Windows\System32\calc.exe",
        r"C:\Windows\SysWOW64\calc.exe",
    ),
    "explorer.exe": (r"C:\Windows\explorer.exe",),
    "mspaint.exe": (r"C:\Windows\System32\mspaint.exe",),
    "taskmgr.exe": (r"C:\Windows\System32\taskmgr.exe",),
    "cmd.exe": (r"C:\Windows\System32\cmd.exe",),
    "powershell.exe": (r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",),
    "code.exe": (
        r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
        r"C:\Program Files\Microsoft VS Code\Code.exe",
    ),
    "kugou.exe": (
        r"D:\KuGou\KGMusic\KuGou.exe",
        r"C:\Program Files (x86)\KuGou\KGMusic\KuGou.exe",
    ),
    "cloudmusic.exe": (
        r"C:\Program Files (x86)\NetEase\CloudMusic\cloudmusic.exe",
        r"C:\Program Files\NetEase\CloudMusic\cloudmusic.exe",
        r"D:\CloudMusic\cloudmusic.exe",
    ),
    "vlc.exe": (
        r"D:\VLC\vlc.exe",
        r"C:\Program Files\VideoLAN\VLC\vlc.exe",
    ),
}

_APP_SEARCH_ALIASES: dict[str, tuple[str, ...]] = {
    "微信": ("微信", "weixin", "wechat"),
    "wechat": ("微信", "weixin", "wechat"),
    "weixin": ("微信", "weixin", "wechat"),
    "qq": ("qq",),
    "钉钉": ("钉钉", "dingtalk"),
    "dingtalk": ("钉钉", "dingtalk"),
    "飞书": ("飞书", "feishu", "lark"),
    "feishu": ("飞书", "feishu", "lark"),
    "企业微信": ("企业微信", "wxwork", "wecom"),
    "wxwork": ("企业微信", "wxwork", "wecom"),
    "酷狗": ("酷狗音乐", "kugou"),
    "酷狗音乐": ("酷狗音乐", "kugou"),
    "kugou": ("酷狗音乐", "kugou"),
    "网易云": ("网易云音乐", "cloudmusic"),
    "网易云音乐": ("网易云音乐", "cloudmusic"),
    "波点": ("波点音乐",),
    "波点音乐": ("波点音乐",),
    "抖音": ("抖音", "douyin"),
    "douyin": ("抖音", "douyin"),
    "快手": ("快手", "kuaishou"),
    "kuaishou": ("快手", "kuaishou"),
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


def _is_uri_or_protocol(raw: str) -> bool:
    low = (raw or "").strip().lower()
    return ("://" in low) or low.startswith(_URI_PREFIXES)


def _is_valid_exe_file(p: Path) -> bool:
    """Return True only for real, non-zero, non-uninstaller, non-Store-stub absolute .exe files."""
    try:
        if not p.is_absolute() or p.suffix.lower() != ".exe" or not p.is_file():
            return False
        stem_low = p.stem.lower()
        if "uninstall" in stem_low or "卸载" in stem_low:
            return False
        full_low = str(p).lower()
        # Reject 0-byte / Store execution alias stubs under %LOCALAPPDATA%\Microsoft\WindowsApps
        if "\\appdata\\local\\microsoft\\windowsapps\\" in full_low:
            return False
        return p.stat().st_size > 0
    except OSError:
        return False


def _lookup_registry_app_paths(exe_name: str) -> Path | None:
    """Step 1 of strict exe resolution: query Windows Registry App Paths."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None
    hives = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    subkeys = (
        rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",
        rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",
    )
    for hive in hives:
        for sub in subkeys:
            try:
                with winreg.OpenKey(hive, sub) as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    if not val:
                        continue
                    cleaned = os.path.expandvars(str(val).strip().strip('"').strip("'"))
                    cand = Path(cleaned)
                    if _is_valid_exe_file(cand):
                        return cand.resolve()
            except OSError:
                continue
    return None


def _lookup_where_or_which(exe_name: str) -> Path | None:
    """Step 2 of strict exe resolution: shutil.which / where.exe."""
    hit = shutil.which(exe_name)
    if hit:
        cand = Path(os.path.expandvars(hit.strip().strip('"')))
        if _is_valid_exe_file(cand):
            return cand.resolve()
    if sys.platform == "win32":
        where_exe = Path(r"C:\Windows\System32\where.exe")
        if where_exe.is_file():
            try:
                proc = subprocess.run(
                    [str(where_exe), exe_name],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    timeout=2.0,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout:
                    for line in proc.stdout.splitlines():
                        cleaned = line.strip().strip('"')
                        if not cleaned:
                            continue
                        cand = Path(cleaned)
                        if _is_valid_exe_file(cand):
                            return cand.resolve()
            except Exception:
                pass
    return None


def _lookup_common_whitelist(exe_name: str) -> Path | None:
    """Step 3 of strict exe resolution: common installation paths whitelist."""
    for tmpl in _COMMON_INSTALL_WHITELIST.get(exe_name.lower(), ()):
        cand = Path(os.path.expandvars(tmpl))
        if _is_valid_exe_file(cand):
            return cand.resolve()
    return None


def _enumerate_registry_app_paths() -> dict[str, str]:
    """Enumerate all valid real .exe entries registered under Windows App Paths."""
    found: dict[str, str] = {}
    if sys.platform != "win32":
        return found
    try:
        import winreg
    except ImportError:
        return found
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for sub in (
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths",
        ):
            try:
                with winreg.OpenKey(hive, sub) as root_key:
                    idx = 0
                    while True:
                        try:
                            name = winreg.EnumKey(root_key, idx)
                            idx += 1
                            if not name.lower().endswith(".exe"):
                                continue
                            with winreg.OpenKey(root_key, name) as app_key:
                                val, _ = winreg.QueryValueEx(app_key, "")
                                if not val:
                                    continue
                                cand = Path(os.path.expandvars(str(val).strip().strip('"').strip("'")))
                                if _is_valid_exe_file(cand):
                                    stem = name.lower().removesuffix(".exe")
                                    found.setdefault(stem, str(cand.resolve()))
                        except OSError:
                            break
            except OSError:
                continue
    return found


def resolve_app_executable(query: str, custom_paths: dict[str, str] | None = None) -> Path | None:
    """Resolve an app name to a real absolute .exe path.

    Strict resolution order:
      0. User-configured `custom_paths` or direct absolute .exe path
      1. Windows Registry `App Paths`
      2. `where` / `shutil.which`
      3. Common installation paths whitelist
    Never returns URI protocols (ms-settings:, about:, shell:), bare aliases, or Store stubs.
    """
    raw = (query or "").strip().strip('"').strip("'")
    if not raw or _is_uri_or_protocol(raw):
        return None
    q = _APP_FILLER_RE.sub("", raw).strip().strip('"').strip("'").lower()
    if not q or _is_uri_or_protocol(q):
        return None

    # 0a. User-supplied explicit path override
    if custom_paths:
        for k, v in custom_paths.items():
            if k.strip().lower() in (raw.lower(), q) and v:
                cand = Path(os.path.expandvars(str(v).strip().strip('"')))
                if _is_valid_exe_file(cand):
                    return cand.resolve()

    # 0b. Direct absolute .exe path
    direct = Path(raw)
    if direct.is_absolute() and _is_valid_exe_file(direct):
        return direct.resolve()

    # Build strict candidate .exe filenames
    if q in _APP_EXE_CANDIDATES:
        exe_names = _APP_EXE_CANDIDATES[q]
    elif q in _APP_SEARCH_ALIASES:
        # Known alias without explicit exe candidate list -> never fuzzy match wrong app
        return None
    elif ":" in q or "\\" in q or "/" in q:
        return None
    else:
        exe_names = (q if q.endswith(".exe") else f"{q}.exe",)

    # 1. Registry App Paths
    for exe_name in exe_names:
        hit = _lookup_registry_app_paths(exe_name)
        if hit is not None:
            return hit

    # 2. where / shutil.which
    for exe_name in exe_names:
        hit = _lookup_where_or_which(exe_name)
        if hit is not None:
            return hit

    # 3. Common installation paths whitelist
    for exe_name in exe_names:
        hit = _lookup_common_whitelist(exe_name)
        if hit is not None:
            return hit

    return None


class AppLauncher:
    """Strictly resolves apps to real absolute .exe paths and launches via subprocess (NO os.startfile / NO URI guessing)."""

    def __init__(self, custom_paths: dict[str, str] | None = None) -> None:
        self._custom_paths: dict[str, str] = dict(custom_paths or {})
        self._index: dict[str, str] = {}
        self._indexed = False

    def set_custom_paths(self, custom_paths: dict[str, str] | None) -> None:
        self._custom_paths = dict(custom_paths or {})
        self._indexed = False

    def refresh_index(self) -> int:
        self._index = {}
        # 1. Enumerate verified Registry App Paths entries
        for stem, exe_str in _enumerate_registry_app_paths().items():
            if "uninstall" not in stem and "卸载" not in stem:
                self._index.setdefault(stem, exe_str)
        # 2. Resolve every canonical app alias strictly via Registry -> where/which -> whitelist
        for alias in _APP_EXE_CANDIDATES:
            exe = resolve_app_executable(alias, self._custom_paths)
            if exe is not None:
                self._index[alias.lower()] = str(exe)
        # 3. Apply explicit user custom paths
        for k, v in self._custom_paths.items():
            if not k or not v:
                continue
            cand = Path(os.path.expandvars(str(v).strip().strip('"')))
            if _is_valid_exe_file(cand):
                self._index[k.strip().lower()] = str(cand.resolve())
        self._indexed = True
        return len(self._index)

    def find(self, query: str) -> tuple[str, str] | None:
        if not self._indexed:
            self.refresh_index()
        raw = (query or "").strip()
        if not raw or _is_uri_or_protocol(raw):
            return None
        q = _APP_FILLER_RE.sub("", raw).strip().lower()
        if not q or _is_uri_or_protocol(q):
            return None

        # Primary strict resolution: Registry App Paths -> where/which -> whitelist
        resolved = resolve_app_executable(raw, self._custom_paths)
        if resolved is not None:
            return q, str(resolved)

        # Strict known-alias gate: never fuzzy-match an uninstalled known app (e.g. 企业微信 -> 微信)
        if q in _APP_EXE_CANDIDATES or q in _APP_SEARCH_ALIASES:
            return None

        # Exact/substring match within verified .exe-only index
        if q in self._index:
            return q, self._index[q]
        sub_hits = [(k, v) for k, v in self._index.items() if q in k]
        if sub_hits:
            sub_hits.sort(key=lambda kv: len(kv[0]))
            return sub_hits[0]
        return None

    def launch(self, query: str, args: list[str] | None = None) -> tuple[bool, str]:
        clean = _APP_FILLER_RE.sub("", (query or "").strip()).strip() or (query or "").strip()
        if not clean or _is_uri_or_protocol(clean):
            return False, f"没找到{clean or '该应用'}，请告诉我安装路径"
        hit = self.find(query)
        if hit is None:
            return False, f"没找到{clean}，请告诉我安装路径"
        _name, target = hit
        exe_path = Path(target)
        if not _is_valid_exe_file(exe_path):
            return False, f"没找到{clean}，请告诉我安装路径"
        try:
            cmd = [str(exe_path.resolve()), *(args or [])]
            subprocess.Popen(cmd, shell=False)
            return True, f"已启动应用：{clean}（{exe_path.resolve()}）"
        except Exception as exc:
            return False, f"启动「{clean}」失败: {exc}"
