"""Pure-function semantic endpointing rules for dual-threshold VAD."""

from __future__ import annotations

COMPLETE_TAIL: tuple[str, ...] = (
    "吧",
    "吗",
    "呢",
    "了",
    "啊",
    "呀",
    "嘛",
    "好的",
    "可以",
    "行",
    "对",
    "是",
    "不是",
    "打开",
    "关闭",
    "启动",
    "发送",
    "停止",
    "停",
    "继续",
    "取消",
    "确认",
    "谢谢",
)

DANGLING_TAIL: tuple[str, ...] = (
    "的",
    "和",
    "跟",
    "把",
    "在",
    "给",
    "然后",
    "那个",
    "这个",
    "再",
    "还",
    "就",
    "并且",
    "或者",
    "但是",
)

QUESTION: tuple[str, ...] = (
    "吗",
    "呢",
    "几",
    "多少",
    "什么",
    "怎么",
    "为什么",
    "哪",
)

COMPLETE_HEAD: tuple[str, ...] = (
    "打开",
    "关闭",
    "启动",
    "搜索",
    "查一下",
    "查询",
    "播放",
    "暂停",
    "继续",
    "停止",
    "取消",
    "发送",
    "清空",
    "截图",
    "截个图",
    "切到",
    "切换",
    "最小化",
    "最大化",
)


def is_complete(text: str) -> bool:
    """Return True when a partial transcript looks semantically complete.

    Conservative by design: when uncertain or ending in a dangling connector,
    return False so dual-threshold endpointing waits up to ``vad_max_wait_ms``.
    """
    t = (text or "").strip().rstrip("。！？!?…~～ 、，,；;")
    if not t:
        return False
    if any(t.endswith(w) for w in COMPLETE_TAIL):
        return True
    if any(t.endswith(w) for w in DANGLING_TAIL):
        return False
    if any(q in t for q in QUESTION):
        return True
    if len(t) >= 4 and any(t.startswith(w) for w in COMPLETE_HEAD):
        return True
    return len(t) >= 12
