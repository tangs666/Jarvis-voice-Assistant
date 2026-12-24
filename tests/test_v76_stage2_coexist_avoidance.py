"""Unit tests for Stage 2 fixes: fly-island.exe coexistence, hotkey conflict probe,
window avoidance, overlay occlusion confirm/restore, browser focus keep-alive,
self-drawn Tkinter/WPF OCR fallback, and strict contact disambiguation.
"""

from __future__ import annotations

import asyncio
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

from jarvis.config import AppConfig
from jarvis.core.events import EventBus, EventType
from jarvis.core.state import StateMachine
from jarvis.gui_agent.executor.action_executor import ActionExecutor, ExecutionContext
from jarvis.gui_agent.executor.browser_adapter import BrowserAdapter
from jarvis.gui_agent.executor.chat_adapter import ChatAdapter, match_contact_strict
from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction, ScreenObservation, UIElementInfo, WindowMeta
from jarvis.gui_agent.overlay_coexist import (
    OverlayTempHideGuard,
    OverlayWindowInfo,
    compute_safe_dock_position,
    format_overlay_scan_report,
)
from jarvis.gui_agent.safety import AppWhitelistGuard, EmergencyStopController
from jarvis.gui_agent.sensing.screen_sensor import ScreenSensor
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.gui_agent.window_avoidance import (
    SelfWindowAvoidanceController,
    compute_avoidance_position,
    rects_intersect,
)
from jarvis.os_control import hotkey as hotkey_mod
from jarvis.os_control.hotkey import Win32GlobalHotkeyThread, probe_hotkey_conflicts


def test_config_coexist_and_avoidance_defaults() -> None:
    cfg = AppConfig()
    g = cfg.gui_agent
    assert g.startup_mode == "manual"
    assert g.coexist_overlay_mode is True
    assert g.demo_test_mode is False
    assert g.orb_avoid_margin_px == 120
    assert g.toggle_ui_hotkey == "Ctrl+Alt+H"
    assert "fly-island.exe" in g.known_conflict_overlays
    assert "focusd-island.exe" in g.known_conflict_overlays
    assert cfg.ui.disable_system_notifications is True


def test_fullscreen_overlays_ignored_while_localized_overlays_avoided() -> None:
    screen = (0, 0, 1920, 1080)
    orb = (160, 160)
    fullscreen_aura = OverlayWindowInfo(
        hwnd=1, process="AntigravityAura.exe", title="AntigravityAuraOverlay",
        rect=(0, 0, 1920, 1080), is_topmost=False, is_known_conflict=True, occupies_top_edge=False,
    )
    fullscreen_nv = OverlayWindowInfo(
        hwnd=2, process="NVIDIA Overlay.exe", title="NVIDIA GeForce Overlay",
        rect=(0, 0, 1920, 1080), is_topmost=False, is_known_conflict=True, occupies_top_edge=False,
    )
    focusd_top = OverlayWindowInfo(
        hwnd=3, process="focusd-island.exe", title="fly-island",
        rect=(445, 0, 1265, 460), is_topmost=True, is_known_conflict=True, occupies_top_edge=True,
    )
    piggy_br = OverlayWindowInfo(
        hwnd=4, process="AntigravityAura.exe", title="AntigravityAuraPiggy",
        rect=(1700, 820, 1890, 1000), is_topmost=False, is_known_conflict=True, occupies_top_edge=False,
    )
    x, y, slot = compute_safe_dock_position(screen, orb, [fullscreen_aura, fullscreen_nv, focusd_top, piggy_br])
    assert slot == "right_middle"
    assert not rects_intersect((x, y, x + orb[0], y + orb[1]), piggy_br.rect, margin=12)

    # If right_middle is occupied too, bottom_right is ALSO blocked by piggy_br -> skips to left_middle
    right_mid_blocker = (1700, 420, 1910, 620)
    _x2, _y2, slot2 = compute_safe_dock_position(
        screen, orb, [fullscreen_aura, fullscreen_nv, focusd_top, piggy_br, right_mid_blocker]
    )
    assert slot2 == "left_middle"


def test_is_viewport_non_blank_ignores_high_dpi_chrome_and_top_island() -> None:
    from jarvis.gui_agent.sensing.screen_sensor import is_viewport_non_blank

    # Simulate 2560x1600 150%-DPI Edge blank white page with dark tab bar / focusd-island in top 140px
    blank_with_chrome = Image.new("RGB", (2560, 1600), (255, 255, 255))
    for y in range(0, 140):
        for x in range(0, 2560, 4):
            blank_with_chrome.putpixel((x, y), (30, 34, 42))
    non_blank, ratio = is_viewport_non_blank(blank_with_chrome)
    assert non_blank is False
    assert ratio < 0.01


def test_compute_safe_dock_position_avoids_top_and_occupied_edges() -> None:
    screen = (0, 0, 1920, 1080)
    orb = (160, 160)
    fly_top = OverlayWindowInfo(
        hwnd=101,
        process="fly-island.exe",
        title="fly-island",
        rect=(660, 0, 1260, 64),
        is_topmost=True,
        is_known_conflict=True,
        occupies_top_edge=True,
    )
    x, y, slot = compute_safe_dock_position(screen, orb, [fly_top])
    assert slot == "right_middle"
    assert not rects_intersect((x, y, x + orb[0], y + orb[1]), fly_top.rect, margin=12)

    # Occupy right_middle -> falls back to bottom_right
    right_blocker = (1700, 400, 1920, 660)
    _x2, _y2, slot2 = compute_safe_dock_position(screen, orb, [fly_top, right_blocker])
    assert slot2 == "bottom_right"

    # Occupy right_middle AND bottom_right -> falls back to left_middle
    bottom_right_blocker = (1700, 800, 1920, 1080)
    _x3, _y3, slot3 = compute_safe_dock_position(screen, orb, [fly_top, right_blocker, bottom_right_blocker])
    assert slot3 == "left_middle"

    # Saved position respected when clear, ignored when colliding with overlay
    sx, sy, slot_saved = compute_safe_dock_position(screen, orb, [fly_top], saved_pos=(300, 300))
    assert (sx, sy, slot_saved) == (300, 300, "saved")
    _cx, _cy, slot_collided = compute_safe_dock_position(screen, orb, [fly_top], saved_pos=(700, 10))
    assert slot_collided == "right_middle"

    report = format_overlay_scan_report([fly_top])
    assert "fly-island.exe" in report
    assert "已知冲突浮窗" in report


def test_overlay_temp_hide_guard_records_and_restores() -> None:
    guard = OverlayTempHideGuard()
    calls: list[tuple[int, int]] = []
    fake_user32 = SimpleNamespace(
        IsWindow=lambda h: True,
        ShowWindow=lambda h, cmd: calls.append((int(h), int(cmd))),
    )
    fake_windll = SimpleNamespace(user32=fake_user32)
    with patch.object(sys, "platform", "win32"), patch("ctypes.windll", fake_windll, create=True):
        assert guard.hide_overlay(555, "fly-island.exe") is True
        assert guard.hidden_count == 1
        restored = guard.restore_all()
        assert restored == ["fly-island.exe"]
        assert guard.hidden_count == 0
    assert calls == [(555, 0), (555, 4)]


def test_probe_hotkey_conflicts_and_partial_thread_failure() -> None:
    def _fake_reg(_hwnd, hid, _mods, vk):
        # Simulate Ctrl+Alt+Q (vk=ord('Q')) occupied, Ctrl+Alt+H free
        return 0 if vk == ord("Q") else 1

    fake_user32 = SimpleNamespace(
        RegisterHotKey=_fake_reg,
        UnregisterHotKey=lambda _hwnd, _hid: 1,
    )
    fake_windll = SimpleNamespace(user32=fake_user32)
    with patch.object(sys, "platform", "win32"), patch("ctypes.windll", fake_windll, create=True):
        res = probe_hotkey_conflicts({"急停热键": "Ctrl+Alt+Q", "开关界面热键": "Ctrl+Alt+H"})
    by_label = {r["label"]: r for r in res}
    assert by_label["急停热键"]["available"] is False
    assert "Ctrl+Alt+Q 快捷键已被其他程序占用，请换一个" in str(by_label["急停热键"]["message"])
    assert by_label["开关界面热键"]["available"] is True

    warnings: list[str] = []
    hk_thread = Win32GlobalHotkeyThread(on_warning=warnings.append)
    hk_thread._specs = {
        1: ("Ctrl+Alt+Q", 0, ord("Q"), lambda: None),
        2: ("Ctrl+Alt+H", 0, ord("H"), lambda: None),
    }

    def _fake_start_loop():
        hk_thread._registered_ids = {2}
        hk_thread._failed_specs = ["Ctrl+Alt+Q"]
        hk_thread._ready.set()

    with patch.object(sys, "platform", "win32"), patch.object(hk_thread, "_run_loop", side_effect=_fake_start_loop):
        reg = hk_thread.start(timeout=1.0)
    assert reg == ["Ctrl+Alt+H"]
    assert any("Ctrl+Alt+Q 快捷键已被其他程序占用，请换一个" in w for w in warnings)


def test_window_avoidance_events_and_diagonal_position() -> None:
    pos = compute_avoidance_position(
        (0, 0, 1920, 1080),
        (160, 160),
        (100, 100, 500, 400),
        margin_px=120,
    )
    assert pos is not None
    orb_box = (pos[0], pos[1], pos[0] + 160, pos[1] + 160)
    assert not rects_intersect(orb_box, (100, 100, 500, 400), margin=120)
    # Target is top-left -> orb moves to bottom-right
    assert pos[0] > 1200 and pos[1] > 700

    bus = EventBus()
    emitted: list[dict] = []
    bus.subscribe(EventType.GUI_SELF_WINDOW_MODE, lambda ev: emitted.append(ev.payload))

    ctrl_demo = SelfWindowAvoidanceController(events=bus, demo_test_mode=True)
    assert ctrl_demo.begin_task(target_rect=(100, 100, 500, 400), screen_rect=(0, 0, 1920, 1080)) == "hidden"
    ctrl_demo.end_task()
    assert [e["mode"] for e in emitted] == ["hidden", "restore"]

    emitted.clear()
    ctrl_orb = SelfWindowAvoidanceController(events=bus, margin_px=120, demo_test_mode=False)
    assert ctrl_orb.begin_task(target_rect=(100, 100, 500, 400), screen_rect=(0, 0, 1920, 1080)) == "collapsed_orb"
    ctrl_orb.end_task()
    assert emitted[0]["mode"] == "collapsed_orb"
    assert emitted[0]["margin_px"] == 120
    assert emitted[0]["suggested_pos"] is not None
    assert emitted[1]["mode"] == "restore"


def test_overlay_occlusion_scroll_then_confirm_hide_and_restore() -> None:
    desktop = MagicMock()
    desktop.mouse_action.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(
        hwnd=100, title="Microsoft Edge", process="msedge.exe", rect=(0, 0, 1200, 800)
    )
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.check_sensitive_input_context.return_value = (False, "")
    sensor.find_uia_element.return_value = UIElementInfo(
        name="搜索按钮", control_type="ButtonControl", rect=(800, 20, 900, 60)
    )
    sensor.observe.return_value = ScreenObservation(
        active_window=WindowMeta(hwnd=100, title="Microsoft Edge", process="msedge.exe", rect=(0, 0, 1200, 800))
    )

    executor = ActionExecutor(
        desktop=desktop,
        sensor=sensor,
        browser=MagicMock(),
        chat=MagicMock(active_draft=None),
        video=MagicMock(),
        files=MagicMock(),
        whitelist=AppWhitelistGuard(["edge"]),
        emergency_stop=EmergencyStopController(),
        known_conflict_overlays=["fly-island.exe"],
    )

    # Case A: Always occluded by fly-island.exe -> tries scroll once, then asks confirm (no blind click!)
    with patch.object(executor, "inspect_point_occlusion", return_value=(True, 999, "fly-island.exe", "fly-island")):
        res = asyncio.run(executor.execute(GUIAction(action=ActionType.CLICK, by="text", value="搜索按钮"), ExecutionContext()))
    assert res.ok is False
    assert res.needs_confirm is True
    assert res.method_used == "overlay_occlusion_confirm"
    assert res.confirm_prompt == "目标被 fly-island.exe 挡住了，要不要我临时隐藏它？"
    assert res.data["occluding_hwnd"] == 999
    assert desktop.mouse_action.call_args_list[0][0][0] == "scroll"

    # Case B: Scroll clears occlusion -> clicks without asking
    desktop.mouse_action.reset_mock()
    with patch.object(
        executor,
        "inspect_point_occlusion",
        side_effect=[
            (True, 999, "fly-island.exe", "fly-island"),
            (False, 0, "", ""),
        ],
    ):
        res2 = asyncio.run(executor.execute(GUIAction(action=ActionType.CLICK, by="text", value="搜索按钮"), ExecutionContext()))
    assert res2.ok is True
    assert res2.method_used == "uia_click"

    # Case C: Through GUITaskManager, approving "临时隐藏" hides hwnd 999 and restores it in finally!
    cfg = AppConfig()
    cfg.gui_agent.mouse_takeover_enabled = False
    mgr = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=desktop,
        sensor=sensor,
        executor=executor,
    )
    hide_calls: list[str] = []
    with (
        patch.object(mgr.overlay_hide_guard, "hide_overlay", side_effect=lambda h, p: (hide_calls.append(f"hide:{h}:{p}") or True)),
        patch.object(mgr.overlay_hide_guard, "restore_all", side_effect=lambda: (hide_calls.append("restore") or ["fly-island.exe"])),
        patch.object(executor, "inspect_point_occlusion", return_value=(True, 999, "fly-island.exe", "fly-island")),
    ):
        plan = ActionPlan(goal="点搜索按钮", steps=[GUIAction(action=ActionType.CLICK, by="text", value="搜索按钮")], source="deterministic")
        prompt = asyncio.run(mgr._run_steps_plan(plan))
        assert "目标被 fly-island.exe 挡住了" in prompt
        assert mgr._pending_overlay_hide == (999, "fly-island.exe")
        hide_calls.clear()
        with patch.object(executor, "inspect_point_occlusion", return_value=(False, 0, "", "")):
            reply = asyncio.run(mgr.handle_user_input("临时隐藏"))
        assert "已点击搜索按钮" in reply
        assert hide_calls[0] == "hide:999:fly-island.exe"
        assert "restore" in hide_calls


def test_match_contact_strict_and_ambiguous_stops_without_enter() -> None:
    hit, ambig = match_contact_strict("我的电脑", ["我的电脑", "我的电脑（备份）"])
    assert hit == "我的电脑"
    assert ambig == ["我的电脑"]

    hit2, ambig2 = match_contact_strict("张三", ["张三（同事）", "张三（高中）"])
    assert hit2 is None
    assert ambig2 == ["张三（同事）", "张三（高中）"]

    # Unique remark-free fallback when no exact match
    hit3, _ = match_contact_strict("我的", ["我的电脑", "我的电脑（备份）"])
    assert hit3 == "我的电脑"

    desktop = MagicMock()
    desktop.find_window.return_value = WindowMeta(hwnd=222, title="QQ", process="QQ.exe", rect=(0, 0, 800, 600))
    desktop.focus_window.return_value = (True, "ok")
    desktop.list_windows.return_value = []
    sensor = MagicMock()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.read_uia_controls.return_value = [
        UIElementInfo(name="张三（同事）", control_type="ListItemControl", rect=(10, 100, 200, 140)),
        UIElementInfo(name="张三（高中）", control_type="ListItemControl", rect=(10, 150, 200, 190)),
    ]
    adapter = ChatAdapter(desktop=desktop, launcher=MagicMock(), sensor=sensor)
    with (
        patch("jarvis.gui_agent.executor.chat_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch.object(adapter, "_verify_search_box_focused", return_value=(True, "ok")),
    ):
        res = asyncio.run(adapter.draft_message("QQ", "张三", "晚上吃饭"))
    assert res.ok is False
    assert res.needs_confirm is True
    assert res.error == "联系人匹配不唯一"
    assert "张三（同事）" in res.confirm_prompt
    assert "张三（高中）" in res.confirm_prompt
    sent_keys = [c[0][0] for c in desktop.send_hotkey.call_args_list]
    assert "enter" not in sent_keys


def test_browser_open_url_refocuses_on_foreground_drift() -> None:
    desktop = MagicMock()
    edge_win = WindowMeta(hwnd=111, title="新标签页 - Microsoft Edge", process="msedge.exe", rect=(0, 0, 1200, 800))
    desktop.list_windows.return_value = [edge_win]
    desktop.find_window.return_value = edge_win
    desktop.focus_window.return_value = (True, "ok")

    sensor = MagicMock()
    seq = [
        WindowMeta(hwnd=111, title="新标签页 - Microsoft Edge", process="msedge.exe", rect=(0, 0, 1200, 800)),  # initial_title
        WindowMeta(hwnd=999, title="Antigravity", process="Antigravity.exe", rect=(0, 0, 1200, 800)),  # drifted!
        WindowMeta(hwnd=111, title="vivo手机 - 抖音搜索 - Microsoft Edge", process="msedge.exe", rect=(0, 0, 1200, 800)),  # after refocus
        WindowMeta(hwnd=111, title="vivo手机 - 抖音搜索 - Microsoft Edge", process="msedge.exe", rect=(0, 0, 1200, 800)),  # final active
    ]
    sensor.get_active_window_meta.side_effect = seq
    # Non-blank checkerboard image
    img = Image.new("RGB", (400, 300), (20, 20, 20))
    for x in range(0, 400, 20):
        for y in range(0, 300, 20):
            img.putpixel((x, y), (240, 120, 40))
    sensor.capture_screen_pil.return_value = img
    sensor.read_uia_controls.return_value = [
        UIElementInfo(name=f"item{i}", control_type="ButtonControl") for i in range(4)
    ]

    adapter = BrowserAdapter(desktop=desktop, cdp=MagicMock(), sensor=sensor, default_mode="daily")
    with (
        patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", return_value=""),
        patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", return_value=True),
        patch("jarvis.gui_agent.executor.browser_adapter.read_browser_address_url", return_value="https://www.douyin.com/search/vivo"),
        patch("jarvis.gui_agent.executor.browser_adapter.is_viewport_non_blank", return_value=(True, 0.45)),
        patch("ctypes.windll.user32.IsWindow", return_value=1),
    ):
        res = asyncio.run(adapter.open_url("douyin", search_query="vivo"))
    assert res.ok is True
    assert desktop.focus_window.call_count >= 2


def test_screen_sensor_generic_uia_wrappers_trigger_ocr_fallback() -> None:
    sensor = ScreenSensor(desktop=MagicMock())
    tk_win = WindowMeta(hwnd=333, title="账号中心", process="python.exe", rect=(100, 100, 420, 230))
    fake_img = Image.new("RGB", (320, 130), (245, 245, 245))
    fake_ocr_line = SimpleNamespace(text="请输入密码")

    # Simulate UIA returning ONLY generic wrappers / OS title-bar chrome controls
    generic_ctrls = [
        UIElementInfo(name="Window", control_type="WindowControl"),
        UIElementInfo(name="账号中心", control_type="WindowControl"),
        UIElementInfo(name="系统", control_type="MenuBarControl"),
        UIElementInfo(name="最小化", control_type="ButtonControl"),
        UIElementInfo(name="最大化", control_type="ButtonControl"),
        UIElementInfo(name="关闭", control_type="ButtonControl"),
        UIElementInfo(name="系统", control_type="MenuItemControl"),
        UIElementInfo(name="TkChild", control_type="PaneControl"),
    ]
    fake_auto = types.ModuleType("uiautomation")
    fake_auto.GetFocusedControl = lambda: None  # type: ignore[attr-defined]

    with (
        patch.object(sys, "platform", "win32"),
        patch.object(sensor, "check_sensitive_block", return_value=(False, "")),
        patch.object(sensor, "read_uia_controls", return_value=generic_ctrls),
        patch.object(sensor, "capture_screen_pil", return_value=fake_img),
        patch("jarvis.gui_agent.sensing.screen_sensor.read_browser_address_url", return_value=""),
        patch("jarvis.gui_agent.sensing.screen_sensor.ocr_pil_image", return_value=[fake_ocr_line]),
        patch("ctypes.windll.user32.IsWindow", return_value=1),
        patch.dict(sys.modules, {"uiautomation": fake_auto}),
    ):
        blocked, reason = sensor.check_sensitive_input_context(active=tk_win)
    assert blocked is True
    assert "密码" in reason


def test_case5_20s_timeout_distinguishes_slow_vs_blocked(tmp_path) -> None:
    from jarvis.gui_agent.executor.browser_adapter import (
        OPEN_URL_WAIT_TIMEOUT_S,
        classify_load_timeout_reason,
    )

    assert OPEN_URL_WAIT_TIMEOUT_S == 20.0

    cat_slow, detail_slow = classify_load_timeout_reason(
        "https://www.douyin.com/search/vivo",
        "douyin.com/search/vivo",
        content_ok=False,
    )
    assert cat_slow == "页面慢"
    assert "20秒" in detail_slow

    cat_blk_url, _ = classify_load_timeout_reason(
        "https://www.douyin.com/verify",
        "安全验证",
        content_ok=False,
    )
    assert cat_blk_url == "页面被拦"

    cat_blk_ocr, _ = classify_load_timeout_reason(
        "https://www.douyin.com/search/vivo",
        "douyin.com/search/vivo",
        ocr_texts=["请完成滑块验证"],
        content_ok=False,
    )
    assert cat_blk_ocr == "页面被拦"

    blank = Image.new("RGB", (640, 480), (255, 255, 255))
    desktop = MagicMock()
    desktop.list_windows.return_value = [
        MagicMock(hwnd=111, title="douyin.com/search/vivo", process="msedge.exe", minimized=False, area=800000)
    ]
    desktop.focus_window.return_value = (True, "ok")
    desktop.send_hotkey.return_value = (True, "ok")

    for title, expected_cat in [("douyin.com/search/vivo", "页面慢"), ("安全验证 - 请登录", "页面被拦")]:
        sensor = MagicMock()
        sensor.screenshot_dir = tmp_path / "shots"
        sensor.check_sensitive_block.return_value = (False, "")
        sensor.get_active_window_meta.side_effect = [
            WindowMeta(hwnd=111, title="新标签页", process="msedge.exe", rect=(0, 0, 640, 480)),
            WindowMeta(hwnd=111, title=title, process="msedge.exe", rect=(0, 0, 640, 480)),
            WindowMeta(hwnd=111, title=title, process="msedge.exe", rect=(0, 0, 640, 480)),
            WindowMeta(hwnd=111, title=title, process="msedge.exe", rect=(0, 0, 640, 480)),
        ]
        sensor.capture_screen_pil.return_value = blank
        adapter = BrowserAdapter(desktop, MagicMock(), sensor, default_mode="daily")
        with (
            patch("jarvis.gui_agent.executor.browser_adapter._win32_get_clipboard", return_value=""),
            patch("jarvis.gui_agent.executor.browser_adapter._win32_set_clipboard", return_value=True),
            patch("jarvis.gui_agent.executor.browser_adapter.DEFAULT_WAIT_TIMEOUT_S", 0.25),
        ):
            res = asyncio.run(adapter.open_url("抖音", search_query="vivo"))
        assert res.ok is False
        assert res.data["timeout_category"] == expected_cat
        assert f"【{expected_cat}】" in res.error
