"""Tests for Candy (糖果) Mark XCIX v6.1: deterministic direct-action router, folder/app fixes, targeted web typing, and guarded QQ/WeChat messaging."""

from __future__ import annotations

from typing import Any

from jarvis import __version__
from jarvis.config import AppConfig
from jarvis.core.events import EventType
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.llm.base import LLMProvider
from jarvis.memory.store import MemoryStore
from jarvis.os_control.action_router import parse_direct_action
from jarvis.os_control.guard import ActionGuard
from jarvis.os_control.windows import AppLauncher, resolve_known_folder
from jarvis.tools.desktop_browser_tools import register_desktop_browser_tools
from jarvis.tools.registry import ToolRegistry


def test_version_is_610() -> None:
    assert tuple(int(x) for x in __version__.split(".")[:3]) >= (6, 1, 0)


def test_app_launcher_never_indexes_uninstaller_and_resolves_real_apps() -> None:
    launcher = AppLauncher()
    count = launcher.refresh_index()
    assert count > 10
    for key in launcher._index:
        assert "卸载" not in key
        assert "uninstall" not in key.lower()

    for query in ("记事本", "计算器", "Edge", "QQ", "微信"):
        hit = launcher.find(query)
        assert hit is not None, f"AppLauncher failed to find {query}"
        assert "卸载" not in hit[0]


def test_resolve_known_folder_spoken_desktop_subfolders() -> None:
    p1 = resolve_known_folder("桌面上的重要文件")
    assert p1 is not None and p1.name == "重要文件"

    p2 = resolve_known_folder("你帮我打开桌面上的停止系统自动更新文件这个文件夹")
    assert p2 is not None and p2.name == "停止系统自动更新文件"

    assert resolve_known_folder("桌面") is not None
    assert resolve_known_folder("下载") is not None
    assert resolve_known_folder("桌面上绝对不存在的文件夹XYZ999") is None


def test_parse_direct_action_all_patterns() -> None:
    launcher = AppLauncher()

    # 1. Folders
    a1 = parse_direct_action("帮我打开桌面上的重要文件吧。", launcher)
    assert a1 is not None and a1.tool == "open_folder"

    a2 = parse_direct_action("你帮我打开桌面上的停止系统自动更新文件这个文件夹。", launcher)
    assert a2 is not None and a2.tool == "open_folder"

    a_miss = parse_direct_action("帮我打开桌面上不存在的神秘文件夹", launcher)
    assert a_miss is not None and a_miss.tool == "open_folder"

    # 2. Local apps
    a_qq = parse_direct_action("打开QQ", launcher)
    assert a_qq is not None and a_qq.tool == "launch_app"

    a_wx = parse_direct_action("打开微信", launcher)
    assert a_wx is not None and a_wx.tool == "launch_app"

    a_note = parse_direct_action("帮我打开记事本", launcher)
    assert a_note is not None and a_note.tool == "launch_app"

    # 3. Browser open site + optional search
    a_bili = parse_direct_action("打开哔哩哔哩", launcher)
    assert a_bili is not None and a_bili.tool == "browser_open"
    assert a_bili.arguments["target"] == "哔哩哔哩"

    a_bili_s = parse_direct_action("打开B站搜一下钢铁侠", launcher)
    assert a_bili_s is not None and a_bili_s.tool == "browser_open"
    assert a_bili_s.arguments["search_query"] == "钢铁侠"

    # 4. Targeted webpage typing
    a_wt1 = parse_direct_action("在当前网页输入人工智能并回车", launcher)
    assert a_wt1 is not None and a_wt1.tool == "browser_control"
    assert a_wt1.arguments == {"action": "type", "site": "", "text": "人工智能", "press_enter": True}

    a_wt2 = parse_direct_action("在百度里输入今天天气", launcher)
    assert a_wt2 is not None and a_wt2.tool == "browser_control"
    assert a_wt2.arguments == {"action": "type", "site": "百度", "text": "今天天气", "press_enter": False}

    # 5. QQ / WeChat contact search + type + send
    a_chat1 = parse_direct_action("帮我在QQ里找到张三，并在聊天框里输入在吗，再发送", launcher)
    assert a_chat1 is not None and a_chat1.tool == "send_chat_message"
    assert a_chat1.arguments == {"app": "qq", "contact": "张三", "message": "在吗", "auto_send": True}

    a_chat2 = parse_direct_action("在QQ里找小明输入晚上吃饭", launcher)
    assert a_chat2 is not None and a_chat2.tool == "send_chat_message"
    assert a_chat2.arguments == {"app": "qq", "contact": "小明", "message": "晚上吃饭", "auto_send": False}

    a_wx_chat = parse_direct_action("在微信里找老王并发送消息明天开会", launcher)
    assert a_wx_chat is not None and a_wx_chat.tool == "send_chat_message"
    assert a_wx_chat.arguments["app"] == "微信"
    assert a_wx_chat.arguments["contact"] == "老王"
    assert a_wx_chat.arguments["auto_send"] is True

    # 6. Must NOT hijack casual conversation or regular queries
    assert parse_direct_action("你好呀糖果", launcher) is None
    assert parse_direct_action("现在几点", launcher) is None
    assert parse_direct_action("说个长故事", launcher) is None
    assert parse_direct_action("今天有什么AI新闻", launcher) is None


class _NeverCalledLLM(LLMProvider):
    @property
    def provider_name(self) -> str:
        return "never"

    @property
    def model_name(self) -> str:
        return "never-v1"

    async def stream_chat(self, *args: Any, **kwargs: Any):
        raise AssertionError("LLM must NOT be called when direct action router handles the command!")
        yield  # pragma: no cover

    async def list_models(self) -> list[str]:
        return []

    async def health_check(self) -> dict[str, Any]:
        return {"provider": "never", "model": "never-v1", "base_url": "", "online": True}


class _SpyDesktop:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str, bool]] = []
        self.opened_folders: list[str] = []

    def open_folder(self, path_or_alias: str) -> tuple[bool, str]:
        self.opened_folders.append(path_or_alias)
        if "不存在" in path_or_alias:
            return False, f"未找到文件夹：{path_or_alias}"
        return True, f"已打开文件夹：C:\\Users\\T\\Desktop\\{path_or_alias}"

    async def send_chat_message(self, app: str, contact: str, message: str, *, auto_send: bool = False, **kwargs: Any) -> tuple[bool, str]:
        self.sent.append((app, contact, message, auto_send))
        return True, f"已在 {app} 中定位到「{contact}」"


async def test_orchestrator_direct_action_zero_hallucination_and_chat_guard() -> None:
    cfg = AppConfig()
    cfg.llm.auto_web_routing = False
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, llm_provider=_NeverCalledLLM(), memory_store=store, enable_audio_hardware=False)

    spy = _SpyDesktop()
    approvals: list[str] = []

    async def _approve_deny(title: str, detail: str, **kwargs: Any) -> bool:
        approvals.append(title)
        return False

    orch.desktop = spy  # type: ignore[assignment]
    orch.guard.request_approval = _approve_deny  # type: ignore[method-assign]
    orch.tools = ToolRegistry()
    register_desktop_browser_tools(orch.tools, orch.browser_cdp, spy, orch.guard, orch.launcher)  # type: ignore[arg-type]

    seen_events: list[EventType] = []
    orch.events.subscribe(EventType.TOOL_CALL_START, lambda e: seen_events.append(e.type))
    orch.events.subscribe(EventType.TOOL_CALL_RESULT, lambda e: seen_events.append(e.type))

    # 1. Missing folder reports honestly with real Desktop folder hints (NEVER hallucinates success!)
    r_miss = await orch.process_turn("帮我打开桌面上不存在的神秘文件夹", speak_reply=False)
    assert "未找到" in r_miss
    assert "当前桌面上的文件夹有" in r_miss
    assert EventType.TOOL_CALL_START in seen_events
    assert EventType.TOOL_CALL_RESULT in seen_events

    # 2. QQ send_chat_message hits ActionGuard approval BEFORE touching desktop
    r_qq = await orch.process_turn("帮我在QQ里找到张三，并在聊天框里输入在吗，再发送", speak_reply=False)
    assert "已取消" in r_qq
    assert spy.sent == []
    assert any("QQ 发送消息给「张三」" in t for t in approvals)

    await orch._aclose_clients()
    store.close()
