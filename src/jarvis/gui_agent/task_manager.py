"""GUITaskManager: single-active-task loop, mid-flight interrupt/replan, queue(max=3), safety & replay."""

from __future__ import annotations

import asyncio
import re
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from jarvis.config import PROJECT_ROOT, AppConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.core.events import EventBus, EventType
from jarvis.core.state import JarvisState, StateMachine
from jarvis.gui_agent.audit import StepLogger
from jarvis.gui_agent.executor import (
    ActionExecutor,
    BrowserAdapter,
    ChatAdapter,
    ExecutionContext,
    FileDesktopAdapter,
    VideoAdapter,
)
from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction, PlatformNotSupportedError, StepExecutionResult, TaskRecord, TaskStatus
from jarvis.gui_agent.narrator import GUINarrator, SlowProgressWatchdog
from jarvis.gui_agent.overlay_coexist import OverlayTempHideGuard, scan_topmost_overlays
from jarvis.gui_agent.planner import (
    ActionPlanner,
    _PURE_CANCEL_CMD_RE,
    _PURE_CLEAR_CMD_RE,
    is_clear_correction,
    match_cancel_cmd,
    match_clear_cmd,
    match_explicit_cancel_cmd,
    match_targeted_chat_clear,
)
from jarvis.gui_agent.safety import (
    AppWhitelistGuard,
    EmergencyStopController,
    MouseTakeoverMonitor,
)
from jarvis.gui_agent.speculative import SpeculativeAction, SpeculativeExecutor, SpeculativeOutcome
from jarvis.gui_agent.visual_stream import VisualStreamSampler, probes_for_action
from jarvis.gui_agent.sensing import ScreenSensor
from jarvis.gui_agent.verifier import ActionVerifier
from jarvis.gui_agent.window_avoidance import SelfWindowAvoidanceController
from jarvis.llm.base import LLMProvider
from jarvis.os_control.browser_cdp import EdgeCDPController
from jarvis.os_control.desktop import DesktopController
from jarvis.os_control.windows import AppLauncher, resolve_app_executable, resolve_known_folder

_INTERRUPT_MODIFY_RE = re.compile(r"(停一下|停止|停下来|等一下|等等|不对|改成|换成|改为|别发|先别|取消|算了)")
_PROGRESS_QUERY_RE = re.compile(r"(到哪了|到哪步|进度|在干嘛|在干什么|还要多久|卡住了?吗|做到哪)")
_ACTION_VERB_RE = re.compile(r"(打开|关闭|搜索|发送|输入|点击|下载|播放|切换|改成|换成)")
_PURE_PAUSE_RE = re.compile(r"^(?:停一下|先停一下|停止|停下来|等一下|等等|暂停|先别动|慢着)[吧啊呀。！!\s]*$")
_RESUME_RE = re.compile(r"^(?:继续|你继续|你继续吧|恢复|接着做|继续执行)[吧啊呀。！!\s]*$")
_SUPPLEMENT_RE = re.compile(r"(顺便|再帮我|还要|同时|顺带)")
_REPLAY_QUERY_RE = re.compile(r"(刚才那几步|重放给我看|操作回放|回放一下|重放步骤)")
_CONFIRM_YES_RE = re.compile(r"^(?:发送|发出去|确认发送|确认|允许|可以|好的|好|对|是|嗯|发|发吧|直接发|发过去|嗯发吧|临时隐藏|隐藏|隐藏它|替换|确认替换|补全|确认补全)[吧啊。！!]*$")


def is_progress_query(text: str) -> bool:
    """Return True when input is a read-only progress question without action verbs."""
    t = (text or "").strip()
    if not t:
        return False
    return bool(_PROGRESS_QUERY_RE.search(t) and not _ACTION_VERB_RE.search(t))
_CONFIRM_NO_RE = _PURE_CANCEL_CMD_RE
_CLEAR_RE = _PURE_CLEAR_CMD_RE
_READ_DRAFT_RE = re.compile(r"^(?:先念一遍|念一遍|读一下|读一遍|念给我听)[吧啊。！!]*$")


def is_confirm_whitelist_utterance(text: str) -> bool:
    """Return True when utterance matches the shared confirmation/cancel/clear/read-draft whitelist."""
    t = (text or "").strip().strip("。！？，,.!?、；; \t\r\n")
    if not t:
        return False
    return bool(
        _CONFIRM_YES_RE.match(t)
        or match_cancel_cmd(t)
        or match_clear_cmd(t)
        or match_targeted_chat_clear(t)
        or _READ_DRAFT_RE.match(t)
    )


def format_pause_reason(reason: str) -> str:
    """Map internal interrupt/pause reason codes to clear, traceable Chinese messages."""
    r = (reason or "").strip()
    low = r.lower()
    if not r or low in ("user", "shutdown"):
        return "已暂停"
    if low in ("user_pause", "orb_click"):
        return "已暂停（界面操作）"
    if low == "hotkey_stop" or "hotkey" in low:
        return "已暂停（急停热键）"
    if low == "mouse_takeover":
        return "已暂停，你接管了"
    if low.startswith("voice_stop"):
        return "已暂停（语音指令）"
    if low.startswith(("voice_barge_in", "voice_keyword", "voice_confirmed")):
        return "已暂停（检测到你的插话）"
    if low == "ptt_hold":
        return "已暂停（你按了空格接管）"
    if any("\u4e00" <= ch <= "\u9fff" for ch in r):
        return r
    return "已暂停"


def classify_mid_task_input(text: str) -> str:
    """Classify new input arriving while a GUI task is running.

    Returns one of: 'interrupt_modify' | 'merge_supplement' | 'queue_new'.
    """
    t = (text or "").strip()
    if _INTERRUPT_MODIFY_RE.search(t):
        return "interrupt_modify"
    if _SUPPLEMENT_RE.search(t):
        return "merge_supplement"
    return "queue_new"


class GUITaskManager:
    """Coordinates all 5 GUI Agent layers with single-task execution, queue(max=3), and safety."""

    def __init__(
        self,
        config: AppConfig,
        *,
        events: EventBus,
        state_machine: StateMachine,
        llm: LLMProvider | None = None,
        desktop: DesktopController | None = None,
        launcher: AppLauncher | None = None,
        browser_cdp: EdgeCDPController | None = None,
        speak_fn: Callable[[str], Any] | None = None,
        is_playing_fn: Callable[[], bool] | None = None,
        asr_decode_ms_fn: Callable[[], float] | None = None,
        sensor: ScreenSensor | None = None,
        executor: ActionExecutor | None = None,
        planner: ActionPlanner | None = None,
        verifier: ActionVerifier | None = None,
        logger: StepLogger | None = None,
    ) -> None:
        self.config = config
        self.events = events
        self.state_machine = state_machine
        self._speak_fn = speak_fn
        self._is_playing_fn = is_playing_fn

        g = config.gui_agent
        self.desktop = desktop or DesktopController()
        self.launcher = launcher or AppLauncher(custom_paths=g.app_paths)
        self.browser_cdp = browser_cdp or EdgeCDPController()

        shot_dir = PROJECT_ROOT / g.screenshot_dir
        log_dir = PROJECT_ROOT / g.log_dir
        self.sensor = sensor or ScreenSensor(
            desktop=self.desktop,
            screenshot_dir=shot_dir,
            preferred_backends=list(g.ocr_backends),
        )
        self.narrator = GUINarrator(
            state_machine,
            speak_fn=speak_fn,
            log_fn=lambda msg, lvl: events.log(msg, lvl),
        )
        self.emergency_stop = EmergencyStopController(on_stop=self._on_emergency_stop)
        self.mouse_monitor = MouseTakeoverMonitor(
            threshold_px=g.mouse_takeover_threshold_px,
            min_sustained_polls=g.mouse_takeover_sustained_polls,
            on_takeover=self._on_mouse_takeover,
            foreground_hwnd_fn=self._current_fg_hwnd,
        )
        self.whitelist = AppWhitelistGuard(list(g.allowed_apps))

        if executor is not None:
            self.executor = executor
            self.chat = executor.chat
        else:
            browser = BrowserAdapter(
                self.desktop,
                self.browser_cdp,
                self.sensor,
                default_mode=g.browser_mode,
                on_announce=self.narrator.announce_progress,
            )
            self.chat = ChatAdapter(self.desktop, self.launcher, self.sensor, screenshot_dir=shot_dir)
            video = VideoAdapter(self.desktop, self.launcher, browser, self.sensor)
            files = FileDesktopAdapter(self.desktop, self.launcher, self.sensor, screenshot_dir=shot_dir)
            self.executor = ActionExecutor(
                desktop=self.desktop,
                sensor=self.sensor,
                browser=browser,
                chat=self.chat,
                video=video,
                files=files,
                whitelist=self.whitelist,
                emergency_stop=self.emergency_stop,
                mouse_monitor=self.mouse_monitor,
                known_conflict_overlays=list(g.known_conflict_overlays),
            )

        self.overlay_hide_guard = OverlayTempHideGuard()
        self.window_avoidance = SelfWindowAvoidanceController(
            events=events,
            margin_px=g.orb_avoid_margin_px,
            demo_test_mode=g.demo_test_mode,
        )
        self.planner = planner or ActionPlanner(
            llm=llm,
            default_browser_mode=g.browser_mode,
            allow_public_screen_summary=getattr(g, "allow_public_llm_screen_summary", False),
            known_contacts=list(getattr(g, "known_contacts", None) or []),
        )
        self.verifier = verifier or ActionVerifier(max_retries=g.max_retries_per_step)
        self.logger = logger or StepLogger(log_dir=log_dir)

        self._queue: deque[str] = deque()
        self._active_task: TaskRecord | None = None
        self._active_token: CancellationToken | None = None
        self._remaining_steps: list[GUIAction] = []
        self._paused_steps: list[GUIAction] = []
        self._paused_goal: str = ""
        self._pending_correction: str | None = None
        self._state_lock = threading.RLock()
        self._correction_seq = 0
        self._pending_confirm_action: GUIAction | None = None
        self._pending_confirm_app: str = ""
        self._pending_overlay_hide: tuple[int, str] | None = None
        self._pending_confirm_remaining_steps: list[GUIAction] = []
        self._pending_confirm_record: TaskRecord | None = None
        self._pending_confirm_browser_mode: str = "daily"
        self._approved_apps: set[str] = set()
        self._last_task_summary: str = ""
        self._running_flag = False
        self._speech_active = False
        self._speech_hold_until = 0.0
        self._speech_hold_started_at = 0.0
        self._hold_notified = False
        self._speech_hold_remind_s = 6.0
        self._progress_reply_holding = False
        self._progress_reply_saw_playing = False
        self._progress_reply_start_deadline = 0.0
        self._progress_reply_start_timeout_s = 2.8
        self.input_ledger = getattr(self.executor, "input_ledger", None)
        self.speculative = SpeculativeExecutor(
            g,
            execute_fn=self._execute_speculative_prep,
            on_log=lambda msg, lvl: events.log(msg, lvl),
            decode_ms_fn=asr_decode_ms_fn,
        )
        self.visual_stream = VisualStreamSampler(
            g,
            capture_fn=self._capture_visual_stream_frame,
            get_focus_key_fn=self._current_focus_key,
            check_sensitive_fn=lambda: bool(self.sensor.check_sensitive_block()[0]),
            on_changed_blocks=self._on_visual_blocks_changed,
        )

    def _on_visual_blocks_changed(self, blocks: list[tuple[int, int]], frame: Any) -> None:
        self.events.log(
            f"持续看屏检测到画面变化：{len(blocks)} 块 (mean_diff={frame.mean_diff:.1f})",
            "INFO",
        )

    def _capture_visual_stream_frame(self):
        try:
            return self.sensor.capture_screen_pil(region=None)
        except Exception:
            return None

    def _current_fg_hwnd(self) -> int:
        try:
            win = self.sensor.get_active_window_meta()
            return int(getattr(win, "hwnd", 0) or 0) if win is not None else 0
        except Exception:
            return 0

    def _current_focus_key(self) -> str:
        try:
            win = self.sensor.get_active_window_meta()
            if win is None:
                return ""
            return f"{getattr(win, 'hwnd', 0)}:{getattr(win, 'title', '')}"
        except Exception:
            return ""

    def update_config(self, config: AppConfig, llm: LLMProvider | None = None) -> None:
        self.config = config
        g = config.gui_agent
        self.whitelist.update(list(g.allowed_apps))
        self.launcher.set_custom_paths(g.app_paths)
        self.verifier.max_retries = max(0, int(g.max_retries_per_step))
        self.planner.default_browser_mode = "managed" if g.browser_mode == "managed" else "daily"
        self.planner.allow_public_screen_summary = bool(getattr(g, "allow_public_llm_screen_summary", False))
        if llm is not None:
            self.planner.llm = llm
        self.mouse_monitor.threshold_px = max(6, int(g.mouse_takeover_threshold_px))
        self.mouse_monitor.min_sustained_polls = max(2, int(g.mouse_takeover_sustained_polls))
        self.window_avoidance.margin_px = max(40, int(g.orb_avoid_margin_px))
        self.window_avoidance.demo_test_mode = bool(g.demo_test_mode)
        self.speculative.update_config(g)
        self.visual_stream.update_config(g)
        if hasattr(self.executor, "known_conflict_overlays"):
            self.executor.known_conflict_overlays = {p.strip().lower() for p in g.known_conflict_overlays if p.strip()}

    def on_partial_speech(self, text: str, stable: bool) -> SpeculativeOutcome:
        if not getattr(self.config.gui_agent, "speculative_enabled", False):
            return SpeculativeOutcome(triggered=False, reason="disabled")
        return self.speculative.on_partial(text, stable=stable)

    def reset_speculative_utterance(self) -> None:
        self.speculative.reset_utterance()

    def reconcile_speculative_final(self, final_text: str) -> tuple[bool, list[str]]:
        ok, errs = self.speculative.reconcile_final(final_text)
        if not ok and errs:
            self.narrator.announce_error(errs[0])
        self.speculative.reset_utterance()
        return ok, errs

    @staticmethod
    def _extract_speculative_folder(raw_text: str) -> Path | None:
        txt = (raw_text or "").strip()
        m_drive = re.search(r"([A-Za-z])盘(?:的)?([^\s，。！？]{1,24}?)(?:文件夹|目录)?$", txt)
        if m_drive:
            drive = m_drive.group(1).upper()
            sub = m_drive.group(2).strip("的\\/")
            cand = Path(f"{drive}:\\{sub}") if sub else Path(f"{drive}:\\")
            if cand.exists() and cand.is_dir():
                return cand
        m_abs = re.search(r"([A-Za-z]:[\\/][^\s，。！？\"']+)", txt)
        if m_abs:
            raw_p = m_abs.group(1).strip()
            for candidate_str in (raw_p, re.sub(r"(?:文件夹|目录)$", "", raw_p)):
                if not candidate_str:
                    continue
                cand = Path(candidate_str)
                if cand.exists() and cand.is_dir():
                    return cand
        for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9_-]{2,20}", txt):
            cleaned = re.sub(r"^(?:打开|定位|查看|找到)", "", token)
            if cleaned and not cleaned.lower().startswith("c"):
                found = resolve_known_folder(cleaned)
                if found is not None and found.is_dir():
                    return found
        return None

    def _snapshot_app_windows(self, query: str) -> dict[int, str] | None:
        """Return {hwnd: title} for matching windows, or None if unavailable."""
        try:
            wins = self.desktop.find_windows(query)
        except Exception:
            return None
        if not isinstance(wins, list):
            return None
        snap: dict[int, str] = {}
        for w in wins:
            hwnd = int(getattr(w, "hwnd", 0) or 0)
            if hwnd:
                snap[hwnd] = str(getattr(w, "title", "") or "")
        return snap

    def _execute_speculative_prep(self, action: SpeculativeAction) -> Callable[[], Any] | None:
        """Execute only safe, reversible preparation and return an undo callback."""
        if self.emergency_stop.is_stopped:
            return None
        try:
            prev_win = self.sensor.get_active_window_meta()
        except Exception:
            prev_win = None
        prev_hwnd = int(getattr(prev_win, "hwnd", 0) or 0) if prev_win is not None else 0
        prev_proc = str(getattr(prev_win, "process", "") or "").strip().lower() if prev_win is not None else ""
        prev_title = str(getattr(prev_win, "title", "") or "") if prev_win is not None else ""

        def _restore_focus() -> bool:
            if prev_title:
                ok, _ = self.desktop.focus_window(prev_title)
                return bool(ok)
            return True

        if action.kind == "open_app":
            if not self.whitelist.is_allowed(action.target):
                return None
            before_wins = self._snapshot_app_windows(action.target)
            ok, _ = self.launcher.launch(action.target)
            if not ok:
                return None

            def _undo_open_app() -> bool:
                if before_wins is not None:
                    after_wins = self._snapshot_app_windows(action.target) or {}
                    new_entries = [(h, t) for h, t in after_wins.items() if h not in before_wins]
                    if not new_entries:
                        # Never close a pre-existing user window; only restore original focus.
                        _restore_focus()
                        return True
                    for _new_hwnd, new_title in new_entries:
                        close_target = new_title or action.target
                        closed, _ = self.desktop.window_action("close", target=close_target)
                        if not closed:
                            return False
                    _restore_focus()
                    return True
                closed, _ = self.desktop.window_action("close", target=action.target)
                if not closed:
                    return False
                _restore_focus()
                return True

            return _undo_open_app

        if action.kind == "open_url":
            if not self.whitelist.is_allowed("浏览器"):
                return None
            exe = resolve_app_executable("edge", self.config.gui_agent.app_paths) or resolve_app_executable(
                "chrome", self.config.gui_agent.app_paths
            )
            if exe is None:
                return None
            browser_proc = exe.name.lower()
            browser_stem = browser_proc.removesuffix(".exe")
            try:
                subprocess.Popen([str(exe), action.target])
            except Exception:
                return None

            def _undo_open_url() -> bool:
                try:
                    cur_win = self.sensor.get_active_window_meta()
                except Exception:
                    cur_win = None
                cur_hwnd = int(getattr(cur_win, "hwnd", 0) or 0) if cur_win is not None else 0
                cur_proc = str(getattr(cur_win, "process", "") or "").strip().lower() if cur_win is not None else ""
                is_browser_fg = bool(
                    cur_proc
                    and (cur_proc == browser_proc or browser_stem in cur_proc)
                    and (cur_hwnd != prev_hwnd or prev_proc == browser_proc)
                )
                if not is_browser_fg:
                    self.events.log("撤销预打开网页时前台非目标浏览器，已跳过 Ctrl+W 仅恢复原焦点。", "WARN")
                    _restore_focus()
                    return True
                closed, _ = self.desktop.send_hotkey("ctrl+w")
                if not closed:
                    return False
                _restore_focus()
                return True

            return _undo_open_url

        if action.kind == "locate_file":
            folder = self._extract_speculative_folder(action.raw_text or action.target)
            if folder is None:
                return None
            ok, _ = self.desktop.open_folder(str(folder))
            if not ok:
                return None
            folder_title = folder.name or str(folder)

            def _undo_locate_file() -> bool:
                closed, _ = self.desktop.window_action("close", target=folder_title)
                if not closed:
                    return False
                _restore_focus()
                return True

            return _undo_locate_file

        if action.kind == "focus_search":
            ok, _ = self.desktop.send_hotkey("ctrl+f")
            return _restore_focus if ok else None

        return None

    @property
    def is_running(self) -> bool:
        return self._running_flag

    @property
    def has_pending_confirm(self) -> bool:
        return self._pending_confirm_action is not None or (
            self.chat.active_draft is not None and not self.chat.active_draft.is_expired()
        )

    def is_pending_confirm_reply(self, text: str) -> bool:
        """Return True only when utterance is an explicit reply to a pending confirm/draft."""
        t = (text or "").strip()
        if not t:
            return False
        return bool(
            _CONFIRM_YES_RE.match(t)
            or match_cancel_cmd(t)
            or match_clear_cmd(t)
            or match_targeted_chat_clear(t)
            or _READ_DRAFT_RE.match(t)
            or _INTERRUPT_MODIFY_RE.search(t)
        )

    def clear_stale_confirm(self) -> None:
        """Drop stale non-draft confirmation actions so casual speech is never hijacked into GUI planning."""
        self._pending_confirm_action = None
        self._pending_confirm_app = ""
        self._pending_overlay_hide = None
        self._pending_confirm_remaining_steps = []
        self._pending_confirm_record = None
        self._pending_confirm_browser_mode = "daily"

    @property
    def is_task_active(self) -> bool:
        return self._running_flag or self.has_pending_confirm

    @property
    def queue_size(self) -> int:
        return len(self._queue)

    def _on_emergency_stop(self, reason: str) -> None:
        mapped = format_pause_reason(reason)
        self.visual_stream.invalidate("emergency_stop")
        if self._active_token is not None:
            self._active_token.cancel(mapped)
        self.mouse_monitor.stop()
        if self._active_task is not None:
            self._active_task.status = TaskStatus.PAUSED
        self.narrator.announce_paused(mapped)
        self.events.emit(EventType.GUI_TASK_PAUSED, {"reason": mapped})

    def _on_mouse_takeover(self, reason: str) -> None:
        if not self._running_flag:
            return
        self.emergency_stop.trigger(format_pause_reason(reason or "mouse_takeover"))

    def suspend_for_speech(self) -> None:
        """Soft-pause the next action while keeping the running task redirectable."""
        if not self._running_flag:
            return
        self.visual_stream.pause("speech_hold")
        self.visual_stream.invalidate("speech_start")
        with self._state_lock:
            if not self._speech_active:
                self._speech_hold_started_at = time.monotonic()
                self._hold_notified = False
            self._speech_active = True
            self._speech_hold_until = float("inf")

    def finish_speech(self) -> None:
        """Allow a short ASR/correction grace period before automatic continuation."""
        with self._state_lock:
            if not self._speech_active:
                return
            self._speech_active = False
            self._speech_hold_until = time.monotonic() + 0.35
        self.visual_stream.resume()

    def _clear_speech_hold(self) -> None:
        with self._state_lock:
            self._speech_active = False
            self._speech_hold_until = 0.0
            self._speech_hold_started_at = 0.0
            self._hold_notified = False
            self._progress_reply_holding = False
            self._progress_reply_saw_playing = False
            self._progress_reply_start_deadline = 0.0
        self.visual_stream.resume()

    def notify_reply_playback_ended(self) -> None:
        """Release the progress-reply hold once TTS playback finishes."""
        with self._state_lock:
            if not self._progress_reply_holding:
                return
            self._progress_reply_holding = False
            self._progress_reply_saw_playing = False
            self._progress_reply_start_deadline = 0.0
            self._speech_active = False
            self._speech_hold_until = time.monotonic() + 0.35
        self.visual_stream.resume()

    async def _wait_for_speech_hold(self) -> None:
        while self._running_flag:
            should_notify = False
            with self._state_lock:
                if self._progress_reply_holding:
                    playing = bool(self._is_playing_fn and self._is_playing_fn())
                    if playing:
                        self._progress_reply_saw_playing = True
                        delay = 0.05
                    elif self._progress_reply_saw_playing or time.monotonic() >= self._progress_reply_start_deadline:
                        self._progress_reply_holding = False
                        self._progress_reply_saw_playing = False
                        self._progress_reply_start_deadline = 0.0
                        self._speech_active = False
                        self._speech_hold_until = time.monotonic() + 0.35
                        self.visual_stream.resume()
                        delay = 0.35
                    else:
                        delay = 0.05
                elif self._speech_active:
                    delay = 0.05
                    if (
                        not self._hold_notified
                        and self._speech_hold_started_at > 0.0
                        and (time.monotonic() - self._speech_hold_started_at) >= self._speech_hold_remind_s
                    ):
                        self._hold_notified = True
                        should_notify = True
                else:
                    delay = self._speech_hold_until - time.monotonic()
            if should_notify and self._speak_fn is not None:
                try:
                    self._speak_fn("我在等你说完")
                except Exception:
                    pass
            if delay <= 0:
                return
            await asyncio.sleep(min(0.05, max(0.01, delay)))

    def _build_progress_reply(self) -> str:
        with self._state_lock:
            task = self._active_task
            remaining = len(self._remaining_steps)
        if task is None:
            return "当前没有正在执行的任务。"
        total = max(int(task.total_steps or 0), int(task.completed_steps or 0) + remaining)
        cur_step = min(total, int(task.completed_steps or 0) + 1) if total > 0 else 1
        parts = [f"正在执行第{cur_step}步，共{total}步，还剩{remaining}步" if total > 0 else f"正在执行：{task.goal}"]
        try:
            recent = self.logger.load_task_steps(task.task_id)[-3:]
        except Exception:
            recent = []
        recent_items: list[str] = []
        for st in recent:
            summary = str(st.get("result_summary") or "").strip()
            if not summary:
                continue
            step_no = int(st.get("step_index", 0) or 0) + 1
            recent_items.append(f"第{step_no}步{summary[:16]}")
        if recent_items:
            prefix = "刚完成：" if len(recent_items) == 1 else "最近完成："
            parts.append(prefix + "、".join(recent_items))
        return "；".join(parts)

    def pause(self, reason: str = "已暂停") -> dict[str, Any]:
        mapped = format_pause_reason(reason)
        self.visual_stream.invalidate("pause")
        self._clear_speech_hold()
        self.emergency_stop.trigger(mapped)
        return self.status()

    def resume(self) -> dict[str, Any]:
        self.emergency_stop.reset()
        self.state_machine.transition(JarvisState.IDLE)
        return self.status()

    def is_replay_query(self, text: str) -> bool:
        return bool(_REPLAY_QUERY_RE.search(text or ""))

    def get_replay(self) -> dict[str, Any]:
        replay = self.logger.get_latest_replay()
        self.events.emit(EventType.GUI_REPLAY_READY, replay)
        return replay

    def status(self) -> dict[str, Any]:
        return {
            "running": self._running_flag,
            "state": self.state_machine.state.value,
            "stopped": self.emergency_stop.is_stopped,
            "stop_reason": self.emergency_stop.reason,
            "queue_size": len(self._queue),
            "queued_goals": list(self._queue),
            "has_active_draft": bool(self.chat.active_draft and not self.chat.active_draft.is_expired()),
            "active_task": self._active_task.model_dump(mode="json") if self._active_task else None,
            "last_summary": self._last_task_summary,
        }

    async def handle_user_input(self, text: str, *, token: CancellationToken | None = None) -> str:
        """Primary entrypoint for GUI utterances: handles replay, confirmations, mid-flight interrupts, queuing, and execution."""
        cleaned = (text or "").strip()
        if not cleaned:
            return ""
        readonly_progress = self._running_flag and is_progress_query(cleaned)
        if not readonly_progress:
            self._clear_speech_hold()

        # 1. Replay query
        if self.is_replay_query(cleaned):
            replay = self.get_replay()
            msg = str(replay.get("summary") or "暂无可回放的操作记录。")
            if self._speak_fn:
                self._speak_fn(msg[:40])
            return msg

        # 2. If a task is currently running -> pure pause, read-only progress query, interrupt/modify, merge, or queue (max 3)
        if self._running_flag:
            if _PURE_PAUSE_RE.match(cleaned):
                self.visual_stream.invalidate("pause")
                ok_undo, undo_errs = self.speculative.undo_recent(reason=cleaned)
                if not ok_undo and self._speak_fn is not None:
                    self.narrator.announce_error(undo_errs[0])
                with self._state_lock:
                    self._paused_steps = list(self._remaining_steps)
                    self._paused_goal = self._active_task.goal if self._active_task else ""
                    self._pending_correction = None
                    self._correction_seq += 1
                self.pause("已暂停")
                return "已暂停，请说后续指示。"
            if (match_targeted_chat_clear(cleaned) or is_clear_correction(cleaned)) and not match_clear_cmd(cleaned):
                self.visual_stream.invalidate("voice_cancel_or_clear")
                ok_undo, undo_errs = self.speculative.undo_recent(reason=cleaned)
                if not ok_undo and self._speak_fn is not None:
                    self.narrator.announce_error(undo_errs[0])
                with self._state_lock:
                    self._paused_steps = list(self._remaining_steps)
                    self._paused_goal = self._active_task.goal if self._active_task else ""
                    self._pending_correction = None
                    self._correction_seq += 1
                    tok = self._active_token
                if tok is not None:
                    tok.cancel("已暂停")
                self.pause("已暂停")
                r = await self.executor.execute(GUIAction(action=ActionType.CHAT_CLEAR, text=""))
                self._pending_confirm_action = None
                self._pending_confirm_app = ""
                self._pending_overlay_hide = None
                self._pending_confirm_remaining_steps = []
                self._pending_confirm_record = None
                self._pending_confirm_browser_mode = "daily"
                self.chat.active_draft = None
                if r.ok:
                    return f"已暂停，{r.summary or '输入框已清空'}"
                return f"已暂停，清空未成功：{r.error or '未能清空输入框'}"
            if match_clear_cmd(cleaned) or match_explicit_cancel_cmd(cleaned):
                self.visual_stream.invalidate("voice_cancel_or_clear")
                ok_undo, undo_errs = self.speculative.undo_recent(reason=cleaned)
                if not ok_undo and self._speak_fn is not None:
                    self.narrator.announce_error(undo_errs[0])
                with self._state_lock:
                    self._paused_steps = list(self._remaining_steps)
                    self._paused_goal = self._active_task.goal if self._active_task else ""
                    self._pending_correction = None
                    self._correction_seq += 1
                    tok = self._active_token
                if tok is not None:
                    tok.cancel("已暂停")
                self.pause("已暂停")
                has_draft = self.chat.active_draft is not None and not self.chat.active_draft.is_expired()
                if has_draft:
                    r = await self.executor.execute(GUIAction(action=ActionType.CHAT_CLEAR, text=""))
                    self._pending_confirm_action = None
                    self._pending_confirm_app = ""
                    self._pending_overlay_hide = None
                    self._pending_confirm_remaining_steps = []
                    self._pending_confirm_record = None
                    self._pending_confirm_browser_mode = "daily"
                    self.chat.active_draft = None
                    if r.ok:
                        return "已暂停，输入框已清空"
                    return f"已暂停，清空未成功：{r.error or '未能清空输入框'}"
                self._pending_confirm_action = None
                self._pending_confirm_app = ""
                self._pending_overlay_hide = None
                self._pending_confirm_remaining_steps = []
                self._pending_confirm_record = None
                self._pending_confirm_browser_mode = "daily"
                self.chat.active_draft = None
                return "已暂停，已取消当前操作。"
            if readonly_progress:
                reply = self._build_progress_reply()
                with self._state_lock:
                    if self._is_playing_fn is not None:
                        self._progress_reply_holding = True
                        self._progress_reply_saw_playing = False
                        self._progress_reply_start_deadline = time.monotonic() + self._progress_reply_start_timeout_s
                        self._speech_active = True
                        self._speech_hold_until = float("inf")
                        self._speech_hold_started_at = 0.0
                        self.visual_stream.pause("progress_reply")
                    else:
                        self._speech_active = False
                        self._speech_hold_until = max(self._speech_hold_until, time.monotonic() + 0.35)
                if self._speak_fn is not None:
                    try:
                        self._speak_fn(reply)
                    except Exception:
                        pass
                    with self._state_lock:
                        if self._progress_reply_holding and self._is_playing_fn and self._is_playing_fn():
                            self._progress_reply_saw_playing = True
                return reply
            kind = classify_mid_task_input(cleaned)
            if kind == "interrupt_modify":
                self.visual_stream.invalidate("interrupt_modify")
                ok_undo, undo_errs = self.speculative.undo_recent(reason=cleaned)
                if not ok_undo:
                    self.narrator.announce_error(undo_errs[0])
                with self._state_lock:
                    self._pending_correction = cleaned
                    self._correction_seq += 1
                    tok = self._active_token
                if tok is not None:
                    tok.cancel("redirect")
                self.narrator.announce_progress("收到，马上改方向")
                return "收到，正在按你的修正调整计划。"
            if kind == "merge_supplement":
                with self._state_lock:
                    self._pending_correction = f"顺便补充：{cleaned}"
                    self._correction_seq += 1
                    tok = self._active_token
                if tok is not None:
                    tok.cancel("supplement")
                self.narrator.announce_progress("已合并进当前任务")
                return "已合并进当前任务。"
            max_q = self.config.gui_agent.max_task_queue
            if len(self._queue) >= max_q:
                msg = f"队列已满（最多{max_q}个），这条先不排了"
                self.narrator.announce_progress(msg)
                return msg
            self._queue.append(cleaned)
            msg = "先排队，做完这个就办"
            self.narrator.announce_progress(msg)
            return msg

        # 2b. If paused with saved remaining steps -> resume or redirect cleanly
        if self._paused_steps:
            if _RESUME_RE.match(cleaned):
                saved_steps = list(self._paused_steps)
                saved_goal = self._paused_goal or "继续任务"
                self._paused_steps.clear()
                self._paused_goal = ""
                return await self._run_steps_plan(ActionPlan(goal=saved_goal, steps=saved_steps, source="replan", browser_mode=self.config.gui_agent.browser_mode), external_token=token)  # type: ignore[arg-type]
            if _INTERRUPT_MODIFY_RE.search(cleaned):
                saved_steps = list(self._paused_steps)
                saved_goal = self._paused_goal or cleaned
                self._paused_steps.clear()
                self._paused_goal = ""
                try:
                    replanned = await self.planner.replan_remaining(saved_goal, saved_steps, cleaned, None, token=token)
                    return await self._run_steps_plan(replanned, external_token=token)
                except Exception:
                    return await self.run_goal(cleaned, external_token=token)

        # 3. Pending confirmation / chat draft follow-up
        if self.has_pending_confirm:
            if _READ_DRAFT_RE.match(cleaned):
                r = await self.executor.execute(GUIAction(action=ActionType.CHAT_READ_DRAFT))
                if r.ok and r.confirm_prompt:
                    self.narrator.announce_high_risk_confirm(r.confirm_prompt)
                    return r.confirm_prompt
                return r.error or "当前没有待确认内容。"
            if match_clear_cmd(cleaned) or match_targeted_chat_clear(cleaned) or is_clear_correction(cleaned):
                r = await self.executor.execute(GUIAction(action=ActionType.CHAT_CLEAR, text=""))
                self._pending_confirm_action = None
                self._pending_confirm_app = ""
                self._pending_overlay_hide = None
                self._pending_confirm_remaining_steps = []
                self._pending_confirm_record = None
                self._pending_confirm_browser_mode = "daily"
                self.chat.active_draft = None
                if r.ok:
                    msg = r.summary or "输入框已清空"
                    self.narrator.announce_done(msg)
                    return msg
                return r.error or "清空失败：未能清空输入框"
            if match_cancel_cmd(cleaned):
                self._pending_confirm_action = None
                self._pending_confirm_app = ""
                self._pending_overlay_hide = None
                self._pending_confirm_remaining_steps = []
                self._pending_confirm_record = None
                self._pending_confirm_browser_mode = "daily"
                self.chat.active_draft = None
                self.narrator.announce_done("已取消操作")
                return "已取消操作。"
            if _CONFIRM_YES_RE.match(cleaned):
                if self._pending_confirm_action is not None:
                    act = self._pending_confirm_action
                    self._pending_confirm_action = None
                    if self._pending_confirm_app:
                        self._approved_apps.add(self._pending_confirm_app.lower())
                        self._pending_confirm_app = ""
                    return await self._execute_single_confirmed(act, token=token)
                if self.chat.active_draft is not None and not self.chat.active_draft.is_expired():
                    return await self._execute_single_confirmed(GUIAction(action=ActionType.CHAT_SEND), token=token)

        # 3b. No draft / no pending confirm: targeted chat clear or clear correction executes CHAT_CLEAR directly
        if match_targeted_chat_clear(cleaned) or is_clear_correction(cleaned):
            r = await self.executor.execute(GUIAction(action=ActionType.CHAT_CLEAR, text=""))
            if r.ok:
                self.chat.active_draft = None
                return r.summary or "输入框已清空"
            return r.error or "清空未成功，没有动发送"

        # Pure short clear/cancel clarification
        if match_clear_cmd(cleaned):
            return "现在没有正在填写的内容，你想删哪里或删什么？"
        if match_explicit_cancel_cmd(cleaned):
            return "现在没有待取消的操作。"

        # 4. Run as new task (and drain any queued tasks after completion)
        reply = await self.run_goal(cleaned, external_token=token)
        while self._queue and not self.emergency_stop.is_stopped:
            next_goal = self._queue.popleft()
            self.narrator.announce_start(f"开始排队任务：{next_goal[:8]}")
            reply = await self.run_goal(next_goal, external_token=token)
        return reply

    async def resume_paused_task(self, *, token: CancellationToken | None = None) -> str:
        """Resume saved paused steps after emergency stop or mouse takeover."""
        with self._state_lock:
            if not self._paused_steps:
                self.resume()
                return "当前没有待恢复的暂停任务。"
            saved_steps = list(self._paused_steps)
            saved_goal = self._paused_goal or "继续任务"
            self._paused_steps.clear()
            self._paused_goal = ""
        return await self._run_steps_plan(
            ActionPlan(goal=saved_goal, steps=saved_steps, source="replan", browser_mode=self.config.gui_agent.browser_mode),  # type: ignore[arg-type]
            external_token=token,
        )

    async def _execute_single_confirmed(self, action: GUIAction, *, token: CancellationToken | None = None) -> str:
        self.emergency_stop.reset()
        hide_req = self._pending_overlay_hide
        self._pending_overlay_hide = None
        cont_steps = list(self._pending_confirm_remaining_steps)
        cont_record = self._pending_confirm_record
        cont_browser_mode = self._pending_confirm_browser_mode or self.config.gui_agent.browser_mode
        self._pending_confirm_remaining_steps = []
        self._pending_confirm_record = None
        self._pending_confirm_browser_mode = "daily"
        ctx = ExecutionContext(
            token=token,
            browser_mode=cont_browser_mode,
            approved_high_risk=True,
            confirm_before_send=self.config.gui_agent.confirm_before_send,
            approved_apps=set(self._approved_apps),
            on_speak=self.narrator.announce_progress,
        )
        self.narrator.announce_start("正在执行确认操作")
        try:
            if hide_req is not None:
                self.overlay_hide_guard.hide_overlay(hide_req[0], hide_req[1])
                await asyncio.sleep(0.12)
            res = await self.executor.execute(action, ctx)
        finally:
            if hide_req is not None:
                self.overlay_hide_guard.restore_all()
        if res.ok:
            if cont_record is not None:
                self.logger.log_step(cont_record.task_id, cont_record.completed_steps, action, res, attempt=1)
                cont_record.completed_steps += 1
            if cont_steps and cont_record is not None:
                cont_plan = ActionPlan(
                    goal=cont_record.goal,
                    steps=cont_steps,
                    source="replan",
                    browser_mode=cont_browser_mode,  # type: ignore[arg-type]
                )
                return await self._continue_confirmed_plan(cont_record, cont_plan, external_token=token)
            if cont_record is not None:
                cont_record.status = TaskStatus.COMPLETED
                cont_record.summary = res.summary or "已执行完成"
            msg = res.summary or "已执行完成"
            self.narrator.announce_done(msg)
            return msg
        msg = res.error or "执行失败"
        self.narrator.announce_error(msg)
        return msg

    async def _continue_confirmed_plan(
        self,
        record: TaskRecord,
        plan: ActionPlan,
        *,
        external_token: CancellationToken | None = None,
    ) -> str:
        self.emergency_stop.reset()
        self._clear_speech_hold()
        self._running_flag = True
        self._pending_correction = None
        record.status = TaskStatus.RUNNING
        self._active_task = record
        self._active_token = external_token.child() if external_token is not None else CancellationToken()
        self.narrator.announce_progress("继续剩余步骤")
        return await self._execute_plan_loop(
            record,
            plan,
            external_token=external_token,
            initial_step_idx=record.completed_steps,
        )

    async def _run_steps_plan(self, plan: ActionPlan, *, external_token: CancellationToken | None = None) -> str:
        self.emergency_stop.reset()
        self._clear_speech_hold()
        if hasattr(self.executor, "reset_task_state"):
            self.executor.reset_task_state()
        self._pending_confirm_remaining_steps = []
        self._pending_confirm_record = None
        self._pending_confirm_browser_mode = "daily"
        self._running_flag = True
        self._pending_correction = None
        record = TaskRecord(goal=plan.goal, status=TaskStatus.RUNNING, plan=plan, total_steps=len(plan.steps))
        self._active_task = record
        self._active_token = external_token.child() if external_token is not None else CancellationToken()
        self.events.emit(EventType.GUI_TASK_STARTED, {"task_id": record.task_id, "goal": plan.goal})
        self.narrator.announce_start(f"继续：{plan.goal[:11]}")
        return await self._execute_plan_loop(record, plan, external_token=external_token)

    async def run_goal(self, goal: str, *, external_token: CancellationToken | None = None) -> str:
        self.emergency_stop.reset()
        self._clear_speech_hold()
        if hasattr(self.executor, "reset_task_state"):
            self.executor.reset_task_state()
        self._pending_confirm_remaining_steps = []
        self._pending_confirm_record = None
        self._pending_confirm_browser_mode = "daily"
        self._running_flag = True
        self._pending_correction = None
        record = TaskRecord(goal=goal, status=TaskStatus.RUNNING)
        self._active_task = record
        self._active_token = external_token.child() if external_token is not None else CancellationToken()

        self.events.emit(EventType.GUI_TASK_STARTED, {"task_id": record.task_id, "goal": goal})
        self.narrator.announce_start(f"开始：{goal[:11]}")

        # Observe BEFORE planning (never act blindly!)
        try:
            obs = self.sensor.observe(capture_screenshot=False, include_controls=True, include_ocr=False)
        except Exception:
            obs = None

        if obs is not None and obs.sensitive_blocked:
            self._running_flag = False
            record.status = TaskStatus.FAILED
            record.last_error = "这个页面我不碰"
            self.narrator.announce_error(f"这个页面我不碰：{obs.block_reason}")
            return f"这个页面我不碰（{obs.block_reason}）。"

        try:
            plan = await self.planner.plan(
                goal,
                obs,
                has_active_draft=bool(self.chat.active_draft and not self.chat.active_draft.is_expired()),
                token=self._active_token,
            )
        except Exception as exc:
            self._running_flag = False
            record.status = TaskStatus.FAILED
            record.last_error = str(exc)
            msg = f"未能规划任务：{exc}"
            self.narrator.announce_error(msg)
            return msg

        record.plan = plan
        record.total_steps = len(plan.steps)
        return await self._execute_plan_loop(record, plan, external_token=external_token)

    async def _execute_plan_loop(
        self,
        record: TaskRecord,
        plan: ActionPlan,
        *,
        external_token: CancellationToken | None = None,
        initial_step_idx: int = 0,
    ) -> str:
        goal = record.goal
        watchdog = SlowProgressWatchdog(self.narrator, timeout_seconds=self.config.gui_agent.slow_progress_seconds)
        if self.config.gui_agent.mouse_takeover_enabled:
            self.mouse_monitor.start()

        try:
            watchdog.start()
            init_target_rect = None
            screen_rect = None
            occ_rects: list[tuple[int, int, int, int]] = []
            try:
                active_m = self.sensor.get_active_window_meta()
                raw_rect = getattr(active_m, "rect", None) if active_m is not None else None
                if isinstance(raw_rect, (tuple, list)) and len(raw_rect) == 4:
                    init_target_rect = (int(raw_rect[0]), int(raw_rect[1]), int(raw_rect[2]), int(raw_rect[3]))
                if not self.window_avoidance.demo_test_mode:
                    overlays = scan_topmost_overlays(self.config.gui_agent.known_conflict_overlays)
                    occ_rects = [o.rect for o in overlays if o.is_known_conflict]
                    from jarvis.gui_agent.sensing.screen_sensor import get_monitors

                    mons = get_monitors()
                    if mons:
                        m0 = next((m for m in mons if m.is_primary), mons[0])
                        screen_rect = (m0.left, m0.top, m0.left + m0.width, m0.top + m0.height)
            except Exception:
                pass
            self.window_avoidance.begin_task(
                target_rect=init_target_rect,
                screen_rect=screen_rect,
                occupied_rects=occ_rects,
            )
            if self.config.gui_agent.continuous_screen:
                self.visual_stream.start_task()
            self._remaining_steps = list(plan.steps)
            step_idx = max(0, int(initial_step_idx))
            last_output = ""

            while self._remaining_steps:
                watchdog.pulse()

                # Check mid-flight user correction BEFORE next step (locked & versioned for consecutive interrupts)
                with self._state_lock:
                    corr = self._pending_correction
                    seq = self._correction_seq
                    if corr:
                        self._pending_correction = None
                if corr:
                    if _PURE_PAUSE_RE.match(corr):
                        with self._state_lock:
                            self._paused_steps = list(self._remaining_steps)
                            self._paused_goal = record.goal
                        record.status = TaskStatus.PAUSED
                        self.narrator.announce_paused("已暂停")
                        return "已暂停，请说后续指示。"
                    self._active_token = external_token.child() if external_token is not None else CancellationToken()
                    try:
                        cur_obs = self.sensor.observe(capture_screenshot=False, include_controls=True)
                    except Exception:
                        cur_obs = None
                    try:
                        replanned = await self.planner.replan_remaining(goal, self._remaining_steps, corr, cur_obs, token=self._active_token)
                    except Exception:
                        with self._state_lock:
                            if self._correction_seq != seq:
                                continue
                            self._paused_steps = list(self._remaining_steps)
                            self._paused_goal = record.goal
                        record.status = TaskStatus.PAUSED
                        self.narrator.announce_paused("已暂停，请重说指令")
                        return "已暂停，没听清要怎么改，请直接告诉我新指令。"
                    with self._state_lock:
                        if self._correction_seq != seq:
                            # A newer interrupt arrived while replanning -> discard stale intermediate plan!
                            continue
                    # Clear stale chat draft when redirecting to a different contact
                    new_contacts = {s.contact.strip().lower() for s in replanned.steps if s.action == ActionType.CHAT_DRAFT and s.contact.strip()}
                    if self.chat.active_draft is not None and new_contacts:
                        if (self.chat.active_draft.contact or "").strip().lower() not in new_contacts:
                            self.chat.active_draft = None
                    self._remaining_steps = list(replanned.steps)
                    record.goal = replanned.goal
                    record.total_steps = step_idx + len(self._remaining_steps)
                    self.narrator.announce_progress("计划已调整")
                    continue

                if self.emergency_stop.is_stopped:
                    self._paused_steps = list(self._remaining_steps)
                    self._paused_goal = record.goal
                    record.status = TaskStatus.PAUSED
                    return self.emergency_stop.reason or "已暂停"

                action = self._remaining_steps[0]
                await self._wait_for_speech_hold()
                if self._pending_correction or self.emergency_stop.is_stopped:
                    continue
                ctx = ExecutionContext(
                    token=self._active_token,
                    browser_mode=plan.browser_mode,
                    approved_high_risk=False,
                    confirm_before_send=self.config.gui_agent.confirm_before_send,
                    approved_apps=set(self._approved_apps),
                    on_speak=self.narrator.announce_progress,
                )

                self.events.emit(
                    EventType.GUI_STEP_PROGRESS,
                    {"task_id": record.task_id, "step_index": step_idx, "action": action.to_compact_dict()},
                )

                # Execute with max retries (default 2 -> halt on 3rd failure)
                passed = False
                final_res = None
                final_ver = None
                max_attempts = 1 + self.config.gui_agent.max_retries_per_step

                for attempt in range(1, max_attempts + 1):
                    ctx.attempt = attempt
                    visual_check = bool(
                        self.config.gui_agent.continuous_screen
                        and action.action
                        not in (
                            ActionType.SPEAK,
                            ActionType.ASK_USER,
                            ActionType.WAIT,
                            ActionType.SCREENSHOT,
                            ActionType.CLIPBOARD,
                            ActionType.CHAT_READ_DRAFT,
                        )
                    )
                    before_digest = self.visual_stream.capture_digest_once() if visual_check else None
                    try:
                        res = await self.executor.execute(action, ctx)
                    except PlatformNotSupportedError as exc:
                        msg = str(exc)
                        err_res = StepExecutionResult(ok=False, action=action.action.value, error=msg)
                        record.status = TaskStatus.FAILED
                        record.last_error = msg
                        self.logger.log_step(record.task_id, step_idx, action, err_res, attempt=attempt)
                        self.narrator.announce_error(msg)
                        return msg
                    action_done_ts = time.monotonic()
                    if action.action in (ActionType.TYPE, ActionType.CLICK, ActionType.HOTKEY):
                        self.visual_stream.invalidate("post_input")
                    watchdog.pulse()

                    # Check if a mid-flight correction arrived during execution!
                    if self._pending_correction:
                        final_res = res
                        break

                    if res.paused or self.emergency_stop.is_stopped:
                        raw_reason = (
                            str(res.data.get("paused_reason") or "").strip()
                            or (res.error if res.error and res.error != "已暂停" else "")
                            or self.emergency_stop.reason
                            or (ctx.token.reason if ctx.token is not None else "")
                            or "已暂停"
                        )
                        pause_reason = format_pause_reason(raw_reason)
                        res.error = pause_reason
                        res.data["paused_reason"] = pause_reason
                        with self._state_lock:
                            self._paused_steps = list(self._remaining_steps)
                            self._paused_goal = record.goal
                        record.status = TaskStatus.PAUSED
                        self.logger.log_step(record.task_id, step_idx, action, res, attempt=attempt)
                        return pause_reason

                    if res.sensitive_blocked:
                        record.status = TaskStatus.FAILED
                        record.last_error = res.error or "这个页面我不碰"
                        self.logger.log_step(record.task_id, step_idx, action, res, attempt=attempt)
                        self.narrator.announce_error(f"这个页面我不碰：{res.error}")
                        return f"这个页面我不碰（{res.error}）。"

                    # Re-observe after step (non-sensitive only)
                    try:
                        post_obs = self.sensor.observe(capture_screenshot=False, include_controls=False, include_ocr=False)
                    except Exception:
                        post_obs = None

                    ver = self.verifier.verify(action, res, attempt=attempt, observation=post_obs)
                    if ver.passed and visual_check and before_digest is not None and res.ok and not res.needs_confirm:
                        changed, vinfo = await self.visual_stream.verify_after_action(
                            before_digest,
                            probes_ms=probes_for_action(action.action.value),
                            action_done_ts=action_done_ts,
                        )
                        if not changed:
                            from jarvis.gui_agent.models import VerificationResult

                            ver = VerificationResult(
                                passed=False,
                                reason=str(vinfo.get("reason") or "画面未变化，动作未生效"),
                                should_retry=(attempt <= self.verifier.max_retries),
                                observed_summary=ver.observed_summary,
                                metrics=vinfo,
                            )
                    step_shot = str(res.data.get("screenshot_path") or "") or (post_obs.screenshot_path if post_obs else None)
                    self.logger.log_step(
                        record.task_id,
                        step_idx,
                        action,
                        res,
                        verification=ver,
                        screenshot_path=step_shot,
                        attempt=attempt,
                    )
                    final_res = res
                    final_ver = ver
                    if ver.passed:
                        passed = True
                        break
                    if not ver.should_retry:
                        break
                    self.narrator.announce_progress(f"重试第{attempt}次")
                    await asyncio.sleep(0.35)

                if self._pending_correction:
                    continue

                assert final_res is not None
                self.events.emit(
                    EventType.GUI_STEP_DONE,
                    {
                        "task_id": record.task_id,
                        "step_index": step_idx,
                        "ok": passed,
                        "summary": (final_res.summary or final_res.error) if passed else (final_ver.reason or final_res.error or final_res.summary),
                    },
                )

                if not passed:
                    assert final_ver is not None
                    record.status = TaskStatus.FAILED
                    diag_obs = None
                    try:
                        # UIA-first fast diagnostic; only invoke WinRT OCR if UIA returned nothing and action is visual
                        diag_obs = self.sensor.observe(
                            capture_screenshot=False,
                            include_controls=True,
                            include_ocr=False,
                        )
                        if (diag_obs is None or not diag_obs.controls) and action.action not in (
                            ActionType.OPEN_FOLDER,
                            ActionType.OPEN_FILE,
                        ):
                            diag_obs = self.sensor.observe(
                                capture_screenshot=True,
                                save_screenshot=False,
                                include_controls=True,
                                include_ocr=True,
                            )
                    except Exception:
                        diag_obs = post_obs if "post_obs" in locals() else None
                    if diag_obs is None:
                        diag_obs = post_obs if "post_obs" in locals() else None
                    stuck = self.verifier.format_stuck_report(action, final_ver, diag_obs)
                    record.last_error = stuck
                    self.narrator.announce_error(stuck)
                    return stuck

                self._remaining_steps.pop(0)
                step_idx += 1
                record.completed_steps = step_idx
                if final_res.summary:
                    last_output = final_res.summary

                # Pause cleanly for high-risk confirmation or chat draft confirmation (FULL clear sentence!)
                if final_res.needs_confirm:
                    record.status = TaskStatus.AWAITING_CONFIRM
                    if action.action != ActionType.CHAT_DRAFT:
                        record.completed_steps = max(0, step_idx - 1)
                        self._pending_confirm_action = action
                        self._pending_confirm_remaining_steps = list(self._remaining_steps)
                        self._pending_confirm_record = record
                        self._pending_confirm_browser_mode = plan.browser_mode
                        if final_res.error.startswith("白名单拦截："):
                            self._pending_confirm_app = final_res.error.split("：", 1)[1].strip()
                        if final_res.method_used == "overlay_occlusion_confirm":
                            occ_h = int(final_res.data.get("occluding_hwnd") or 0)
                            occ_p = str(final_res.data.get("occluding_process") or "")
                            if occ_h:
                                self._pending_overlay_hide = (occ_h, occ_p)
                    prompt = final_res.confirm_prompt or final_res.summary or "请确认是否继续？"
                    self.narrator.announce_high_risk_confirm(prompt)
                    return prompt

                if final_res.summary and self._remaining_steps:
                    self.narrator.announce_progress(final_res.summary)

            record.status = TaskStatus.COMPLETED
            summary = last_output or f"已完成：{record.goal}"
            record.summary = summary
            self._last_task_summary = summary
            self.events.emit(EventType.GUI_TASK_COMPLETED, {"task_id": record.task_id, "summary": summary})
            self.narrator.announce_done(summary)
            return summary
        finally:
            watchdog.stop()
            self.mouse_monitor.stop()
            self.visual_stream.stop_task()
            self.overlay_hide_guard.restore_all()
            self.window_avoidance.end_task()
            self._running_flag = False
            self._active_token = None
            self._remaining_steps = []
