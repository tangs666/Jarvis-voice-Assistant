"""Tests for ToolRegistry, ReAct fallback parsing, native tool calling, and cancellation."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from jarvis.config import AppConfig
from jarvis.core.cancellation import CancellationToken, TurnContext
from jarvis.core.orchestrator import JarvisOrchestrator
from jarvis.llm.base import LLMProvider, StreamChunk, ToolCallRequest
from jarvis.memory.store import MemoryStore
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec, parse_react_tool_calls


def test_parse_react_tool_calls() -> None:
    text = '我先帮你查一下。<tool_call>{"name": "web_search", "arguments": {"query": "AI新闻"}}</tool_call> 稍等。'
    cleaned, calls = parse_react_tool_calls(text)
    assert len(calls) == 1
    assert calls[0].name == "web_search"
    assert calls[0].arguments == {"query": "AI新闻"}
    assert "<tool_call>" not in cleaned


async def test_tool_registry_execute_and_missing() -> None:
    reg = ToolRegistry()

    async def echo(args: dict[str, Any], token: CancellationToken | None) -> ToolResult:
        return ToolResult(name="echo", ok=True, summary=f"echo:{args.get('msg')}")

    reg.register(ToolSpec(name="echo", description="echo back", parameters={"type": "object", "properties": {"msg": {"type": "string"}}}, handler=echo))
    res = await reg.execute(ToolCallRequest(id="1", name="echo", arguments={"msg": "hello"}))
    assert res.ok and res.summary == "echo:hello"

    miss = await reg.execute(ToolCallRequest(id="2", name="nonexistent"))
    assert not miss.ok


class _MockToolLLM(LLMProvider):
    def __init__(self) -> None:
        self.round = 0

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return "mock-v1"

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        top_p: float = 0.9,
        token: CancellationToken | None = None,
    ) -> AsyncIterator[StreamChunk]:
        self.round += 1
        if self.round == 1:
            yield StreamChunk(
                delta_text="",
                tool_calls=[ToolCallRequest(id="c1", name="get_current_time", arguments={})],
                done=True,
            )
        else:
            yield StreamChunk(delta_text="现在时间", done=False)
            yield StreamChunk(delta_text="已查询完毕。", done=True)

    async def list_models(self) -> list[str]:
        return ["mock-v1"]

    async def health_check(self) -> dict[str, Any]:
        return {"provider": "mock", "model": "mock-v1", "base_url": "mock://", "online": True}


async def test_orchestrator_native_tool_loop() -> None:
    cfg = AppConfig()
    cfg.llm.auto_web_routing = False
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, llm_provider=_MockToolLLM(), memory_store=store, enable_audio_hardware=False)
    reply = await orch.process_turn("现在几点", speak_reply=False)
    assert "现在时间已查询完毕。" in reply
    store.close()


async def test_orchestrator_barge_in_cancellation() -> None:
    class _SlowLLM(LLMProvider):
        @property
        def provider_name(self) -> str:
            return "slow"

        @property
        def model_name(self) -> str:
            return "slow-v1"

        async def stream_chat(self, messages, *, tools=None, temperature=0.7, top_p=0.9, token=None):
            for i in range(5):
                if token:
                    token.raise_if_cancelled()
                if i == 2 and token:
                    token.cancel("spacebar")
                yield StreamChunk(delta_text=f"tok{i}", done=False)
            yield StreamChunk(delta_text="", done=True)

        async def list_models(self):
            return []

        async def health_check(self):
            return {"provider": "slow", "model": "slow-v1", "base_url": "", "online": True}

    cfg = AppConfig()
    cfg.llm.auto_web_routing = False
    store = MemoryStore(":memory:")
    orch = JarvisOrchestrator(cfg, llm_provider=_SlowLLM(), memory_store=store, enable_audio_hardware=False)
    turn = TurnContext(turn_id=99)
    reply = await orch.process_turn("说个长故事", turn=turn, speak_reply=False)
    assert reply == ""
    assert turn.token.is_cancelled
    store.close()
