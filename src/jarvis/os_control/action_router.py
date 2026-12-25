"""Deterministic zero-hallucination direct action router for v6.2 desktop, Sky context & browser commands."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from jarvis.os_control.windows import AppLauncher, resolve_known_folder


@dataclass(frozen=True)
class DirectAction:
    tool: str
    arguments: dict[str, Any]


@dataclass
class PendingChatAction:
    """Remembers an incomplete QQ/WeChat action across turns (e.g. waiting for contact name or send confirmation)."""

    app: str
    contact: str
    message: str
    auto_send: bool = False
    awaiting_send_confirm: bool = False
    created_at: float = field(default_factory=time.monotonic)

    def is_expired(self, ttl_seconds: float = 180.0) -> bool:
        return (time.monotonic() - self.created_at) > ttl_seconds


# 0. Active chat inspection (Sky context query — NEVER fire when user asks to type/send!)
_INSPECT_CHAT_RE = re.compile(
    r"(?:(?:当前|现在|目前).{0,6}(?:聊天框|对话框|聊天窗口).{0,6}(?:是谁|哪个|什么)|"
    r"(?:当前|现在|目前).{0,4}(?:聊的是谁|在和谁聊|是谁的聊天)|"
    r"(?:看看|看下|查看|识别|告诉我).{0,6}(?:QQ|微信).{0,6}(?:是谁|聊天框|对话框|聊的是谁))",
    re.IGNORECASE,
)
_WRITE_VERB_RE = re.compile(r"(输入|填入|写上|打上|发送|发一条|发消息|把)")
_LEADING_FILLER_RE = re.compile(
    r"^(?:(?:你好呀|你好|嗨|哈喽|糖果|贾维斯|嗯+|哎+|诶+|唉+|哦+|啊+|那个|对了|那|还有|并|请问|麻烦你?|请你?)[，,、\s。！!]*)+"
)
_EXPLICIT_CLAUSE_ACTION_RE = re.compile(
    r"(?:打开|启动|切到|切换到|列出|最小化|显示桌面|在\s*qq|在\s*微信|在当前|在百度|在\s*b站|在知乎)",
    re.IGNORECASE,
)

# 1. QQ / WeChat WITH contact name
_CHAT_WITH_CONTACT_RE = re.compile(
    r"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?(?:打开|切到)?\s*在\s*(QQ|微信|wechat|weixin)\s*"
    r"(?:里|中|上)?(?:找到|找一下|找|搜索|搜一下|打开)\s*(.+?)"
    r"(?:[，,、\s]*(?:并|然后|再)?\s*(?:在聊天框|在对话框|在输入框|聊天框|对话框|输入框)(?:里|中)?"
    r"|[，,、\s]*(?:并|然后|再)?(?:给他|给她|给ta)?\s*)"
    r"(?:输入|填上?|写上?|发一条(?:消息)?|发送消息|发消息|发送|发)\s*(?:一个|一条)?(?:内容|消息)?\s*(?:[是为：:]\s*)?"
    r"[「\"“']?(.+?)[」\"”']?\s*[。！!？?]*$",
    re.IGNORECASE,
)

# 1b. Natural alternate: "给QQ里的张三发一条消息说我到了"
_CHAT_GIVE_RE = re.compile(
    r"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?给\s*(QQ|微信|wechat|weixin)\s*(?:里|中|上)?(?:的)?\s*(.+?)\s*"
    r"(?:发一条(?:消息)?|发送消息|发消息|发个消息|发|输入)\s*(?:说|内容[是为：:]|[：:])?\s*"
    r"[「\"“']?(.+?)[」\"”']?\s*[。！!？?]*$",
    re.IGNORECASE,
)

# 2. QQ / WeChat WITHOUT contact name (draft/send in CURRENT open chat!)
_CHAT_NO_CONTACT_PATTERNS = [
    # "帮我在QQ里发一个信息，把「你好」输入在聊天框里但是不发送，由我来发送"
    re.compile(
        r"(?:在)?\s*(QQ|微信|wechat|weixin)\s*(?:里|中|上)?.*?"
        r"把\s*[「\"“']?(.+?)[」\"”']?\s*(?:输入|填|写|打)(?:到|进|在)?(?:聊天框|对话框|输入框)(?:里|中)?(.*)$",
        re.IGNORECASE,
    ),
    # "在QQ聊天框里输入「晚上吃饭」但是不发送"
    re.compile(
        r"(?:在|到)?\s*(QQ|微信|wechat|weixin)\s*(?:的)?(?:聊天框|对话框|输入框)(?:里|中)?\s*"
        r"(?:输入|填上?|写上?|打上?)\s*(?:内容|消息)?\s*(?:[是为：:]\s*)?[「\"“']?(.+?)[」\"”']?$",
        re.IGNORECASE,
    ),
    # "在QQ里输入「晚上吃饭」，不要发送"
    re.compile(
        r"(?:在)\s*(QQ|微信|wechat|weixin)\s*(?:里|中|上)?\s*"
        r"(?:输入|填上?|写上?)\s*(?:内容|消息)?\s*(?:[是为：:]\s*)?[「\"“']?(.+?)[」\"”']?$",
        re.IGNORECASE,
    ),
    # "把「晚上吃饭」输入到QQ聊天框里"
    re.compile(
        r"把\s*[「\"“']?(.+?)[」\"”']?\s*(?:输入|填|写|打)(?:到|进|在)\s*"
        r"(QQ|微信|wechat|weixin)\s*(?:的)?(?:聊天框|对话框|输入框)?(?:里|中)?(.*)$",
        re.IGNORECASE,
    ),
]
# "在当前这个聊天框里输入这个你真帅。" / "并在当前这个聊天页里发送一个文字，文字是这样的，你太帅了。"
_CURRENT_CHATBOX_RE = re.compile(
    r"(?:在|到)?\s*(?:当前(?:这个|那个)?|这个|那个)(?:的)?(?:聊天框|聊天页|聊天窗口|对话框|输入框)(?:里|中)?\s*"
    r"(?:输入|填上?|写上?|打上?|发送|发)(?:一个|一条)?(?:文字|消息|内容|这个|那个|一句|一下)?\s*"
    r"(?:[，,：:]\s*(?:文字|消息|内容)?(?:是(?:这样)?的)?\s*[，,：:]\s*|[是为：:]\s*)?"
    r"[「\"“']?(.+?)[」\"”']?$",
    re.IGNORECASE,
)

# 3. Targeted webpage typing
_WEB_TYPE_RE = re.compile(
    r"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?(?:在)\s*"
    r"(当前网页|当前页面|这个网页|这个页面|网页|浏览器|b站|bilibili|哔哩哔哩|知乎|百度|必应|bing|github|淘宝|京东|小红书|抖音|微博|豆瓣|youtube|google|谷歌)"
    r"(?:的)?(?:搜索框|输入框)?(?:里|中|上)?\s*(?:输入|填入|写上|打上)\s*[「\"“']?(.+?)[」\"”']?\s*[。！!]*$",
    re.IGNORECASE,
)

# 4. Browser open site + optional search
_SITE_NAMES_PAT = (
    r"b站|bilibili|哔哩哔哩|知乎|百度|必应|bing|github|淘宝|京东|小红书|抖音网页版|抖音|douyin|快手|kuaishou|微博|豆瓣|youtube|google|谷歌"
)
_BROWSER_OPEN_RE = re.compile(
    rf"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?"
    rf"(?:(?:在|用|打开)\s*(?:本机|默认)?(?:edge|chrome|谷歌)?浏览器(?:里|中|里的|上的)?[，,、\s]*)?"
    rf"(?:打开|前往|进入|访问|用\s*edge\s*打开|用浏览器打开)?\s*(?:一下)?\s*"
    rf"(?:浏览器(?:里|中|上)?的\s*)?(?:网页版\s*)?"
    rf"({_SITE_NAMES_PAT})"
    rf"(?:\s*[，,、]?\s*(?:并|然后|再)?(?:搜一下|搜索一下|搜索|搜|查一下|找一下)\s*(.+?))?\s*[吧啊呀哦呢。！!]*$",
    re.IGNORECASE,
)

# 5. Explicit folder / directory open (checked BEFORE app launch!)
_EXPLICIT_FOLDER_RE = re.compile(
    r"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?(?:打开|进入|浏览)\s*(?:一下)?\s*(.+?)(?:这个|那个)?(?:文件夹|目录)[吧啊呀哦呢。！!]*$"
)
_SCOPED_OPEN_RE = re.compile(
    r"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?(?:打开|进入|浏览)\s*(?:一下)?\s*((?:桌面|下载|文档|图片|音乐|视频|c盘|d盘)(?:(?:上|里|中)?(?:的)?.+)?)[吧啊呀哦呢。！!]*$",
    re.IGNORECASE,
)

# 6. Window quick controls
_WIN_LIST_RE = re.compile(r"(?:列出|查看|显示).{0,4}窗口|有哪些窗口")
_WIN_MIN_ALL_RE = re.compile(r"最小化所有窗口|全部最小化|显示桌面")
_WIN_FOCUS_RE = re.compile(r"^(?:请你?|你)?(?:帮我)?(?:切到|切换到)\s*(.+?)(?:窗口)?[吧啊呀。！!]*$")

# 7. Local app launch
_APP_OPEN_RE = re.compile(
    r"^(?:请你?|麻烦你?|你)?(?:帮我|给我)?(?:打开|启动)\s*(?:一下)?\s*(?:桌面上的)?(.+?)[吧啊呀哦呢。！!]*$"
)

_TRAILING_SEND_RE = re.compile(r"[，,、\s]*(?:并|然后|再)?(?:发送|发出去|发过去)[吧啊呀。！!]*$")
_NO_SEND_RE = re.compile(r"(?:[，,、\s]*(?:但是|但|先|不过)?\s*)?(?:不发送|不要发送|不要发|别发送|别发|先别发|不用发|由我来发(?:送)?|我自己发(?:送)?|我来发(?:送)?|只输入|先输入)[吧啊呀。！!]*$")
_ANY_NO_SEND_RE = re.compile(r"(不发送|不要发送|不要发|别发送|别发|先别发|不用发|由我来发|我自己发|我来发|只输入|先输入)")
_TRAILING_ENTER_RE = re.compile(r"[，,、\s]*(?:并|然后|再)?(?:回车|按回车|搜索|确认)[吧啊呀。！!]*$")

_CANCEL_PENDING_RE = re.compile(r"^(?:算了|取消|不用了|不要了|先不用|撤回)[吧啊呀。！!]*$")
_CONFIRM_SEND_RE = re.compile(r"^(?:帮我)?(?:发出去|发送吧|确认发送|发吧|直接发)[吧啊呀。！!]*$")
_FOLLOWUP_CONTACT_RE = re.compile(
    r"^(?:是|就是|发给|给|找|找到|联系人是|对象是|发到|发到给|在|打开)\s*(?:的)?\s*[「\"“']?(.+?)[」\"”']?\s*(?:的)?(?:聊天框|对话框|聊天窗口|窗口|那里|那边)?[吧啊呀。！!]*$"
)


_FOLLOWUP_CLAUSE_CONTACT_RE = re.compile(
    r"(?:就是|联系人是|对象是|发给|找到|找|是)\s*(?:这个|那个)?\s*[「\"“']?([^，,。！!？?]{1,18})[」\"”']?(?:的聊天框|的对话框|的聊天窗口|的窗口)?\s*[。！!]*$"
)
_FOLLOWUP_DRAFT_ONLY_RE = re.compile(r"(不发送|不要发|发不发送|由我来决定|我自己发|在聊天框里就可以|只输入)")


def _strip_leading_fillers(text: str) -> str:
    cur = (text or "").strip()
    cleaned = _LEADING_FILLER_RE.sub("", cur).strip()
    return cleaned if cleaned else cur


def _strip_quotes(s: str) -> str:
    return s.strip().strip("「」\"“”'。！!").strip()


def _normalize_app(raw: str) -> str:
    low = (raw or "").strip().lower()
    return "微信" if low in ("微信", "wechat", "weixin") else "qq"


def _strip_no_send_tail(msg: str) -> str:
    prev = None
    cur = msg.strip()
    while prev != cur:
        prev = cur
        cur = _NO_SEND_RE.sub("", cur).strip(" ，,、。！!")
    return _strip_quotes(cur)


def parse_followup_action(user_text: str, pending: PendingChatAction) -> DirectAction | None:
    """Resolve a short follow-up reply (like '是张三的聊天框' or '张三') against a pending chat action."""
    raw = (user_text or "").strip()
    if not raw or pending.is_expired():
        return None
    if _CANCEL_PENDING_RE.match(raw):
        return DirectAction(tool="__cancel_pending__", arguments={})

    if pending.awaiting_send_confirm and _CONFIRM_SEND_RE.match(raw):
        return DirectAction(
            tool="send_chat_message",
            arguments={
                "app": pending.app,
                "contact": pending.contact,
                "message": pending.message,
                "auto_send": True,
            },
        )

    if not pending.contact:
        # Don't swallow obvious new commands or questions
        if raw.startswith("/") or any(q in raw for q in ("打开", "搜索", "查一下", "几点", "天气", "新闻", "吗", "？", "?")):
            return None
        auto_send = False if _FOLLOWUP_DRAFT_ONLY_RE.search(raw) else pending.auto_send
        # Check multi-clause replies from last clause backward (e.g. "在聊天框里就可以了。由我来决定发不发送，就是这个ME的小号。")
        clauses = [c.strip() for c in re.split(r"[。；;，,！!]+", raw) if c.strip()]
        contact = ""
        for cl in reversed(clauses):
            mc = _FOLLOWUP_CLAUSE_CONTACT_RE.search(cl)
            if mc:
                cand = _strip_quotes(mc.group(1))
                cand = re.sub(r"(?:的)?(?:聊天框|对话框|聊天窗口|窗口)$", "", cand).strip()
                if cand and cand not in ("我", "你", "他", "她", "这个", "那个"):
                    contact = cand
                    break
        if not contact:
            m = _FOLLOWUP_CONTACT_RE.match(raw)
            contact = _strip_quotes(m.group(1)) if m else _strip_quotes(raw).rstrip("。！!，,")
            contact = re.sub(r"(?:的)?(?:聊天框|对话框|聊天窗口|窗口)$", "", contact).strip()
        if contact and 1 <= len(contact) <= 18:
            return DirectAction(
                tool="send_chat_message",
                arguments={
                    "app": pending.app,
                    "contact": contact,
                    "message": pending.message,
                    "auto_send": auto_send,
                },
            )
    return None


def parse_direct_action(user_text: str, launcher: AppLauncher | None = None) -> DirectAction | None:
    """Parse unambiguous browser/desktop commands into deterministic tool calls (zero LLM hallucination)."""
    raw = (user_text or "").strip()
    if not raw or raw.startswith("/"):
        return None
    text = _strip_leading_fillers(raw)
    hit = _match_direct_single(text, launcher)
    if hit is not None:
        return hit

    # First-clause fallback for trailing ASR noise (e.g. "帮我打开QQ啊，你要东西吗？")
    if re.search(r"[，,。！!？?]", text):
        first_clause = re.split(r"[，,。！!？?]", text, maxsplit=1)[0].strip()
        if first_clause and first_clause != text and _EXPLICIT_CLAUSE_ACTION_RE.search(first_clause):
            return _match_direct_single(first_clause, launcher)
    return None


def _match_direct_single(text: str, launcher: AppLauncher | None = None) -> DirectAction | None:
    # 0. Active chat inspection ("现在QQ里是谁的聊天框？") — never steal write/send commands!
    if not _WRITE_VERB_RE.search(text) and _INSPECT_CHAT_RE.search(text):
        app = "微信" if "微信" in text or "wechat" in text.lower() else "qq"
        return DirectAction(tool="inspect_active_chat", arguments={"app": app})

    # 1a. QQ / WeChat WITH contact name
    m = _CHAT_WITH_CONTACT_RE.match(text)
    if m:
        app = _normalize_app(m.group(1))
        contact = _strip_quotes(m.group(2)).strip(" ，,、里中")
        message = m.group(3).strip()
        auto_send = False
        if _ANY_NO_SEND_RE.search(text):
            auto_send = False
            message = _strip_no_send_tail(message)
        elif _TRAILING_SEND_RE.search(message) or any(k in text for k in ("发送", "发一条", "发消息", "发给")):
            auto_send = True
        message = _TRAILING_SEND_RE.sub("", message).strip(" ，,、")
        message = _strip_quotes(message)
        if contact and message:
            return DirectAction(
                tool="send_chat_message",
                arguments={"app": app, "contact": contact, "message": message, "auto_send": auto_send},
            )

    # 1b. "给QQ里的张三发一条消息说我到了"
    m = _CHAT_GIVE_RE.match(text)
    if m:
        app = _normalize_app(m.group(1))
        contact = _strip_quotes(m.group(2)).strip(" ，,、里中")
        message = m.group(3).strip()
        auto_send = not bool(_ANY_NO_SEND_RE.search(text))
        if not auto_send:
            message = _strip_no_send_tail(message)
        else:
            message = _TRAILING_SEND_RE.sub("", message).strip(" ，,、")
        message = _strip_quotes(message)
        if contact and message:
            return DirectAction(
                tool="send_chat_message",
                arguments={"app": app, "contact": contact, "message": message, "auto_send": auto_send},
            )

    # 2. QQ / WeChat WITHOUT contact name (draft/send in CURRENT open chat!)
    for idx, pat in enumerate(_CHAT_NO_CONTACT_PATTERNS):
        m = pat.search(text)
        if not m:
            continue
        if idx == 3:
            raw_msg, raw_app, tail = m.group(1), m.group(2), m.group(3)
        elif idx == 0:
            raw_app, raw_msg, tail = m.group(1), m.group(2), m.group(3)
        else:
            raw_app, raw_msg, tail = m.group(1), m.group(2), ""
        app = _normalize_app(raw_app)
        has_no_send = bool(_ANY_NO_SEND_RE.search(text))
        message = _strip_no_send_tail(raw_msg)
        if not has_no_send:
            message = _TRAILING_SEND_RE.sub("", message).strip(" ，,、")
        message = _strip_quotes(message)
        auto_send = False if has_no_send else bool(_TRAILING_SEND_RE.search(tail or raw_msg))
        if message:
            return DirectAction(
                tool="send_chat_message",
                arguments={"app": app, "contact": "", "message": message, "auto_send": auto_send},
            )

    m = _CURRENT_CHATBOX_RE.search(text)
    if m:
        has_no_send = bool(_ANY_NO_SEND_RE.search(text))
        message = _strip_no_send_tail(m.group(1))
        if not has_no_send:
            message = _TRAILING_SEND_RE.sub("", message).strip(" ，,、")
        message = _strip_quotes(message)
        auto_send = False if has_no_send else bool(_TRAILING_SEND_RE.search(m.group(1)))
        if message:
            app = "微信" if "微信" in text else "qq"
            return DirectAction(
                tool="send_chat_message",
                arguments={"app": app, "contact": "", "message": message, "auto_send": auto_send},
            )

    # 3. Targeted webpage input
    m = _WEB_TYPE_RE.match(text)
    if m:
        site_raw = m.group(1).strip()
        site = "" if site_raw in ("当前网页", "当前页面", "这个网页", "这个页面", "网页", "浏览器") else site_raw
        val = m.group(2).strip()
        press_enter = bool(_TRAILING_ENTER_RE.search(val))
        val = _TRAILING_ENTER_RE.sub("", val).strip()
        val = _strip_quotes(val)
        if val:
            return DirectAction(
                tool="browser_control",
                arguments={"action": "type", "site": site, "text": val, "press_enter": press_enter},
            )

    # 4. Browser open site (+ optional search)
    m = _BROWSER_OPEN_RE.match(text)
    if m:
        site = m.group(1).strip()
        query = (m.group(2) or "").strip()
        return DirectAction(
            tool="browser_open",
            arguments={"target": site, "search_query": query},
        )

    # 5a. Explicit folder/directory open
    m = _EXPLICIT_FOLDER_RE.match(text)
    if m:
        target = m.group(1).strip()
        if target:
            return DirectAction(tool="open_folder", arguments={"path": target})

    # 5b. Scoped path open ("打开桌面上的重要文件吧")
    m = _SCOPED_OPEN_RE.match(text)
    if m:
        target = m.group(1).strip()
        resolved = resolve_known_folder(target)
        if resolved is not None:
            return DirectAction(tool="open_folder", arguments={"path": target})
        if launcher is not None:
            sub = re.sub(r"^(桌面|下载|文档|c盘|d盘)(?:上|里|中)?(?:的)?", "", target, flags=re.IGNORECASE).strip()
            if sub and launcher.find(sub) is not None:
                return DirectAction(tool="launch_app", arguments={"name": sub})

    # 6. Window quick controls
    if _WIN_MIN_ALL_RE.search(text):
        return DirectAction(tool="window_control", arguments={"action": "minimize_all"})
    if _WIN_LIST_RE.search(text):
        return DirectAction(tool="window_control", arguments={"action": "list"})
    m = _WIN_FOCUS_RE.match(text)
    if m:
        target = m.group(1).strip()
        if target and len(target) <= 20:
            return DirectAction(tool="window_control", arguments={"action": "focus", "target": target})

    # 7. Local app launch
    m = _APP_OPEN_RE.match(text)
    if m and launcher is not None:
        candidate = m.group(1).strip()
        if candidate and len(candidate) <= 24 and not any(q in candidate for q in ("什么", "怎么", "为什么", "吗", "？", "?")):
            hit = launcher.find(candidate)
            if hit is not None:
                return DirectAction(tool="launch_app", arguments={"name": candidate})

    return None
