"""Tests for Candy (糖果) Mark XCIX v6.2: Sky-class WinRT OCR chat context, multi-turn pending memory & anti-hallucination guard."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from jarvis import __version__
from jarvis.config import AppConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.llm.base import LLMProvider, StreamChunk
from jarvis.memory.store import MemoryStore
from jarvis.os_control.action_router import PendingChatAction, parse_direct_action, parse_followup_action
from jarvis.os_control.desktop import ChatActionResult
from jarvis.os_control.sky_context import (
    LastExternalWindowTracker,
    OCRLine,
    _parse_chat_context_from_ocr,
    text_matches_expected,
)
from jarvis.os_control.windows import AppLauncher
from jarvis.tools.desktop_browser_tools import register_desktop_browser_tools
from jarvis.tools.registry import ToolRegistry


def test_version_is_620() -> None:
    assert tuple(int(x) for x in __version__.split(".")[:3]) >= (6, 2, 0)


def test_sky_ocr_chat_context_parser_and_text_matcher() -> None:
    rect = (800, 0, 1700, 1000)
    bottom_lines = [
        OCRLine(text="发送(S)", x=760, y=220, w=90, h=42),
    ]
    header_lines = [
        OCRLine(text="QQ", x=10, y=10, w=40, h=24),
        OCRLine(text="张三", x=40, y=28, w=70, h=30),
    ]
    ctx = _parse_chat_context_from_ocr(
        "QQ",
        12345,
        rect,
        bottom_lines,
        bottom_origin=(1025, 790),
        header_lines=header_lines,
        scale=(1.5, 1.5),
    )
    assert ctx.has_open_chat is True
    assert ctx.chat_partner == "张三"
    assert ctx.send_button_xy is not None
    assert ctx.input_box_xy is not None
    # Input box must lie ABOVE the send button
    assert ctx.input_box_xy[1] < ctx.send_button_xy[1]
    assert rect[0] < ctx.input_box_xy[0] < rect[2]

    # Without a send button -> has_open_chat is False
    empty_ctx = _parse_chat_context_from_ocr("QQ", 12345, rect, [], (1025, 790), header_lines, scale=(1.5, 1.5))
    assert empty_ctx.has_open_chat is False
    assert empty_ctx.input_box_xy is None

    assert text_matches_expected("晚上一起吃饭吧", "晚上吃饭") is True
    assert text_matches_expected("完全无关的文字", "晚上吃饭") is False


def test_last_external_window_tracker_ignores_jarvis() -> None:
    tr = LastExternalWindowTracker()
    tr.record("QQ", "QQ.exe", 111)
    tr.record("J.A.R.V.I.S. Mark XCIX", "python.exe", 222)
    last = tr.latest()
    assert last is not None and last["title"] == "QQ" and last["hwnd"] == 111


def test_parse_direct_action_current_chat_and_inspect() -> None:
    launcher = AppLauncher()

    # Sky active-chat query
    q1 = parse_direct_action("现在QQ里是谁的聊天框？", launcher)
    assert q1 is not None and q1.tool == "inspect_active_chat" and q1.arguments["app"] == "qq"

    # Draft-only without contact name
    d1 = parse_direct_action("帮我在QQ里发一个信息，把「你好」输入在聊天框里但是不发送，由我来发送", launcher)
    assert d1 is not None and d1.tool == "send_chat_message"
    assert d1.arguments == {"app": "qq", "contact": "", "message": "你好", "auto_send": False}

    d2 = parse_direct_action("在QQ聊天框里输入晚上吃饭，不要发送", launcher)
    assert d2 is not None and d2.tool == "send_chat_message"
    assert d2.arguments == {"app": "qq", "contact": "", "message": "晚上吃饭", "auto_send": False}

    d3 = parse_direct_action("把「我马上到」输入到QQ聊天框里不发送", launcher)
    assert d3 is not None and d3.tool == "send_chat_message"
    assert d3.arguments == {"app": "qq", "contact": "", "message": "我马上到", "auto_send": False}

    # Multi-turn follow-up resolution
    pending = PendingChatAction(app="qq", contact="", message="晚上吃饭", auto_send=False)
    f1 = parse_followup_action("是张三的聊天框", pending)
    assert f1 is not None and f1.tool == "send_chat_message"
    assert f1.arguments == {"app": "qq", "contact": "张三", "message": "晚上吃饭", "auto_send": False}

    f_cancel = parse_followup_action("算了", pending)
    assert f_cancel is not None and f_cancel.tool == "__cancel_pending__"

    # Draft confirmation follow-up
    pending_confirm = PendingChatAction(app="qq", contact="张三", message="晚上吃饭", auto_send=False, awaiting_send_confirm=True)
    f_send = parse_followup_action("帮我发出去", pending_confirm)
    assert f_send is not None and f_send.arguments["auto_send"] is True


class _FakeSmartDesktop:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, bool]] = []

    async def send_chat_message_detailed(
        self,
        app: str,
        contact: str,
        message: str,
        *,
        auto_send: bool = False,
        **kwargs: Any,
    ) -> ChatActionResult:
        self.calls.append((app, contact, message, auto_send))
        if not contact:
            return ChatActionResult(
                False,
                "我检测到 QQ 当前还没有打开具体的聊天框，请直接告诉我联系人名字。",
                app=app,
                contact="",
                message=message,
                auto_send=auto_send,
                needs_contact=True,
            )
        return ChatActionResult(
            True,
            f"已在 {app} 聊天框（{contact}）中填入「{message}」（已校验）。",
            app=app,
            contact=contact,
            message=message,
            auto_send=auto_send,
            chat_partner=contact,
            verified=True,
        )

    def inspect_active_chat(self, app: str = "qq") -> tuple[bool, str, dict[str, Any]]:
        return True, f"当前 {app.upper()} 聊天窗口对象：张三", {"app": app, "chat_partner": "张三", "has_open_chat": True}


class _NeverCalledLLM(LLMProvider):
    @property
    def provider_name(self) -> str:
        return "never"

    @property
    def model_name(self) -> str:
        return "never-v1"

    async def stream_chat(self, *args: Any, **kwargs: Any) -> AsyncIterator[StreamChunk]:
        raise AssertionError("LLM must not be called for deterministic direct/follow-up actions!")
        yield  # pragma: no cover

    async def list_models(self) -> list[str]:
        return []

    async def health_check(self) -> dict[str, Any]:
        return {"provider": "never", "model": "never-v1", "base_url": "", "online": True}


async def test_multiturn_pending_chat_flow_without_llm() -> None:
    cfg = AppConfig()
    cfg.llm.auto_web_routing = False
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, llm_provider=_NeverCalledLLM(), memory_store=store, enable_audio_hardware=False)
    spy = _FakeSmartDesktop()
    orch.desktop = spy  # type: ignore[assignment]
    orch.tools = ToolRegistry()
    register_desktop_browser_tools(orch.tools, orch.browser_cdp, spy, orch.guard, orch.launcher)  # type: ignore[arg-type]

    # Turn 1: no contact named & QQ has no open chat -> saves pending chat honestly
    r1 = await orch.process_turn("在QQ聊天框里输入晚上吃饭，不要发送", speak_reply=False)
    assert "还没有打开具体的聊天框" in r1
    assert orch._pending_chat is not None
    assert orch._pending_chat.message == "晚上吃饭"

    # Turn 2: user specifies contact -> immediately resolves and fills without LLM!
    r2 = await orch.process_turn("是张三的聊天框", speak_reply=False)
    assert "张三" in r2 and "晚上吃饭" in r2
    assert spy.calls[-1] == ("QQ", "张三", "晚上吃饭", False)

    await orch._aclose_clients()
    store.close()


class _HallucinatingLLM(LLMProvider):
    def __init__(self) -> None:
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "halluc"

    @property
    def model_name(self) -> str:
        return "halluc-v1"

    async def stream_chat(self, *args: Any, **kwargs: Any) -> AsyncIterator[StreamChunk]:
        self.calls += 1
        yield StreamChunk(delta_text="好的，我已经帮您输入到聊天框里了！", done=True)

    async def list_models(self) -> list[str]:
        return []

    async def health_check(self) -> dict[str, Any]:
        return {"provider": "halluc", "model": "halluc-v1", "base_url": "", "online": True}


async def test_anti_hallucination_guard_blocks_fake_completion() -> None:
    cfg = AppConfig()
    cfg.llm.auto_web_routing = False
    store = MemoryStore(":memory:")
    fake_llm = _HallucinatingLLM()
    orch = JarvisOrchestrator(cfg, llm_provider=fake_llm, memory_store=store, enable_audio_hardware=False)

    # Control-intent phrasing that deliberately bypasses direct regex parser to hit LLM loop
    reply = await orch.process_turn("请在浏览器里帮我操作一下刚才说的那个地方输入点东西", speak_reply=False)
    assert fake_llm.calls == 2  # Forced 1 retry after rejecting fake completion!
    assert "未能自动执行" in reply
    assert "已经帮您输入" not in reply

    await orch._aclose_clients()
    store.close()
