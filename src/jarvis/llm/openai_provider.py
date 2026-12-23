"""Async SSE streaming OpenAI-compatible provider (OpenAI, DeepSeek, Qwen, OpenRouter, etc.)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx

from jarvis.config import LLMConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.llm.base import LLMError, LLMProvider, StreamChunk, ToolCallRequest


class OpenAICompatibleProvider(LLMProvider):
    """Async SSE client for `/chat/completions` endpoints with incremental tool_calls assembly."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._base_url = (config.base_url.strip() or "https://api.openai.com/v1").rstrip("/")
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def provider_name(self) -> str:
        return "openai_compatible"

    @property
    def model_name(self) -> str:
        return self.config.model

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            headers = {"Content-Type": "application/json"}
            if self.config.api_key.strip():
                headers["Authorization"] = f"Bearer {self.config.api_key.strip()}"
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self.config.timeout_seconds, connect=10.0),
                headers=headers,
                transport=self._transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        top_p: float = 0.9,
        token: CancellationToken | None = None,
    ) -> AsyncIterator[StreamChunk]:
        client = await self._ensure_client()
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "top_p": top_p,
        }
        if tools:
            payload["tools"] = tools

        tool_acc: dict[int, dict[str, str]] = {}
        try:
            async with client.stream("POST", "/chat/completions", json=payload) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="ignore")
                    raise LLMError(
                        f"LLM 接口返回 HTTP {resp.status_code}: {body[:300]}",
                        status_code=resp.status_code,
                    )

                async for line in resp.aiter_lines():
                    if token is not None:
                        token.raise_if_cancelled()
                    stripped = line.strip()
                    if not stripped or stripped.startswith(":"):
                        continue
                    if not stripped.startswith("data:"):
                        continue
                    raw = stripped[5:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text = str(delta.get("content") or "")
                    if text:
                        yield StreamChunk(delta_text=text, done=False)

                    for tc_delta in delta.get("tool_calls") or []:
                        idx = int(tc_delta.get("index", 0))
                        slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if tc_delta.get("id"):
                            slot["id"] = str(tc_delta["id"])
                        fn = tc_delta.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            slot["arguments"] += str(fn["arguments"])
        except httpx.HTTPError as exc:
            raise LLMError(f"无法连接到 LLM 服务 ({self._base_url}): {exc}") from exc

        final_calls: list[ToolCallRequest] = []
        for idx in sorted(tool_acc):
            slot = tool_acc[idx]
            name = slot["name"].strip()
            if not name:
                continue
            try:
                args = json.loads(slot["arguments"]) if slot["arguments"].strip() else {}
            except Exception:
                args = {}
            final_calls.append(
                ToolCallRequest(
                    id=slot["id"] or f"call_{uuid.uuid4().hex[:8]}",
                    name=name,
                    arguments=args if isinstance(args, dict) else {},
                )
            )

        yield StreamChunk(delta_text="", tool_calls=final_calls, done=True)

    async def list_models(self) -> list[str]:
        client = await self._ensure_client()
        try:
            resp = await client.get("/models", timeout=5.0)
            resp.raise_for_status()
            data = resp.json()
            return [str(m.get("id", "")) for m in data.get("data", []) if m.get("id")]
        except Exception:
            return []

    async def health_check(self) -> dict[str, Any]:
        models = await self.list_models()
        return {
            "provider": self.provider_name,
            "base_url": self._base_url,
            "model": self.config.model,
            "online": bool(models) or bool(self.config.api_key.strip()),
            "model_available": self.config.model in models if models else None,
            "models": models[:30],
        }
