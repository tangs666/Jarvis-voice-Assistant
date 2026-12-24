"""Tests for Module 1 (v7.0): Config, StateMachine, Events, Models, EnvCheck, and Narrator."""

from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest

from jarvis.config import AppConfig, load_config
from jarvis.core.events import EventType
from jarvis.core.state import JarvisState, StateMachine
from jarvis.gui_agent import (
    ActionType,
    GUIAction,
    GUINarrator,
    SlowProgressWatchdog,
    run_startup_self_check,
)
from jarvis.gui_agent.env_check import detect_perception_backends, has_graphical_session


def test_gui_agent_config_defaults_and_env_override() -> None:
    cfg = AppConfig()
    g = cfg.gui_agent
    assert g.startup_mode == "manual"
    assert g.browser_mode == "daily"
    assert g.emergency_stop_hotkey == "Ctrl+Alt+Q"
    assert g.confirm_before_send is True
    assert g.max_retries_per_step == 2
    assert g.max_task_queue == 3
    assert g.slow_progress_seconds == 8.0
    assert "微信" in g.allowed_apps
    assert "qq" in g.allowed_apps
    assert "抖音" in g.allowed_apps
    assert "快手" in g.allowed_apps

    loaded = load_config(
        environ={
            "JARVIS_STARTUP_MODE": "listen",
            "JARVIS_EMERGENCY_HOTKEY": "Ctrl+Alt+X",
            "JARVIS_BROWSER_MODE": "managed",
        }
    )
    assert loaded.gui_agent.startup_mode == "listen"
    assert loaded.gui_agent.emergency_stop_hotkey == "Ctrl+Alt+X"
    assert loaded.gui_agent.browser_mode == "managed"


def test_explicit_state_machine_and_events() -> None:
    sm = StateMachine()
    assert sm.state == JarvisState.IDLE

    sm.transition(JarvisState.EXECUTING, "打开微信")
    assert sm.state == JarvisState.EXECUTING
    assert sm.state.label == "EXECUTING"

    sm.transition(JarvisState.AWAITING_CONFIRM, "确认发送")
    assert sm.state == JarvisState.AWAITING_CONFIRM
    assert sm.state.label == "CONFIRM"

    sm.transition(JarvisState.PAUSED_TAKEOVER, "用户接管")
    assert sm.state == JarvisState.PAUSED_TAKEOVER
    assert sm.state.label == "PAUSED"

    sm.transition(JarvisState.IDLE)
    assert sm.state == JarvisState.IDLE

    for ev_name in (
        "GUI_TASK_STARTED",
        "GUI_STEP_PROGRESS",
        "GUI_STEP_DONE",
        "GUI_TASK_PAUSED",
        "GUI_TASK_COMPLETED",
        "GUI_REPLAY_READY",
    ):
        assert hasattr(EventType, ev_name)


def test_gui_action_isomorphic_primitives_strict_json() -> None:
    core_samples = [
        {"action": "open_app", "target": "WeChat"},
        {"action": "focus_window", "match": "微信"},
        {"action": "click", "by": "text", "value": "搜索", "anchor": "wx_main"},
        {"action": "type", "text": "晚上一起吃饭", "method": "clipboard"},
        {"action": "hotkey", "keys": ["ctrl", "f"]},
        {"action": "scroll", "direction": "down", "amount": 3},
        {"action": "wait", "until": "window_title_contains", "value": "张三"},
        {"action": "speak", "text": "文字已填好，等你确认"},
        {"action": "ask_user", "question": "要发送吗？", "options": ["发送", "取消"]},
    ]
    for raw in core_samples:
        act = GUIAction.from_json_dict(raw)
        compact = act.to_compact_dict()
        assert compact["action"] == raw["action"]

    # Domain extensions
    a_url = GUIAction.from_json_dict({"action": "open_url", "url": "https://www.bilibili.com/"})
    assert a_url.action == ActionType.OPEN_URL
    a_swipe = GUIAction.from_json_dict({"action": "video_swipe", "direction": "down", "amount": 2})
    assert a_swipe.amount == 2

    with pytest.raises(ValueError):
        GUIAction.from_json_dict({"target": "missing_action"})


def test_env_check_real_windows_and_no_heavy_imports() -> None:
    cfg = AppConfig()
    report = run_startup_self_check(cfg)
    assert report.platform == sys.platform
    assert report.has_gui_session is True
    assert "实际 OCR 后端" in report.summary_line
    if sys.platform == "win32":
        assert report.platform_supported is True
        assert report.backends["uia"] is True
        assert report.backends["clipboard"] is True
        assert report.backends["mss"] is True
        assert report.backends["websockets"] is True
        assert report.backends["winrt"] is True

    # Crucial lazy-import rule: heavy optional libraries must NOT be imported at startup check
    for heavy in ("paddleocr", "pytesseract", "pyautogui", "cv2"):
        assert heavy not in sys.modules, f"{heavy} should not be imported during env_check!"

    probe = detect_perception_backends(cfg.gui_agent.ocr_backends)
    assert probe["chain"][0] == "uia"


def test_env_check_headless_ssh_detection() -> None:
    with (
        patch("jarvis.gui_agent.env_check.sys.platform", "linux"),
        patch.dict("os.environ", {"SSH_CONNECTION": "1.2.3.4 22 5.6.7.8 22"}, clear=True),
    ):
        ok, msg = has_graphical_session()
        assert ok is False
        assert msg == "当前没有桌面会话，无法执行GUI操作"


async def test_narrator_minimalist_rules_and_high_risk_exception() -> None:
    spoken: list[str] = []
    sm = StateMachine()
    narr = GUINarrator(sm, speak_fn=spoken.append)

    assert narr.is_minimalist_mode() is False

    # Entering start switches state machine explicitly to EXECUTING
    s1 = narr.announce_start("好的，我来帮你打开微信并准备发消息，请稍等一下啊")
    assert sm.state == JarvisState.EXECUTING
    assert narr.is_minimalist_mode() is True
    assert len(s1) <= 15
    assert "好的" not in s1 and "请稍等" not in s1

    # Progress strips filler and clamps to <=15 chars
    p1 = narr.announce_progress("嘻嘻已找到张三的聊天窗口准备开始输入文字啦")
    assert len(p1) <= 15
    assert "嘻嘻" not in p1

    # HIGH-RISK CONFIRMATION exits minimalist truncation and preserves full sentence!
    confirm_msg = "准备给微信里的张三发送消息：晚上七点一起在老地方吃饭，确认发送吗？"
    assert len(confirm_msg) > 15
    c1 = narr.announce_high_risk_confirm(confirm_msg)
    assert sm.state == JarvisState.AWAITING_CONFIRM
    assert c1 == confirm_msg

    # Done clamps to <=40 chars and restores IDLE
    d1 = narr.announce_done("请稍等，" + "完成" * 25)
    assert len(d1) <= 40
    assert sm.state == JarvisState.IDLE
    assert narr.is_minimalist_mode() is False

    # Slow-progress watchdog fires once if no progress
    narr.announce_start("打开抖音")
    wd = SlowProgressWatchdog(narr, timeout_seconds=0.08)
    wd.start()
    await asyncio.sleep(0.18)
    wd.stop()
    assert any("还在处理，界面比较慢" in x for x in spoken)
