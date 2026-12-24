"""Explicit state-machine driven minimalist voice narrator for GUI tasks."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any

from jarvis.core.state import JarvisState, StateMachine

MAX_PROGRESS_CHARS = 15
MAX_DONE_CHARS = 40

_FILLER_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"好的[，,。!！\s]*我来(?:帮|为)?(?:你|您)(?:处理|打开|操作|做|执行)?[，,。!！\s]*"),
    re.compile(r"请稍等(?:一下|片刻)?[，,。!！\s]*"),
    re.compile(r"马上(?:帮|为)?(?:你|您)(?:处理|打开|操作|做)?[，,。!！\s]*"),
    re.compile(r"嘻嘻|哈哈|嘿嘿|哇塞|呀~+|啦~+|呢~+"),
    re.compile(r"^(?:嗯+|哦+|好哒|好的呀|收到啦|没问题)[，,。!！\s]*"),
]
_TRAIL_PUNCT_RE = re.compile(r"[，,、；;：:\s]+$")


def strip_filler_phrases(text: str) -> str:
    """Remove low-information filler phrases and emotional interjections."""
    out = (text or "").strip()
    for pat in _FILLER_PATTERNS:
        out = pat.sub("", out).strip()
    out = re.sub(r"\s+", " ", out).strip()
    return _TRAIL_PUNCT_RE.sub("", out)


def clamp_narration(text: str, max_chars: int) -> str:
    """Clamp narration strictly to max_chars without trailing partial punctuation."""
    cleaned = strip_filler_phrases(text)
    if len(cleaned) <= max_chars:
        return cleaned
    return _TRAIL_PUNCT_RE.sub("", cleaned[:max_chars])


class GUINarrator:
    """Enforces strict voice reporting rules controlled explicitly by StateMachine state.

    - IDLE / THINKING / RESEARCHING: Candy persona is handled normally outside this narrator.
    - EXECUTING: Minimalist reporting only (<=15 chars progress, <=40 chars final, no fillers).
    - AWAITING_CONFIRM: Explicitly EXITS minimalist truncation for high-risk confirmations
      so recipient & message content are spoken clearly in full.
    """

    def __init__(
        self,
        state_machine: StateMachine,
        *,
        speak_fn: Callable[[str], Any] | None = None,
        log_fn: Callable[[str, str], None] | None = None,
    ) -> None:
        self.state_machine = state_machine
        self._speak_fn = speak_fn
        self._log_fn = log_fn
        self.history: list[dict[str, str]] = []

    def is_minimalist_mode(self) -> bool:
        """True strictly while executing GUI actions."""
        return self.state_machine.state == JarvisState.EXECUTING

    def _emit(self, kind: str, text: str) -> str:
        if not text:
            return ""
        self.history.append({"kind": kind, "text": text, "state": self.state_machine.state.value})
        if self._log_fn is not None:
            self._log_fn(f"[播报/{kind}] {text}", "INFO")
        if self._speak_fn is not None:
            self._speak_fn(text)
        return text

    def announce_start(self, text: str) -> str:
        self.state_machine.transition(JarvisState.EXECUTING, text[:30])
        msg = clamp_narration(text, MAX_PROGRESS_CHARS)
        return self._emit("start", msg)

    def announce_progress(self, text: str) -> str:
        if self.state_machine.state != JarvisState.EXECUTING:
            self.state_machine.transition(JarvisState.EXECUTING, text[:30])
        msg = clamp_narration(text, MAX_PROGRESS_CHARS)
        return self._emit("progress", msg)

    def announce_slow(self) -> str:
        msg = "还在处理，界面比较慢"
        return self._emit("slow", msg)

    def announce_paused(self, reason: str = "已暂停，你接管了") -> str:
        self.state_machine.transition(JarvisState.PAUSED_TAKEOVER, reason[:30])
        msg = clamp_narration(reason, MAX_PROGRESS_CHARS)
        return self._emit("paused", msg)

    def announce_error(self, text: str) -> str:
        msg = clamp_narration(text, MAX_DONE_CHARS)
        self.state_machine.transition(JarvisState.IDLE)
        return self._emit("error", msg)

    def announce_done(self, text: str) -> str:
        msg = clamp_narration(text, MAX_DONE_CHARS)
        self.state_machine.transition(JarvisState.IDLE)
        return self._emit("done", msg)

    def announce_high_risk_confirm(self, full_sentence: str) -> str:
        """HIGH-RISK EXCEPTION: Never truncate to 15 chars; state recipient & content clearly."""
        self.state_machine.transition(JarvisState.AWAITING_CONFIRM, "等待高危操作确认")
        cleaned = (full_sentence or "").strip()
        return self._emit("confirm", cleaned)


class SlowProgressWatchdog:
    """Fires a single slow-progress voice notice if no progress occurs within timeout_seconds."""

    def __init__(self, narrator: GUINarrator, timeout_seconds: float = 8.0) -> None:
        self.narrator = narrator
        self.timeout_seconds = max(0.05, float(timeout_seconds))
        self._task: asyncio.Task[None] | None = None
        self._notified = False
        self._stopped = False

    def start(self) -> None:
        self.stop()
        self._stopped = False
        self._notified = False
        loop = asyncio.get_running_loop()
        self._task = loop.create_task(self._watch())

    def pulse(self) -> None:
        """Reset countdown when a step finishes or makes real progress."""
        if self._stopped:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self.start()

    def stop(self) -> None:
        self._stopped = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _watch(self) -> None:
        try:
            await asyncio.sleep(self.timeout_seconds)
            if not self._stopped and not self._notified:
                self._notified = True
                self.narrator.announce_slow()
        except asyncio.CancelledError:
            pass
