"""Local-only audit logger & replay reader (NEVER uploads screenshots or logs)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from jarvis.config import PROJECT_ROOT
from jarvis.gui_agent.models import GUIAction, StepExecutionResult, StepLogEntry, VerificationResult


class StepLogger:
    """Persists per-step action records and optional screenshot paths strictly on local disk."""

    def __init__(self, log_dir: Path | None = None) -> None:
        self.log_dir = Path(log_dir) if log_dir else (PROJECT_ROOT / "data" / "gui_logs")
        self._last_task_id: str | None = None

    @property
    def last_task_id(self) -> str | None:
        return self._last_task_id

    def _task_file(self, task_id: str) -> Path:
        return self.log_dir / task_id / "steps.jsonl"

    def log_step(
        self,
        task_id: str,
        step_index: int,
        action: GUIAction,
        result: StepExecutionResult,
        *,
        verification: VerificationResult | None = None,
        screenshot_path: str | None = None,
        attempt: int = 1,
    ) -> StepLogEntry:
        self._last_task_id = task_id
        # Privacy hard-rule: never record screenshot path for sensitive-blocked steps
        safe_shot = None if result.sensitive_blocked else screenshot_path
        safe_data = dict(result.data or {})
        if result.sensitive_blocked:
            safe_data.pop("screenshot_path", None)
            safe_data.pop("crop_screenshot_path", None)
        if result.paused and not safe_data.get("paused_reason"):
            safe_data["paused_reason"] = result.error or "已暂停"
        entry = StepLogEntry(
            task_id=task_id,
            step_index=step_index,
            timestamp=time.time(),
            action=action.to_compact_dict(),
            result_ok=result.ok,
            result_summary=result.summary or result.error,
            verified=verification.passed if verification is not None else None,
            verify_reason=verification.reason if verification is not None else "",
            screenshot_path=safe_shot,
            attempt=attempt,
            latency_ms=result.latency_ms,
            data=safe_data,
        )
        p = self._task_file(task_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.model_dump(mode="json"), ensure_ascii=False) + "\n")
        return entry

    def load_task_steps(self, task_id: str) -> list[dict[str, Any]]:
        p = self._task_file(task_id)
        if not p.is_file():
            return []
        steps: list[dict[str, Any]] = []
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                steps.append(json.loads(s))
            except json.JSONDecodeError:
                continue
        return steps

    def get_latest_replay(self) -> dict[str, Any]:
        tid = self._last_task_id
        if not tid and self.log_dir.is_dir():
            dirs = [d for d in self.log_dir.iterdir() if d.is_dir() and (d / "steps.jsonl").is_file()]
            if dirs:
                dirs.sort(key=lambda d: (d / "steps.jsonl").stat().st_mtime, reverse=True)
                tid = dirs[0].name
        if not tid:
            return {"ok": False, "task_id": None, "steps": [], "summary": "暂无可回放的操作记录。"}
        steps = self.load_task_steps(tid)
        if not steps:
            return {"ok": False, "task_id": tid, "steps": [], "summary": "暂无可回放的操作记录。"}
        lines = [f"共 {len(steps)} 步："]
        for st in steps:
            act = st.get("action", {}).get("action", "?")
            flag = "✓" if st.get("result_ok") else "✗"
            lines.append(f"{st.get('step_index', 0) + 1}.{flag}{act}({st.get('result_summary', '')[:18]})")
        return {
            "ok": True,
            "task_id": tid,
            "steps": steps,
            "summary": " ".join(lines),
        }
