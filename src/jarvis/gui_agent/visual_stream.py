"""Continuous in-memory screen sampler & post-action 3-frame verification (disabled by default).

Aligned with Open Skydive's ``desktop/visual-stream.mjs`` and §Duplex controls item 6:
- Single latest frame retained in memory (never written to disk, recorded, or uploaded).
- Single capture in flight (concurrent triggers skip immediately).
- Static screen exponential backoff from 100ms up to 800ms.
- Drops stale in-flight frames on input, focus change, or interruption.
- Post-action verification probes at +0ms, +50ms, and +150ms; unchanged screen blocks completion.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from jarvis.config import GUIAgentConfig

GRID_SIZE = 16
THUMB_WIDTH = 320
FAST_ACTION_PROBES_MS: tuple[int, ...] = (0, 50, 150)
SLOW_ACTION_PROBES_MS: tuple[int, ...] = (0, 150, 400, 800, 1500)
SLOW_VISUAL_ACTIONS: frozenset[str] = frozenset(
    {"open_app", "open_url", "open_folder", "open_file", "focus_window", "window_control", "close_window"}
)


def probes_for_action(action_name: str) -> tuple[int, ...]:
    """Select post-action probe schedule based on expected rendering latency."""
    if (action_name or "").strip().lower() in SLOW_VISUAL_ACTIONS:
        return SLOW_ACTION_PROBES_MS
    return FAST_ACTION_PROBES_MS


def compute_frame_digest(img: Image.Image, *, width: int = THUMB_WIDTH, grid: int = GRID_SIZE) -> np.ndarray:
    """Downscale an image to grayscale (width=320) and return a 16x16 block-mean matrix."""
    gray = img.convert("L")
    w, h = gray.size
    if w <= 0 or h <= 0:
        return np.zeros((grid, grid), dtype=np.float32)
    target_w = max(grid, int(width))
    target_h = max(grid, int(round(h * (target_w / float(w)))))
    resized = gray.resize((target_w, target_h), Image.Resampling.BILINEAR)
    arr = np.asarray(resized, dtype=np.float32)
    ys = np.array_split(np.arange(arr.shape[0]), grid)
    xs = np.array_split(np.arange(arr.shape[1]), grid)
    out = np.zeros((grid, grid), dtype=np.float32)
    for r, row_idx in enumerate(ys):
        sub_rows = arr[row_idx, :]
        for c, col_idx in enumerate(xs):
            out[r, c] = float(np.mean(sub_rows[:, col_idx]))
    return out


def diff_block_digests(
    prev: np.ndarray | None,
    curr: np.ndarray,
    *,
    block_threshold: float = 6.0,
) -> tuple[bool, list[tuple[int, int]], float]:
    """Compare two 16x16 digests and return (changed, changed_block_coords, mean_abs_diff)."""
    if prev is None or prev.shape != curr.shape:
        return False, [], 0.0
    delta = np.abs(curr - prev)
    mean_diff = float(np.mean(delta))
    coords = np.argwhere(delta >= float(block_threshold))
    changed_blocks = [(int(r), int(c)) for r, c in coords]
    return bool(changed_blocks), changed_blocks, round(mean_diff, 3)


@dataclass(frozen=True)
class VisualFrame:
    seq: int
    captured_at: float
    digest: np.ndarray
    changed_blocks: list[tuple[int, int]]
    mean_diff: float
    focus_key: str


class VisualStreamSampler:
    """Task-scoped, single-inflight, backoff-aware screen change sampler."""

    def __init__(
        self,
        config: GUIAgentConfig,
        *,
        capture_fn: Callable[[], Image.Image | None] | None = None,
        get_focus_key_fn: Callable[[], str] | None = None,
        check_sensitive_fn: Callable[[], bool] | None = None,
        on_changed_blocks: Callable[[list[tuple[int, int]], VisualFrame], None] | None = None,
        block_threshold: float = 6.0,
    ) -> None:
        self.enabled: bool = bool(getattr(config, "continuous_screen", False))
        self.fps: int = max(1, int(getattr(config, "screen_fps", 2)))
        self.min_interval_ms: int = max(50, int(getattr(config, "screen_min_interval_ms", 100)))
        self.max_interval_ms: int = max(self.min_interval_ms, int(getattr(config, "screen_max_interval_ms", 800)))
        self.block_threshold: float = float(block_threshold)
        self._capture_fn = capture_fn
        self._get_focus_key_fn = get_focus_key_fn
        self._check_sensitive_fn = check_sensitive_fn
        self._on_changed_blocks = on_changed_blocks

        self._lock = threading.Lock()
        self._capture_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False
        self._paused = False
        self._epoch = 0
        self._seq = 0
        self._current_interval_ms = self.min_interval_ms
        self._latest_frame: VisualFrame | None = None

    def update_config(self, config: GUIAgentConfig) -> None:
        with self._lock:
            self.enabled = bool(getattr(config, "continuous_screen", False))
            self.fps = max(1, int(getattr(config, "screen_fps", 2)))
            self.min_interval_ms = max(50, int(getattr(config, "screen_min_interval_ms", 100)))
            self.max_interval_ms = max(self.min_interval_ms, int(getattr(config, "screen_max_interval_ms", 800)))
            self._current_interval_ms = min(max(self._current_interval_ms, self.min_interval_ms), self.max_interval_ms)
        if not self.enabled and self._running:
            self.stop_task()

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def pause(self, reason: str = "pause") -> None:
        """Pause background sampling (e.g. during TTS playback or speech hold) and drop stale frames."""
        with self._lock:
            self._paused = True
            self._epoch += 1

    def resume(self) -> None:
        """Resume background sampling after playback or speech hold ends."""
        with self._lock:
            self._paused = False

    @property
    def current_interval_ms(self) -> int:
        with self._lock:
            return self._current_interval_ms

    @property
    def latest_frame(self) -> VisualFrame | None:
        with self._lock:
            return self._latest_frame

    def invalidate(self, reason: str = "invalidate") -> None:
        """Invalidate in-flight captures and drop the cached frame on focus/input/interrupt."""
        with self._lock:
            self._epoch += 1
            self._latest_frame = None
            self._current_interval_ms = self.min_interval_ms

    def _is_sensitive(self) -> bool:
        if self._check_sensitive_fn is None:
            return False
        try:
            return bool(self._check_sensitive_fn())
        except Exception:
            return True

    def _focus_key(self) -> str:
        if self._get_focus_key_fn is None:
            return ""
        try:
            return str(self._get_focus_key_fn() or "")
        except Exception:
            return ""

    def start_task(self) -> bool:
        with self._lock:
            if not self.enabled:
                return False
            if self._running:
                return True
            self._running = True
            self._paused = False
            self._stop_event.clear()
            self._current_interval_ms = self.min_interval_ms
            self._thread = threading.Thread(target=self._loop, daemon=True, name="JarvisVisualStream")
            self._thread.start()
            return True

    def stop_task(self) -> None:
        with self._lock:
            self._running = False
            self._paused = False
            self._stop_event.set()
            self._epoch += 1
            self._latest_frame = None
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            base_fps_ms = max(self.min_interval_ms, int(1000.0 / max(1, self.fps)))
            wait_ms = max(self.current_interval_ms, base_fps_ms)
            if self._stop_event.wait(timeout=wait_ms / 1000.0):
                break
            if self.is_paused:
                continue
            self.sample_once()

    def sample_once(self) -> VisualFrame | None:
        """Capture one in-memory frame if no other capture is in flight."""
        if self._capture_fn is None or self._is_sensitive() or self.is_paused:
            return None
        if not self._capture_lock.acquire(blocking=False):
            return None
        try:
            with self._lock:
                epoch = self._epoch
            focus_before = self._focus_key()
            img = self._capture_fn()
            if img is None:
                return None
            focus_after = self._focus_key()
            digest = compute_frame_digest(img)

            with self._lock:
                # Drop stale frame if invalidated or window focus changed during capture.
                if epoch != self._epoch or (focus_before and focus_after and focus_before != focus_after):
                    return None
                prev_frame = self._latest_frame
                if prev_frame is None:
                    changed, blocks, mean_diff = False, [], 0.0
                    self._current_interval_ms = self.min_interval_ms
                else:
                    changed, blocks, mean_diff = diff_block_digests(
                        prev_frame.digest,
                        digest,
                        block_threshold=self.block_threshold,
                    )
                    if changed:
                        self._current_interval_ms = self.min_interval_ms
                    else:
                        self._current_interval_ms = min(self.max_interval_ms, self._current_interval_ms * 2)
                self._seq += 1
                frame = VisualFrame(
                    seq=self._seq,
                    captured_at=time.monotonic(),
                    digest=digest,
                    changed_blocks=blocks,
                    mean_diff=mean_diff,
                    focus_key=focus_after or focus_before,
                )
                self._latest_frame = frame

            if changed and blocks and self._on_changed_blocks is not None:
                try:
                    self._on_changed_blocks(blocks, frame)
                except Exception:
                    pass
            return frame
        except Exception:
            return None
        finally:
            self._capture_lock.release()

    def capture_digest_once(self) -> np.ndarray | None:
        """Capture a single in-memory 16x16 digest for before/after action verification."""
        if self._capture_fn is None or self._is_sensitive():
            return None
        try:
            img = self._capture_fn()
            if img is None:
                return None
            return compute_frame_digest(img)
        except Exception:
            return None

    async def verify_after_action(
        self,
        before_digest: np.ndarray | None,
        *,
        probes_ms: tuple[int, ...] = FAST_ACTION_PROBES_MS,
        action_done_ts: float | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Probe screen at absolute offsets from ``action_done_ts``; all-None probes skip cleanly."""
        if before_digest is None:
            return True, {"skipped": True, "reason": "no_before_digest"}
        base_ts = time.monotonic() if action_done_ts is None else float(action_done_ts)
        last_mean = 0.0
        valid_probes = 0
        for idx, offset_ms in enumerate(probes_ms):
            target_ts = base_ts + (max(0, int(offset_ms)) / 1000.0)
            rem = target_ts - time.monotonic()
            if rem > 0:
                await asyncio.sleep(rem)
            after_digest = self.capture_digest_once()
            if after_digest is None:
                continue
            valid_probes += 1
            changed, blocks, mean_diff = diff_block_digests(
                before_digest,
                after_digest,
                block_threshold=self.block_threshold,
            )
            last_mean = mean_diff
            if changed:
                return True, {
                    "probe_index": idx,
                    "probe_ms": int(offset_ms),
                    "changed_blocks": len(blocks),
                    "mean_diff": mean_diff,
                }
        if valid_probes == 0:
            return True, {
                "skipped": True,
                "reason": "unable_to_capture_after_action",
                "probes_ms": list(probes_ms),
            }
        return False, {
            "reason": "画面未变化，动作未生效",
            "probes_ms": list(probes_ms),
            "mean_diff": last_mean,
            "valid_probes": valid_probes,
        }
