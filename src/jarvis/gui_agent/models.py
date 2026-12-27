"""Isomorphic data models for the five-layer GUI Agent."""

from __future__ import annotations

import json
import time
import uuid
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class PlatformNotSupportedError(RuntimeError):
    """Raised explicitly when an operation is not implemented on the current OS."""


class ActionType(str, Enum):
    # 9 Core isomorphic primitives required by specification
    OPEN_APP = "open_app"
    FOCUS_WINDOW = "focus_window"
    CLICK = "click"
    TYPE = "type"
    HOTKEY = "hotkey"
    SCROLL = "scroll"
    WAIT = "wait"
    SPEAK = "speak"
    ASK_USER = "ask_user"

    # Isomorphic domain extensions
    OPEN_URL = "open_url"
    BROWSER_TAB = "browser_tab"
    BROWSER_READ_TOP = "browser_read_top"
    OPEN_FILE = "open_file"
    OPEN_FOLDER = "open_folder"
    CLOSE_WINDOW = "close_window"
    WINDOW_CONTROL = "window_control"
    CLIPBOARD = "clipboard"
    SCREENSHOT = "screenshot"
    VIDEO_SWIPE = "video_swipe"
    CHAT_DRAFT = "chat_draft"
    CHAT_SEND = "chat_send"
    CHAT_CLEAR = "chat_clear"
    CHAT_READ_DRAFT = "chat_read_draft"


CORE_ACTION_NAMES: frozenset[str] = frozenset(a.value for a in ActionType)


class GUIAction(BaseModel):
    """Unified isomorphic action primitive shared by planner, executor, verifier, and audit log."""

    action: ActionType
    target: str = ""
    match: str = ""
    by: Literal["text", "image", "coord", "uia", "auto"] | None = None
    value: Any = None
    anchor: str = ""
    text: str = ""
    method: Literal["clipboard", "keystroke", "auto"] = "clipboard"
    keys: list[str] = Field(default_factory=list)
    direction: Literal["up", "down", "left", "right", "top", "bottom"] = "down"
    amount: int = 1
    until: str = ""
    question: str = ""
    options: list[str] = Field(default_factory=list)
    app: str = ""
    contact: str = ""
    url: str = ""
    path: str = ""
    operation: str = ""
    timeout_s: float = Field(default=15.0, gt=0.0, le=120.0)
    verify_expect: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)

    def to_compact_dict(self) -> dict[str, Any]:
        """Serialize to compact JSON dict omitting empty defaults for logging & LLM context."""
        raw = self.model_dump(mode="json")
        out: dict[str, Any] = {"action": raw["action"]}
        for k, v in raw.items():
            if k == "action":
                continue
            if v in ("", None, [], {}):
                continue
            if k == "method" and v == "clipboard" and self.action != ActionType.TYPE:
                continue
            if k == "direction" and v == "down" and self.action not in (ActionType.SCROLL, ActionType.VIDEO_SWIPE):
                continue
            if k == "amount" and v == 1 and self.action not in (ActionType.SCROLL, ActionType.VIDEO_SWIPE):
                continue
            if k == "timeout_s" and v == 15.0:
                continue
            out[k] = v
        return out

    @classmethod
    def from_json_dict(cls, payload: dict[str, Any]) -> GUIAction:
        """Strictly parse a planner JSON action dict into a validated GUIAction."""
        if not isinstance(payload, dict) or "action" not in payload:
            raise ValueError("动作对象必须为包含 'action' 字段的 JSON dict。")
        return cls.model_validate(payload)


class MonitorInfo(BaseModel):
    index: int
    left: int
    top: int
    width: int
    height: int
    dpi_x: int = 96
    dpi_y: int = 96
    scale_x: float = 1.0
    scale_y: float = 1.0
    is_primary: bool = False


class UIElementInfo(BaseModel):
    name: str = ""
    control_type: str = ""
    automation_id: str = ""
    class_name: str = ""
    rect: tuple[int, int, int, int] | None = None
    is_password: bool = False
    is_enabled: bool = True
    value: str = ""


class WindowMeta(BaseModel):
    hwnd: int = 0
    title: str = ""
    process: str = ""
    pid: int = 0
    rect: tuple[int, int, int, int] | None = None
    minimized: bool = False
    maximized: bool = False
    is_foreground: bool = False


class ScreenObservation(BaseModel):
    timestamp: float = Field(default_factory=time.time)
    backend_used: str = "none"
    active_window: WindowMeta = Field(default_factory=WindowMeta)
    windows: list[WindowMeta] = Field(default_factory=list)
    monitors: list[MonitorInfo] = Field(default_factory=list)
    controls: list[UIElementInfo] = Field(default_factory=list)
    ocr_lines: list[dict[str, Any]] = Field(default_factory=list)
    clipboard_text: str = ""
    screenshot_path: str | None = None
    sensitive_blocked: bool = False
    block_reason: str = ""

    def to_planner_summary(self, *, max_windows: int = 12, max_controls: int = 25, max_ocr: int = 30) -> str:
        """Build a concise structured text summary for the LLM planner."""
        if self.sensitive_blocked:
            return f"当前窗口为敏感窗口（{self.block_reason or '禁止读取与操作'}），已跳过截图与内容采集。"
        lines = [
            f"前台窗口：{self.active_window.title or '(无标题)'} ({self.active_window.process or '未知进程'})",
            f"感知后端：{self.backend_used}",
        ]
        if self.windows:
            win_names = [f"{w.title}({w.process})" for w in self.windows[:max_windows] if w.title]
            if win_names:
                lines.append("可见窗口：" + " | ".join(win_names))
        if self.controls:
            ctrl_desc = [
                f"[{c.control_type}] {c.name[:24]}"
                for c in self.controls[:max_controls]
                if c.name and not c.is_password
            ]
            if ctrl_desc:
                lines.append("可见控件：" + " ; ".join(ctrl_desc))
        if self.ocr_lines:
            ocr_desc = [str(it.get("text", ""))[:30] for it in self.ocr_lines[:max_ocr] if it.get("text")]
            if ocr_desc:
                lines.append("可见文字：" + " / ".join(ocr_desc))
        return "\n".join(lines)


class ActionPlan(BaseModel):
    plan_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    goal: str
    steps: list[GUIAction] = Field(default_factory=list)
    source: Literal["deterministic", "llm", "replan"] = "deterministic"
    browser_mode: Literal["daily", "managed"] = "daily"
    created_at: float = Field(default_factory=time.time)

    def to_json(self) -> str:
        return json.dumps(
            {
                "goal": self.goal,
                "browser_mode": self.browser_mode,
                "steps": [s.to_compact_dict() for s in self.steps],
            },
            ensure_ascii=False,
        )


class StepExecutionResult(BaseModel):
    ok: bool
    action: str
    summary: str = ""
    error: str = ""
    method_used: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    needs_confirm: bool = False
    confirm_prompt: str = ""
    confirm_options: list[str] = Field(default_factory=list)
    sensitive_blocked: bool = False
    paused: bool = False
    latency_ms: float = 0.0


class VerificationResult(BaseModel):
    passed: bool
    reason: str = ""
    should_retry: bool = False
    retry_hint: str = ""
    observed_summary: str = ""
    metrics: dict[str, Any] = Field(default_factory=dict)


class StepLogEntry(BaseModel):
    task_id: str
    step_index: int
    timestamp: float = Field(default_factory=time.time)
    action: dict[str, Any]
    result_ok: bool
    result_summary: str = ""
    verified: bool | None = None
    verify_reason: str = ""
    screenshot_path: str | None = None
    attempt: int = 1
    latency_ms: float = 0.0
    data: dict[str, Any] = Field(default_factory=dict)


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    AWAITING_CONFIRM = "awaiting_confirm"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskRecord(BaseModel):
    task_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    goal: str
    status: TaskStatus = TaskStatus.PENDING
    plan: ActionPlan | None = None
    completed_steps: int = 0
    total_steps: int = 0
    last_error: str = ""
    summary: str = ""
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
