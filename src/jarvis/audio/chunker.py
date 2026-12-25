"""Incremental streaming sentence chunker and Markdown-to-speech sanitizer."""

from __future__ import annotations

import re

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_UNCLOSED_CODE_BLOCK_RE = re.compile(r"```[\s\S]*$", re.MULTILINE)
_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think>[\s\S]*$", re.IGNORECASE)
_TOOL_CALL_RE = re.compile(r"<tool_call>[\s\S]*?</tool_call>", re.IGNORECASE)
_UNCLOSED_TOOL_CALL_RE = re.compile(r"<tool_call>[\s\S]*$", re.IGNORECASE)
_INLINE_TOOL_JSON_RE = re.compile(r'\{\s*"name"\s*:[\s\S]*?\}', re.MULTILINE)
_RAW_JSON_OBJ_RE = re.compile(r"\{[^{}]{0,400}\}")
_YAML_TOOL_LINE_RE = re.compile(
    r"(?m)^\s*[-*•]?\s*(?:action|target|tool|function|url|text|query|method|path|selector|params|arguments)\s*[:：]\s*.*$",
    re.IGNORECASE,
)
_KNOWN_TOOL_NAMES = (
    r"browser_open|browser_control|desktop_input|send_chat_message|launch_app|"
    r"window_control|open_folder|keenable_search|keenable_fetch|"
    r"control_media_volume|inspect_active_chat|shell_exec|tool_call"
)
_KNOWN_TOOL_RE = re.compile(rf"\b(?:{_KNOWN_TOOL_NAMES})\b", re.IGNORECASE)
_SNAKE_TOOL_RE = re.compile(r"\b[a-z]{2,}_[a-z0-9_]{2,}\b")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s，。！？,;；\"'”’）)]+")
_BRACKET_TAG_RE = re.compile(r"\[(?:环境自检|提示|警告|悬浮窗检测|Jarvis[^\]]*|\d+)\]", re.IGNORECASE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
_RAW_URL_RE = re.compile(r"https?://\S+")
_HEADER_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
_LIST_PREFIX_RE = re.compile(r"(?m)^\s*(?:[-*+]|\d+[.)、])\s+")
_MD_EMPH_RE = re.compile(r"(\*\*|__|\*|~~)")
_CITATION_NUM_RE = re.compile(r"\[\d+\]")
_ORPHAN_TOOL_PROSE_RE = re.compile(r"(?:正在使用|调用工具|执行工具|准备使用)\s*(?:打开|执行|进行|操作)?")


def _clean_inline_code(match: re.Match[str]) -> str:
    inner = match.group(1).strip()
    if not inner:
        return ""
    if (
        _KNOWN_TOOL_RE.search(inner)
        or _SNAKE_TOOL_RE.search(inner)
        or _RAW_URL_RE.search(inner)
        or _WIN_PATH_RE.search(inner)
        or "{" in inner
        or "}" in inner
        or ":" in inner
        or "：" in inner
        or inner.startswith(("/", "-", "--"))
        or re.fullmatch(r"[\x00-\x7F]+", inner)
    ):
        return ""
    return inner
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE0F"
    "]+",
    flags=re.UNICODE,
)
_ABBREV_END_RE = re.compile(r"(?:Mr|Mrs|Ms|Dr|Prof|St|vs|etc|e\.g|i\.e|v\d+)\.$", re.IGNORECASE)
_NUMBER_DOT_RE = re.compile(r"\d+\.$")
_HARD_DELIMS = set("。！？；!?\n")
_SOFT_DELIMS = set("，、：,;:")


def sanitize_for_speech(text: str) -> str:
    """Clean Markdown, think blocks, code blocks, raw tool JSON/YAML, tool IDs, paths, URLs, and emojis."""
    if not text:
        return ""
    s = _THINK_BLOCK_RE.sub("", text)
    s = _UNCLOSED_THINK_RE.sub("", s)
    s = _TOOL_CALL_RE.sub("", s)
    s = _UNCLOSED_TOOL_CALL_RE.sub("", s)
    s = _CODE_BLOCK_RE.sub("", s)
    s = _UNCLOSED_CODE_BLOCK_RE.sub("", s)
    s = _INLINE_TOOL_JSON_RE.sub("", s)
    s = _RAW_JSON_OBJ_RE.sub("", s)
    s = _YAML_TOOL_LINE_RE.sub("", s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _RAW_URL_RE.sub("", s)
    s = _WIN_PATH_RE.sub("", s)
    s = _INLINE_CODE_RE.sub(_clean_inline_code, s)
    had_tool_id = bool(_KNOWN_TOOL_RE.search(s))
    s = _KNOWN_TOOL_RE.sub("", s)
    s = _SNAKE_TOOL_RE.sub("", s)
    if had_tool_id:
        s = _ORPHAN_TOOL_PROSE_RE.sub("", s)
        # If removing a leaked tool identifier leaves only punctuation or filler like "目标网站：", drop it
        if len(re.sub(r"[\s，。！？、：:；;（）()\[\]\-]", "", s)) <= 2:
            return ""
    s = _BRACKET_TAG_RE.sub("", s)
    s = _HEADER_RE.sub("", s)
    s = _LIST_PREFIX_RE.sub("", s)
    s = _MD_EMPH_RE.sub("", s)
    s = _CITATION_NUM_RE.sub("", s)
    s = _EMOJI_RE.sub("", s)
    s = re.sub(r"\(\s*\)|（\s*）", "", s)
    s = re.sub(r"^\s*[:：，,；;。.\-]+\s*", "", s)
    s = re.sub(r"\s*[:：]\s*(?=$|[。！？!?])", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", s):
        return ""
    return s


class SentenceChunker:
    """Consumes streaming LLM token deltas, suppresses code/tool blocks, and yields speakable sentences."""

    def __init__(
        self,
        *,
        min_chars: int = 8,
        max_chars: int = 75,
        first_min_chars: int | None = None,
        first_max_chars: int | None = None,
    ) -> None:
        self.min_chars = min_chars
        self.max_chars = max_chars
        self.first_min_chars = first_min_chars
        self.first_max_chars = first_max_chars
        self._first_emitted = False
        self._buf = ""
        self._raw_pending = ""
        self._in_code_block = False
        self._in_tool_call = False
        self._in_think = False

    def _filter_streaming_blocks(self, delta: str) -> str:
        """Strip fenced ```...```, <tool_call>...</tool_call>, and <think>...</think> across chunk boundaries."""
        self._raw_pending += delta
        out_parts: list[str] = []

        while self._raw_pending:
            if self._in_code_block:
                close_idx = self._raw_pending.find("```")
                if close_idx == -1:
                    # Keep up to 2 trailing backticks in case closing fence spans chunks
                    if len(self._raw_pending) > 2:
                        self._raw_pending = self._raw_pending[-2:]
                    break
                self._raw_pending = self._raw_pending[close_idx + 3 :]
                self._in_code_block = False
                continue

            if self._in_tool_call:
                close_idx = self._raw_pending.lower().find("</tool_call>")
                if close_idx == -1:
                    if len(self._raw_pending) > 11:
                        self._raw_pending = self._raw_pending[-11:]
                    break
                self._raw_pending = self._raw_pending[close_idx + len("</tool_call>") :]
                self._in_tool_call = False
                continue

            if self._in_think:
                close_idx = self._raw_pending.lower().find("</think>")
                if close_idx == -1:
                    if len(self._raw_pending) > 7:
                        self._raw_pending = self._raw_pending[-7:]
                    break
                self._raw_pending = self._raw_pending[close_idx + len("</think>") :]
                self._in_think = False
                continue

            low = self._raw_pending.lower()
            code_idx = self._raw_pending.find("```")
            tool_idx = low.find("<tool_call>")
            think_idx = low.find("<think>")

            candidates = [i for i in (code_idx, tool_idx, think_idx) if i != -1]
            if candidates:
                first = min(candidates)
                if first > 0:
                    out_parts.append(self._raw_pending[:first])
                if first == code_idx:
                    self._raw_pending = self._raw_pending[first + 3 :]
                    self._in_code_block = True
                elif first == tool_idx:
                    self._raw_pending = self._raw_pending[first + len("<tool_call>") :]
                    self._in_tool_call = True
                else:
                    self._raw_pending = self._raw_pending[first + len("<think>") :]
                    self._in_think = True
                continue

            # Hold back short trailing prefixes that might start ```, <tool_call>, or <think>
            hold = 0
            for suffix_len in range(min(len(self._raw_pending), 10), 0, -1):
                tail = self._raw_pending[-suffix_len:].lower()
                if "```".startswith(tail) or "<tool_call>".startswith(tail) or "<think>".startswith(tail):
                    hold = suffix_len
                    break
            if hold > 0:
                safe = self._raw_pending[:-hold]
                if safe:
                    out_parts.append(safe)
                self._raw_pending = self._raw_pending[-hold:]
                break
            out_parts.append(self._raw_pending)
            self._raw_pending = ""

        return "".join(out_parts)

    def push(self, delta: str) -> list[str]:
        if not delta:
            return []
        visible = self._filter_streaming_blocks(delta)
        if not visible:
            # If we just entered a code/tool/think block, flush any complete prose buffered before it
            if (self._in_code_block or self._in_tool_call or self._in_think) and self._buf.strip():
                cleaned = sanitize_for_speech(self._buf.strip())
                self._buf = ""
                if cleaned:
                    self._first_emitted = True
                    return [cleaned]
            return []

        self._buf += visible
        emitted: list[str] = []

        while True:
            cut = self._find_split_index(self._buf)
            if cut is None:
                break
            chunk = self._buf[:cut].strip()
            self._buf = self._buf[cut:].lstrip()
            cleaned = sanitize_for_speech(chunk)
            if cleaned:
                emitted.append(cleaned)
                self._first_emitted = True

        # If we transitioned into a code/tool/think block mid-delta, emit prose prior to it
        if (self._in_code_block or self._in_tool_call or self._in_think) and self._buf.strip():
            cleaned = sanitize_for_speech(self._buf.strip())
            self._buf = ""
            if cleaned:
                emitted.append(cleaned)
                self._first_emitted = True
        return emitted

    def flush(self) -> str | None:
        if not self._in_code_block and not self._in_tool_call and not self._in_think and self._raw_pending:
            self._buf += self._raw_pending
        self._raw_pending = ""
        if not self._buf.strip():
            self._buf = ""
            return None
        cleaned = sanitize_for_speech(self._buf.strip())
        self._buf = ""
        if cleaned:
            self._first_emitted = True
        return cleaned or None

    def _find_split_index(self, buf: str) -> int | None:
        fast_first = (
            not self._first_emitted
            and self.first_min_chars is not None
            and self.first_max_chars is not None
        )
        min_c = self.first_min_chars if fast_first else self.min_chars
        max_c = self.first_max_chars if fast_first else self.max_chars
        assert min_c is not None and max_c is not None

        n = len(buf)
        if n < min_c:
            return None

        delims = _HARD_DELIMS | _SOFT_DELIMS if fast_first else _HARD_DELIMS

        # 1. Primary sentence boundary (includes soft commas for the very first chunk to cut TTFA)
        hard_limit = min(n, max_c)
        for i in range(hard_limit):
            ch = buf[i]
            if i + 1 < min_c:
                continue
            if ch in delims:
                return i + 1
            if ch == "." and i + 1 < n and buf[i + 1].isspace():
                prefix = buf[: i + 1].strip()
                if not _NUMBER_DOT_RE.search(prefix) and not _ABBREV_END_RE.search(prefix):
                    return i + 1

        # 2. Force soft split when buffer grows long (keeps TTFA low)
        if n >= max_c:
            for i in range(min(n - 1, max_c), min_c - 1, -1):
                if buf[i] in _SOFT_DELIMS:
                    return i + 1
            for i in range(min(n - 1, max_c), min_c - 1, -1):
                if buf[i].isspace():
                    return i + 1
            return max_c

        return None
