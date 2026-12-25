"""Regression tests for v7.9 live desktop usability fixes:
1. AppWhitelistGuard accepts 'Title (proc.exe)' format without weakening unknown-app blocking.
2. Stale pending confirmation never hijacks unrelated casual speech into GUI planning.
3. Current-chat typing ('打开QQ并在当前聊天页面输入你真帅' / '开在当前页面发送，你真帅。') is deterministic & draft-only.
4. Desktop Douyin launch + search ('打开我桌面上的抖音软件并搜索vivo手机') drives native client & verifies cleanly.
5. Mutual exclusion between DashboardWindow and OrbWindow (zero overlap).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.executor import VideoAdapter
from jarvis.gui_agent.models import ActionType, GUIAction, ScreenObservation, StepExecutionResult, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner
from jarvis.gui_agent.safety import AppWhitelistGuard
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.gui_agent.verifier import ActionVerifier

SRC_DIR = Path(__file__).resolve().parents[1] / "src"


def test_whitelist_accepts_title_with_process_paren() -> None:
    wl = AppWhitelistGuard(["edge", "chrome", "微信", "qq", "抖音", "快手", "资源管理器"])
    assert wl.is_allowed("QQ (QQ.exe)") is True
    assert wl.is_allowed("微信 (Weixin.exe)") is True
    assert wl.is_allowed("抖音（douyin.exe）") is True
    assert wl.is_allowed("Microsoft Edge (msedge.exe)") is True

    # Must still strictly reject unknown or conflicting processes!
    assert wl.is_allowed("fly-island(focusd-island.exe)") is False
    assert wl.is_allowed("powershell") is False
    assert wl.is_allowed("fake_qq_malware.exe") is False


def test_stale_confirm_reply_classifier_and_clear() -> None:
    cfg = AppConfig()
    mgr = GUITaskManager(cfg, events=EventBus(), state_machine=StateMachine())
    mgr._pending_confirm_action = GUIAction(action=ActionType.FOCUS_WINDOW, match="QQ")
    mgr._pending_confirm_app = "QQ (QQ.exe)"
    assert mgr.has_pending_confirm is True

    assert mgr.is_pending_confirm_reply("允许") is True
    assert mgr.is_pending_confirm_reply("取消") is True
    assert mgr.is_pending_confirm_reply("发送") is True
    assert mgr.is_pending_confirm_reply("清空") is True
    assert mgr.is_pending_confirm_reply("先念一遍") is True
    assert mgr.is_pending_confirm_reply("改成发给王五") is True

    # Angry/casual unrelated speech must NOT be hijacked as a confirm reply!
    assert mgr.is_pending_confirm_reply("真是。") is False
    assert mgr.is_pending_confirm_reply("今天天气真不错") is False
    assert mgr.is_pending_confirm_reply("什么东西啊") is False

    mgr.clear_stale_confirm()
    assert mgr._pending_confirm_action is None
    assert mgr._pending_confirm_app == ""


def test_planner_matches_desktop_douyin_search_and_current_chat() -> None:
    planner = ActionPlanner()

    p_dy = planner.parse_fast_plan("打开我桌面上的抖音软件并搜索vivo手机")
    assert p_dy is not None
    assert p_dy.steps[0].action == ActionType.OPEN_URL
    assert p_dy.steps[0].target == "抖音"
    assert p_dy.steps[0].text == "vivo手机"
    assert p_dy.steps[0].meta.get("prefer_native") is True

    p_dy_web = planner.parse_fast_plan("打开网页版抖音搜索vivo手机")
    assert p_dy_web is not None
    assert p_dy_web.steps[0].meta.get("prefer_native") is False

    p_dy_open = planner.parse_fast_plan("打开我桌面上的抖音软件")
    assert p_dy_open is not None
    assert p_dy_open.steps[0].action == ActionType.OPEN_APP
    assert p_dy_open.steps[0].target == "抖音"

    # Current open chat window typing -> ALWAYS CHAT_DRAFT with contact="" (NEVER auto-send!)
    p_qq = planner.parse_fast_plan("打开QQ并在当前聊天页面输入你真帅")
    assert p_qq is not None
    assert p_qq.steps[0].action == ActionType.CHAT_DRAFT
    assert p_qq.steps[0].app == "qq"
    assert p_qq.steps[0].contact == ""
    assert p_qq.steps[0].text == "你真帅"

    p_wx = planner.parse_fast_plan("打开微信，在当前页面输入晚上好")
    assert p_wx is not None
    assert p_wx.steps[0].action == ActionType.CHAT_DRAFT
    assert p_wx.steps[0].app == "微信"
    assert p_wx.steps[0].contact == ""
    assert p_wx.steps[0].text == "晚上好"

    p_cur = planner.parse_fast_plan("开在当前页面发送，你真帅。")
    assert p_cur is not None
    assert p_cur.steps[0].action == ActionType.CHAT_DRAFT
    assert p_cur.steps[0].app == ""
    assert p_cur.steps[0].contact == ""
    assert p_cur.steps[0].text == "你真帅"

    p_cur2 = planner.parse_fast_plan("在当前聊天框发送你好")
    assert p_cur2 is not None
    assert p_cur2.steps[0].action == ActionType.CHAT_DRAFT
    assert p_cur2.steps[0].contact == ""
    assert p_cur2.steps[0].text == "你好"


async def test_video_open_and_search_native_pastes_and_restores_clipboard() -> None:
    win = WindowMeta(hwnd=42, title="抖音", process="douyin.exe", rect=(100, 100, 1300, 820))
    desktop = MagicMock()
    desktop.find_window.return_value = win
    desktop.focus_window.return_value = (True, "ok")
    desktop.mouse_action.return_value = (True, "ok")
    desktop.send_hotkey.return_value = (True, "ok")

    sensor = MagicMock()
    sensor.read_uia_controls.return_value = []
    sensor.capture_screen_pil.return_value = None
    sensor.get_active_window_meta.return_value = win

    clip = ["user_original_clip"]

    def _get_clip() -> str:
        return clip[0]

    def _set_clip(val: str) -> bool:
        clip[0] = val
        return True

    video = VideoAdapter(desktop, MagicMock(), MagicMock(), sensor)
    with (
        patch("jarvis.gui_agent.executor.video_adapter.resolve_app_executable", return_value=Path("D:/soft/douyin/douyin.exe")),
        patch("jarvis.gui_agent.executor.video_adapter._win32_get_clipboard", side_effect=_get_clip),
        patch("jarvis.gui_agent.executor.video_adapter._win32_set_clipboard", side_effect=_set_clip),
    ):
        res = await video.open_and_search("抖音", "vivo手机", prefer_native=True)

    assert res.ok is True
    assert res.method_used == "native_video_search"
    assert res.summary == "抖音已搜索vivo手机"
    assert clip[0] == "user_original_clip"
    hotkeys = [c.args[0] for c in desktop.send_hotkey.call_args_list]
    assert "ctrl+v" in hotkeys and "enter" in hotkeys

    verifier = ActionVerifier(max_retries=2)
    obs = ScreenObservation(active_window=win, windows=[win])
    ver = verifier.verify(
        GUIAction(action=ActionType.OPEN_URL, target="抖音", text="vivo手机", verify_expect="vivo手机"),
        res,
        observation=obs,
    )
    assert ver.passed is True


def test_dashboard_and_orb_mutual_exclusion_subprocess() -> None:
    probe = r"""
import json, sys
sys.path.insert(0, r"__SRC__")
from PySide6.QtWidgets import QApplication
from jarvis.config import AppConfig
from jarvis.core.events import EventBus
from jarvis.ui_v2.manager import JarvisV2UIManager

app = QApplication.instance() or QApplication([])
cfg = AppConfig()
bus = EventBus()

ui = JarvisV2UIManager(
    cfg,
    bus,
    orchestrator=None,
    show_on_init=True,
    dashboard_url="about:blank",
    show_dashboard_on_init=True,
)
app.processEvents()
assert ui.dashboard is not None
assert ui.dashboard.isVisible() is True
assert ui.orb.isVisible() is False, "Orb must stay hidden while dashboard is visible!"
assert ui.console.isVisible() is False

# Closing dashboard reveals the floating orb
ui.dashboard.close()
app.processEvents()
assert ui.dashboard.isVisible() is False
assert ui.orb.isVisible() is True, "Orb must appear when dashboard closes!"

# Reopening dashboard hides the floating orb again
ui.toggle_dashboard()
app.processEvents()
assert ui.dashboard.isVisible() is True
assert ui.orb.isVisible() is False

# Collapse-to-orb API helper hides dashboard & shows orb
ui.collapse_to_orb()
app.processEvents()
assert ui.dashboard.isVisible() is False
assert ui.orb.isVisible() is True

ui.close()
print(json.dumps({"ok": True}))
""".replace("__SRC__", str(SRC_DIR))

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        timeout=25,
        env=env,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
