"""Stage 3 restricted speculative execution tests (disabled by default)."""

from __future__ import annotations

import threading
import time

from jarvis.config import AppConfig, GUIAgentConfig
from jarvis.gui_agent.speculative import (
    ALLOWED_SPECULATIVE_ACTIONS,
    SpeculativeAction,
    SpeculativeExecutor,
    match_safe_speculative_action,
)


def _enabled_cfg(**overrides) -> GUIAgentConfig:
    params = {
        "speculative_enabled": True,
        "speculative_min_chars": 6,
        "speculative_max_per_utterance": 3,
        "speculative_growth_chars": 4,
    }
    params.update(overrides)
    return GUIAgentConfig(**params)


def test_speculative_off_by_default() -> None:
    cfg = AppConfig()
    assert cfg.gui_agent.speculative_enabled is False
    called: list[SpeculativeAction] = []
    ex = SpeculativeExecutor(
        cfg.gui_agent,
        execute_fn=lambda act: (called.append(act), None)[1],
    )
    out = ex.on_partial("帮我打开浏览器吧", stable=True)
    assert out.triggered is False
    assert out.reason == "disabled"
    assert called == []


def test_speculative_blocked_for_send() -> None:
    called: list[SpeculativeAction] = []
    ex = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=lambda act: (called.append(act), None)[1],
    )
    dangerous_phrases = [
        "打开微信发送晚上吃饭",
        "把这条消息发出去",
        "帮我按一下回车确认",
        "打开支付宝支付100元",
        "打开文件夹删除资料",
        "把当前窗口关闭掉",
        "用管理员身份提权运行",
        "帮我输入密码和验证码",
    ]
    for phrase in dangerous_phrases:
        ex.reset_utterance()
        assert match_safe_speculative_action(phrase) is None, f"Should block: {phrase}"
        ex.on_partial(phrase, stable=True)
        out = ex.on_partial(phrase, stable=True)
        assert out.triggered is False, f"Triggered on dangerous phrase: {phrase}"
    assert called == []


def test_speculative_requires_stable_prefix() -> None:
    called: list[SpeculativeAction] = []
    ex = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=lambda act: (called.append(act), None)[1],
    )

    # 1. Incomplete prefix words blocked even if stable=True
    for prefix in ("你好", "帮我", "请帮我", "我想", "那个", "就是", "然后"):
        ex.reset_utterance()
        ex.on_partial(prefix, stable=True)
        out = ex.on_partial(prefix, stable=True)
        assert out.triggered is False
    assert called == []

    # 2. Shorter than min_chars (6) blocked
    ex.reset_utterance()
    ex.on_partial("打开微信", stable=True)
    out_short = ex.on_partial("打开微信", stable=True)
    assert out_short.triggered is False
    assert out_short.reason == "too_short"

    # 3. Unstable partial blocked
    ex.reset_utterance()
    out_u1 = ex.on_partial("打开哔哩哔哩网站", stable=False)
    assert out_u1.triggered is False
    assert out_u1.reason == "unstable"

    # 4. Disjoint prefixes (not consistent) do NOT trigger on first mismatch
    ex.reset_utterance()
    ex.on_partial("打开哔哩哔哩", stable=True)
    out_mismatch = ex.on_partial("搜索今天天气预报", stable=True)
    assert out_mismatch.triggered is False
    assert out_mismatch.reason == "prefix_changed"

    # 5. Consistent stable prefix >= 6 chars with allowed action triggers!
    ex.reset_utterance()
    first = ex.on_partial("打开哔哩哔哩网页", stable=True)
    assert first.triggered is False
    second = ex.on_partial("打开哔哩哔哩网页版", stable=True)
    assert second.triggered is True
    assert second.action is not None
    assert second.action.kind == "open_url"
    assert len(called) == 1


def test_speculative_respects_budget() -> None:
    called: list[SpeculativeAction] = []
    ex = SpeculativeExecutor(
        _enabled_cfg(speculative_max_per_utterance=3, speculative_growth_chars=4),
        execute_fn=lambda act: (called.append(act), None)[1],
    )
    # 1st trigger: 8 chars ("打开哔哩哔哩网页") -> confirm with strictly longer prefix (+4 chars: 8 -> 12)
    ex.on_partial("打开哔哩哔哩网页", stable=True)
    r1 = ex.on_partial("打开哔哩哔哩网页版搜首页", stable=True)
    assert r1.triggered is True
    assert ex.wait_inflight(timeout=1.0)

    # Growth < 4 chars -> rejected
    r_small = ex.on_partial("打开哔哩哔哩网页版搜首页内", stable=True)
    assert r_small.triggered is False
    assert r_small.reason == "insufficient_growth"

    # 2nd trigger: +4 chars from first trigger (12 -> 16)
    r2 = ex.on_partial("打开哔哩哔哩网页版搜首页内容测试", stable=True)
    assert r2.triggered is True
    assert ex.wait_inflight(timeout=1.0)

    # 3rd trigger: +4 chars (16 -> 20)
    r3 = ex.on_partial("打开哔哩哔哩网页版搜首页内容测试继续加长", stable=True)
    assert r3.triggered is True
    assert ex.wait_inflight(timeout=1.0)

    # 4th attempt exceeds max_per_utterance=3
    r4 = ex.on_partial("打开哔哩哔哩网页版搜首页内容测试继续加长再多一点", stable=True)
    assert r4.triggered is False
    assert r4.reason == "budget_exceeded"
    assert len(called) == 3


def test_speculative_undo_on_correction() -> None:
    logs: list[tuple[str, str]] = []
    undone: list[str] = []

    def _exec_ok(act: SpeculativeAction):
        return lambda: (undone.append(act.target), True)[1]

    ex = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=_exec_ok,
        on_log=lambda msg, lvl: logs.append((lvl, msg)),
    )
    ex.on_partial("打开记事本应用", stable=True)
    out = ex.on_partial("打开记事本应用程序", stable=True)
    assert out.triggered is True
    assert ex.wait_inflight(timeout=1.0)

    # Within 1.5s -> undo executes cleanly
    ok, errs = ex.undo_recent(reason="不对，改成计算器", now=time.monotonic() + 0.5)
    assert ok is True
    assert errs == []
    assert undone == ["记事本"]

    # Outside 1.5s window -> old record is NOT auto-undone
    ex.reset_utterance()
    undone.clear()
    ex.on_partial("打开记事本应用", stable=True)
    out2 = ex.on_partial("打开记事本应用程序", stable=True)
    assert out2.triggered is True
    assert ex.wait_inflight(timeout=1.0)
    ok_late, errs_late = ex.undo_recent(reason="改口", now=time.monotonic() + 2.0)
    assert ok_late is True
    assert errs_late == []
    assert undone == []

    # Failing undo MUST report error and log ERROR (never silent!)
    def _exec_bad_undo(act: SpeculativeAction):
        def _boom():
            raise RuntimeError("关闭预开窗口失败")
        return _boom

    ex_fail = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=_exec_bad_undo,
        on_log=lambda msg, lvl: logs.append((lvl, msg)),
    )
    ex_fail.on_partial("打开记事本应用", stable=True)
    assert ex_fail.on_partial("打开记事本应用程序", stable=True).triggered is True
    assert ex_fail.wait_inflight(timeout=1.0)
    ok_fail, errs_fail = ex_fail.undo_recent(reason="停一下")
    assert ok_fail is False
    assert any("关闭预开窗口失败" in e for e in errs_fail)
    assert any(lvl == "ERROR" for lvl, _ in logs)


def test_speculative_single_inflight_skips_concurrent() -> None:
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def _slow_exec(_act: SpeculativeAction):
        nonlocal calls
        calls += 1
        started.set()
        release.wait(2.0)
        return None

    ex = SpeculativeExecutor(_enabled_cfg(), execute_fn=_slow_exec)
    ex.on_partial("打开记事本应用", stable=True)
    first = ex.on_partial("打开记事本应用程序", stable=True)
    assert first.triggered is True
    assert started.wait(1.0)
    try:
        # While first speculative action is in flight, concurrent partial MUST skip immediately
        t0 = time.perf_counter()
        busy = ex.on_partial("打开记事本应用程序并继续加长", stable=True)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert busy.triggered is False
        assert busy.reason == "inflight_busy"
        assert dt_ms < 50.0
    finally:
        release.set()
        assert ex.wait_inflight(timeout=1.0)

    assert calls == 1


def test_speculative_auto_disables_on_cpu_contention() -> None:
    logs: list[tuple[str, str]] = []
    ex = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=lambda _act: None,
        on_log=lambda msg, lvl: logs.append((lvl, msg)),
    )
    # Normal partial interval is 300ms; 520ms > 1.5x (450ms) -> auto-disable
    out = ex.on_partial("打开哔哩哔哩网页版", stable=True, partial_interval_ms=520.0)
    assert out.triggered is False
    assert out.reason == "cpu_contention_disabled"
    assert ex.enabled is False
    assert any(lvl == "WARN" for lvl, _ in logs)

    # Subsequent partials stay disabled
    ex.on_partial("打开哔哩哔哩网页版", stable=True)
    out2 = ex.on_partial("打开哔哩哔哩网页版", stable=True)
    assert out2.triggered is False
    assert out2.reason == "disabled"


def test_speculative_whitelist_only_allows_safe_prep() -> None:
    assert ALLOWED_SPECULATIVE_ACTIONS == frozenset({"open_app", "open_url", "focus_search", "locate_file"})
    a_app = match_safe_speculative_action("打开记事本应用程序")
    assert a_app is not None and a_app.kind == "open_app"
    a_url = match_safe_speculative_action("打开哔哩哔哩网页版")
    assert a_url is not None and a_url.kind == "open_url"
    a_search = match_safe_speculative_action("聚焦搜索框准备查询")
    assert a_search is not None and a_search.kind == "focus_search"
    a_file = match_safe_speculative_action("打开D盘的资料文件夹")
    assert a_file is not None and a_file.kind == "locate_file"

    # Non-whitelisted casual chat / arbitrary typing must be rejected
    assert match_safe_speculative_action("今天天气真不错啊") is None
    assert match_safe_speculative_action("在记事本里输入一段长文字") is None


def test_speculative_on_partial_returns_fast_when_exec_slow() -> None:
    started = threading.Event()
    finished = threading.Event()

    def _slow(_act: SpeculativeAction):
        started.set()
        time.sleep(0.30)
        finished.set()
        return None

    ex = SpeculativeExecutor(_enabled_cfg(), execute_fn=_slow)
    ex.on_partial("打开记事本应用", stable=True)
    t0 = time.perf_counter()
    out = ex.on_partial("打开记事本应用程序", stable=True)
    dt_ms = (time.perf_counter() - t0) * 1000.0

    assert out.triggered is True
    assert dt_ms < 50.0
    assert started.wait(0.2)
    assert not finished.is_set()
    assert ex.wait_inflight(timeout=1.0)
    assert finished.is_set()


def test_speculative_internal_clock_auto_disables_on_slow_interval() -> None:
    now = {"t": 10.0}
    logs: list[tuple[str, str]] = []
    ex = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=lambda _act: None,
        on_log=lambda msg, lvl: logs.append((lvl, msg)),
        clock=lambda: now["t"],
    )
    ex.on_partial("打开记事本应用", stable=True)
    # 500ms elapsed (> 450ms threshold) without passing partial_interval_ms explicitly
    now["t"] += 0.50
    out = ex.on_partial("打开记事本应用程序", stable=True)
    assert out.triggered is False
    assert out.reason == "cpu_contention_disabled"
    assert ex.enabled is False
    assert any(lvl == "WARN" for lvl, _ in logs)


def test_speculative_idle_final_mismatch_triggers_undo(tmp_path) -> None:
    from unittest.mock import MagicMock

    from jarvis.config import AppConfig
    from jarvis.core.events import EventBus
    from jarvis.core.state import StateMachine
    from jarvis.gui_agent.models import WindowMeta
    from jarvis.gui_agent.task_manager import GUITaskManager

    cfg = AppConfig()
    cfg.gui_agent.speculative_enabled = True
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    spoken: list[str] = []
    desktop = MagicMock()
    desktop.window_action.return_value = (True, "已关闭")
    desktop.focus_window.return_value = (True, "ok")
    launcher = MagicMock()
    launcher.launch.return_value = (True, "已启动")
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=101, title="原窗口", process="code.exe")

    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=desktop,
        launcher=launcher,
        sensor=sensor,
        browser_cdp=MagicMock(),
        speak_fn=spoken.append,
    )
    assert tm.is_running is False
    tm.on_partial_speech("打开记事本应用", stable=True)
    out = tm.on_partial_speech("打开记事本应用程序", stable=True)
    assert out.triggered is True
    assert tm.speculative.wait_inflight(timeout=1.0)
    launcher.launch.assert_called_once_with("记事本")

    # Final transcript diverges while idle -> MUST undo the speculative open_app!
    ok, errs = tm.reconcile_speculative_final("今天天气怎么样")
    assert ok is True
    assert errs == []
    desktop.window_action.assert_called_once_with("close", target="记事本")
    desktop.focus_window.assert_called_once_with("原窗口")


def test_speculative_open_app_undo_closes_window_and_reports_failure(tmp_path) -> None:
    from unittest.mock import MagicMock

    from jarvis.config import AppConfig
    from jarvis.core.events import EventBus
    from jarvis.core.state import StateMachine
    from jarvis.gui_agent.models import WindowMeta
    from jarvis.gui_agent.task_manager import GUITaskManager

    cfg = AppConfig()
    cfg.gui_agent.speculative_enabled = True
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    spoken: list[str] = []
    desktop = MagicMock()
    desktop.window_action.return_value = (False, "关闭失败")
    desktop.focus_window.return_value = (True, "ok")
    launcher = MagicMock()
    launcher.launch.return_value = (True, "已启动")
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=202, title="原窗口", process="code.exe")

    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=desktop,
        launcher=launcher,
        sensor=sensor,
        browser_cdp=MagicMock(),
        speak_fn=spoken.append,
    )
    tm.on_partial_speech("打开记事本应用", stable=True)
    assert tm.on_partial_speech("打开记事本应用程序", stable=True).triggered is True
    assert tm.speculative.wait_inflight(timeout=1.0)

    ok, errs = tm.reconcile_speculative_final("算了不开了")
    assert ok is False
    assert errs
    desktop.window_action.assert_called_once_with("close", target="记事本")
    desktop.focus_window.assert_not_called()
    assert any("撤销预执行失败" in s for s in spoken)


def test_speculative_shrinking_prefix_and_small_growth_blocked() -> None:
    called: list[SpeculativeAction] = []
    ex = SpeculativeExecutor(
        _enabled_cfg(speculative_growth_chars=4),
        execute_fn=lambda act: (called.append(act), None)[1],
    )
    ex.on_partial("打开记事本应用程序", stable=True)
    # Shrinking prefix MUST NOT trigger
    shrunk = ex.on_partial("打开记事本应用", stable=True)
    assert shrunk.triggered is False
    assert shrunk.reason in ("prefix_changed", "prefix_not_growing")

    # Identical prefix MUST NOT trigger
    same = ex.on_partial("打开记事本应用", stable=True)
    assert same.triggered is False
    assert same.reason == "prefix_not_growing"

    # Growing prefix triggers 1st time (7 -> 9)
    first = ex.on_partial("打开记事本应用程序", stable=True)
    assert first.triggered is True
    assert ex.wait_inflight(timeout=1.0)

    # Growing by < 4 chars (9 -> 11) MUST NOT trigger again
    small = ex.on_partial("打开记事本应用程序打开", stable=True)
    assert small.triggered is False
    assert small.reason == "insufficient_growth"
    assert len(called) == 1


def test_speculative_open_url_and_locate_file_real_prep_and_undo(tmp_path) -> None:
    from pathlib import Path
    from unittest.mock import MagicMock, patch

    from jarvis.config import AppConfig
    from jarvis.core.events import EventBus
    from jarvis.core.state import StateMachine
    from jarvis.gui_agent.models import WindowMeta
    from jarvis.gui_agent.task_manager import GUITaskManager

    cfg = AppConfig()
    cfg.gui_agent.speculative_enabled = True
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    desktop = MagicMock()
    desktop.send_hotkey.return_value = (True, "ok")
    desktop.open_folder.return_value = (True, "已打开")
    desktop.window_action.return_value = (True, "已关闭")
    desktop.focus_window.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=303, title="工作窗口", process="code.exe")

    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=desktop,
        sensor=sensor,
        browser_cdp=MagicMock(),
    )

    # 1. open_url genuinely spawns browser executable with fixed URL and undoes with ctrl+w
    sensor.get_active_window_meta.side_effect = [
        WindowMeta(hwnd=303, title="工作窗口", process="code.exe"),
        WindowMeta(hwnd=404, title="哔哩哔哩 - Microsoft Edge", process="msedge.exe"),
    ]
    with (
        patch("jarvis.gui_agent.task_manager.resolve_app_executable", return_value=Path(r"C:\Edge\msedge.exe")),
        patch("jarvis.gui_agent.task_manager.subprocess.Popen") as mock_popen,
    ):
        undo_url = tm._execute_speculative_prep(
            SpeculativeAction(kind="open_url", target="https://www.bilibili.com", raw_text="打开哔哩哔哩网页")
        )
        assert undo_url is not None
        mock_popen.assert_called_once_with([r"C:\Edge\msedge.exe", "https://www.bilibili.com"])
        assert undo_url() is True
        desktop.send_hotkey.assert_called_once_with("ctrl+w")

    # 2. locate_file genuinely opens real folder via explorer and undoes by closing that folder window
    sensor.get_active_window_meta.side_effect = None
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=303, title="工作窗口", process="code.exe")
    target_dir = tmp_path / "测试资料"
    target_dir.mkdir()
    undo_file = tm._execute_speculative_prep(
        SpeculativeAction(kind="locate_file", target=f"打开{target_dir}文件夹", raw_text=f"打开{target_dir}文件夹")
    )
    assert undo_file is not None
    desktop.open_folder.assert_called_once_with(str(target_dir))
    assert undo_file() is True
    desktop.window_action.assert_called_once_with("close", target=target_dir.name)


def test_speculative_open_app_undo_preserves_preexisting_window(tmp_path) -> None:
    from unittest.mock import MagicMock

    from jarvis.config import AppConfig
    from jarvis.core.events import EventBus
    from jarvis.core.state import StateMachine
    from jarvis.gui_agent.models import WindowMeta
    from jarvis.gui_agent.task_manager import GUITaskManager
    from jarvis.os_control.desktop import WindowInfo

    cfg = AppConfig()
    cfg.gui_agent.speculative_enabled = True
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    desktop = MagicMock()
    desktop.focus_window.return_value = (True, "ok")
    desktop.window_action.return_value = (True, "ok")
    launcher = MagicMock()
    launcher.launch.return_value = (True, "ok")
    sensor = MagicMock()
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=10, title="原工作窗口", process="code.exe")

    old_win = WindowInfo(hwnd=500, title="用户原有记事本", process="notepad.exe", pid=111)
    new_win = WindowInfo(hwnd=600, title="无标题 - 记事本", process="notepad.exe", pid=222)
    # Case A: No new window appeared -> MUST NOT close user's existing window
    desktop.find_windows.side_effect = [[old_win], [old_win]]
    tm = GUITaskManager(
        cfg,
        events=EventBus(),
        state_machine=StateMachine(),
        desktop=desktop,
        launcher=launcher,
        sensor=sensor,
        browser_cdp=MagicMock(),
    )
    undo_a = tm._execute_speculative_prep(
        SpeculativeAction(kind="open_app", target="记事本", raw_text="打开记事本应用程序")
    )
    assert undo_a is not None
    assert undo_a() is True
    desktop.window_action.assert_not_called()
    desktop.focus_window.assert_called_with("原工作窗口")

    # Case B: A new window spawned -> closes ONLY the new window, never the old one
    desktop.find_windows.side_effect = [[old_win], [old_win, new_win]]
    undo_b = tm._execute_speculative_prep(
        SpeculativeAction(kind="open_app", target="记事本", raw_text="打开记事本应用程序")
    )
    assert undo_b is not None
    assert undo_b() is True
    desktop.window_action.assert_called_once_with("close", target="无标题 - 记事本")


def test_speculative_open_url_undo_refuses_blind_ctrl_w_when_foreground_not_browser(tmp_path) -> None:
    from pathlib import Path
    from unittest.mock import MagicMock, patch

    from jarvis.config import AppConfig
    from jarvis.core.events import EventBus, EventType
    from jarvis.core.state import StateMachine
    from jarvis.gui_agent.models import WindowMeta
    from jarvis.gui_agent.task_manager import GUITaskManager

    cfg = AppConfig()
    cfg.gui_agent.speculative_enabled = True
    cfg.gui_agent.log_dir = str(tmp_path / "logs")
    cfg.gui_agent.screenshot_dir = str(tmp_path / "shots")
    events = EventBus()
    logs: list[tuple[str, str]] = []
    events.subscribe(EventType.SYSTEM_LOG, lambda ev: logs.append((str(ev.payload.get("level")), str(ev.payload.get("message")))))
    desktop = MagicMock()
    desktop.focus_window.return_value = (True, "ok")
    sensor = MagicMock()
    # Both before launch AND during undo, foreground is NOT the browser (user stayed in VS Code)
    sensor.get_active_window_meta.return_value = WindowMeta(hwnd=303, title="工作窗口", process="code.exe")

    tm = GUITaskManager(
        cfg,
        events=events,
        state_machine=StateMachine(),
        desktop=desktop,
        sensor=sensor,
        browser_cdp=MagicMock(),
    )
    with (
        patch("jarvis.gui_agent.task_manager.resolve_app_executable", return_value=Path(r"C:\Edge\msedge.exe")),
        patch("jarvis.gui_agent.task_manager.subprocess.Popen"),
    ):
        undo_url = tm._execute_speculative_prep(
            SpeculativeAction(kind="open_url", target="https://www.bilibili.com", raw_text="打开哔哩哔哩网页")
        )
        assert undo_url is not None
        assert undo_url() is True

    desktop.send_hotkey.assert_not_called()
    desktop.focus_window.assert_called_once_with("工作窗口")
    assert any(lvl == "WARN" and "Ctrl+W" in msg for lvl, msg in logs)


def test_speculative_cpu_contention_uses_decode_ms_and_three_streak_guard() -> None:
    # 1. With decode_ms_fn reporting fast decoding, long natural pauses (>450ms) do NOT auto-disable
    now = {"t": 10.0}
    decode = {"ms": 110.0}
    logs: list[tuple[str, str]] = []
    ex_decode = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=lambda _act: None,
        on_log=lambda msg, lvl: logs.append((lvl, msg)),
        clock=lambda: now["t"],
        decode_ms_fn=lambda: decode["ms"],
    )
    ex_decode.on_partial("打开记事本应用", stable=True)
    now["t"] += 1.2
    ex_decode.on_partial("打开记事本应用程序", stable=True)
    assert ex_decode.enabled is True

    # Real slow decode (>300ms) DOES auto-disable
    decode["ms"] = 360.0
    out_slow = ex_decode.on_partial("打开记事本应用程序继续加长", stable=True)
    assert out_slow.triggered is False
    assert out_slow.reason == "cpu_contention_disabled"
    assert ex_decode.enabled is False
    assert any(lvl == "WARN" for lvl, _ in logs)

    # 2. Without decode_ms_fn, 3-streak limit avoids false disable on 1 or 2 long pauses
    now2 = {"t": 20.0}
    ex_streak = SpeculativeExecutor(
        _enabled_cfg(),
        execute_fn=lambda _act: None,
        clock=lambda: now2["t"],
        slow_streak_limit=3,
    )
    ex_streak.on_partial("打开记事本", stable=True)
    now2["t"] += 0.60
    ex_streak.on_partial("打开记事本应", stable=True)
    assert ex_streak.enabled is True
    now2["t"] += 0.60
    ex_streak.on_partial("打开记事本应用", stable=True)
    assert ex_streak.enabled is True
    now2["t"] += 0.60
    out3 = ex_streak.on_partial("打开记事本应用程", stable=True)
    assert out3.reason == "cpu_contention_disabled"
    assert ex_streak.enabled is False
