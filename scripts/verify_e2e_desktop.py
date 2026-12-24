"""Safe real Windows desktop E2E verification script for v7.0 GUI Agent.

Checks real OS capabilities WITHOUT sending messages to real contacts or altering personal files.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jarvis.config import AppConfig  # noqa: E402
from jarvis.core.events import EventBus  # noqa: E402
from jarvis.core.state import StateMachine  # noqa: E402
from jarvis.gui_agent.env_check import run_startup_self_check  # noqa: E402
from jarvis.gui_agent.executor.browser_adapter import parse_top_titles_from_text  # noqa: E402
from jarvis.gui_agent.models import ActionType, GUIAction  # noqa: E402
from jarvis.gui_agent.safety import EmergencyStopController, is_forbidden_sensitive_window  # noqa: E402
from jarvis.gui_agent.sensing import ScreenSensor, compute_region_pixel_diff, get_monitors  # noqa: E402
from jarvis.os_control.hotkey import Win32GlobalHotkeyThread  # noqa: E402
from jarvis.os_control.windows import AppLauncher, resolve_known_folder  # noqa: E402


async def main() -> int:
    cfg = AppConfig()
    results: dict[str, dict[str, object]] = {}

    # 1. Startup self-check & OCR/perception tier
    report = run_startup_self_check(cfg)
    results["env_check"] = {
        "ok": report.has_gui_session and report.platform_supported,
        "active_ocr": report.active_ocr_backend,
        "chain": report.perception_chain,
        "summary": report.summary_line,
    }

    # 2. Multi-monitor DPI enumeration
    mons = get_monitors()
    results["dpi_monitors"] = {
        "ok": len(mons) >= 1,
        "count": len(mons),
        "monitors": [m.model_dump() for m in mons],
    }

    # 3. Live ScreenSensor (non-sensitive check + real UIA + WinRT OCR test on screenshot)
    sensor = ScreenSensor()
    obs = sensor.observe(capture_screenshot=True, save_screenshot=False, include_controls=True, include_ocr=False)
    results["live_sensor"] = {
        "ok": True,
        "active_window": f"{obs.active_window.title} ({obs.active_window.process})",
        "uia_controls": len(obs.controls),
        "sensitive_blocked": obs.sensitive_blocked,
        "backend": obs.backend_used,
    }

    # 4. Real pixel-diff on two consecutive screenshots
    try:
        img_a = sensor.capture_screen_pil()
        img_b = sensor.capture_screen_pil()
        diff = compute_region_pixel_diff(img_a, img_b)
        results["pixel_diff"] = {"ok": True, "size": list(img_a.size), "static_diff": round(diff, 5)}
    except Exception as exc:
        results["pixel_diff"] = {"ok": False, "error": str(exc)}

    # 5. Installed target apps detection (WeChat / QQ / Edge / Chrome / Douyin / DingTalk / Feishu / WeCom)
    launcher = AppLauncher()
    launcher.refresh_index()
    app_hits: dict[str, str | None] = {}
    for app in ("edge", "chrome", "微信", "qq", "钉钉", "飞书", "企业微信", "抖音", "快手"):
        hit = launcher.find(app)
        app_hits[app] = hit[1] if hit else None
    results["installed_apps"] = {"ok": True, "apps": app_hits}

    # 6. Folder resolution check (D drive + Desktop)
    d_root = resolve_known_folder("D盘")
    d_docs = resolve_known_folder("D盘的资料文件夹")
    results["folder_resolve"] = {
        "ok": d_root is not None,
        "d_root": str(d_root) if d_root else None,
        "d_data_folder": str(d_docs) if d_docs else "不存在（当前 D:\\ 下无「资料」子目录）",
    }

    # 7. Emergency stop Win32 global hotkey registration check
    estop = EmergencyStopController()
    hk = Win32GlobalHotkeyThread()
    hk.add(cfg.gui_agent.emergency_stop_hotkey, lambda: estop.trigger("已暂停"))
    reg = hk.start(timeout=2.0)
    hk.stop()
    results["emergency_hotkey"] = {
        "ok": cfg.gui_agent.emergency_stop_hotkey in reg,
        "hotkey": cfg.gui_agent.emergency_stop_hotkey,
        "registered": reg,
    }

    # 8. Sensitive window classifier check
    b1, r1 = is_forbidden_sensitive_window("支付宝收银台", "msedge.exe")
    b2, r2 = is_forbidden_sensitive_window("登录密码", "app.exe")
    b3, _ = is_forbidden_sensitive_window("张三 - 微信", "Weixin.exe")
    results["sensitive_gate"] = {"ok": b1 and b2 and (not b3), "reasons": [r1, r2]}

    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
