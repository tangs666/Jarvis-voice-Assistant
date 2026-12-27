"""Tests for v8.0 real QQNT Electron chat fixes:
1. Blue/green rounded Send button pill detector (ignoring outer colored window border!).
2. Opaque-UIA 3-stage contact selection (Stage 0 active header, Stage 1 sidebar OCR click, Stage 2 search box OCR click + result click + ambiguous stop).
3. ActionPlanner deterministic parsing for '选中我的手机发送你真帅' and '打开QQ，选中我的手机，发送你真帅'.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image, ImageDraw

from jarvis.gui_agent.executor.chat_adapter import ChatAdapter
from jarvis.gui_agent.models import ActionType, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner
from jarvis.os_control.sky_context import _detect_send_button_pill, verify_input_box_contains


def _make_qqnt_image(*, pill_color=(0, 153, 255), border_color=(0, 153, 255)) -> Image.Image:
    w, h = 1280, 900
    img = Image.new("RGB", (w, h), (242, 242, 242))
    draw = ImageDraw.Draw(img)
    # Outer blue window resize border (must be ignored!)
    draw.rectangle([0, 0, w - 1, h - 1], outline=border_color, width=6)
    # Bottom-right rounded Send pill
    draw.rounded_rectangle([1070, 810, 1210, 858], radius=10, fill=pill_color)
    # Light-blue dimmed text inside pill
    draw.text((1115, 825), "Send", fill=(180, 225, 255))
    return img


def test_detect_send_button_pill_qqnt_blue_and_wechat_green() -> None:
    qq_img = _make_qqnt_image(pill_color=(0, 153, 255), border_color=(0, 153, 255))
    hit_qq = _detect_send_button_pill(qq_img, (100, 50, 1380, 950), scale=(1.0, 1.0))
    assert hit_qq is not None
    send_xy, input_xy = hit_qq
    # Screen coordinates: pill center around (100+1140, 50+834) = (1240, 884)
    assert 1225 <= send_xy[0] <= 1255
    assert 870 <= send_xy[1] <= 898
    assert input_xy[0] < send_xy[0] - 100
    assert input_xy[1] < send_xy[1] - 50

    wx_img = _make_qqnt_image(pill_color=(7, 193, 96), border_color=(200, 200, 200))
    hit_wx = _detect_send_button_pill(wx_img, (0, 0, 1280, 900), scale=(1.0, 1.0))
    assert hit_wx is not None
    assert 1125 <= hit_wx[0][0] <= 1155
    assert 820 <= hit_wx[0][1] <= 848

    # Blank window with only blue border must return None
    blank = Image.new("RGB", (1280, 900), (245, 245, 245))
    ImageDraw.Draw(blank).rectangle([0, 0, 1279, 899], outline=(0, 153, 255), width=6)
    assert _detect_send_button_pill(blank, (0, 0, 1280, 900), scale=(1.0, 1.0)) is None


def test_planner_contact_selection_with_and_without_app_name() -> None:
    planner = ActionPlanner()

    p1 = planner.parse_fast_plan("打开QQ，选中我的手机，发送你真帅")
    assert p1 is not None
    assert p1.steps[0].action == ActionType.CHAT_DRAFT
    assert p1.steps[0].app == "qq"
    assert p1.steps[0].contact == "我的手机"
    assert p1.steps[0].text == "你真帅"

    p2 = planner.parse_fast_plan("选中我的手机发送你真帅")
    assert p2 is not None
    assert p2.steps[0].action == ActionType.CHAT_DRAFT
    assert p2.steps[0].contact == "我的手机"
    assert p2.steps[0].text == "你真帅"


async def test_opaque_uia_contact_selection_stages() -> None:
    desktop = MagicMock()
    desktop.find_window.return_value = WindowMeta(hwnd=999, title="QQ", process="QQ.exe", rect=(100, 0, 1380, 900))
    desktop.focus_window.return_value = (True, "ok")
    desktop.mouse_action.return_value = (True, "ok")
    desktop.send_hotkey.return_value = (True, "ok")

    sensor = MagicMock()
    sensor.read_uia_controls.return_value = [
        SimpleNamespace(name="QQ", control_type="WindowControl", rect=(100, 0, 1380, 900)),
        SimpleNamespace(name="QQ", control_type="PaneControl", rect=(100, 0, 1380, 900)),
    ]
    adapter = ChatAdapter(desktop, MagicMock(), sensor)

    # Stage 0: Active header already matches '我的手机' -> zero search clicks!
    with (
        patch.object(adapter, "_is_real_hwnd", return_value=True),
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window") as mock_insp,
    ):
        mock_insp.return_value = MagicMock(chat_partner="我的手机", input_box_xy=(900, 760), send_button_xy=(1200, 830))
        ok, hit, ambig, _err = await adapter._select_contact_opaque_uia(
            desktop.find_window.return_value,
            MagicMock(label="QQ"),
            "我的手机",
        )
    assert ok is True and hit == "我的手机" and ambig == []
    desktop.mouse_action.assert_not_called()

    # Stage 1: Header differs, visible sidebar contains '我的手机' -> click it directly!
    with (
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window") as mock_insp,
        patch("jarvis.gui_agent.executor.chat_adapter.find_sidebar_contact_ocr", return_value=[("我的手机", (260, 320)), ("群聊", (260, 400))]),
    ):
        mock_insp.side_effect = [
            MagicMock(chat_partner="其他群", is_login_window=False),
            MagicMock(chat_partner="我的手机", input_box_xy=(900, 760), is_login_window=False),
        ]
        ok, hit, ambig, _err = await adapter._select_contact_opaque_uia(
            desktop.find_window.return_value,
            MagicMock(label="QQ"),
            "我的手机",
        )
    assert ok is True and hit == "我的手机" and ambig == []
    desktop.mouse_action.assert_called_with("click", x=260, y=320)

    # Stage 2: Not in sidebar -> click search box, paste, click dropdown result; ambiguous stops!
    desktop.mouse_action.reset_mock()
    with (
        patch("jarvis.gui_agent.executor.chat_adapter.inspect_chat_window") as mock_insp,
        patch("jarvis.gui_agent.executor.chat_adapter.find_chat_search_box_ocr", return_value=(220, 95)),
        patch("jarvis.gui_agent.executor.chat_adapter._win32_set_clipboard", return_value=True),
        patch(
            "jarvis.gui_agent.executor.chat_adapter.find_sidebar_contact_ocr",
            side_effect=[
                [("无关群", (260, 320))],  # Stage 1 miss
                [("张三（同学）", (280, 200)), ("张三（同事）", (280, 260))],  # Stage 2 ambiguous
            ],
        ),
    ):
        mock_insp.side_effect = [
            MagicMock(chat_partner="其他群", is_login_window=False),
            MagicMock(chat_partner="我的手机", input_box_xy=(900, 760), is_login_window=False),
        ]
        ok, hit, ambig, _err = await adapter._select_contact_opaque_uia(
            desktop.find_window.return_value,
            MagicMock(label="QQ"),
            "张三",
        )
    assert ok is False and hit is None and len(ambig) == 2
    desktop.mouse_action.assert_called_with("click", x=220, y=95)
    assert "escape" in [c.args[0] for c in desktop.send_hotkey.call_args_list]
