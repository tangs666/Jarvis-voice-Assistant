"""Tests for Module 4 (v7.0): ActionPlanner, ActionVerifier, and local-only StepLogger."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from jarvis.gui_agent.audit import StepLogger
from jarvis.gui_agent.models import ActionType, GUIAction, ScreenObservation, StepExecutionResult, WindowMeta
from jarvis.gui_agent.planner import ActionPlanner, is_gui_agent_intent
from jarvis.gui_agent.verifier import ActionVerifier
from jarvis.llm.base import LLMProvider, StreamChunk


class _JsonLLM(LLMProvider):
    def __init__(self, outputs: list[str]) -> None:
        self._outputs = list(outputs)
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return "mock-json"

    async def stream_chat(self, *args: Any, **kwargs: Any) -> AsyncIterator[StreamChunk]:
        out = self._outputs[min(self.calls, len(self._outputs) - 1)]
        self.calls += 1
        yield StreamChunk(delta_text=out, done=True)

    async def list_models(self) -> list[str]:
        return []

    async def health_check(self) -> dict[str, Any]:
        return {"online": True}


def test_fast_planner_all_domains_and_draft_only() -> None:
    p = ActionPlanner()

    assert is_gui_agent_intent("打开浏览器，哔哩哔哩搜索vivo手机") is True
    plan1 = p.parse_fast_plan("打开浏览器，哔哩哔哩搜索vivo手机")
    assert plan1 is not None and len(plan1.steps) == 2
    assert plan1.steps[0].action == ActionType.OPEN_URL
    assert plan1.steps[0].target == "哔哩哔哩"
    assert plan1.steps[0].text == "vivo手机"
    assert plan1.steps[1].action == ActionType.BROWSER_READ_TOP

    # All 5 chat apps MUST emit CHAT_DRAFT (never CHAT_SEND!)
    for app in ("微信", "QQ", "钉钉", "飞书", "企业微信"):
        cp = p.parse_fast_plan(f"打开{app}，选中张三，输入晚上一起吃饭")
        assert cp is not None and cp.steps[0].action == ActionType.CHAT_DRAFT
        assert cp.steps[0].contact == "张三"
        assert cp.steps[0].text == "晚上一起吃饭"

    # Draft follow-ups
    assert p.parse_fast_plan("发送", has_active_draft=True).steps[0].action == ActionType.CHAT_SEND  # type: ignore[union-attr]
    assert p.parse_fast_plan("清空", has_active_draft=True).steps[0].action == ActionType.CHAT_CLEAR  # type: ignore[union-attr]
    assert p.parse_fast_plan("先念一遍", has_active_draft=True).steps[0].action == ActionType.CHAT_READ_DRAFT  # type: ignore[union-attr]
    rt = p.parse_fast_plan("改了，重新输入明天见", has_active_draft=True)
    assert rt is not None and rt.steps[0].action == ActionType.CHAT_CLEAR and rt.steps[0].text == "明天见"

    # Short video & swipe
    vp = p.parse_fast_plan("打开抖音，搜索vivo手机")
    assert vp is not None and vp.steps[0].target == "抖音" and vp.steps[0].text == "vivo手机"
    sw = p.parse_fast_plan("下滑两个视频")
    assert sw is not None and sw.steps[0].action == ActionType.VIDEO_SWIPE and sw.steps[0].amount == 2

    # Folder & screenshot & managed browser switch
    fp = p.parse_fast_plan("打开D盘的资料文件夹")
    assert fp is not None and fp.steps[0].action == ActionType.OPEN_FOLDER
    mp = p.parse_fast_plan("用托管浏览器打开B站搜vivo")
    assert mp is not None and mp.browser_mode == "managed"


async def test_llm_planner_strict_json_and_replan() -> None:
    llm = _JsonLLM(
        [
            "好的，我给你规划如下：{\"steps\": []}",  # mixed prose -> rejected on attempt 1!
            '{"steps":[{"action":"open_app","target":"记事本"},{"action":"chat_send","app":"微信","contact":"张三","text":"hi"}]}',
        ]
    )
    p = ActionPlanner(llm=llm)
    obs = ScreenObservation(active_window=WindowMeta(title="桌面", process="explorer.exe"))
    plan = await p.plan("随便做个复杂任务", obs)
    assert llm.calls == 2
    assert plan.steps[0].action == ActionType.OPEN_APP
    # Safety check: LLM-emitted chat_send MUST be downgraded to ask_user!
    assert plan.steps[1].action == ActionType.ASK_USER

    # Mid-task redirect replan: 张三 -> 王五
    rem = [GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="张三", text="晚上一起吃饭")]
    replanned = await p.replan_remaining("发给张三", rem, "等一下，改成发给王五", obs)
    assert replanned.source == "replan"
    assert replanned.steps[0].contact == "王五"
    assert replanned.steps[0].text == "晚上一起吃饭"


def test_verifier_retry_cap_and_video_stuck() -> None:
    v = ActionVerifier(max_retries=2)
    act = GUIAction(action=ActionType.OPEN_URL, target="B站", text="vivo")
    fail_res = StepExecutionResult(ok=False, action="open_url", error="超时")

    v1 = v.verify(act, fail_res, attempt=1)
    assert v1.passed is False and v1.should_retry is True
    v2 = v.verify(act, fail_res, attempt=2)
    assert v2.passed is False and v2.should_retry is True
    v3 = v.verify(act, fail_res, attempt=3)
    assert v3.passed is False and v3.should_retry is False

    # Video stuck stops immediately without retrying
    sw_act = GUIAction(action=ActionType.VIDEO_SWIPE, direction="down", amount=2)
    sw_res = StepExecutionResult(ok=False, action="video_swipe", error="滑不动了，可能是页面变了")
    vs = v.verify(sw_act, sw_res, attempt=1)
    assert vs.passed is False and vs.should_retry is False and "滑不动了" in vs.reason

    # Chat draft must NEVER be auto-sent
    cd = GUIAction(action=ActionType.CHAT_DRAFT, app="微信", contact="张三", text="hi")
    bad_cd = StepExecutionResult(ok=True, action="chat_draft", data={"sent": True})
    assert v.verify(cd, bad_cd).passed is False


def test_step_logger_local_replay_and_sensitive_scrub(tmp_path: Path) -> None:
    logger = StepLogger(log_dir=tmp_path)
    a1 = GUIAction(action=ActionType.OPEN_URL, target="哔哩哔哩", text="vivo手机")
    r1 = StepExecutionResult(ok=True, action="open_url", summary="已打开B站", latency_ms=120.0)
    logger.log_step("t1", 0, a1, r1, screenshot_path="data/shot1.png")

    a2 = GUIAction(action=ActionType.SCREENSHOT)
    r2 = StepExecutionResult(ok=False, action="screenshot", sensitive_blocked=True, error="这个页面我不碰")
    logger.log_step("t1", 1, a2, r2, screenshot_path="SHOULD_BE_SCRUBBED.png")

    replay = logger.get_latest_replay()
    assert replay["ok"] is True
    assert replay["task_id"] == "t1"
    assert len(replay["steps"]) == 2
    assert replay["steps"][0]["screenshot_path"] == "data/shot1.png"
    assert replay["steps"][1]["screenshot_path"] is None
    assert "共 2 步" in replay["summary"]
