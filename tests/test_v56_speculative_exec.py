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
    # 1st trigger: 8 chars ("打开哔哩哔哩网页")
    ex.on_partial("打开哔哩哔哩网页", stable=True)
    r1 = ex.on_partial("打开哔哩哔哩网页", stable=True)
    assert r1.triggered is True

    # Growth < 4 chars -> rejected
    r_small = ex.on_partial("打开哔哩哔哩网页版", stable=True)
    assert r_small.triggered is False
    assert r_small.reason == "insufficient_growth"

    # 2nd trigger: +4 chars from first trigger (8 -> 12)
    r2 = ex.on_partial("打开哔哩哔哩网页版搜首页", stable=True)
    assert r2.triggered is True

    # 3rd trigger: +4 chars (12 -> 16)
    r3 = ex.on_partial("打开哔哩哔哩网页版搜首页内容测试", stable=True)
    assert r3.triggered is True

    # 4th attempt exceeds max_per_utterance=3
    r4 = ex.on_partial("打开哔哩哔哩网页版搜首页内容测试继续加长", stable=True)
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
    ex.on_partial("打开记事本应用程序", stable=True)
    out = ex.on_partial("打开记事本应用程序", stable=True)
    assert out.triggered is True

    # Within 1.5s -> undo executes cleanly
    ok, errs = ex.undo_recent(reason="不对，改成计算器", now=time.monotonic() + 0.5)
    assert ok is True
    assert errs == []
    assert undone == ["记事本"]

    # Outside 1.5s window -> old record is NOT auto-undone
    ex.reset_utterance()
    undone.clear()
    ex.on_partial("打开记事本应用程序", stable=True)
    out2 = ex.on_partial("打开记事本应用程序", stable=True)
    assert out2.triggered is True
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
    ex_fail.on_partial("打开记事本应用程序", stable=True)
    assert ex_fail.on_partial("打开记事本应用程序", stable=True).triggered is True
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
    ex.on_partial("打开记事本应用程序", stable=True)

    worker = threading.Thread(
        target=lambda: ex.on_partial("打开记事本应用程序", stable=True),
        daemon=True,
    )
    worker.start()
    assert started.wait(1.0)
    try:
        # While first speculative action is in flight, concurrent partial MUST skip immediately
        t0 = time.perf_counter()
        busy = ex.on_partial("打开记事本应用程序并继续", stable=True)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert busy.triggered is False
        assert busy.reason == "inflight_busy"
        assert dt_ms < 50.0
    finally:
        release.set()
        worker.join(timeout=1.0)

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
