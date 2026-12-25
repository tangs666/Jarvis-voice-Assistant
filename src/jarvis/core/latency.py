"""Thread-safe monotonic latency ledger for real measured full-duplex timestamps."""

from __future__ import annotations

import threading
import time
from typing import Any

LATENCY_FIELDS: tuple[str, ...] = (
    "speech_start",
    "first_partial",
    "speech_endpoint",
    "asr_final",
    "llm_first",
    "tts_first_audio",
    "playback_end",
)


def _diff_ms(start: float | None, end: float | None) -> float | None:
    if start is None or end is None:
        return None
    val = (end - start) * 1000.0
    if val < 0.0:
        return 0.0
    return round(val, 1)


class LatencyLedger:
    """Records strictly measured monotonic timestamps for a single voice turn.

    Field names align with Open Skydive's duplex timing metrics:
    ``speech_start``, ``first_partial``, ``speech_endpoint``, ``asr_final``,
    ``llm_first``, ``tts_first_audio``, and ``playback_end``.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turn: int = 0
        self._marks: dict[str, float] = {}

    def begin_turn(self, turn: int | None = None) -> None:
        with self._lock:
            if turn is not None:
                self._turn = int(turn)
            self._marks.clear()

    def set_turn(self, turn: int) -> None:
        with self._lock:
            self._turn = int(turn)

    def mark(self, name: str, ts: float | None = None) -> None:
        stamp = time.monotonic() if ts is None else float(ts)
        with self._lock:
            self._marks[name] = stamp

    def mark_once(self, name: str, ts: float | None = None) -> None:
        stamp = time.monotonic() if ts is None else float(ts)
        with self._lock:
            if name not in self._marks:
                self._marks[name] = stamp

    def has_marks(self) -> bool:
        with self._lock:
            return bool(self._marks)

    def reset(self) -> None:
        with self._lock:
            self._marks.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            turn = self._turn
            m = dict(self._marks)

        speech_start = m.get("speech_start")
        first_partial = m.get("first_partial")
        speech_endpoint = m.get("speech_endpoint")
        asr_final = m.get("asr_final")
        llm_first = m.get("llm_first")
        tts_first_audio = m.get("tts_first_audio")
        playback_end = m.get("playback_end")

        e2e_start = speech_endpoint if speech_endpoint is not None else speech_start
        e2e_end = (
            tts_first_audio
            if tts_first_audio is not None
            else (playback_end if playback_end is not None else (llm_first if llm_first is not None else asr_final))
        )

        return {
            "turn": turn,
            "marks": {k: m[k] for k in LATENCY_FIELDS if k in m},
            "first_partial_ms": _diff_ms(speech_start, first_partial),
            "endpoint_ms": _diff_ms(speech_start, speech_endpoint),
            "asr_ms": _diff_ms(speech_endpoint, asr_final),
            "llm_first_ms": _diff_ms(asr_final if asr_final is not None else speech_endpoint, llm_first),
            "tts_first_ms": _diff_ms(llm_first if llm_first is not None else asr_final, tts_first_audio),
            "playback_ms": _diff_ms(tts_first_audio, playback_end),
            "e2e_ms": _diff_ms(e2e_start, e2e_end),
        }

    def format_log_payload(self, turn: int | None = None) -> dict[str, Any]:
        snap = self.snapshot()
        turn_val = snap["turn"] if turn is None else int(turn)
        return {
            "kind": "latency",
            "turn": turn_val,
            "first_partial_ms": snap["first_partial_ms"],
            "endpoint_ms": snap["endpoint_ms"],
            "asr_ms": snap["asr_ms"],
            "llm_first_ms": snap["llm_first_ms"],
            "tts_first_ms": snap["tts_first_ms"],
            "e2e_ms": snap["e2e_ms"],
        }
