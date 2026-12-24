"""Cancellable sleep, mandatory-timeout condition polling, and timeout screenshot capture."""

from __future__ import annotations

import asyncio
import datetime
import inspect
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from jarvis.core.cancellation import CancellationToken

DEFAULT_WAIT_TIMEOUT_S = 15.0


def capture_timeout_screenshot(sensor: Any, label: str = "wait_timeout") -> str | None:
    """Save a diagnostic screenshot on wait timeout (strictly respecting sensitive-window block)."""
    if sensor is None:
        return None
    try:
        blocked, _ = sensor.check_sensitive_block()
        if blocked:
            return None
    except Exception:
        pass
    try:
        img = sensor.capture_screen_pil(region=None)
        if img is None:
            return None
        shot_dir = Path(getattr(sensor, "screenshot_dir", None) or (Path.cwd() / "data" / "gui_screenshots"))
        shot_dir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^a-zA-Z0-9_\-]+", "_", (label or "wait_timeout").strip())[:32] or "wait_timeout"
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
        dest = shot_dir / f"timeout_{safe}_{ts}.png"
        img.save(dest, format="PNG")
        return str(dest)
    except Exception:
        return None


async def cancellable_sleep(
    seconds: float,
    *,
    token: CancellationToken | None = None,
    step_s: float = 0.05,
) -> bool:
    """Sleep in small slices, returning False immediately if cancelled."""
    remaining = max(0.0, float(seconds))
    slice_s = max(0.01, float(step_s))
    while remaining > 0.0:
        if token is not None and token.is_cancelled:
            return False
        nap = min(remaining, slice_s)
        await asyncio.sleep(nap)
        remaining -= nap
    return not (token is not None and token.is_cancelled)


async def wait_for_condition(
    predicate: Callable[[], bool | Awaitable[bool]],
    *,
    timeout_s: float = DEFAULT_WAIT_TIMEOUT_S,
    interval_s: float = 0.2,
    token: CancellationToken | None = None,
) -> bool:
    """Poll predicate until truthy, cancelled, or timed out (mandatory positive timeout, default 15s)."""
    if timeout_s is None or float(timeout_s) <= 0.0:
        raise ValueError("wait_for_condition requires positive timeout_s")
    clamped = min(float(timeout_s), 120.0)
    deadline = time.monotonic() + max(0.05, clamped)
    while True:
        if token is not None and token.is_cancelled:
            return False
        try:
            res = predicate()
            if inspect.isawaitable(res):
                res = await res
            if bool(res):
                return True
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return False
        if not await cancellable_sleep(interval_s, token=token):
            return False
