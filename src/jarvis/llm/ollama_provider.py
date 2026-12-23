"""Async streaming Ollama provider with multimodal images, auto-start & tool fallback."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx

from jarvis.config import LLMConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.llm.base import LLMError, LLMProvider, StreamChunk, ToolCallRequest

_OLLAMA_START_ATTEMPTED = False


async def ensure_ollama_running(base_url: str = "http://localhost:11434", timeout: float = 4.0) -> bool:
    """Ping Ollama; if stopped and installed locally, launch `ollama serve` detached."""
    global _OLLAMA_START_ATTEMPTED
    try:
        async with httpx.AsyncClient(timeout=1.2, trust_env=False) as client:
            r = await client.get(f"{base_url.rstrip('/')}/api/version")
            if r.status_code == 200:
                return True
    except Exception:
        pass

    if _OLLAMA_START_ATTEMPTED:
        return False
    _OLLAMA_START_ATTEMPTED = True

    ollama_exe = shutil.which("ollama")
    if not ollama_exe:
        return False
    try:
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        subprocess.Popen(
            [ollama_exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
    except Exception:
        return False

    steps = max(1, int(timeout / 0.4))
    for _ in range(steps):
        await asyncio.sleep(0.4)
        try:
            async with httpx.AsyncClient(timeout=1.0, trust_env=False) as client:
                r = await client.get(f"{base_url.rstrip('/')}/api/version")
                if r.status_code == 200:
                    return True
        except Exception:
            continue
    return False


def _format_messages_for_ollama(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    formatted: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role", "user")
        raw_content = m.get("content", "")
        images: list[str] = []
        if isinstance(raw_content, list):
            text_parts: list[str] = []
            for part in raw_content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    text_parts.append(str(part.get("text", "")))
                elif part.get("type") == "image_url":
                    url = str((part.get("image_url") or {}).get("url", ""))
                    if "base64," in url:
                        images.append(url.split("base64,", 1)[1])
            content = "\n".join(text_parts)
        else:
            content = str(raw_content or "")

        entry: dict[str, Any] = {"role": role, "content": content}
        if images:
            entry["images"] = images
        if role == "assistant" and m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                fn = tc.get("function", tc)
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                calls.append({"function": {"name": fn.get("name", ""), "arguments": args}})
            entry["tool_calls"] = calls
        if role == "tool" and m.get("name"):
            entry["tool_name"] = m["name"]
        formatted.append(entry)
    return formatted


class OllamaProvider(LLMProvider):
    """Async NDJSON streaming client for Ollama `/api/chat`."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._base_url = (config.base_url.strip() or config.ollama_base_url.strip()).rstrip("/")
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._tools_unsupported = False

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_name(self) -> str:
        return self.config.model

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self.config.timeout_seconds, connect=10.0),
                transport=self._transport,
                trust_env=False,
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
        use_tools = bool(tools) and not self._tools_unsupported
        try:
            async for chunk in self._stream_once(
                messages,
                tools=tools if use_tools else None,
                temperature=temperature,
                top_p=top_p,
                token=token,
            ):
                yield chunk
        except LLMError as exc:
            if use_tools and exc.status_code == 400 and "tool" in str(exc).lower():
                self._tools_unsupported = True
                async for chunk in self._stream_once(
                    messages,
                    tools=None,
                    temperature=temperature,
                    top_p=top_p,
                    token=token,
                ):
                    yield chunk
            else:
                raise

    async def _stream_once(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        temperature: float,
        top_p: float,
        token: CancellationToken | None,
    ) -> AsyncIterator[StreamChunk]:
        client = await self._ensure_client()
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": _format_messages_for_ollama(messages),
            "stream": True,
            "keep_alive": "3m",
            "options": {"temperature": temperature, "top_p": top_p},
        }
        if tools:
            payload["tools"] = tools

        collected_calls: list[ToolCallRequest] = []
        try:
            async with client.stream("POST", "/api/chat", json=payload) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="ignore")
                    raise LLMError(
                        f"Ollama 返回 HTTP {resp.status_code}: {body[:300]}",
                        status_code=resp.status_code,
                    )
                async for line in resp.aiter_lines():
                    if token is not None:
                        token.raise_if_cancelled()
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if data.get("error"):
                        raise LLMError(str(data["error"]), status_code=500)

                    msg = data.get("message") or {}
                    delta = str(msg.get("content") or "")
                    raw_tcs = msg.get("tool_calls") or []
                    for tc in raw_tcs:
                        fn = tc.get("function") or {}
                        name = str(fn.get("name") or "").strip()
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {}
                        if name:
                            collected_calls.append(
                                ToolCallRequest(
                                    id=str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                                    name=name,
                                    arguments=args if isinstance(args, dict) else {},
                                )
                            )

                    done = bool(data.get("done", False))
                    if delta or (done and collected_calls) or done:
                        usage = {}
                        if done:
                            usage = {
                                "prompt_tokens": data.get("prompt_eval_count", 0),
                                "completion_tokens": data.get("eval_count", 0),
                            }
                        yield StreamChunk(
                            delta_text=delta,
                            tool_calls=collected_calls if done else [],
                            done=done,
                            usage=usage,
                        )
        except httpx.HTTPError as exc:
            raise LLMError(f"无法连接到 Ollama ({self._base_url}): {exc}") from exc

    async def list_models(self) -> list[str]:
        client = await self._ensure_client()
        try:
            resp = await client.get("/api/tags", timeout=3.0)
            resp.raise_for_status()
            data = resp.json()
            return [str(m.get("name", "")) for m in data.get("models", []) if m.get("name")]
        except Exception:
            return []

    async def health_check(self) -> dict[str, Any]:
        models = await self.list_models()
        online = bool(models) or await self._ping()
        return {
            "provider": self.provider_name,
            "base_url": self._base_url,
            "model": self.config.model,
            "online": online,
            "model_available": self.config.model in models if models else False,
            "models": models,
        }

    async def _ping(self) -> bool:
        client = await self._ensure_client()
        try:
            resp = await client.get("/api/version", timeout=2.0)
            return resp.status_code == 200
        except Exception:
            return False
