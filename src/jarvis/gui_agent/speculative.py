"""Restricted, reversible speculative execution driven by stable streaming partials.

Disabled by default (``gui_agent.speculative_enabled = False``).
Aligned with Open Skydive's ``desktop/incremental.mjs`` and MiniSkydive's
``skydive_session.py`` / ``match_instant_partial_prep`` with more conservative gates.
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from jarvis.config import GUIAgentConfig

ALLOWED_SPECULATIVE_ACTIONS: frozenset[str] = frozenset(
    {"open_app", "open_url", "focus_search", "locate_file"}
)

INCOMPLETE_PARTIAL_PREFIXES: tuple[str, ...] = (
    "你好",
    "帮我",
    "请帮我",
    "我想",
    "那个",
    "就是",
    "然后",
)

DESTRUCTIVE_PARTIAL_RE = re.compile(
    r"(发送|发出去|发消息|发给|回车|确认|支付|付款|转账|下单|购买|删除|删掉|移除|卸载|"
    r"关闭|关掉|关窗|退出|关机|重启|管理员|提权|sudo|runas|发布|提交|密码|passwd|验证码|银行卡|身份证)",
    re.IGNORECASE,
)

_CORRECTION_CANCEL_RE = re.compile(r"(算了|不对|不要|别打开|别开了|取消|改成|换成|改为|停一下|等一下|停止)")

_FIXED_SITE_MAP: tuple[tuple[str, str], ...] = (
    ("哔哩哔哩", "https://www.bilibili.com"),
    ("b站", "https://www.bilibili.com"),
    ("bilibili", "https://www.bilibili.com"),
    ("百度", "https://www.baidu.com"),
    ("知乎", "https://www.zhihu.com"),
    ("抖音", "https://www.douyin.com"),
    ("快手", "https://www.kuaishou.com"),
    ("github", "https://github.com"),
    ("google", "https://www.google.com"),
)

_SAFE_APPS: tuple[str, ...] = (
    "记事本",
    "计算器",
    "资源管理器",
    "浏览器",
    "edge",
    "chrome",
    "微信",
    "qq",
    "钉钉",
    "飞书",
    "企业微信",
    "画图",
)

_FOCUS_SEARCH_RE = re.compile(r"(?:聚焦|定位|点开|切到)搜索框")
_LOCATE_FILE_RE = re.compile(r"(?:打开|定位|查看|找到)(?:[A-Za-z]盘|[A-Za-z]:|\\|/|的)?[^\s]{0,18}(?:文件夹|目录|文件)")


def _normalize_partial(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text or "").strip()
    return re.sub(r"[\s。！？，,.!?、；;·…—-]+", "", norm)


def _make_set_event() -> threading.Event:
    ev = threading.Event()
    ev.set()
    return ev


@dataclass(frozen=True)
class SpeculativeAction:
    kind: str  # open_app | open_url | focus_search | locate_file
    target: str
    raw_text: str


@dataclass
class UndoRecord:
    action: SpeculativeAction
    created_at: float
    undo_fn: Callable[[], Any] | None = None
    undone: bool = False
    done_event: threading.Event = field(default_factory=_make_set_event)


@dataclass(frozen=True)
class SpeculativeOutcome:
    triggered: bool
    reason: str
    action: SpeculativeAction | None = None


def match_safe_speculative_action(text: str) -> SpeculativeAction | None:
    """Return a safe whitelisted speculative prep action, or None if disallowed."""
    raw = (text or "").strip()
    norm = _normalize_partial(raw)
    if not norm:
        return None
    # Hard safety gate: never speculate on destructive, send, payment, close, or credential actions.
    if DESTRUCTIVE_PARTIAL_RE.search(raw):
        return None

    low = raw.lower()
    if _FOCUS_SEARCH_RE.search(raw):
        return SpeculativeAction(kind="focus_search", target="search_box", raw_text=raw)

    if any(k in low for k in ("打开", "访问", "去")):
        for label, url in _FIXED_SITE_MAP:
            if label in low:
                return SpeculativeAction(kind="open_url", target=url, raw_text=raw)

    if _LOCATE_FILE_RE.search(raw):
        return SpeculativeAction(kind="locate_file", target=raw, raw_text=raw)

    if "打开" in raw or "启动" in raw:
        for app in _SAFE_APPS:
            if app in low:
                return SpeculativeAction(kind="open_app", target=app, raw_text=raw)

    return None


class SpeculativeExecutor:
    """Manages conservative, non-blocking, single-inflight, undoable speculative preparation."""

    UNDO_WINDOW_S: float = 1.5
    BASELINE_PARTIAL_INTERVAL_MS: float = 300.0
    CPU_CONTENTION_FACTOR: float = 1.5
    DECODE_CONTENTION_MS: float = 300.0
    SLOW_INTERVAL_STREAK_LIMIT: int = 3

    def __init__(
        self,
        config: GUIAgentConfig,
        *,
        execute_fn: Callable[[SpeculativeAction], Callable[[], Any] | None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        decode_ms_fn: Callable[[], float] | None = None,
        slow_streak_limit: int | None = None,
    ) -> None:
        self.enabled: bool = bool(getattr(config, "speculative_enabled", False))
        self.min_chars: int = max(3, int(getattr(config, "speculative_min_chars", 6)))
        self.max_per_utterance: int = max(1, int(getattr(config, "speculative_max_per_utterance", 3)))
        self.growth_chars: int = max(1, int(getattr(config, "speculative_growth_chars", 4)))
        self._execute_fn = execute_fn
        self._on_log = on_log
        self._clock = clock
        self._custom_clock = clock is not time.monotonic
        self._decode_ms_fn = decode_ms_fn
        self._slow_streak_limit = (
            max(1, int(slow_streak_limit))
            if slow_streak_limit is not None
            else (1 if (self._custom_clock and decode_ms_fn is None) else self.SLOW_INTERVAL_STREAK_LIMIT)
        )

        self._lock = threading.Lock()
        self._inflight = threading.Lock()
        self._prev_norm: str = ""
        self._last_trigger_len: int = 0
        self._last_partial_ts: float = 0.0
        self._slow_interval_streak: int = 0
        self._count: int = 0
        self._undo_records: list[UndoRecord] = []

    def update_config(self, config: GUIAgentConfig) -> None:
        with self._lock:
            self.enabled = bool(getattr(config, "speculative_enabled", False))
            self.min_chars = max(3, int(getattr(config, "speculative_min_chars", 6)))
            self.max_per_utterance = max(1, int(getattr(config, "speculative_max_per_utterance", 3)))
            self.growth_chars = max(1, int(getattr(config, "speculative_growth_chars", 4)))

    def _log(self, message: str, level: str = "INFO") -> None:
        if self._on_log is not None:
            try:
                self._on_log(message, level)
            except Exception:
                pass

    def reset_utterance(self) -> None:
        with self._lock:
            self._prev_norm = ""
            self._last_trigger_len = 0
            self._last_partial_ts = 0.0
            self._slow_interval_streak = 0
            self._count = 0

    def _run_background(self, rec: UndoRecord) -> None:
        try:
            if self._execute_fn is not None:
                rec.undo_fn = self._execute_fn(rec.action)
        except Exception as exc:
            self._log(f"受限预执行失败（{rec.action.kind}）：{exc}", "WARN")
        finally:
            rec.done_event.set()
            self._inflight.release()

    def on_partial(
        self,
        text: str,
        *,
        stable: bool,
        partial_interval_ms: float | None = None,
        decode_ms: float | None = None,
    ) -> SpeculativeOutcome:
        now = float(self._clock())
        with self._lock:
            if not self.enabled:
                return SpeculativeOutcome(triggered=False, reason="disabled")
            interval_limit = self.BASELINE_PARTIAL_INTERVAL_MS * self.CPU_CONTENTION_FACTOR
            measured_decode_ms: float | None = float(decode_ms) if decode_ms is not None else None
            if measured_decode_ms is None and self._decode_ms_fn is not None:
                try:
                    val = float(self._decode_ms_fn() or 0.0)
                    if val > 0.0:
                        measured_decode_ms = val
                except Exception:
                    measured_decode_ms = None

            if measured_decode_ms is not None and measured_decode_ms > self.DECODE_CONTENTION_MS:
                self.enabled = False
                self._log(
                    f"检测到 ASR 单次解码耗时过高（{measured_decode_ms:.0f}ms），已自动关闭受限预执行以避免抢核。",
                    "WARN",
                )
                return SpeculativeOutcome(triggered=False, reason="cpu_contention_disabled")

            if partial_interval_ms is not None:
                self._last_partial_ts = now
                if float(partial_interval_ms) > interval_limit:
                    self.enabled = False
                    self._log(
                        f"检测到 partial 间隔异常拉长（{partial_interval_ms:.0f}ms），已自动关闭受限预执行以避免抢核。",
                        "WARN",
                    )
                    return SpeculativeOutcome(triggered=False, reason="cpu_contention_disabled")
            elif measured_decode_ms is None:
                measured_interval_ms: float | None = None
                if self._last_partial_ts > 0.0:
                    measured_interval_ms = (now - self._last_partial_ts) * 1000.0
                self._last_partial_ts = now
                if measured_interval_ms is not None and measured_interval_ms > interval_limit:
                    self._slow_interval_streak += 1
                    if self._slow_interval_streak >= self._slow_streak_limit:
                        self.enabled = False
                        self._log(
                            f"连续 {self._slow_interval_streak} 次 partial 间隔超阈（{measured_interval_ms:.0f}ms），已自动关闭受限预执行以避免抢核。",
                            "WARN",
                        )
                        return SpeculativeOutcome(triggered=False, reason="cpu_contention_disabled")
                else:
                    self._slow_interval_streak = 0
            else:
                self._last_partial_ts = now
                self._slow_interval_streak = 0

        norm = _normalize_partial(text)
        if not norm:
            return SpeculativeOutcome(triggered=False, reason="empty")
        if norm in INCOMPLETE_PARTIAL_PREFIXES:
            return SpeculativeOutcome(triggered=False, reason="incomplete_prefix")
        if DESTRUCTIVE_PARTIAL_RE.search(text or ""):
            return SpeculativeOutcome(triggered=False, reason="destructive_blocked")
        if not stable:
            return SpeculativeOutcome(triggered=False, reason="unstable")
        if len(norm) < self.min_chars:
            return SpeculativeOutcome(triggered=False, reason="too_short")

        with self._lock:
            prev = self._prev_norm
            self._prev_norm = norm
            if not prev:
                return SpeculativeOutcome(triggered=False, reason="awaiting_confirmation_prefix")
            # Strictly growing matching prefix only: shrinking or unchanged partials never trigger.
            if not norm.startswith(prev):
                return SpeculativeOutcome(triggered=False, reason="prefix_changed")
            if len(norm) <= len(prev):
                return SpeculativeOutcome(triggered=False, reason="prefix_not_growing")
            if self._count >= self.max_per_utterance:
                return SpeculativeOutcome(triggered=False, reason="budget_exceeded")
            if self._last_trigger_len > 0 and (len(norm) - self._last_trigger_len) < self.growth_chars:
                return SpeculativeOutcome(triggered=False, reason="insufficient_growth")

        action = match_safe_speculative_action(text)
        if action is None or action.kind not in ALLOWED_SPECULATIVE_ACTIONS:
            return SpeculativeOutcome(triggered=False, reason="not_whitelisted")

        if not self._inflight.acquire(blocking=False):
            return SpeculativeOutcome(triggered=False, reason="inflight_busy")

        done_evt = threading.Event()
        rec = UndoRecord(
            action=action,
            created_at=now,
            undo_fn=None,
            undone=False,
            done_event=done_evt,
        )
        with self._lock:
            self._count += 1
            self._last_trigger_len = len(norm)
            self._undo_records.append(rec)

        worker = threading.Thread(
            target=self._run_background,
            args=(rec,),
            daemon=True,
            name="JarvisSpeculativePrep",
        )
        try:
            worker.start()
        except Exception as exc:
            rec.done_event.set()
            self._inflight.release()
            self._log(f"启动受限预执行线程失败（{action.kind}）：{exc}", "WARN")
            return SpeculativeOutcome(triggered=False, reason=f"exec_error:{exc}")

        self._log(f"受限预执行已派发：{action.kind}({action.target})", "INFO")
        return SpeculativeOutcome(triggered=True, reason="executed", action=action)

    def wait_inflight(self, timeout: float = 2.0) -> bool:
        """Wait for any currently running speculative worker (useful for deterministic tests)."""
        with self._lock:
            pending = [rec.done_event for rec in self._undo_records if not rec.done_event.is_set()]
        ok = True
        for ev in pending:
            if not ev.wait(timeout=timeout):
                ok = False
        return ok

    def reconcile_final(self, final_text: str, *, now: float | None = None) -> tuple[bool, list[str]]:
        """Reconcile final transcript against recent speculative actions; undo if mismatched/negated."""
        ts_now = float(self._clock()) if now is None else float(now)
        with self._lock:
            active = [
                rec
                for rec in self._undo_records
                if not rec.undone and (ts_now - rec.created_at) <= self.UNDO_WINDOW_S
            ]
        if not active:
            return True, []

        final_clean = (final_text or "").strip()
        if not final_clean or DESTRUCTIVE_PARTIAL_RE.search(final_clean) or _CORRECTION_CANCEL_RE.search(final_clean):
            return self.undo_recent(reason=f"final_cancelled:{final_clean[:24]}", now=ts_now)

        final_action = match_safe_speculative_action(final_clean)
        latest = active[-1]
        if (
            final_action is None
            or final_action.kind != latest.action.kind
            or final_action.target != latest.action.target
        ):
            return self.undo_recent(reason=f"final_mismatch:{final_clean[:24]}", now=ts_now)

        with self._lock:
            for rec in active:
                rec.undone = True
        return True, []

    def undo_recent(self, *, reason: str = "correction", now: float | None = None) -> tuple[bool, list[str]]:
        """Undo any speculative actions triggered within the last 1.5s. Errors are always reported."""
        ts_now = float(self._clock()) if now is None else float(now)
        with self._lock:
            candidates = [
                rec
                for rec in reversed(self._undo_records)
                if not rec.undone and (ts_now - rec.created_at) <= self.UNDO_WINDOW_S
            ]
            # Expire stale undo entries so memory never grows unbounded.
            self._undo_records = [
                rec for rec in self._undo_records if not rec.undone and (ts_now - rec.created_at) <= self.UNDO_WINDOW_S
            ]

        errors: list[str] = []
        for rec in candidates:
            rec.undone = True
            rec.done_event.wait(timeout=1.0)
            if rec.undo_fn is None:
                continue
            try:
                ok = rec.undo_fn()
                if ok is False:
                    msg = f"撤销预执行失败（{rec.action.kind}:{rec.action.target}，原因：{reason}）"
                    errors.append(msg)
                    self._log(msg, "ERROR")
            except Exception as exc:
                msg = f"撤销预执行异常（{rec.action.kind}:{rec.action.target}）：{exc}"
                errors.append(msg)
                self._log(msg, "ERROR")
        return (len(errors) == 0, errors)
