"""Zero-key public Pollinations.ai OpenAI-compatible provider using verified anonymous models."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from jarvis.config import LLMConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.llm.base import LLMError, LLMProvider, StreamChunk


class PollinationsProvider(LLMProvider):
    """Legitimate free public LLM fallback (`https://text.pollinations.ai/openai`, no key required)."""

    ENDPOINT = "https://text.pollinations.ai/openai"
    MODELS_URL = "https://text.pollinations.ai/models"

    def __init__(
        self,
        config: LLMConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._model = "openai-fast"
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def provider_name(self) -> str:
        return "pollinations"

    @property
    def model_name(self) -> str:
        return self._model

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(min(self.config.timeout_seconds, 45.0), connect=10.0),
                transport=self._transport,
                headers={"Content-Type": "application/json"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def _discover_anonymous_model(self) -> str | None:
        client = await self._ensure_client()
        try:
            resp = await client.get(self.MODELS_URL, timeout=6.0)
            if resp.status_code == 200:
                models = resp.json()
                if isinstance(models, list):
                    for m in models:
                        if isinstance(m, dict) and m.get("tier") == "anonymous" and m.get("name"):
                            return str(m["name"])
                    for m in models:
                        if isinstance(m, dict) and m.get("name"):
                            return str(m["name"])
        except Exception:
            pass
        return None

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        top_p: float = 0.9,
        token: CancellationToken | None = None,
    ) -> AsyncIterator[StreamChunk]:
        clean_msgs: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role", "user")
            if role == "tool":
                role = "system"
            content = m.get("content", "")
            if isinstance(content, list):
                text_parts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
                content = "\n".join(text_parts)
            clean_msgs.append({"role": role, "content": str(content)})

        try:
            async for chunk in self._stream_once(clean_msgs, self._model, temperature, token):
                yield chunk
        except LLMError as exc:
            if exc.status_code == 400:
                alt = await self._discover_anonymous_model()
                if alt and alt != self._model:
                    self._model = alt
                    async for chunk in self._stream_once(clean_msgs, alt, temperature, token):
                        yield chunk
                    return
            raise

    async def _stream_once(
        self,
        clean_msgs: list[dict[str, Any]],
        model: str,
        temperature: float,
        token: CancellationToken | None,
    ) -> AsyncIterator[StreamChunk]:
        client = await self._ensure_client()
        payload: dict[str, Any] = {
            "model": model,
            "messages": clean_msgs,
            "stream": True,
            "temperature": temperature,
        }
        try:
            async with client.stream("POST", self.ENDPOINT, json=payload) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", errors="ignore")
                    raise LLMError(f"Pollinations HTTP {resp.status_code}: {body[:240]}", status_code=resp.status_code)

                ctype = resp.headers.get("content-type", "").lower()
                if "application/json" in ctype:
                    raw = (await resp.aread()).decode("utf-8", errors="ignore")
                    data = json.loads(raw)
                    text = str(data.get("choices", [{}])[0].get("message", {}).get("content", ""))
                    yield StreamChunk(delta_text=text, done=True)
                    return

                async for line in resp.aiter_lines():
                    if token is not None:
                        token.raise_if_cancelled()
                    s = line.strip()
                    if not s or s.startswith(":"):
                        continue
                    if s.startswith("{"):
                        try:
                            data = json.loads(s)
                            text = str(data.get("choices", [{}])[0].get("message", {}).get("content", ""))
                            if text:
                                yield StreamChunk(delta_text=text, done=True)
                                return
                        except Exception:
                            continue
                    if not s.startswith("data:"):
                        continue
                    raw = s[5:].strip()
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
        except httpx.HTTPError as exc:
            raise LLMError(f"无法连接到 Pollinations 公共免费节点: {exc}") from exc

        yield StreamChunk(delta_text="", done=True)

    async def list_models(self) -> list[str]:
        alt = await self._discover_anonymous_model()
        return [alt] if alt else ["openai-fast"]

    async def health_check(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "base_url": self.ENDPOINT,
            "model": self._model,
            "online": True,
            "note": "Zero-key public free fallback",
        }
