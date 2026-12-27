"""Planning layer: deterministic fast planner + strict-JSON LLM planner + mid-task replanner."""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction, ScreenObservation
from jarvis.llm.base import LLMProvider
from jarvis.os_control.desktop import _WINDOW_ALIASES, normalize_window_query

_MANAGED_BROWSER_RE = re.compile(r"(托管浏览器|cdp浏览器|用托管)", re.IGNORECASE)
_REPLAY_RE = re.compile(r"(刚才那几步|重放给我看|操作回放|回放一下|重放步骤)")
_SCREENSHOT_RE = re.compile(r"^(?:帮我|请)?(?:截个图|截屏|截图保存|保存截图)(?:到\s*(.+))?[。！!]*$")

_CLEAR_WORDS = (
    "全部删掉",
    "全部删了",
    "全部清掉",
    "清空输入框",
    "清空",
    "清掉",
    "清除",
    "删掉",
    "删了",
    "删除",
    "删一下",
    "去掉",
    "不要了",
    "别要了",
    "全删",
)  # 长词在前，刻意不含“重来/重新输入”以免和 _CLEAR_RETYPE_RE 冲突
_CANCEL_WORDS = (
    "不要发了",
    "不要发",
    "不发了",
    "不发",
    "别发了",
    "别发",
    "先别发",
    "不发送",
    "取消",
    "算了",
    "拒绝",
    "不允许",
    "不",
)  # 长词在前，“不”放最后
_SFX = r"[吧啊呀了啊哦嗯了。！!，,、\s]*"
_PURE_CLEAR_CMD_RE = re.compile(r"^(?:(?:" + "|".join(_CLEAR_WORDS) + r")" + _SFX + r")+$")
_PURE_CANCEL_CMD_RE = re.compile(r"^(?:(?:" + "|".join(_CANCEL_WORDS) + r")" + _SFX + r")+$")
# 无草稿兜底取消专用：不含单字“不/拒绝/不允许”，避免误伤日常聊天说“不”
_EXPLICIT_CANCEL_WORDS = tuple(w for w in _CANCEL_WORDS if len(w) >= 2 and w not in ("拒绝", "不允许"))
_EXPLICIT_CANCEL_RE = re.compile(r"^(?:(?:" + "|".join(_EXPLICIT_CANCEL_WORDS) + r")" + _SFX + r")+$")


def _norm_cmd_text(text: str) -> str:
    return (text or "").strip().strip("。！？，,.!?、；; \t\r\n")


def match_clear_cmd(text: str) -> bool:
    t = _norm_cmd_text(text)
    if t in ("删去", "删丢", "删净"):
        return True
    return bool(t and len(t) <= 24 and _PURE_CLEAR_CMD_RE.match(t))


_TARGETED_CLEAR_EXCLUDE_RE = re.compile(
    r"(?:改成|换成|重新输入|重新填|然后输入|再输入|并发|发送给|顺便发|"
    r"文件|文件夹|文档|桌面|回收站|好友|群成员|聊天记录|历史记录|消息记录|软件|程序|账号|QQ号|微信好友|联系人|照片|图片|视频|代码|脚本|"
    r"别删|别清|不要删|不要清|不用删|没让你删)",
    re.IGNORECASE,
)
_TARGETED_CLEAR_VERB_RE = re.compile(
    r"(?:清空|清掉|清除|清光|清干净|删掉|删除|删了|删一下|删去|删丢|删没|去掉|弄掉|擦掉|抹掉|消掉|不要了|别要了|全删)"
)
_TARGETED_CLEAR_TARGET_RE = re.compile(
    r"(?:当前聊天框|这个聊天框|现在这.{0,6}聊天框|当前窗口|这个窗口|聊天框|输入框|对话框|"
    r"框里的(?:字|文字|内容)|里面的(?:字|文字|内容)|刚输入的|刚打的|框里的字|上面的字|这段文字|那串字)"
)
_CLEAR_CORRECTION_EXCLUDE_RE = re.compile(r"(?:文件|文件夹|网页|代码|游戏|别删|别清|不要删|不要清|没让你删)")
_CLEAR_CORRECTION_RE = re.compile(
    r"(?:没(?:有)?(?:清空|清掉|删掉|删除|删干净)|"
    r"只(?:是)?选中|光选中|还是选中|选中(?:了)?(?:却|但)?(?:没|没有)(?:删|清)|"
    r"怎么(?:还)?没(?:删掉|删除|清空)|还(?:留着|在里面|在框里)|"
    r"再删(?:一?次)?|重新删|再清(?:一?次)?|重新清)"
)


def match_targeted_chat_clear(text: str) -> bool:
    """Match explicit requests to clear/delete text inside a chat/current input box."""
    t = _norm_cmd_text(text)
    if not (2 <= len(t) <= 32):
        return False
    if _TARGETED_CLEAR_EXCLUDE_RE.search(t):
        return False
    return bool(_TARGETED_CLEAR_VERB_RE.search(t) and _TARGETED_CLEAR_TARGET_RE.search(t))


def is_clear_correction(text: str) -> bool:
    """Match user corrections reporting that the previous chat clear failed or only selected text."""
    t = _norm_cmd_text(text)
    if not (2 <= len(t) <= 36):
        return False
    if _CLEAR_CORRECTION_EXCLUDE_RE.search(t):
        return False
    return bool(_CLEAR_CORRECTION_RE.search(t))


def match_cancel_cmd(text: str) -> bool:
    t = _norm_cmd_text(text)
    return bool(t and len(t) <= 24 and _PURE_CANCEL_CMD_RE.match(t))


def match_explicit_cancel_cmd(text: str) -> bool:
    t = _norm_cmd_text(text)
    return bool(t and len(t) <= 24 and _EXPLICIT_CANCEL_RE.match(t))


_CLEAR_ONLY_RE = _PURE_CLEAR_CMD_RE
_CLEAR_RETYPE_RE = re.compile(r"^(?:清空|改了|不对|重新输入)[，,、\s]*(?:重新输入|改成|换成|输入)?\s*[「\"“']?(.+?)[」\"”']?[。！!]*$")
_READ_DRAFT_RE = re.compile(r"^(?:先念一遍|念一遍|读一下|读一遍|念给我听|看看写了什么)[吧啊。！!]*$")
_CONFIRM_SEND_RE = re.compile(r"^(?:发送|发出去|确认发送|发吧|直接发|发过去|好的发送|嗯发吧)[吧啊。！!]*$")

_WEB_BROWSER_HINTS = ("网页版", "浏览器", "edge", "chrome", "http", "网址")
_SHORT_VIDEO_PLATFORMS = frozenset({"抖音", "douyin", "快手", "kuaishou"})
_SHORT_VIDEO_PLAT_RE = re.compile(r"(抖音|快手|douyin|kuaishou)", re.IGNORECASE)
_SHORT_VIDEO_SEARCH_VERB_RE = re.compile(r"(?:搜索结果|搜索一下|搜一下|找一下|查一下|看一下|看看|搜索|搜|找|查|看)")
_LEADING_OPEN_PLAT_RE = re.compile(
    r"^开\s*(抖音|快手|douyin|kuaishou|哔哩哔哩|bilibili|b站|微信|wechat|weixin|qq|钉钉|飞书|企业微信|浏览器|记事本|计算器)",
    re.IGNORECASE,
)

# Browser search: "打开浏览器，哔哩哔哩搜索vivo手机" / "打开B站搜vivo手机" / "帮我打开浏览器里的哔哩哔哩"
_SITE_PAT = r"哔哩哔哩|bilibili|b站|知乎|百度|必应|bing|github|淘宝|京东|小红书|微博|豆瓣|youtube|google|谷歌|抖音|douyin|快手|kuaishou"
_BROWSER_PREFIX_PAT = (
    r"^(?:请你?|麻烦你?)?(?:帮我|给我)?"
    r"(?:(?:在|用|打开)\s*(?:本机|默认|托管|cdp)?(?:edge|chrome|谷歌)?浏览器(?:里|中|里的|上的)?[，,、\s]*)?"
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
    r"^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:打开|启动|开|去|在|用)?\s*"
    r"(?:(?:我|电脑|本机)?(?:桌面|电脑)?(?:上|里)?(?:的)?\s*)?"
    r"(?:网页版\s*)?(抖音|快手|douyin|kuaishou)\s*(?:软件|客户端|应用|app|网页版)?\s*[，,、\s]*"
    r"(?:并|然后|再|里|中)?\s*(?:帮我)?(?:搜索结果|搜索一下|搜一下|找一下|查一下|看一下|看看|搜索|搜|找|查|看)\s*(.+?)[。！!？?]*$",
    re.IGNORECASE,
)
_VIDEO_OPEN_ONLY_RE = re.compile(
    r"^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:打开|启动|开)\s*"
    r"(?:(?:我|电脑|本机)?(?:桌面|电脑)?(?:上|里)?(?:的)?\s*)?"
    r"(抖音|快手|douyin|kuaishou)\s*(?:软件|客户端|应用|app)?[吧啊呢。！!\s]*$",
    re.IGNORECASE,
)
_VIDEO_SWIPE_RE = re.compile(
    r"(下滑|往下滑|向下滑|上滑|往上滑|向上滑|回到上一个|上一个视频|下一个视频)\s*([0-9一二两三四五六七八九十]+)?\s*(?:个|条)?(?:视频)?",
)
_VIDEO_PAUSE_RE = re.compile(r"^(?:暂停|继续播放|播放|暂停播放|恢复播放)[吧啊。！!]*$")

# Unified 5 chat apps: ALWAYS draft-only (NEVER auto-send!)
_CHAT_APPS_PAT = r"微信|wechat|weixin|qq|钉钉|dingtalk|飞书|feishu|企业微信|wxwork"
_CHAT_WIN_NOUN_PAT = r"(?:聊天页面|聊天窗口|聊天框|聊天界面|聊天页|对话框|会话框|输入框|页面|窗口)"
_CHAT_CURRENT_MOD_PAT = r"(?:当前|目前|现在|这个|那个)(?:已?打开|正?打开|激活|所在)?(?:的)?\s*(?:这个|那个)?"
_CURRENT_CONTACT_NOISE_RE = re.compile(
    r"(当前|目前|现在|这个|那个|聊天框|聊天窗口|聊天页面|聊天界面|聊天页|对话框|会话框|输入框)"
)
_CHAT_CURRENT_WINDOW_RE = re.compile(
    rf"^(?:请你?|麻烦你?)?(?:帮我|给我)?"
    rf"(?:"
    rf"(?:(?:打开|切到|在|开)\s*(?P<app1>{_CHAT_APPS_PAT})\s*(?:软件|客户端)?[，,、\s]*(?:并|然后|再)?\s*)?"
    rf"(?:在|到|开在|往|向|朝|对|给)?\s*{_CHAT_CURRENT_MOD_PAT}\s*"
    rf"(?P<app2>{_CHAT_APPS_PAT})?\s*(?:软件|客户端)?(?:的)?\s*"
    rf"{_CHAT_WIN_NOUN_PAT}(?:里|中|上|内|里面|当中)?[，,、\s]*"
    rf"(?:输入|填入|填上?|写上?|打上?|发送|发一条(?:消息)?|发消息|发)\s*(?:文字|消息|内容)?(?:[，,：:]\s*)?"
    rf"|"
    rf"(?:在|到|往|向|朝|对|给)?\s*(?P<app3>{_CHAT_APPS_PAT})\s*(?:软件|客户端)?(?:的)?\s*"
    rf"{_CHAT_CURRENT_MOD_PAT}\s*"
    rf"{_CHAT_WIN_NOUN_PAT}(?:里|中|上|内|里面|当中)?[，,、\s]*"
    rf"(?:输入|填入|填上?|写上?|打上?|发送|发一条(?:消息)?|发消息|发)\s*(?:文字|消息|内容)?(?:[，,：:]\s*)?"
    rf"|"
    rf"(?:在|往|向|给)\s*(?P<app4>{_CHAT_APPS_PAT})\s*(?:软件|客户端)?(?:里|中|内)[，,、\s]*"
    rf"(?:输入|填入|填上?|写上?|打上?)\s*(?:文字|消息|内容)?(?:[，,：:]\s*)?"
    rf")"
    rf"[「\"“']?(?P<msg>.+?)[」\"”']?[。！!？?]*$",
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


def _clean_chat_contact(raw_contact: str) -> str:
    """Clean extracted contact and wipe deictic 'current chat box' stopwords to ''."""
    cleaned = (raw_contact or "").strip(" 「」\"“”'，,的聊天框对话框里中内")
    if not cleaned:
        return ""
    if _CURRENT_CONTACT_NOISE_RE.search(cleaned):
        return ""
    return cleaned


def _norm_contact_key(s: str) -> str:
    t = unicodedata.normalize("NFKC", s or "")
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", t)).lower()


def fuzzy_resolve_contact(
    raw_contact: str,
    candidates: list[str] | None,
    *,
    threshold: float = 0.72,
) -> str:
    """Resolve ASR contact noise against optional known_contacts without guessing on ties."""
    if not raw_contact or not candidates:
        return raw_contact
    target_norm = _norm_contact_key(raw_contact)
    if not target_norm:
        return raw_contact

    valid: list[tuple[str, str]] = []
    seen_raw: set[str] = set()
    for c in candidates:
        if not isinstance(c, str):
            continue
        nc = _norm_contact_key(c)
        if not nc or c in seen_raw:
            continue
        seen_raw.add(c)
        valid.append((c, nc))
    if not valid:
        return raw_contact

    # 1. Unique normalized exact match
    exact = [c for c, nc in valid if nc == target_norm]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return raw_contact

    # 2. Fuzzy SequenceMatcher match (require unique highest >= threshold)
    scored = [
        (difflib.SequenceMatcher(None, target_norm, nc).ratio(), c)
        for c, nc in valid
    ]
    best_score = max(score for score, _c in scored)
    if best_score < threshold:
        return raw_contact
    best_matches = [c for score, c in scored if abs(score - best_score) < 1e-6]
    if len(best_matches) != 1:
        return raw_contact
    return best_matches[0]


def _detect_chat_app_from_window(win: Any) -> str:
    """Detect canonical chat app from a ScreenObservation active_window meta object."""
    if win is None:
        return ""
    title = str(getattr(win, "title", "") or "").lower()
    proc = str(getattr(win, "process", "") or "").lower()
    hay = f"{title} {proc}"
    for canonical, aliases in (
        ("微信", ("微信", "wechat", "weixin")),
        ("企业微信", ("企业微信", "wxwork", "wecom")),
        ("qq", ("qq.exe", "qqnt", "腾讯qq", "qq")),
        ("钉钉", ("钉钉", "dingtalk")),
        ("飞书", ("飞书", "feishu", "lark")),
    ):
        for a in aliases:
            if a == "qq":
                if proc.removesuffix(".exe") == "qq" or title == "qq" or re.search(r"\bqq\b", hay):
                    return canonical
            elif a in hay:
                return canonical
    return ""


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


def _has_web_browser_hint(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in _WEB_BROWSER_HINTS)


def _norm_video_platform(raw: str) -> str:
    low = (raw or "").strip().lower()
    if low in ("抖音", "douyin"):
        return "抖音"
    if low in ("快手", "kuaishou"):
        return "快手"
    return (raw or "").strip()


def _normalize_goal_text(text: str) -> str:
    """Normalize a matching copy of user text (never replaces ActionPlan.goal)."""
    s = (text or "").strip().strip("。！？，,.!?、；; \t\r\n")
    s = re.sub(r"^(?:请你?|麻烦你?|帮我|给我)+\s*", "", s)
    s = _LEADING_OPEN_PLAT_RE.sub(lambda m: f"打开{m.group(1)}", s)
    s = re.sub(r"[吧啊呢呀哦]+$", "", s).strip()
    return s


_GENERIC_VIDEO_QUERIES = frozenset({"视频", "内容", "结果", "东西"})


def _clean_video_query(raw: str) -> str:
    q = (raw or "").strip().strip(" 「」\"“”'。！？，,.!?、；;")
    q = re.sub(r"[吧啊呢呀哦]+$", "", q).strip(" 「」\"“”'。！？，,.!?、；;")
    if not q:
        return ""
    m_verb_fill = re.match(r"^(?:结果|一下)\s*(.+)$", q)
    if m_verb_fill:
        cand = m_verb_fill.group(1).strip()
        if cand and cand not in _GENERIC_VIDEO_QUERIES:
            q = cand
    m_lead_fill = re.match(r"^(?:随便的|随便|一个|个|一些|关于|打开|开|去|帮我|给我|的)+\s*(.+)$", q)
    if m_lead_fill:
        lead = q[: m_lead_fill.start(1)]
        cand = m_lead_fill.group(1).strip()
        cand_no_tail = re.sub(r"(?:的视频|的内容|的结果|视频|内容|结果)$", "", cand).strip()
        if (
            cand_no_tail
            and cand_no_tail not in _GENERIC_VIDEO_QUERIES
            and not (lead.strip() in ("一个", "个") and cand.startswith("人"))
        ):
            q = cand_no_tail
    else:
        stripped_tail = re.sub(r"(?:的视频|视频|内容|结果)$", "", q).strip(" 「」\"“”'。！？，,.!?、；;")
        if stripped_tail and stripped_tail not in _GENERIC_VIDEO_QUERIES:
            q = stripped_tail
    return q.strip()


def _native_video_search_intent(text: str, *, browser_mode: str = "daily") -> ActionPlan | None:
    """Detect native Douyin/Kuaishou search or open intents (strictly excluded when web hints exist)."""
    raw = (text or "").strip()
    if not raw or _has_web_browser_hint(raw):
        return None
    norm = _normalize_goal_text(raw)
    m_plat = _SHORT_VIDEO_PLAT_RE.search(norm)
    if not m_plat:
        return None
    plat = _norm_video_platform(m_plat.group(1))
    after_plat = norm[m_plat.end() :]
    m_verb = _SHORT_VIDEO_SEARCH_VERB_RE.search(after_plat)
    if m_verb:
        q = _clean_video_query(after_plat[m_verb.end() :])
        if q:
            return ActionPlan(
                goal=raw,
                steps=[
                    GUIAction(
                        action=ActionType.OPEN_URL,
                        target=plat,
                        text=q,
                        verify_expect=q,
                        meta={"prefer_native": True},
                    )
                ],
                source="deterministic",
                browser_mode=browser_mode,  # type: ignore[arg-type]
            )
    if _VIDEO_OPEN_ONLY_RE.match(norm):
        return ActionPlan(
            goal=raw,
            steps=[GUIAction(action=ActionType.OPEN_APP, target=plat)],
            source="deterministic",
            browser_mode=browser_mode,  # type: ignore[arg-type]
        )
    return None


def _is_native_video_goal(goal: str) -> bool:
    return bool(goal and _SHORT_VIDEO_PLAT_RE.search(goal) and not _has_web_browser_hint(goal))


def _is_browser_like_open_url(step: GUIAction) -> bool:
    if step.action != ActionType.OPEN_URL:
        return False
    target = (step.url or step.target or "").strip().lower()
    return target.startswith(("http://", "https://")) or target in ("edge", "chrome", "msedge", "firefox", "浏览器")


def _window_matches_chat_app(win: Any, app: str) -> bool:
    if win is None or not app:
        return False
    norm_app = normalize_window_query(app)
    terms = {norm_app}
    for alias in _WINDOW_ALIASES.get(norm_app, ()):
        terms.add(alias.lower())
        terms.add(alias.lower().removesuffix(".exe"))
    title = str(getattr(win, "title", "") or "").lower()
    proc = str(getattr(win, "process", "") or "").lower()
    proc_stem = proc.removesuffix(".exe")
    return any(t and (t == proc_stem or t == title or t in proc or t in title) for t in terms)


def is_gui_agent_intent(text: str) -> bool:
    """Fast check whether an utterance targets desktop GUI automation."""
    t = (text or "").strip()
    if not t or t.startswith("/"):
        return False
    if match_targeted_chat_clear(t):
        return True
    norm = _normalize_goal_text(t)
    return bool(
        _native_video_search_intent(t) is not None
        or _BROWSER_SEARCH_RE.search(t)
        or _BROWSER_SEARCH_RE.search(norm)
        or _BROWSER_OPEN_ONLY_RE.search(t)
        or _BROWSER_OPEN_ONLY_RE.search(norm)
        or _VIDEO_SEARCH_RE.search(t)
        or _VIDEO_SWIPE_RE.search(t)
        or _VIDEO_PAUSE_RE.match(t)
        or _CHAT_CURRENT_WINDOW_RE.match(t)
        or _CHAT_CURRENT_WINDOW_RE.match(norm)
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
        or _OPEN_STANDALONE_APP_RE.match(norm)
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
        known_contacts: list[str] | None = None,
    ) -> None:
        self.llm = llm
        self.default_browser_mode = "managed" if default_browser_mode == "managed" else "daily"
        self.allow_public_screen_summary = bool(allow_public_screen_summary)
        self.known_contacts: list[str] = list(known_contacts or [])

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

    def _sanitize_plan(
        self,
        goal: str,
        steps: list[GUIAction],
        observation: ScreenObservation | None = None,
        *,
        allow_chat_send: bool = False,
    ) -> list[GUIAction]:
        cleaned: list[GUIAction] = []
        for step in steps:
            s = step
            if not allow_chat_send and s.action == ActionType.CHAT_SEND:
                s = GUIAction(action=ActionType.ASK_USER, question="要发送这条消息吗？", options=["发送", "取消"])
            if s.action == ActionType.CHAT_DRAFT and s.contact:
                clean_c = fuzzy_resolve_contact(_clean_chat_contact(s.contact), self.known_contacts)
                if clean_c != s.contact:
                    s = s.model_copy(update={"contact": clean_c})
            if s.action in (
                ActionType.FOCUS_WINDOW,
                ActionType.OPEN_APP,
                ActionType.CLOSE_WINDOW,
                ActionType.WINDOW_CONTROL,
            ):
                updates: dict[str, Any] = {}
                if s.target:
                    norm_t = normalize_window_query(s.target)
                    if norm_t:
                        updates["target"] = norm_t
                if s.match:
                    norm_m = normalize_window_query(s.match)
                    if norm_m:
                        updates["match"] = norm_m
                if updates:
                    s = s.model_copy(update=updates)
            cleaned.append(s)

        # Native Douyin/Kuaishou single-path enforcement (never mix in browser steps)
        if _is_native_video_goal(goal):
            has_native_video_step = any(
                (
                    s.action == ActionType.OPEN_URL
                    and (s.target or "").strip().lower() in _SHORT_VIDEO_PLATFORMS
                )
                or (
                    s.action == ActionType.OPEN_APP
                    and (s.target or "").strip().lower() in _SHORT_VIDEO_PLATFORMS
                )
                for s in cleaned
            )
            if has_native_video_step:
                native_steps: list[GUIAction] = []
                for s in cleaned:
                    if s.action in (ActionType.BROWSER_READ_TOP, ActionType.BROWSER_TAB):
                        continue
                    if _is_browser_like_open_url(s):
                        continue
                    if s.action == ActionType.OPEN_URL and (s.target or "").strip().lower() in _SHORT_VIDEO_PLATFORMS:
                        s = s.model_copy(update={"meta": {**s.meta, "prefer_native": True}})
                        native_steps.append(s)
                    elif s.action == ActionType.OPEN_APP and (s.target or "").strip().lower() in _SHORT_VIDEO_PLATFORMS:
                        native_steps.append(s)
                    elif s.action == ActionType.VIDEO_SWIPE:
                        native_steps.append(s)
                if native_steps:
                    cleaned = native_steps

        # Drop redundant FOCUS_WINDOW right before CHAT_DRAFT when that chat app is already foreground
        active_win = getattr(observation, "active_window", None) if observation is not None else None
        if active_win is not None and len(cleaned) >= 2:
            pruned: list[GUIAction] = []
            for idx, s in enumerate(cleaned):
                if (
                    s.action == ActionType.FOCUS_WINDOW
                    and idx + 1 < len(cleaned)
                    and cleaned[idx + 1].action == ActionType.CHAT_DRAFT
                ):
                    next_app = (cleaned[idx + 1].app or "").strip()
                    foc_target = (s.match or s.target or "").strip()
                    same_app = bool(
                        foc_target
                        and next_app
                        and (
                            normalize_window_query(foc_target) == normalize_window_query(next_app)
                            or _norm_chat_app(foc_target) == _norm_chat_app(next_app)
                        )
                    )
                    if same_app and _window_matches_chat_app(active_win, next_app):
                        continue
                pruned.append(s)
            cleaned = pruned

        # Guard against empty TYPE or pure clear/cancel command words emitted as TYPE
        guarded: list[GUIAction] = []
        for s in cleaned:
            if s.action == ActionType.TYPE:
                type_text = (s.text or s.value or "").strip()
                if not type_text:
                    guarded.append(GUIAction(action=ActionType.ASK_USER, question="没听清要输入什么？"))
                    continue
                if match_clear_cmd(type_text):
                    guarded.append(
                        GUIAction(action=ActionType.ASK_USER, question="现在没有正在填写的内容，你想删哪里或删什么？")
                    )
                    continue
                if match_explicit_cancel_cmd(type_text):
                    guarded.append(GUIAction(action=ActionType.ASK_USER, question="现在没有待取消的操作。"))
                    continue
            guarded.append(s)

        return guarded

    def _build_fast_plan(self, goal: str, steps: list[GUIAction], browser_mode: str, *, allow_chat_send: bool = False) -> ActionPlan:
        safe_steps = self._sanitize_plan(goal, steps, allow_chat_send=allow_chat_send)
        return ActionPlan(goal=goal, steps=safe_steps, source="deterministic", browser_mode=browser_mode)  # type: ignore[arg-type]

    def parse_fast_plan(
        self,
        user_text: str,
        *,
        has_active_draft: bool = False,
        observation: ScreenObservation | None = None,
    ) -> ActionPlan | None:
        raw = (user_text or "").strip()
        if not raw:
            return None
        norm_raw = _normalize_goal_text(raw)
        browser_mode = "managed" if _MANAGED_BROWSER_RE.search(raw) else self.default_browser_mode

        # Explicit targeted chat input-box clear (e.g. "QQ当前聊天框的内容删去")
        if match_targeted_chat_clear(raw):
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.CHAT_CLEAR, text="")], browser_mode)

        # Pending draft follow-up commands
        if has_active_draft:
            if _CONFIRM_SEND_RE.match(raw):
                return self._build_fast_plan(raw, [GUIAction(action=ActionType.CHAT_SEND)], browser_mode, allow_chat_send=True)
            if _READ_DRAFT_RE.match(raw):
                return self._build_fast_plan(raw, [GUIAction(action=ActionType.CHAT_READ_DRAFT)], browser_mode)
            if match_clear_cmd(raw):
                return self._build_fast_plan(raw, [GUIAction(action=ActionType.CHAT_CLEAR, text="")], browser_mode)
            m_rt = _CLEAR_RETYPE_RE.match(raw)
            if m_rt and m_rt.group(1).strip():
                return self._build_fast_plan(raw, [GUIAction(action=ActionType.CHAT_CLEAR, text=m_rt.group(1).strip())], browser_mode)
        else:
            if match_clear_cmd(raw):
                return self._build_fast_plan(
                    raw,
                    [GUIAction(action=ActionType.ASK_USER, question="现在没有正在填写的内容，你想删哪里或删什么？")],
                    browser_mode,
                )
            if match_explicit_cancel_cmd(raw):
                return self._build_fast_plan(
                    raw,
                    [GUIAction(action=ActionType.ASK_USER, question="现在没有待取消的操作。")],
                    browser_mode,
                )

        # Screenshot
        m_shot = _SCREENSHOT_RE.match(raw)
        if m_shot:
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.SCREENSHOT, path=(m_shot.group(1) or "").strip())], browser_mode)

        # Current open chat window draft (ALWAYS contact="", NEVER auto-send!)
        m_cur_chat = _CHAT_CURRENT_WINDOW_RE.match(raw) or _CHAT_CURRENT_WINDOW_RE.match(norm_raw)
        if m_cur_chat:
            app_raw = (
                m_cur_chat.group("app1")
                or m_cur_chat.group("app2")
                or m_cur_chat.group("app3")
                or m_cur_chat.group("app4")
                or ""
            ).strip()
            app = _norm_chat_app(app_raw) if app_raw else ""
            if not app and observation is not None and observation.active_window is not None:
                aw = observation.active_window
                if aw.hwnd or aw.title or aw.process:
                    detected = _detect_chat_app_from_window(aw)
                    if not detected:
                        return None
                    app = detected
            msg = _strip_no_send(re.sub(r"[，,、\s]*(?:并|然后|再)?(?:发送|发出去|发过去)$", "", m_cur_chat.group("msg")).strip())
            if msg:
                return self._build_fast_plan(
                    raw,
                    [GUIAction(action=ActionType.CHAT_DRAFT, app=app, contact="", text=msg)],
                    browser_mode,
                )

        # 5 Chat apps -> ALWAYS chat_draft (NEVER auto-send!)
        m_chat = _CHAT_DRAFT_RE.match(raw) or _CHAT_GIVE_DRAFT_RE.match(raw)
        if m_chat:
            app = _norm_chat_app(m_chat.group(1))
            contact = fuzzy_resolve_contact(_clean_chat_contact(m_chat.group(2)), self.known_contacts)
            msg = _strip_no_send(re.sub(r"[，,、\s]*(?:并|然后|再)?(?:发送|发出去|发过去)$", "", m_chat.group(3)).strip())
            if msg:
                return self._build_fast_plan(
                    raw,
                    [GUIAction(action=ActionType.CHAT_DRAFT, app=app, contact=contact, text=msg)],
                    browser_mode,
                )

        # Contact selection without explicit app name (e.g. "选中我的手机发送你真帅")
        m_sel = _CHAT_SELECT_SEND_RE.match(raw)
        if m_sel:
            app_raw = (m_sel.group(1) or "").strip()
            app = _norm_chat_app(app_raw) if app_raw else ""
            contact = fuzzy_resolve_contact(_clean_chat_contact(m_sel.group(2)), self.known_contacts)
            msg = _strip_no_send(re.sub(r"[，,、\s]*(?:并|然后|再)?(?:发送|发出去|发过去)$", "", m_sel.group(3)).strip())
            if msg and (contact or app or _CURRENT_CONTACT_NOISE_RE.search(m_sel.group(2) or "")):
                return self._build_fast_plan(
                    raw,
                    [GUIAction(action=ActionType.CHAT_DRAFT, app=app, contact=contact, text=msg)],
                    browser_mode,
                )

        # Close window (always flagged high-risk requiring confirmation)
        m_cw = _CLOSE_WIN_RE.match(raw)
        if m_cw and "标签" not in raw:
            tgt = m_cw.group(1).strip()
            if tgt:
                return self._build_fast_plan(raw, [GUIAction(action=ActionType.CLOSE_WINDOW, target=tgt)], browser_mode)

        # Short video native search / open (BEFORE browser search regex!)
        native_vid_plan = _native_video_search_intent(raw, browser_mode=browser_mode)
        if native_vid_plan is not None:
            return self._build_fast_plan(raw, native_vid_plan.steps, browser_mode)

        # Short video explicit search (e.g. web version "打开网页版抖音搜索vivo手机")
        m_vid = _VIDEO_SEARCH_RE.match(raw) or _VIDEO_SEARCH_RE.match(norm_raw)
        if m_vid:
            plat, q = _norm_video_platform(m_vid.group(1)), _clean_video_query(m_vid.group(2))
            prefer_web = _has_web_browser_hint(raw)
            return self._build_fast_plan(
                raw,
                [
                    GUIAction(
                        action=ActionType.OPEN_URL,
                        target=plat,
                        text=q,
                        verify_expect=q,
                        meta={"prefer_native": not prefer_web},
                    )
                ],
                browser_mode,
            )

        # Short video swipe
        m_sw = _VIDEO_SWIPE_RE.search(raw)
        if m_sw:
            verb, num = m_sw.group(1), m_sw.group(2)
            direction = "up" if any(k in verb for k in ("上滑", "往上", "向上", "上一个")) else "down"
            return self._build_fast_plan(
                raw,
                [GUIAction(action=ActionType.VIDEO_SWIPE, direction=direction, amount=_parse_count(num))],  # type: ignore[arg-type]
                browser_mode,
            )

        if _VIDEO_PAUSE_RE.match(raw):
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.HOTKEY, keys=["space"])], browser_mode)

        # Browser search (e.g. "打开浏览器，哔哩哔哩搜索vivo手机")
        m_bs = _BROWSER_SEARCH_RE.search(raw) or _BROWSER_SEARCH_RE.search(norm_raw)
        if m_bs:
            site, q = m_bs.group(1).strip(), m_bs.group(2).strip()
            is_short_vid = site.lower() in _SHORT_VIDEO_PLATFORMS
            if is_short_vid and not _has_web_browser_hint(raw):
                return self._build_fast_plan(
                    raw,
                    [
                        GUIAction(
                            action=ActionType.OPEN_URL,
                            target=_norm_video_platform(site),
                            text=_clean_video_query(q),
                            verify_expect=_clean_video_query(q),
                            meta={"prefer_native": True},
                        )
                    ],
                    browser_mode,
                )
            open_meta = {"prefer_native": False} if is_short_vid else {}
            return self._build_fast_plan(
                raw,
                [
                    GUIAction(action=ActionType.OPEN_URL, target=site, text=q, verify_expect=q, meta=open_meta),
                    GUIAction(action=ActionType.BROWSER_READ_TOP, text=q, amount=3),
                ],
                browser_mode,
            )

        m_bo = _BROWSER_OPEN_ONLY_RE.search(raw) or _BROWSER_OPEN_ONLY_RE.search(norm_raw)
        if m_bo:
            site = (m_bo.group(1) or m_bo.group(2) or "").strip()
            has_browser_hint = _has_web_browser_hint(raw)
            if site.lower() in _SHORT_VIDEO_PLATFORMS and not has_browser_hint:
                return self._build_fast_plan(
                    raw,
                    [GUIAction(action=ActionType.OPEN_APP, target=_norm_video_platform(site))],
                    browser_mode,
                )
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.OPEN_URL, target=site)], browser_mode)

        # Scroll & browser tabs
        m_sc = _SCROLL_RE.match(raw)
        if m_sc:
            w = m_sc.group(1)
            d = "bottom" if "底" in w else ("top" if "顶" in w else ("up" if "上" in w else "down"))
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.SCROLL, direction=d, amount=1)], browser_mode)

        m_tb = _TAB_RE.match(raw)
        if m_tb:
            w = m_tb.group(1)
            op = "new" if "新" in w else ("close" if "关" in w else ("switch" if "切" in w else ("refresh" if "刷新" in w else "back")))
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.BROWSER_TAB, operation=op)], browser_mode)

        # Open specific file (before folder)
        m_file = _FILE_RE.match(raw)
        if m_file:
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.OPEN_FILE, path=m_file.group(1).strip())], browser_mode)

        # Standalone apps (BEFORE folder regex so "打开我桌面上的抖音软件" never misroutes to OPEN_FOLDER!)
        m_app = _OPEN_STANDALONE_APP_RE.match(raw) or _OPEN_STANDALONE_APP_RE.match(norm_raw)
        if m_app:
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.OPEN_APP, target=m_app.group(1).strip())], browser_mode)

        # Open folder
        m_fold = _FOLDER_RE.match(raw)
        if m_fold:
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.OPEN_FOLDER, path=m_fold.group(1).strip())], browser_mode)

        # Focus window / window controls (unified via ActionExecutor)
        if _WIN_MIN_ALL_RE.match(raw):
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.WINDOW_CONTROL, operation="minimize_all")], browser_mode)
        if _WIN_LIST_RE.match(raw):
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.WINDOW_CONTROL, operation="list")], browser_mode)
        m_min = _WIN_MIN_RE.match(raw)
        if m_min and m_min.group(1).strip():
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.WINDOW_CONTROL, operation="minimize", target=m_min.group(1).strip())], browser_mode)
        m_max = _WIN_MAX_RE.match(raw)
        if m_max and m_max.group(1).strip():
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.WINDOW_CONTROL, operation="maximize", target=m_max.group(1).strip())], browser_mode)
        m_res = _WIN_RESTORE_RE.match(raw)
        if m_res and m_res.group(1).strip():
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.WINDOW_CONTROL, operation="restore", target=m_res.group(1).strip())], browser_mode)

        m_foc = _FOCUS_RE.match(raw)
        if m_foc:
            return self._build_fast_plan(raw, [GUIAction(action=ActionType.FOCUS_WINDOW, match=m_foc.group(1).strip())], browser_mode)

        return None

    async def plan(
        self,
        user_text: str,
        observation: ScreenObservation | None = None,
        *,
        has_active_draft: bool = False,
        token: CancellationToken | None = None,
    ) -> ActionPlan:
        fast = self.parse_fast_plan(user_text, has_active_draft=has_active_draft, observation=observation)
        if fast is not None:
            allow_send = bool(has_active_draft and len(fast.steps) == 1 and fast.steps[0].action == ActionType.CHAT_SEND)
            return fast.model_copy(
                update={
                    "steps": self._sanitize_plan(
                        user_text,
                        fast.steps,
                        observation=observation,
                        allow_chat_send=allow_send,
                    )
                }
            )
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
            "安全铁律：发消息只能规划 chat_draft（填完停住），禁止直接规划 chat_send！\n"
            "清空铁律：chat_clear 专门用于清空/删掉/删除/删去聊天输入框里已有的内容（text 必须为空）；chat_draft 仅用于填入用户给出的具体新文字（text 绝不能为空字符串）。凡用户要求清空/删掉/删除/删去/清除聊天框内容，一律输出 chat_clear，严禁输出 chat_draft。\n"
            "硬规则：\n"
            "1. 抖音/快手搜索未明说“网页版/浏览器/edge/chrome”时，一律只规划单步原生 open_url（meta.prefer_native=true），禁止追加 browser_read_top 或任何浏览器步骤！\n"
            "2. 在当前聊天框发消息时，只规划单步 chat_draft(app, contact=\"\", text)，不要先规划 focus_window；窗口名/应用名禁止照抄屏幕摘要里的「标题(进程名)」格式（例如写 qq，不要写 QQ(QQ.exe)）。\n"
            "示例1（开抖音并搜索vivo手机）：{\"steps\":[{\"action\":\"open_url\",\"target\":\"抖音\",\"text\":\"vivo手机\",\"verify_expect\":\"vivo手机\",\"meta\":{\"prefer_native\":true}}]}\n"
            "示例2（在目前的QQ聊天框里发送你真帅）：{\"steps\":[{\"action\":\"chat_draft\",\"app\":\"qq\",\"contact\":\"\",\"text\":\"你真帅\"}]}"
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
                        safe_actions = self._sanitize_plan(goal, actions, observation=observation)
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
                sanitized = self._sanitize_plan(original_goal, updated, observation=observation)
                return ActionPlan(goal=f"{original_goal}（改为发给{new_contact}）", steps=sanitized, source="replan", browser_mode=self.default_browser_mode)  # type: ignore[arg-type]

        # If correction itself is a clear fast plan (e.g. "改成打开B站搜xxx"), apply directly
        fast = self.parse_fast_plan(correction)
        if fast is not None:
            sanitized = self._sanitize_plan(correction, fast.steps, observation=observation)
            return fast.model_copy(update={"steps": sanitized, "source": "replan"})

        if self.llm is not None:
            extra = (
                f"原剩余步骤：{json.dumps([s.to_compact_dict() for s in remaining_steps], ensure_ascii=False)}\n"
                f"中断/修正说明：{correction}"
            )
            return await self._plan_with_llm(original_goal, observation, extra_context=extra, source="replan", token=token)

        raise ValueError(f"无法重规划剩余步骤：{correction}")
