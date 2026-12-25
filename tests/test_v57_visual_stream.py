"""Stage 4 continuous screen sampler & post-action 3-frame verification tests (disabled by default)."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
from PIL import Image

from jarvis.config import AppConfig, GUIAgentConfig
from jarvis.core.events import EventBus
from jarvis.core.state import StateMachine
from jarvis.gui_agent.models import ActionPlan, ActionType, GUIAction, WindowMeta
from jarvis.gui_agent.task_manager import GUITaskManager
from jarvis.gui_agent.visual_stream import (
    VisualStreamSampler,
    compute_frame_digest,
    diff_block_digests,
)


def _solid_img(val: int, size: tuple[int, int] = (640, 360)) -> Image.Image:
    return Image.fromarray(np.full((size[1], size[0], 3), val, dtype=np.uint8))


def _enabled_cfg(**overrides) -> GUIAgentConfig:
    params = {
        "continuous_screen": True,
        "screen_fps": 2,
        "screen_min_interval_ms": 100,
        "screen_max_interval_ms": 800,
    }
    params.update(overrides)
    return GUIAgentConfig(**params)


def test_sampler_single_inflight() -> None:
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def _slow_capture():
        nonlocal calls
        calls += 1
        started.set()
        release.wait(2.0)
        return _solid_img(100)

    sampler = VisualStreamSampler(
        _enabled_cfg(),
        capture_fn=_slow_capture,
        get_focus_key_fn=lambda: "win:1",
    )
    t = threading.Thread(target=sampler.sample_once, daemon=True)
    t.start()
    assert started.wait(1.0)
    try:
        t0 = time.perf_counter()
        skipped = sampler.sample_once()
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert skipped is None
        assert dt_ms < 50.0
    finally:
        release.set()
        t.join(timeout=1.0)

    assert calls == 1
    assert sampler.latest_frame is not None


def test_sampler_backoff_on_static() -> None:
    img_static = _solid_img(80)
    img_changed = _solid_img(80)
    # Modify a localized patch inside the image (top-left quarter)
    arr = np.asarray(img_changed).copy()
    arr[20:100, 40:160, :] = 220
    img_changed = Image.fromarray(arr)

    frames = iter([img_static, img_static, img_static, img_static, img_static, img_changed])
    changed_events: list[list[tuple[int, int]]] = []
    sampler = VisualStreamSampler(
        _enabled_cfg(screen_min_interval_ms=100, screen_max_interval_ms=800),
        capture_fn=lambda: next(frames),
        get_focus_key_fn=lambda: "win:1",
        on_changed_blocks=lambda blocks, _frame: changed_events.append(blocks),
    )

    # First frame establishes baseline
    sampler.sample_once()
    assert sampler.current_interval_ms == 100
    assert changed_events == []

    # Static frames back off exponentially: 100 -> 200 -> 400 -> 800 -> 800 (capped)
    sampler.sample_once()
    assert sampler.current_interval_ms == 200
    sampler.sample_once()
    assert sampler.current_interval_ms == 400
    sampler.sample_once()
    assert sampler.current_interval_ms == 800
    sampler.sample_once()
    assert sampler.current_interval_ms == 800
    assert changed_events == [], "Static frames must NOT trigger OCR/LLM change callbacks"

    # Localized change resets interval back to min (100ms) and reports only changed blocks
    f_changed = sampler.sample_once()
    assert f_changed is not None
    assert sampler.current_interval_ms == 100
    assert len(changed_events) == 1
    assert 0 < len(changed_events[0]) < 256


def test_sampler_drops_stale_on_focus_change() -> None:
    started = threading.Event()
    release = threading.Event()
    focus = {"key": "win:A"}

    def _capture():
        started.set()
        release.wait(2.0)
        return _solid_img(150)

    sampler = VisualStreamSampler(
        _enabled_cfg(),
        capture_fn=_capture,
        get_focus_key_fn=lambda: focus["key"],
    )
    holder: list = []
    t = threading.Thread(target=lambda: holder.append(sampler.sample_once()), daemon=True)
    t.start()
    assert started.wait(1.0)

    # Focus changes & invalidates mid-capture
    focus["key"] = "win:B"
    sampler.invalidate("focus_change")
    release.set()
    t.join(timeout=1.0)

    assert holder == [None]
    assert sampler.latest_frame is None


async def test_after_action_unchanged_blocks_completion(tmp_path: Path) -> None:
    cfg = AppConfig()
    cfg.gui_agent.mouse_takeover_enabled = False
    cfg.gui_agent.continuous_screen = True
    cfg.gui_agent.max_retries_per_step = 2
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")

    desktop = MagicMock()
    desktop.send_hotkey.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1001, title="记事本", process="notepad.exe")
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.observe.return_value = None
    # Screen NEVER changes across all attempts and +0/+50/+150ms probes!
    sensor.capture_screen_pil.return_value = _solid_img(64)

    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=desktop,
        sensor=sensor,
        browser_cdp=MagicMock(),
    )
    plan = ActionPlan(
        goal="发送快捷键看画面变化",
        steps=[GUIAction(action=ActionType.HOTKEY, keys=["ctrl", "s"])],
        source="deterministic",
    )
    out = await tm._run_steps_plan(plan)

    assert "画面未变化" in out
    assert desktop.send_hotkey.call_count == 3  # 1 initial + 2 retries = 3 max
    assert tm._active_task is not None
    assert tm._active_task.completed_steps == 0
    assert tm.visual_stream.is_running is False

    # Now simulate a real screen change on a subsequent probe -> passes completion!
    seq_imgs = [_solid_img(10), _solid_img(10), _solid_img(220)]
    sensor.capture_screen_pil.side_effect = lambda region=None: seq_imgs.pop(0) if seq_imgs else _solid_img(220)
    desktop.send_hotkey.reset_mock()
    out_ok = await tm._run_steps_plan(plan)
    assert "画面未变化" not in out_ok
    assert tm._active_task.completed_steps == 1
    assert desktop.send_hotkey.call_count == 1
    assert tm.visual_stream.is_running is False


def test_screen_off_outside_task() -> None:
    cfg = AppConfig()
    assert cfg.gui_agent.continuous_screen is False
    calls = 0

    def _cap():
        nonlocal calls
        calls += 1
        return _solid_img(120)

    sampler_off = VisualStreamSampler(cfg.gui_agent, capture_fn=_cap)
    assert sampler_off.start_task() is False
    assert sampler_off.is_running is False
    assert calls == 0

    sampler_on = VisualStreamSampler(_enabled_cfg(), capture_fn=_cap)
    assert sampler_on.is_running is False
    assert sampler_on.start_task() is True
    assert sampler_on.is_running is True
    sampler_on.stop_task()
    assert sampler_on.is_running is False
    assert sampler_on.latest_frame is None


def test_frame_digest_320_gray_16x16_zero_disk(tmp_path: Path) -> None:
    img = _solid_img(90, size=(1280, 720))
    d1 = compute_frame_digest(img)
    assert d1.shape == (16, 16)
    changed, blocks, mean_diff = diff_block_digests(d1, d1)
    assert changed is False
    assert blocks == []
    assert mean_diff == 0.0
    assert list(tmp_path.iterdir()) == []


def test_sensitive_window_skips_capture() -> None:
    called = 0

    def _cap():
        nonlocal called
        called += 1
        return _solid_img(100)

    sampler = VisualStreamSampler(
        _enabled_cfg(),
        capture_fn=_cap,
        check_sensitive_fn=lambda: True,
    )
    assert sampler.sample_once() is None
    assert sampler.capture_digest_once() is None
    assert called == 0


async def test_verify_after_action_slow_action_uses_extended_absolute_schedule() -> None:
    from jarvis.gui_agent.visual_stream import (
        FAST_ACTION_PROBES_MS,
        SLOW_ACTION_PROBES_MS,
        probes_for_action,
    )

    assert probes_for_action("open_app") == SLOW_ACTION_PROBES_MS == (0, 150, 400, 800, 1500)
    assert probes_for_action("open_url") == SLOW_ACTION_PROBES_MS
    assert probes_for_action("open_folder") == SLOW_ACTION_PROBES_MS
    assert probes_for_action("open_file") == SLOW_ACTION_PROBES_MS
    assert probes_for_action("type") == FAST_ACTION_PROBES_MS == (0, 50, 150)
    assert probes_for_action("click") == FAST_ACTION_PROBES_MS
    assert probes_for_action("hotkey") == FAST_ACTION_PROBES_MS
    assert probes_for_action("scroll") == FAST_ACTION_PROBES_MS

    # Verify absolute offset scheduling (NOT cumulative sleep) and late change passes
    before = compute_frame_digest(_solid_img(20))
    probe_count = [0]
    probe_times_ms: list[float] = []
    t_start = time.monotonic()

    def _late_capture():
        probe_count[0] += 1
        probe_times_ms.append((time.monotonic() - t_start) * 1000.0)
        # Change arrives only at the 4th probe (800ms), after 0/150/400ms
        return _solid_img(220) if probe_count[0] >= 4 else _solid_img(20)

    sampler = VisualStreamSampler(_enabled_cfg(), capture_fn=_late_capture)
    ok, info = await sampler.verify_after_action(
        before,
        probes_ms=SLOW_ACTION_PROBES_MS,
        action_done_ts=t_start,
    )
    assert ok is True
    assert info["probe_ms"] == 800
    assert probe_count[0] == 4
    # Absolute offset around 800ms (would be 0+150+400+800 = 1350ms if cumulative!)
    assert probe_times_ms[-1] < 1150.0


async def test_verify_after_action_all_none_returns_skipped_not_failed() -> None:
    before = compute_frame_digest(_solid_img(50))
    sampler = VisualStreamSampler(_enabled_cfg(), capture_fn=lambda: None)
    ok, info = await sampler.verify_after_action(before, probes_ms=(0, 20, 40))
    assert ok is True
    assert info.get("skipped") is True
    assert info.get("reason") == "unable_to_capture_after_action"


def test_visual_stream_pauses_during_speech_and_tts_and_invalidates(tmp_path: Path) -> None:
    from jarvis.core.events import EventBus
    from jarvis.core.state import StateMachine

    cfg = AppConfig()
    cfg.gui_agent.continuous_screen = True
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    calls = 0

    def _cap():
        nonlocal calls
        calls += 1
        return _solid_img(100)

    sensor = MagicMock()
    sensor.capture_screen_pil.side_effect = lambda region=None: _cap()
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1, title="App", process="app.exe")

    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=MagicMock(),
        sensor=sensor,
        browser_cdp=MagicMock(),
        is_playing_fn=lambda: False,
    )
    tm._running_flag = True
    assert tm.visual_stream.sample_once() is not None
    assert calls == 1

    # Speech hold pauses sampler and invalidates cached frame
    tm.suspend_for_speech()
    assert tm.visual_stream.is_paused is True
    assert tm.visual_stream.latest_frame is None
    assert tm.visual_stream.sample_once() is None
    assert calls == 1

    # finish_speech resumes sampler
    tm.finish_speech()
    assert tm.visual_stream.is_paused is False
    assert tm.visual_stream.sample_once() is not None
    assert calls == 2
    tm._running_flag = False


async def test_task_manager_wires_on_changed_blocks_and_invalidates_on_events(tmp_path: Path) -> None:
    from jarvis.core.events import EventBus, EventType
    from jarvis.core.state import StateMachine

    events = EventBus()
    logs: list[str] = []
    events.subscribe(EventType.SYSTEM_LOG, lambda ev: logs.append(str(ev.payload.get("message", ""))))

    cfg = AppConfig()
    cfg.gui_agent.continuous_screen = True
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    img_a = _solid_img(30)
    img_b = _solid_img(30)
    arr = np.asarray(img_b).copy()
    arr[10:120, 10:160, :] = 220
    img_b = Image.fromarray(arr)
    seq = iter([img_a, img_b])

    sensor = MagicMock()
    sensor.capture_screen_pil.side_effect = lambda region=None: next(seq)
    sensor.check_sensitive_block.return_value = (False, "")
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=1, title="App", process="app.exe")

    tm = GUITaskManager(
        cfg,
        events=events,
        state_machine=StateMachine(),
        desktop=MagicMock(),
        sensor=sensor,
        browser_cdp=MagicMock(),
    )
    tm.visual_stream.sample_once()
    tm.visual_stream.sample_once()
    assert any("持续看屏检测到画面变化" in m for m in logs)

    # pause / emergency stop invalidates cached frame
    assert tm.visual_stream.latest_frame is not None
    tm.pause("用户暂停")
    assert tm.visual_stream.latest_frame is None
