"""Tool schema registry, execution engine, and ReAct <tool_call> fallback parser."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from jarvis.core.cancellation import CancellationToken
from jarvis.llm.base import ToolCallRequest

_TOOL_CALL_BLOCK_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL | re.IGNORECASE)
_FENCED_TOOL_BLOCK_RE = re.compile(r"```(?:python|json)?\s*(\{[\s\S]*?\})\s*```", re.IGNORECASE)
_TOOL_NAME_ALIASES: dict[str, str] = {
    "web_search": "keenable_search",
    "search": "keenable_search",
    "browse": "keenable_fetch",
}


@dataclass
class ToolResult:
    name: str
    ok: bool
    summary: str
    data: Any = None
    sources: list[dict[str, Any]] = field(default_factory=list)
    credits: float = 0.0
    latency_ms: float = 0.0

    def to_llm_content(self, max_chars: int = 10000) -> str:
        text = self.summary
        if len(text) > max_chars:
            text = text[:max_chars] + "\n...(内容已截断)"
        return text


ToolHandler = Callable[[dict[str, Any], CancellationToken | None], Awaitable[ToolResult]]


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    timeout_seconds: float = 35.0
    is_research: bool = False

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def parse_react_tool_calls(
    text: str,
    *,
    valid_names: set[str] | None = None,
) -> tuple[str, list[ToolCallRequest]]:
    """Extract `<tool_call>{...}</tool_call>` and fenced JSON/python tool-call blocks from model output."""
    calls: list[ToolCallRequest] = []
    spans_to_strip: list[tuple[int, int]] = []

    def _try_parse(raw: str, span: tuple[int, int]) -> bool:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return False
        if not isinstance(obj, dict) or not obj.get("name"):
            return False
        raw_name = str(obj["name"]).strip()
        if valid_names is not None and raw_name not in valid_names:
            return False
        mapped_name = _TOOL_NAME_ALIASES.get(raw_name, raw_name) if valid_names is not None else raw_name
        args = obj.get("arguments", {})
        calls.append(
            ToolCallRequest(
                id=f"react_{uuid.uuid4().hex[:8]}",
                name=mapped_name,
                arguments=args if isinstance(args, dict) else {},
            )
        )
        spans_to_strip.append(span)
        return True

    for match in _TOOL_CALL_BLOCK_RE.finditer(text):
        _try_parse(match.group(1), match.span())
    for match in _FENCED_TOOL_BLOCK_RE.finditer(text):
        # Skip if already inside a matched <tool_call> span
        if any(s <= match.start() and match.end() <= e for s, e in spans_to_strip):
            continue
        _try_parse(match.group(1), match.span())

    if not spans_to_strip:
        return text.strip(), calls
    spans_to_strip.sort()
    pieces: list[str] = []
    cursor = 0
    for s, e in spans_to_strip:
        if s > cursor:
            pieces.append(text[cursor:s])
        cursor = max(cursor, e)
    if cursor < len(text):
        pieces.append(text[cursor:])
    cleaned = "".join(pieces).strip()
    return cleaned, calls


class ToolRegistry:
    """Manages registered agent tools, schema generation, and safe execution."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [spec.to_openai_schema() for spec in self._tools.values()]

    def react_instructions(self) -> str:
        """Compact tool instructions for models without native tool calling."""
        if not self._tools:
            return ""
        lines = [
            "你可以调用以下工具。需要调用时，请严格输出 `<tool_call>{\"name\": \"工具名\", \"arguments\": {...}}</tool_call>`："
        ]
        for spec in self._tools.values():
            props = spec.parameters.get("properties", {})
            keys = ", ".join(props.keys())
            lines.append(f"- `{spec.name}`({keys}): {spec.description}")
        return "\n".join(lines)

    async def execute(
        self,
        call: ToolCallRequest,
        *,
        token: CancellationToken | None = None,
    ) -> ToolResult:
        spec = self._tools.get(call.name)
        if spec is None:
            return ToolResult(
                name=call.name,
                ok=False,
                summary=f"未知工具: {call.name}",
            )
        if token is not None and token.is_cancelled:
            return ToolResult(name=call.name, ok=False, summary="任务已被用户取消。")
        try:
            coro = spec.handler(call.arguments, token)
            return await asyncio.wait_for(coro, timeout=spec.timeout_seconds)
        except TimeoutError:
            return ToolResult(
                name=call.name,
                ok=False,
                summary=f"工具 `{call.name}` 执行超时（>{spec.timeout_seconds:.0f}s）。",
            )
        except Exception as exc:
            return ToolResult(
                name=call.name,
                ok=False,
                summary=f"工具 `{call.name}` 执行失败: {exc}",
            )
