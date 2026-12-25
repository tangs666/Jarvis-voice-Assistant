"""Thread-safe InputLedger and Skydive-aligned 3-state input verification classifier."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Literal

VerifyState = Literal["complete", "partial", "mismatch", "uncertain"]


@dataclass
class InputLedgerEntry:
    target: str
    text: str
    committed: bool = False
    updated_at: float = 0.0


class InputLedger:
    """Tracks what text the agent pasted into each target control and whether it was committed."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, InputLedgerEntry] = {}

    def record(self, target: str, text: str, committed: bool = False) -> None:
        key = (target or "default").strip() or "default"
        with self._lock:
            self._entries[key] = InputLedgerEntry(
                target=key,
                text=text,
                committed=bool(committed),
                updated_at=time.time(),
            )

    def mark_committed(self, target: str | None = None) -> None:
        with self._lock:
            if target:
                key = target.strip() or "default"
                entry = self._entries.get(key)
                if entry is not None:
                    entry.committed = True
                    entry.updated_at = time.time()
            else:
                now = time.time()
                for entry in self._entries.values():
                    entry.committed = True
                    entry.updated_at = now

    def get(self, target: str) -> InputLedgerEntry | None:
        key = (target or "default").strip() or "default"
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            return InputLedgerEntry(
                target=entry.target,
                text=entry.text,
                committed=entry.committed,
                updated_at=entry.updated_at,
            )

    def expect(self, target: str) -> str | None:
        entry = self.get(target)
        return entry.text if entry is not None else None

    def clear(self, target: str | None = None) -> None:
        with self._lock:
            if target is None:
                self._entries.clear()
            else:
                key = (target or "default").strip() or "default"
                self._entries.pop(key, None)


def _norm_ws(text: str) -> str:
    return "".join((text or "").split())


def classify_input_verification(
    expected: str,
    observed: str | None,
    *,
    method: str = "uia",
) -> VerifyState:
    """Classify post-paste input verification into complete / partial / mismatch / uncertain."""
    if observed is None:
        return "uncertain"

    exp = (expected or "").strip()
    obs = (observed or "").strip()

    if method == "ocr":
        exp_n = _norm_ws(exp)[:20]
        obs_n = _norm_ws(obs)[:20]
        if not exp_n:
            return "complete" if not obs_n else "mismatch"
        if not obs_n:
            return "mismatch"
        if exp_n in obs_n or obs_n == exp_n:
            return "complete"
        if exp_n.startswith(obs_n) and len(obs_n) >= 2:
            return "partial"
        return "mismatch"

    if obs == exp:
        return "complete"
    if obs and exp.startswith(obs) and len(obs) < len(exp):
        return "partial"
    return "mismatch"
