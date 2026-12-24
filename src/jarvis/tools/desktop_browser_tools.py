"""Consolidated guarded tools for real Microsoft Edge CDP & Windows desktop control (v6.0)."""

from __future__ import annotations

from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.os_control.browser_cdp import EdgeCDPController
from jarvis.os_control.desktop import (
    DesktopController,
    is_sensitive_hotkey,
    is_sensitive_window,
)
from jarvis.os_control.guard import ActionGuard, RiskLevel
from jarvis.os_control.windows import AppLauncher, list_desktop_folders
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec
from jarvis.vision.screen import get_active_window_context


def _format_page_snapshot(snap: dict[str, Any], prefix: str = "") -> str:
    if not snap.get("ok"):
        return str(snap.get("error") or "浏览器操作失败。")
    title = str(snap.get("title") or "").strip()
    url = str(snap.get("url") or "").strip()
    header_parts = [p for p in (prefix, f"页面：{title or '(无标题)'}") if p]
    lines = [" | ".join(header_parts)]
    if url:
        lines.append(f"URL：{url}")
    elements = snap.get("elements") or []
    if elements:
        lines.append("可交互元素（点击/输入可引用序号）：")
        for el in elements[:18]:
            label = str(el.get("label") or el.get("type") or el.get("tag") or "").strip()
            lines.append(f"  [{el.get('idx')}] <{el.get('tag')}> {label}")
    body = str(snap.get("text") or "").strip()
    if body:
        lines.append(f"正文节选：\n{body[:1200]}")
    return "\n".join(lines)


def register_desktop_browser_tools(
    registry: ToolRegistry,
    browser: EdgeCDPController,
    desktop: DesktopController,
    guard: ActionGuard,
    launcher: AppLauncher | None = None,
) -> None:
    """Register the 6 consolidated v6.1 real-browser & Windows desktop control tools."""

    async def _browser_open(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        target = str(args.get("target") or "").strip()
        search_query = str(args.get("search_query") or "").strip()
        if not target and not search_query:
            return ToolResult(name="browser_open", ok=False, summary="请提供 target（网站/URL）或 search_query。")
        snap = await browser.open_page(target, search_query=search_query, token=token)
        prefix = f"已在本机 Edge 打开：{snap.get('navigated_to', target)}"
        return ToolResult(
            name="browser_open",
            ok=bool(snap.get("ok")),
            summary=_format_page_snapshot(snap, prefix=prefix),
            data=snap,
        )

    async def _browser_control(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        action = str(args.get("action") or "inspect").strip().lower()
        target = str(args.get("target") or "").strip()
        text = str(args.get("text") or "")
        press_enter = bool(args.get("press_enter", True))
        direction = str(args.get("direction") or "down").strip().lower()

        if action == "inspect":
            snap = await browser.inspect_page(token=token)
            return ToolResult(name="browser_control", ok=bool(snap.get("ok")), summary=_format_page_snapshot(snap, "当前 Edge 页面"), data=snap)
        if action == "click":
            snap = await browser.click(target, guard=guard, token=token)
            prefix = f"已点击「{snap.get('clicked', target)}」" if snap.get("ok") else ""
            return ToolResult(name="browser_control", ok=bool(snap.get("ok")), summary=_format_page_snapshot(snap, prefix), data=snap)
        if action == "type":
            site = str(args.get("site") or "").strip()
            snap = await browser.open_and_type(site, text, target=target, press_enter=press_enter, guard=guard, token=token)
            prefix = f"已在「{site or '当前网页'}」输入「{text[:30]}」" if snap.get("ok") else ""
            return ToolResult(name="browser_control", ok=bool(snap.get("ok")), summary=_format_page_snapshot(snap, prefix), data=snap)
        if action == "scroll":
            snap = await browser.scroll(direction=direction, token=token)
            return ToolResult(name="browser_control", ok=bool(snap.get("ok")), summary=_format_page_snapshot(snap, f"已向 {direction} 滚动"), data=snap)
        if action == "back":
            snap = await browser.go_back(token=token)
            return ToolResult(name="browser_control", ok=bool(snap.get("ok")), summary=_format_page_snapshot(snap, "已返回上一页"), data=snap)
        if action == "read":
            data = await browser.read_page(max_chars=5000, token=token)
            if not data.get("ok"):
                return ToolResult(name="browser_control", ok=False, summary=str(data.get("error") or "读取网页失败。"))
            summary = f"### {data.get('title') or data.get('url')}\nURL：{data.get('url')}\n\n{str(data.get('text') or '')[:4500]}"
            return ToolResult(name="browser_control", ok=True, summary=summary, data=data)
        if action == "close_tab":
            data = await browser.close_tab(token=token)
            msg = f"已关闭标签页：{data.get('closed')}" if data.get("ok") else str(data.get("error") or "关闭失败")
            return ToolResult(name="browser_control", ok=bool(data.get("ok")), summary=msg, data=data)
        return ToolResult(name="browser_control", ok=False, summary=f"不支持的浏览器动作：{action}")

    async def _window_control(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        action = str(args.get("action") or "list").strip().lower()
        target = str(args.get("target") or "").strip()
        if action == "close":
            if not target:
                return ToolResult(name="window_control", ok=False, summary="关闭窗口需要指定 target 名称。")
            win = desktop.find_window(target)
            label = win.title if win is not None else target
            approved = await guard.request_approval(
                f"关闭窗口：{label}",
                f"确认向窗口「{label}」发送关闭请求吗？",
                risk=RiskLevel.MEDIUM,
            )
            if not approved:
                return ToolResult(name="window_control", ok=False, summary=f"已取消关闭窗口「{label}」。")
        ok, msg = desktop.window_action(action, target=target)
        return ToolResult(name="window_control", ok=ok, summary=msg)

    async def _desktop_input(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        action = str(args.get("action") or "").strip().lower()
        text = str(args.get("text") or "")
        keys = str(args.get("keys") or "").strip()
        target_window = str(args.get("target_window") or "").strip()
        press_enter = bool(args.get("press_enter", False))
        x = args.get("x")
        y = args.get("y")
        delta = int(args.get("delta", -360))

        if action == "hotkey":
            if is_sensitive_hotkey(keys):
                approved = await guard.request_approval(
                    f"高风险快捷键：{keys}",
                    f"确认发送敏感系统快捷键 `{keys}` 吗？",
                    risk=RiskLevel.HIGH,
                )
                if not approved:
                    return ToolResult(name="desktop_input", ok=False, summary=f"已取消快捷键 `{keys}`。")
            ok, msg = desktop.send_hotkey(keys)
            return ToolResult(name="desktop_input", ok=ok, summary=msg)

        if action == "type_text":
            title = ""
            proc = ""
            if target_window:
                win = desktop.find_window(target_window)
                if win is not None:
                    title, proc = win.title, win.process
            else:
                active = get_active_window_context()
                title, proc = active.title, active.process_name

            if is_sensitive_window(title, proc):
                risk = RiskLevel.HIGH if press_enter else RiskLevel.MEDIUM
                verb = "输入并按回车发送" if press_enter else "输入文字"
                approved = await guard.request_approval(
                    f"敏感应用{verb}",
                    f"目标窗口：{title or proc or target_window}\n内容：{text[:200]}",
                    risk=risk,
                )
                if not approved:
                    return ToolResult(name="desktop_input", ok=False, summary="已取消向敏感应用自动输入。")
            ok, msg = desktop.type_text(text, press_enter=press_enter, target_window=target_window)
            return ToolResult(name="desktop_input", ok=ok, summary=msg)

        if action in ("click", "double_click", "right_click", "scroll"):
            ix = int(x) if x is not None else None
            iy = int(y) if y is not None else None
            ok, msg = desktop.mouse_action(action, x=ix, y=iy, delta=delta)
            return ToolResult(name="desktop_input", ok=ok, summary=msg)

        return ToolResult(name="desktop_input", ok=False, summary=f"不支持的桌面输入动作：{action}")

    async def _open_folder(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        path = str(args.get("path") or "").strip()
        if not path:
            return ToolResult(name="open_folder", ok=False, summary="请提供文件夹路径或别名（桌面/下载/文档）。")
        ok, msg = desktop.open_folder(path)
        if not ok:
            desk = list_desktop_folders(15)
            if desk:
                msg += f"\n当前桌面上的文件夹有：{'、'.join(desk)}"
        return ToolResult(name="open_folder", ok=ok, summary=msg)

    async def _send_chat_message(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        app = str(args.get("app") or "qq").strip().lower()
        is_wx = app in ("微信", "wechat", "weixin")
        app_label = "微信" if is_wx else "QQ"
        contact = str(args.get("contact") or "").strip()
        message = str(args.get("message") or "")
        auto_send = bool(args.get("auto_send", False))
        if not message:
            return ToolResult(name="send_chat_message", ok=False, summary="请告诉我具体要输入或发送的消息内容。")

        # Safety policy: ONLY require HIGH approval when auto_send=True (actually sending a message!).
        # Draft-only mode (auto_send=False) executes immediately and leaves sending to the user.
        if auto_send:
            target_desc = f"「{contact}」" if contact else "当前打开的聊天框"
            approved = await guard.request_approval(
                f"{app_label} 发送消息给{target_desc}",
                f"联系人：{contact or '当前聊天框'}\n消息内容：{message}\n\n批准后将自动切到 {app_label} 并按回车发送。",
                risk=RiskLevel.HIGH,
            )
            if not approved:
                return ToolResult(name="send_chat_message", ok=False, summary=f"已取消 {app_label} 消息发送。")

        if hasattr(desktop, "send_chat_message_detailed"):
            res = await desktop.send_chat_message_detailed(
                app_label,
                contact,
                message,
                auto_send=auto_send,
                launcher=launcher,
                token=token,
            )
            return ToolResult(name="send_chat_message", ok=res.ok, summary=res.summary, data=res.to_dict())

        ok, msg = await desktop.send_chat_message(
            app_label,
            contact,
            message,
            auto_send=auto_send,
            launcher=launcher,
            token=token,
        )
        return ToolResult(
            name="send_chat_message",
            ok=ok,
            summary=msg,
            data={"ok": ok, "app": app_label, "contact": contact, "message": message, "auto_send": auto_send},
        )

    async def _inspect_active_chat(args: dict[str, Any], __: CancellationToken | None) -> ToolResult:
        app = str(args.get("app") or "qq").strip().lower()
        ok, msg, data = desktop.inspect_active_chat(app)
        return ToolResult(name="inspect_active_chat", ok=ok, summary=msg, data=data)

    registry.register(
        ToolSpec(
            name="browser_open",
            description="在本机真实 Microsoft Edge 浏览器中打开指定网站/URL 或搜索内容（支持 B站、知乎、百度、必应、GitHub、淘宝等别名）。",
            parameters={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "网站名、URL 或域名，如 B站 / zhihu / https://example.com"},
                    "search_query": {"type": "string", "description": "可选：在目标网站内直接搜索的关键词"},
                },
                "required": ["target"],
            },
            handler=_browser_open,
            timeout_seconds=30.0,
        )
    )
    registry.register(
        ToolSpec(
            name="browser_control",
            description="操控当前本机 Edge 网页：查看可交互元素、点击按钮/链接、输入文字搜索、滚动、后退、读取当前网页正文或关闭标签页。",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["inspect", "click", "type", "scroll", "back", "read", "close_tab"],
                    },
                    "target": {"type": "string", "description": "元素序号（如 1）或可见文字/占位符"},
                    "site": {"type": "string", "description": "可选：先定位或打开的目标网站（如 百度、B站、知乎，留空为当前网页）"},
                    "text": {"type": "string", "description": "要输入的文字（action=type 时）"},
                    "press_enter": {"type": "boolean", "description": "输入后是否自动按回车，默认 true"},
                    "direction": {"type": "string", "enum": ["down", "up", "top", "bottom"]},
                },
                "required": ["action"],
            },
            handler=_browser_control,
            timeout_seconds=30.0,
        )
    )
    registry.register(
        ToolSpec(
            name="window_control",
            description="操控 Windows 桌面窗口：列出所有可见窗口、切换置顶、最小化、最大化、还原、最小化全部或安全关闭窗口。",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "focus", "minimize", "maximize", "restore", "minimize_all", "close"],
                    },
                    "target": {"type": "string", "description": "窗口标题或应用名（如 微信、Edge、记事本）"},
                },
                "required": ["action"],
            },
            handler=_window_control,
        )
    )
    registry.register(
        ToolSpec(
            name="desktop_input",
            description="向桌面应用执行中文输入、快捷键或鼠标点击/滚动（微信/QQ/支付窗口与高风险快捷键会自动弹窗确认）。",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["type_text", "hotkey", "click", "double_click", "right_click", "scroll"],
                    },
                    "text": {"type": "string", "description": "要输入的中文/文本"},
                    "keys": {"type": "string", "description": "快捷键组合，如 ctrl+c / ctrl+v / ctrl+s / alt+tab"},
                    "target_window": {"type": "string", "description": "可选：先切换到的目标窗口名"},
                    "press_enter": {"type": "boolean", "description": "输入文字后是否按回车，默认 false"},
                    "x": {"type": "integer", "description": "可选鼠标 X 坐标"},
                    "y": {"type": "integer", "description": "可选鼠标 Y 坐标"},
                    "delta": {"type": "integer", "description": "滚轮幅度，负数为向下滚动"},
                },
                "required": ["action"],
            },
            handler=_desktop_input,
        )
    )
    registry.register(
        ToolSpec(
            name="open_folder",
            description="在 Windows 文件资源管理器中打开本地文件夹、桌面子文件夹或常用别名（桌面、下载、文档、图片、音乐、C盘、D盘）。",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件夹路径或别名，例如 桌面上的重要文件"},
                },
                "required": ["path"],
            },
            handler=_open_folder,
        )
    )
    registry.register(
        ToolSpec(
            name="send_chat_message",
            description="在 QQ 或微信当前聊天框（或搜索指定联系人）填入消息，可选自动发送。仅在 auto_send=true 时弹出确认卡片，只填不发立即执行并做屏幕校验。",
            parameters={
                "type": "object",
                "properties": {
                    "app": {"type": "string", "enum": ["qq", "微信"], "description": "目标聊天软件：qq 或 微信"},
                    "contact": {"type": "string", "description": "可选：联系人备注/昵称；留空表示直接在当前打开的聊天框输入"},
                    "message": {"type": "string", "description": "要输入或发送的消息内容"},
                    "auto_send": {"type": "boolean", "description": "是否自动按回车发送，默认 false"},
                },
                "required": ["app", "message"],
            },
            handler=_send_chat_message,
            timeout_seconds=60.0,
        )
    )
    registry.register(
        ToolSpec(
            name="inspect_active_chat",
            description="使用本机 OCR 识别当前 QQ 或微信打开的聊天窗口对象及是否存在可用输入框。",
            parameters={
                "type": "object",
                "properties": {
                    "app": {"type": "string", "enum": ["qq", "微信"], "description": "目标聊天软件"},
                },
            },
            handler=_inspect_active_chat,
            timeout_seconds=20.0,
        )
    )
