"""Tests for Candy (糖果) Mark XCIX v6.0: Real Edge CDP + Windows desktop control & safety guards."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from typing import Any

from aiohttp.test_utils import TestClient, TestServer

from jarvis import __version__
from jarvis.config import AppConfig
from jarvis.core.orchestrator import JarvisOrchestrator, is_direct_control_intent, needs_tools
from jarvis.memory.store import MemoryStore
from jarvis.os_control.browser_cdp import (
    is_sensitive_browser_action,
    is_sensitive_input_field,
    resolve_browser_target,
)
from jarvis.os_control.desktop import INPUT, is_sensitive_hotkey, is_sensitive_window
from jarvis.os_control.guard import ActionGuard
from jarvis.os_control.windows import resolve_known_folder
from jarvis.tools.desktop_browser_tools import register_desktop_browser_tools
from jarvis.tools.registry import ToolRegistry
from jarvis.web_ui.server import JarvisWebServer


def test_version_is_600() -> None:
    assert tuple(int(x) for x in __version__.split(".")[:3]) >= (6, 0, 0)


def test_resolve_browser_target() -> None:
    assert resolve_browser_target("https://example.com/a") == "https://example.com/a"
    assert resolve_browser_target("B站") == "https://www.bilibili.com/"
    assert "search.bilibili.com/all?keyword=" in resolve_browser_target("b站", "钢铁侠")
    assert "zhihu.com/search" in resolve_browser_target("知乎搜索", "AI 助手")
    assert resolve_browser_target("docs.python.org/3/") == "https://docs.python.org/3/"
    assert "bing.com/search?q=" in resolve_browser_target("今天天气怎么样")


def test_safety_classifiers() -> None:
    assert is_sensitive_browser_action("立即购买", "")[0] is True
    assert is_sensitive_browser_action("提交订单", "")[0] is True
    assert is_sensitive_browser_action("Proceed to Checkout", "https://shop.test/pay")[0] is True
    assert is_sensitive_browser_action("查看详情", "https://example.com/info")[0] is False

    assert is_sensitive_input_field("password 请输入密码") is True
    assert is_sensitive_input_field("短信验证码 OTP") is True
    assert is_sensitive_input_field("搜索关键词 search") is False

    assert is_sensitive_window("微信", "Weixin.exe") is True
    assert is_sensitive_window("张三 - QQ", "QQ.exe") is True
    assert is_sensitive_window("支付宝收银台", "msedge.exe") is True
    assert is_sensitive_window("无标题 - 记事本", "notepad.exe") is False

    assert is_sensitive_hotkey("alt+f4") is True
    assert is_sensitive_hotkey("Shift+Del") is True
    assert is_sensitive_hotkey("Control+Alt+Delete") is True
    assert is_sensitive_hotkey("ctrl+c") is False
    assert is_sensitive_hotkey("ctrl+s") is False


def test_win32_input_struct_size_on_64bit() -> None:
    if sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(INPUT) == 40


def test_dual_track_routing() -> None:
    # Real browser / desktop control -> needs_tools=True AND is_direct_control_intent=True
    assert needs_tools("打开B站搜一下钢铁侠") is True
    assert is_direct_control_intent("打开B站搜一下钢铁侠") is True
    assert is_direct_control_intent("切到微信窗口") is True
    assert is_direct_control_intent("列出当前窗口") is True
    assert is_direct_control_intent("打开下载文件夹") is True
    assert is_direct_control_intent("帮我点第一个") is True
    assert is_direct_control_intent("总结一下当前网页") is True
    assert is_direct_control_intent("最小化所有窗口") is True

    # Info lookup -> needs_tools=True AND is_direct_control_intent=False (Keenable fast track)
    assert needs_tools("今天有什么AI新闻") is True
    assert is_direct_control_intent("今天有什么AI新闻") is False
    assert needs_tools("OpenAI 最新发布的模型是什么") is True
    assert is_direct_control_intent("OpenAI 最新发布的模型是什么") is False

    # Casual chat -> fast-path (no tools injected)
    assert needs_tools("你好呀糖果") is False
    assert is_direct_control_intent("你好呀糖果") is False


def test_resolve_known_folder() -> None:
    desk = resolve_known_folder("桌面")
    assert desk is not None and desk.exists()
    assert resolve_known_folder("definitely_nonexistent_folder_xyz_123") is None


class _FakeBrowser:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def open_page(self, target: str, search_query: str = "", *, token: Any = None) -> dict[str, Any]:
        self.calls.append(("open_page", (target, search_query)))
        return {
            "ok": True,
            "navigated_to": resolve_browser_target(target, search_query),
            "title": "示例页面",
            "url": resolve_browser_target(target, search_query),
            "text": "欢迎来到示例页面",
            "elements": [{"idx": 1, "tag": "a", "type": "", "label": "立即购买", "href": "https://shop.test/pay"}],
        }

    async def inspect_page(self, *, token: Any = None) -> dict[str, Any]:
        return {"ok": True, "title": "示例", "url": "https://example.com", "text": "正文", "elements": []}

    async def click(self, target: str, *, guard: ActionGuard | None = None, token: Any = None) -> dict[str, Any]:
        if guard is not None:
            approved = await guard.request_approval("敏感点击", target)
            if not approved:
                return {"ok": False, "blocked": True, "error": "已拦截敏感点击"}
        return {"ok": True, "clicked": target, "title": "已跳转", "url": "https://example.com/ok", "text": "", "elements": []}

    async def type_text(self, text: str, target: str = "", *, press_enter: bool = True, guard: ActionGuard | None = None, token: Any = None) -> dict[str, Any]:
        return {"ok": True, "typed": text, "title": "搜索结果", "url": "https://example.com/s", "text": text, "elements": []}

    async def scroll(self, direction: str = "down", *, token: Any = None) -> dict[str, Any]:
        return {"ok": True, "title": "滚动后", "url": "https://example.com", "text": "", "elements": []}

    async def go_back(self, *, token: Any = None) -> dict[str, Any]:
        return {"ok": True, "title": "上一页", "url": "https://example.com", "text": "", "elements": []}

    async def read_page(self, max_chars: int = 5000, *, token: Any = None) -> dict[str, Any]:
        return {"ok": True, "title": "文章标题", "url": "https://example.com/a", "text": "长文内容"}

    async def close_tab(self, *, token: Any = None) -> dict[str, Any]:
        return {"ok": True, "closed": "tab1"}


class _FakeDesktop:
    def __init__(self) -> None:
        self.closed: list[str] = []
        self.typed: list[tuple[str, bool]] = []
        self.hotkeys: list[str] = []
        self.folders: list[str] = []

    def find_window(self, query: str) -> Any:
        class _W:
            title = "张三 - 微信" if "微信" in query else f"{query} 窗口"
            process = "Weixin.exe" if "微信" in query else "notepad.exe"

        return _W()

    def window_action(self, action: str, target: str = "") -> tuple[bool, str]:
        if action == "close":
            self.closed.append(target)
        return True, f"mock:{action}:{target}"

    def send_hotkey(self, keys: str) -> tuple[bool, str]:
        self.hotkeys.append(keys)
        return True, f"hotkey:{keys}"

    def type_text(self, text: str, *, press_enter: bool = False, target_window: str = "") -> tuple[bool, str]:
        self.typed.append((text, press_enter))
        return True, f"typed:{len(text)}"

    def mouse_action(self, action: str, *, x: int | None = None, y: int | None = None, delta: int = -360) -> tuple[bool, str]:
        return True, f"mouse:{action}"

    def open_folder(self, path_or_alias: str) -> tuple[bool, str]:
        self.folders.append(path_or_alias)
        return True, f"folder:{path_or_alias}"


async def test_guarded_browser_and_desktop_tools() -> None:
    reg = ToolRegistry()
    browser = _FakeBrowser()
    desktop = _FakeDesktop()
    requests: list[dict[str, Any]] = []
    deny_guard = ActionGuard(on_request=lambda p: requests.append(p), auto_approve=False)

    # Override request_approval to immediately deny without sleeping 45s
    async def _deny(*args: Any, **kwargs: Any) -> bool:
        requests.append({"title": args[0] if args else "", "risk": str(kwargs.get("risk", ""))})
        return False

    deny_guard.request_approval = _deny  # type: ignore[method-assign]
    register_desktop_browser_tools(reg, browser, desktop, deny_guard)  # type: ignore[arg-type]

    from jarvis.llm.base import ToolCallRequest

    # 1. browser_open works cleanly
    r_open = await reg.execute(ToolCallRequest(id="1", name="browser_open", arguments={"target": "B站", "search_query": "钢铁侠"}))
    assert r_open.ok and "search.bilibili.com" in r_open.summary

    # 2. browser_control click blocked by deny guard
    r_click = await reg.execute(ToolCallRequest(id="2", name="browser_control", arguments={"action": "click", "target": "立即购买"}))
    assert not r_click.ok and "拦截" in r_click.summary

    # 3. window_control close blocked by deny guard
    r_close = await reg.execute(ToolCallRequest(id="3", name="window_control", arguments={"action": "close", "target": "记事本"}))
    assert not r_close.ok and desktop.closed == []

    # 4. desktop_input sensitive hotkey blocked by deny guard
    r_hk = await reg.execute(ToolCallRequest(id="4", name="desktop_input", arguments={"action": "hotkey", "keys": "alt+f4"}))
    assert not r_hk.ok and desktop.hotkeys == []

    # 5. desktop_input chat-app send blocked by deny guard
    r_chat = await reg.execute(
        ToolCallRequest(id="5", name="desktop_input", arguments={"action": "type_text", "target_window": "微信", "text": "在吗", "press_enter": True})
    )
    assert not r_chat.ok and desktop.typed == []

    # 6. desktop_input safe notepad typing allowed
    r_note = await reg.execute(
        ToolCallRequest(id="6", name="desktop_input", arguments={"action": "type_text", "target_window": "记事本", "text": "会议纪要", "press_enter": False})
    )
    assert r_note.ok and desktop.typed == [("会议纪要", False)]

    # 7. open_folder allowed
    r_fold = await reg.execute(ToolCallRequest(id="7", name="open_folder", arguments={"path": "桌面"}))
    assert r_fold.ok and desktop.folders == ["桌面"]

    assert len(requests) >= 4


async def test_windows_slash_command_and_api() -> None:
    cfg = AppConfig()
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, memory_store=store, enable_audio_hardware=False)
    reply = await orch.process_turn("/windows", speak_reply=False)
    assert "当前桌面可见窗口" in reply

    server = JarvisWebServer(orch, port=0)
    async with TestClient(TestServer(server._app)) as client:
        data = await (await client.get("/api/desktop/windows")).json()
        assert data["ok"] is True
        assert isinstance(data["windows"], list)

    await orch._aclose_clients()
    store.close()
