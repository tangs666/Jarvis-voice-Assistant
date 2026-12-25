"""Planning layer: deterministic fast planner + strict-JSON LLM planner + mid-task replanner."""

from __future__ import annotations

import json
import re
from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction, ScreenObservation
from jarvis.llm.base import LLMProvider

_MANAGED_BROWSER_RE = re.compile(r"(托管浏览器|cdp浏览器|用托管)", re.IGNORECASE)
_REPLAY_RE = re.compile(r"(刚才那几步|重放给我看|操作回放|回放一下|重放步骤)")
_SCREENSHOT_RE = re.compile(r"^(?:帮我|请)?(?:截个图|截屏|截图保存|保存截图)(?:到\s*(.+))?[。！!]*$")
_CLEAR_ONLY_RE = re.compile(r"^(?:清空|清空输入框|删掉|全删|清掉)[吧啊。！!]*$")
_CLEAR_RETYPE_RE = re.compile(r"^(?:清空|改了|不对|重新输入)[，,、\s]*(?:重新输入|改成|换成|输入)?\s*[「\"“']?(.+?)[」\"”']?[。！!]*$")
_READ_DRAFT_RE = re.compile(r"^(?:先念一遍|念一遍|读一下|读一遍|念给我听|看看写了什么)[吧啊。！!]*$")
_CONFIRM_SEND_RE = re.compile(r"^(?:发送|发出去|确认发送|发吧|直接发|发过去|好的发送|嗯发吧)[吧啊。！!]*$")

# Browser search: "打开浏览器，哔哩哔哩搜索vivo手机" / "打开B站搜vivo手机" / "帮我打开浏览器里的哔哩哔哩"
_SITE_PAT = r"哔哩哔哩|bilibili|b站|知乎|百度|必应|bing|github|淘宝|京东|小红书|微博|豆瓣|youtube|google|谷歌|抖音|douyin|快手|kuaishou"
_BROWSER_PREFIX_PAT = (
    r"(?:请你?|麻烦你?)?(?:帮我|给我)?"
    r"(?:(?:在|用|打开)\s*(?:本机|默认)?(?:edge|chrome|谷歌)?浏览器(?:里|中|里的|上的)?[，,、\s]*)?"
    r"(?:打开|前往|进入|访问|用浏览器打开)?\s*(?:浏览器(?:里|中|上)?的\s*)?(?:网页版\s*)?"
)
_BROWSER_SEARCH_RE = re.compile(
    rf"{_BROWSER_PREFIX_PAT}({_SITE_PAT})\s*(?:并|然后|里)?\s*(?:搜索一下|搜一下|搜索|搜|查一下)\s*(.+?)[。！!？?]*$",
    re.IGNORECASE,
)
_BROWSER_OPEN_ONLY_RE = re.compile(
    rf"^(?:请你?|麻烦你?)?(?:帮我|给我)?"
    rf"(?:(?:在|用|打开)\s*(?:本机|默认)?(?:edge|chrome|谷歌)?浏览器(?:里|中|里的|上的)?[，,、\s]*)"
    rf"(?:打开|前往|进入|访问)?\s*({_SITE_PAT})[吧啊。！!]*$"
    rf"|^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:打开|前往|进入|访问|用浏览器打开)\s*"
    rf"(?:浏览器(?:里|中|上)?的\s*)?(?:网页版\s*)?({_SITE_PAT})[吧啊。！!]*$",
    re.IGNORECASE,
)

# Short video: "打开我桌面上的抖音软件并搜索vivo手机" / "打开抖音，搜索vivo手机" / "下滑两个视频"
_VIDEO_SEARCH_RE = re.compile(
    r"^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:打开|启动|在|用)?\s*"
    r"(?:(?:我|电脑|本机)?(?:桌面|电脑)?(?:上|里)?(?:的)?\s*)?"
    r"(?:网页版\s*)?(抖音|快手)\s*(?:软件|客户端|应用|app|网页版)?\s*[，,、\s]*"
    r"(?:并|然后|再|里|中)?\s*(?:帮我)?(?:搜索一下|搜一下|搜索|搜|查一下)\s*(.+?)[。！!？?]*$",
    re.IGNORECASE,
)
_VIDEO_SWIPE_RE = re.compile(
    r"(下滑|往下滑|向下滑|上滑|往上滑|向上滑|回到上一个|上一个视频|下一个视频)\s*([0-9一二两三四五六七八九十]+)?\s*(?:个|条)?(?:视频)?",
)
_VIDEO_PAUSE_RE = re.compile(r"^(?:暂停|继续播放|播放|暂停播放|恢复播放)[吧啊。！!]*$")

# Unified 5 chat apps: ALWAYS draft-only (NEVER auto-send!)
_CHAT_APPS_PAT = r"微信|wechat|weixin|qq|钉钉|dingtalk|飞书|feishu|企业微信|wxwork"
_CHAT_CURRENT_WINDOW_RE = re.compile(
    rf"^(?:请你?|麻烦你?)?(?:帮我|给我)?"
    rf"(?:(?:打开|切到|在|开)?\s*({_CHAT_APPS_PAT})?\s*(?:软件|客户端)?[，,、\s]*(?:并|然后|再)?\s*)?"
    rf"(?:在|到|开在)\s*(?:当前|这个|那个)(?:的)?(?:聊天页面|聊天窗口|聊天框|聊天页|对话框|输入框|页面|窗口)(?:里|中|上)?[，,、\s]*"
    rf"(?:输入|填入|填上?|写上?|打上?|发送|发一条(?:消息)?|发消息|发)\s*(?:文字|消息|内容)?(?:[，,：:]\s*)?"
    rf"[「\"“']?(.+?)[」\"”']?[。！!？?]*$",
    re.IGNORECASE,
)
_CHAT_SELECT_SEND_RE = re.compile(
    rf"^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:选中|找到|找一下|打开)\s*"
    rf"(?:({_CHAT_APPS_PAT})\s*(?:里|中|上)?(?:的)?)?\s*"
    rf"[「\"“']?([^，,。！!]{{1,18}}?)[」\"”']?[，,、\s]*(?:并|然后|再)?\s*"
    rf"(?:输入|填入|写上?|发送|发一条(?:消息)?|发消息|发)\s*(?:文字|消息|内容)?(?:[，,：:]\s*)?"
    rf"[「\"“']?(.+?)[」\"”']?[。！!？?]*$",
    re.IGNORECASE,
)
_CHAT_DRAFT_RE = re.compile(
    rf"^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:打开|切到|在)?\s*({_CHAT_APPS_PAT})\s*(?:里|中|上)?[，,、\s]*"
    rf"(?:选中|找到|找一下|找|搜索|打开|给)?\s*(.+?)\s*[，,、\s]*"
    rf"(?:(?:并|然后|再)?\s*(?:在聊天框|在对话框|在输入框|聊天框|对话框|输入框)(?:里|中)?)?\s*"
    rf"(?:输入|填上?|写上?|发一条(?:消息)?|发送消息|发消息|发送|发)\s*(?:说|内容[是为：:]|[：:])?\s*"
    rf"[「\"“']?(.+?)[」\"”']?[。！!？?]*$",
    re.IGNORECASE,
)
_CHAT_GIVE_DRAFT_RE = re.compile(
    rf"^(?:请你?|麻烦你?)?(?:帮我|给我)?给\s*({_CHAT_APPS_PAT})\s*(?:里|中|上)?(?:的)?\s*(.+?)\s*"
    r"(?:发一条(?:消息)?|发送消息|发消息|发个消息|发|输入)\s*(?:说|内容[是为：:]|[：:])?\s*"
    r"[「\"“']?(.+?)[」\"”']?[。！!？?]*$",
    re.IGNORECASE,
)
_CLOSE_WIN_RE = re.compile(r"^(?:帮我|请)?(?:关闭|关掉)\s*(.+?)(?:窗口)?[吧啊。！!]*$")
_CHAT_REDIRECT_RE = re.compile(
    r"(?:停|等一下|等等|不对|改一下|改成|换成)[，,、\s]*(?:改成|换成|改为)?(?:发给|给|选中|找)\s*[「\"“']?([^，,。！!]{1,20})[」\"”']?",
)

# Folder / file / window switch
_FOLDER_RE = re.compile(r"^(?:帮我|请)?(?:打开|浏览|进入)\s*(.+?(?:文件夹|目录|桌面|下载|文档|图片|音乐|视频|c盘|d盘).*?)[吧啊。！!]*$", re.IGNORECASE)
_FILE_RE = re.compile(r"^(?:帮我|请)?(?:打开)\s*([a-zA-Z]:\\.+?\.[a-zA-Z0-9]{1,8}|.+?\.(?:pdf|docx?|xlsx?|pptx?|txt|md|png|jpg|mp4))[吧啊。！!]*$", re.IGNORECASE)
_FOCUS_RE = re.compile(r"^(?:帮我|请)?(?:切到|切回|切换到)\s*(.+?)(?:窗口)?[吧啊。！!]*$")
_WIN_MIN_ALL_RE = re.compile(r"^(?:帮我|请)?(?:最小化所有窗口|全部最小化|显示桌面)[吧啊。！!]*$")
_WIN_LIST_RE = re.compile(r"^(?:帮我|请)?(?:列出当前窗口|看看打开了哪些窗口|查看当前窗口|有哪些窗口)[吧啊。！!？?]*$")
_WIN_MIN_RE = re.compile(r"^(?:帮我|请)?最小化\s*(.+?)(?:窗口)?[吧啊。！!]*$")
_WIN_MAX_RE = re.compile(r"^(?:帮我|请)?最大化\s*(.+?)(?:窗口)?[吧啊。！!]*$")
_WIN_RESTORE_RE = re.compile(r"^(?:帮我|请)?还原\s*(.+?)\s*窗口[吧啊。！!]*$")
_OPEN_STANDALONE_APP_RE = re.compile(
    r"^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:打开|启动)\s*"
    r"(?:(?:我|电脑|本机)?(?:桌面|电脑)?(?:上|里)?(?:的)?\s*)?"
    r"(记事本|计算器|微信|qq|钉钉|飞书|企业微信|抖音|快手|任务管理器|画图)"
    r"\s*(?:软件|客户端|应用|app)?[吧啊。！!]*$",
    re.IGNORECASE,
)
_SCROLL_RE = re.compile(r"^(?:页面)?(上滚一屏|下滚一屏|滚到底|滚到顶|向下滚动|向上滚动)[吧啊。！!]*$")
_TAB_RE = re.compile(r"^(新开标签页|新建标签页|关闭当前标签页?|关掉当前标签页?|切换标签页|刷新页面|刷新|返回上一页)[吧啊。！!]*$")

_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _parse_count(raw: str | None) -> int:
    if not raw:
        return 1
    s = raw.strip()
    if s.isdigit():
        return max(1, min(int(s), 10))
    return _CN_NUM.get(s, 1)


def _strip_no_send(msg: str) -> str:
    return re.sub(r"[，,、\s]*(?:但是|但|先)?(?:不发送|不要发送|不要发|别发|先别发|只输入).*$", "", msg).strip(" 「」\"“”'。！!")


def _norm_chat_app(raw: str) -> str:
    low = (raw or "").strip().lower()
    if low in ("微信", "wechat", "weixin"):
        return "微信"
    if low in ("qq",):
        return "qq"
    if low in ("钉钉", "dingtalk"):
        return "钉钉"
    if low in ("飞书", "feishu"):
        return "飞书"
    if low in ("企业微信", "wxwork"):
        return "企业微信"
    return raw


def _extract_json_payload(raw_text: str) -> dict[str, Any] | list[Any] | None:
    s = (raw_text or "").strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", s, re.IGNORECASE)
    if fenced:
        s = fenced.group(1).strip()
    # Try strict direct parse first (reject prose mixed with JSON)
    try:
        obj = json.loads(s)
        if isinstance(obj, (dict, list)):
            return obj
    except json.JSONDecodeError:
        return None
    return None


def is_gui_agent_intent(text: str) -> bool:
    """Fast check whether an utterance targets desktop GUI automation."""
    t = (text or "").strip()
    if not t or t.startswith("/"):
        return False
    return bool(
        _BROWSER_SEARCH_RE.search(t)
        or _BROWSER_OPEN_ONLY_RE.search(t)
        or _VIDEO_SEARCH_RE.search(t)
        or _VIDEO_SWIPE_RE.search(t)
        or _VIDEO_PAUSE_RE.match(t)
        or _CHAT_CURRENT_WINDOW_RE.match(t)
        or _CHAT_SELECT_SEND_RE.match(t)
        or _CHAT_DRAFT_RE.match(t)
        or _CHAT_GIVE_DRAFT_RE.match(t)
        or _CLOSE_WIN_RE.match(t)
        or _FOLDER_RE.match(t)
        or _FILE_RE.match(t)
        or _FOCUS_RE.match(t)
        or _WIN_MIN_ALL_RE.match(t)
        or _WIN_LIST_RE.match(t)
        or _WIN_MIN_RE.match(t)
        or _WIN_MAX_RE.match(t)
        or _WIN_RESTORE_RE.match(t)
        or _OPEN_STANDALONE_APP_RE.match(t)
        or _SCREENSHOT_RE.match(t)
        or _REPLAY_RE.search(t)
        or _SCROLL_RE.match(t)
        or _TAB_RE.match(t)
        or _MANAGED_BROWSER_RE.search(t)
    )


class ActionPlanner:
    """Produces strict-JSON isomorphic ActionPlans via fast deterministic rules + LLM fallback."""

    def __init__(
        self,
        llm: LLMProvider | None = None,
        *,
        default_browser_mode: str = "daily",
        allow_public_screen_summary: bool = False,
    ) -> None:
        self.llm = llm
        self.default_browser_mode = "managed" if default_browser_mode == "managed" else "daily"
        self.allow_public_screen_summary = bool(allow_public_screen_summary)

    async def _is_using_public_untrusted_llm(self) -> bool:
        """Return True if planning would send screen summaries to a keyless public LLM (e.g. pollinations)."""
        if self.llm is None:
            return False
        prov = str(getattr(self.llm, "provider_name", "") or "").lower()
        if prov == "pollinations":
            return True
        cfg = getattr(self.llm, "config", None)
        if cfg is not None and str(getattr(cfg, "provider", "") or "").lower() == "pollinations":
            return True
        # Inspect SmartLLMRouter: auto mode with no cloud key and Ollama offline falls back to pollinations
        if hasattr(self.llm, "_cloud") and hasattr(self.llm, "_probe_ollama_chat_models"):
            if getattr(self.llm, "_cloud", None) is not None:
                return False
            if cfg is not None and str(getattr(cfg, "provider", "") or "").lower() == "openai_compatible":
                return False
            if cfg is not None and not bool(getattr(cfg, "enable_pollinations_fallback", True)):
                return False
            try:
                models = await self.llm._probe_ollama_chat_models()
                return not bool(models)
            except Exception:
                return True
        return False

    def parse_fast_plan(self, user_text: str, *, has_active_draft: bool = False) -> ActionPlan | None:
        raw = (user_text or "").strip()
        if not raw:
            return None
        browser_mode = "managed" if _MANAGED_BROWSER_RE.search(raw) else self.default_browser_mode

        # Pending draft follow-up commands
        if has_active_draft:
            if _CONFIRM_SEND_RE.match(raw):
                return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.CHAT_SEND)], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]
            if _READ_DRAFT_RE.match(raw):
                return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.CHAT_READ_DRAFT)], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]
            if _CLEAR_ONLY_RE.match(raw):
                return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.CHAT_CLEAR, text="")], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]
            m_rt = _CLEAR_RETYPE_RE.match(raw)
            if m_rt and m_rt.group(1).strip():
                return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.CHAT_CLEAR, text=m_rt.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        # Screenshot
        m_shot = _SCREENSHOT_RE.match(raw)
        if m_shot:
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.SCREENSHOT, path=(m_shot.group(1) or "").strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        # Current open chat window draft (ALWAYS contact="", NEVER auto-send!)
        m_cur_chat = _CHAT_CURRENT_WINDOW_RE.match(raw)
        if m_cur_chat:
            app_raw = (m_cur_chat.group(1) or "").strip()
            app = _norm_chat_app(app_raw) if app_raw else ""
            msg = _strip_no_send(re.sub(r"[，,、\s]*(?:并|然后|再)?(?:发送|发出去|发过去)$", "", m_cur_chat.group(2)).strip())
            if msg:
                return ActionPlan(
                    goal=raw,
                    steps=[GUIAction(action=ActionType.CHAT_DRAFT, app=app, contact="", text=msg)],
                    source="deterministic",
                    browser_mode=browser_mode,  # type: ignore[arg-type]
                )

        # 5 Chat apps -> ALWAYS chat_draft (NEVER auto-send!)
        m_chat = _CHAT_DRAFT_RE.match(raw) or _CHAT_GIVE_DRAFT_RE.match(raw)
        if m_chat:
            app = _norm_chat_app(m_chat.group(1))
            contact = m_chat.group(2).strip(" 「」\"“”'，,的聊天框对话框里中")
            msg = _strip_no_send(re.sub(r"[，,、\s]*(?:并|然后|再)?(?:发送|发出去|发过去)$", "", m_chat.group(3)).strip())
            if msg:
                return ActionPlan(
                    goal=raw,
                    steps=[GUIAction(action=ActionType.CHAT_DRAFT, app=app, contact=contact, text=msg)],
                    source="deterministic",
                    browser_mode=browser_mode,  # type: ignore[arg-type]
                )

        # Contact selection without explicit app name (e.g. "选中我的手机发送你真帅")
        m_sel = _CHAT_SELECT_SEND_RE.match(raw)
        if m_sel:
            app_raw = (m_sel.group(1) or "").strip()
            app = _norm_chat_app(app_raw) if app_raw else ""
            contact = m_sel.group(2).strip(" 「」\"“”'，,的聊天框对话框里中")
            msg = _strip_no_send(re.sub(r"[，,、\s]*(?:并|然后|再)?(?:发送|发出去|发过去)$", "", m_sel.group(3)).strip())
            if contact and msg:
                return ActionPlan(
                    goal=raw,
                    steps=[GUIAction(action=ActionType.CHAT_DRAFT, app=app, contact=contact, text=msg)],
                    source="deterministic",
                    browser_mode=browser_mode,  # type: ignore[arg-type]
                )

        # Close window (always flagged high-risk requiring confirmation)
        m_cw = _CLOSE_WIN_RE.match(raw)
        if m_cw and "标签" not in raw:
            tgt = m_cw.group(1).strip()
            if tgt:
                return ActionPlan(
                    goal=raw,
                    steps=[GUIAction(action=ActionType.CLOSE_WINDOW, target=tgt)],
                    source="deterministic",
                    browser_mode=browser_mode,  # type: ignore[arg-type]
                )

        # Short video search (抖音 / 快手 — prefer native installed desktop client unless user asks for web!)
        m_vid = _VIDEO_SEARCH_RE.match(raw)
        if m_vid:
            plat, q = m_vid.group(1).strip(), m_vid.group(2).strip()
            prefer_web = any(k in raw.lower() for k in ("网页版", "浏览器", "edge", "chrome"))
            return ActionPlan(
                goal=raw,
                steps=[
                    GUIAction(
                        action=ActionType.OPEN_URL,
                        target=plat,
                        text=q,
                        verify_expect=q,
                        meta={"prefer_native": not prefer_web},
                    )
                ],
                source="deterministic",
                browser_mode=browser_mode,  # type: ignore[arg-type]
            )

        # Short video swipe
        m_sw = _VIDEO_SWIPE_RE.search(raw)
        if m_sw:
            verb, num = m_sw.group(1), m_sw.group(2)
            direction = "up" if any(k in verb for k in ("上滑", "往上", "向上", "上一个")) else "down"
            return ActionPlan(
                goal=raw,
                steps=[GUIAction(action=ActionType.VIDEO_SWIPE, direction=direction, amount=_parse_count(num))],  # type: ignore[arg-type]
                source="deterministic",
                browser_mode=browser_mode,  # type: ignore[arg-type]
            )

        if _VIDEO_PAUSE_RE.match(raw):
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.HOTKEY, keys=["space"])], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        # Browser search (e.g. "打开浏览器，哔哩哔哩搜索vivo手机")
        m_bs = _BROWSER_SEARCH_RE.search(raw)
        if m_bs:
            site, q = m_bs.group(1).strip(), m_bs.group(2).strip()
            return ActionPlan(
                goal=raw,
                steps=[
                    GUIAction(action=ActionType.OPEN_URL, target=site, text=q, verify_expect=q),
                    GUIAction(action=ActionType.BROWSER_READ_TOP, text=q, amount=3),
                ],
                source="deterministic",
                browser_mode=browser_mode,  # type: ignore[arg-type]
            )

        m_bo = _BROWSER_OPEN_ONLY_RE.search(raw)
        if m_bo:
            site = (m_bo.group(1) or m_bo.group(2) or "").strip()
            has_browser_hint = any(k in raw.lower() for k in ("浏览器", "网页版", "edge", "chrome"))
            if site.lower() in ("抖音", "douyin", "快手", "kuaishou") and not has_browser_hint:
                return ActionPlan(
                    goal=raw,
                    steps=[GUIAction(action=ActionType.OPEN_APP, target=site)],
                    source="deterministic",
                    browser_mode=browser_mode,  # type: ignore[arg-type]
                )
            return ActionPlan(
                goal=raw,
                steps=[GUIAction(action=ActionType.OPEN_URL, target=site)],
                source="deterministic",
                browser_mode=browser_mode,  # type: ignore[arg-type]
            )

        # Scroll & browser tabs
        m_sc = _SCROLL_RE.match(raw)
        if m_sc:
            w = m_sc.group(1)
            d = "bottom" if "底" in w else ("top" if "顶" in w else ("up" if "上" in w else "down"))
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.SCROLL, direction=d, amount=1)], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        m_tb = _TAB_RE.match(raw)
        if m_tb:
            w = m_tb.group(1)
            op = "new" if "新" in w else ("close" if "关" in w else ("switch" if "切" in w else ("refresh" if "刷新" in w else "back")))
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.BROWSER_TAB, operation=op)], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        # Open specific file (before folder)
        m_file = _FILE_RE.match(raw)
        if m_file:
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.OPEN_FILE, path=m_file.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        # Standalone apps (BEFORE folder regex so "打开我桌面上的抖音软件" never misroutes to OPEN_FOLDER!)
        m_app = _OPEN_STANDALONE_APP_RE.match(raw)
        if m_app:
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.OPEN_APP, target=m_app.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        # Open folder
        m_fold = _FOLDER_RE.match(raw)
        if m_fold:
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.OPEN_FOLDER, path=m_fold.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        # Focus window / window controls (unified via ActionExecutor)
        if _WIN_MIN_ALL_RE.match(raw):
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.WINDOW_CONTROL, operation="minimize_all")], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]
        if _WIN_LIST_RE.match(raw):
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.WINDOW_CONTROL, operation="list")], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]
        m_min = _WIN_MIN_RE.match(raw)
        if m_min and m_min.group(1).strip():
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.WINDOW_CONTROL, operation="minimize", target=m_min.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]
        m_max = _WIN_MAX_RE.match(raw)
        if m_max and m_max.group(1).strip():
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.WINDOW_CONTROL, operation="maximize", target=m_max.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]
        m_res = _WIN_RESTORE_RE.match(raw)
        if m_res and m_res.group(1).strip():
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.WINDOW_CONTROL, operation="restore", target=m_res.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        m_foc = _FOCUS_RE.match(raw)
        if m_foc:
            return ActionPlan(goal=raw, steps=[GUIAction(action=ActionType.FOCUS_WINDOW, match=m_foc.group(1).strip())], source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

        return None

    async def plan(
        self,
        user_text: str,
        observation: ScreenObservation | None = None,
        *,
        has_active_draft: bool = False,
        token: CancellationToken | None = None,
    ) -> ActionPlan:
        fast = self.parse_fast_plan(user_text, has_active_draft=has_active_draft)
        if fast is not None:
            return fast
        if self.llm is None:
            raise ValueError(f"无法直接解析指令且未配置 LLM 规划器：{user_text}")
        return await self._plan_with_llm(user_text, observation, token=token)

    async def _plan_with_llm(
        self,
        goal: str,
        observation: ScreenObservation | None,
        *,
        extra_context: str = "",
        source: str = "llm",
        token: CancellationToken | None = None,
    ) -> ActionPlan:
        assert self.llm is not None
        if not self.allow_public_screen_summary and await self._is_using_public_untrusted_llm():
            raise PermissionError(
                "隐私保护：当前为免密钥公共大模型回退（pollinations），已禁止发送屏幕摘要；请启动本地 Ollama 或配置可信云端 API Key。"
            )
        screen_summary = observation.to_planner_summary() if observation is not None else "无屏幕摘要"
        system_prompt = (
            "你是桌面 GUI 动作规划器。你必须且只能输出严格 JSON，禁止任何自然语言解释、前后缀或 Markdown 以外的文字。\n"
            "输出格式：{\"steps\": [{\"action\": \"...\", ...}]}\n"
            "可用 action：open_app(target), focus_window(match), open_url(target,text), browser_tab(operation), "
            "browser_read_top(text,amount), chat_draft(app,contact,text), chat_send(), chat_clear(text), "
            "video_swipe(direction,amount), open_folder(path), open_file(path), click(by,value,anchor), "
            "type(text,method), hotkey(keys), scroll(direction,amount), wait(until,value,timeout_s), "
            "clipboard(operation,text), screenshot(path), speak(text), ask_user(question,options)。\n"
            "安全铁律：发消息只能规划 chat_draft（填完停住），禁止直接规划 chat_send！"
        )
        user_prompt = f"用户目标：{goal}\n当前屏幕状态：\n{screen_summary}\n"
        if extra_context:
            user_prompt += f"\n补充上下文：\n{extra_context}\n"

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        for attempt in range(2):
            parts: list[str] = []
            async for chunk in self.llm.stream_chat(messages, tools=None, temperature=0.1, top_p=0.9, token=token):
                if chunk.delta_text:
                    parts.append(chunk.delta_text)
            raw_out = "".join(parts).strip()
            parsed = _extract_json_payload(raw_out)
            if parsed is not None:
                raw_steps = parsed.get("steps", []) if isinstance(parsed, dict) else parsed
                if isinstance(raw_steps, list) and raw_steps:
                    try:
                        actions = [GUIAction.from_json_dict(item) for item in raw_steps]
                        # Enforce safety: never allow LLM planner to auto-emit chat_send directly
                        safe_actions = [
                            GUIAction(action=ActionType.ASK_USER, question="要发送这条消息吗？", options=["发送", "取消"])
                            if a.action == ActionType.CHAT_SEND
                            else a
                            for a in actions
                        ]
                        return ActionPlan(goal=goal, steps=safe_actions, source=source, browser_mode=self.default_browser_mode)  # type: ignore[arg-type]
                    except Exception:
                        pass
            if attempt == 0:
                messages.append({"role": "assistant", "content": raw_out})
                messages.append({"role": "user", "content": "输出不是合法 JSON 动作序列，请仅返回纯 JSON：{\"steps\":[...]}。"})
        raise ValueError("LLM 规划器连续两次未返回合法 JSON 动作序列。")

    async def replan_remaining(
        self,
        original_goal: str,
        remaining_steps: list[GUIAction],
        correction: str,
        observation: ScreenObservation | None = None,
        *,
        token: CancellationToken | None = None,
    ) -> ActionPlan:
        """Replan ONLY remaining steps after failure or mid-flight user redirection (e.g. '改成发给王五')."""
        m_redir = _CHAT_REDIRECT_RE.search(correction or "")
        if m_redir and remaining_steps:
            new_contact = m_redir.group(1).strip(" 「」\"“”'的")
            updated: list[GUIAction] = []
            patched = False
            for step in remaining_steps:
                if step.action == ActionType.CHAT_DRAFT:
                    updated.append(step.model_copy(update={"contact": new_contact}))
                    patched = True
                else:
                    updated.append(step)
            if patched:
                return ActionPlan(goal=f"{original_goal}（改为发给{new_contact}）", steps=updated, source="replan", browser_mode=self.default_browser_mode)  # type: ignore[arg-type]

        # If correction itself is a clear fast plan (e.g. "改成打开B站搜xxx"), apply directly
        fast = self.parse_fast_plan(correction)
        if fast is not None:
            return fast.model_copy(update={"source": "replan"})

        if self.llm is not None:
            extra = (
                f"原剩余步骤：{json.dumps([s.to_compact_dict() for s in remaining_steps], ensure_ascii=False)}\n"
                f"中断/修正说明：{correction}"
            )
            return await self._plan_with_llm(original_goal, observation, extra_context=extra, source="replan", token=token)

        raise ValueError(f"无法重规划剩余步骤：{correction}")
