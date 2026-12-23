"""Smart hybrid LLM router: Cloud API -> Local Ollama (auto-start, chat-only filter) -> Free Pollinations."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from jarvis.config import LLMConfig
from jarvis.core.cancellation import CancellationToken
from jarvis.llm.base import LLMError, LLMProvider, StreamChunk
from jarvis.llm.ollama_provider import OllamaProvider, ensure_ollama_running
from jarvis.llm.openai_provider import OpenAICompatibleProvider
from jarvis.llm.pollinations_provider import PollinationsProvider


def filter_chat_models(models: list[str]) -> list[str]:
    """Exclude embedding-only models when auto-selecting a chat LLM from Ollama."""
    blocked = ("embed", "bge-", "mxbai-embed", "nomic-embed", "rerank")
    chat = [m for m in models if not any(tok in m.lower() for tok in blocked)]
    return chat or models


@dataclass(frozen=True)
class ProviderPreset:
    id: str
    label: str
    provider: str
    base_url: str
    model: str
    note: str


PROVIDER_PRESETS: list[ProviderPreset] = [
    ProviderPreset("auto", "自动智能路由 (推荐)", "auto", "", "qwen2.5:7b", "优先云端Key → 本地Ollama(自动启动) → Pollinations免费"),
    ProviderPreset("ollama", "Ollama 本地 RTX 加速", "ollama", "http://localhost:11434", "qwen2.5:7b", "本地高速大模型，零费用"),
    ProviderPreset("pollinations", "Pollinations 免密钥免费层", "pollinations", "https://text.pollinations.ai/openai", "openai-fast", "无需Key，开箱即用"),
    ProviderPreset("zhipu_free", "智谱 GLM-4-Flash (官方免费)", "openai_compatible", "https://open.bigmodel.cn/api/paas/v4", "glm-4-flash", "需在 bigmodel.cn 领免费 Key"),
    ProviderPreset("siliconflow", "硅基流动 SiliconFlow (免费模型)", "openai_compatible", "https://api.siliconflow.cn/v1", "Qwen/Qwen2.5-7B-Instruct", "需在 siliconflow.cn 领免费 Key"),
    ProviderPreset("openrouter_free", "OpenRouter (:free 免费路由)", "openai_compatible", "https://openrouter.ai/api/v1", "meta-llama/llama-3.3-70b-instruct:free", "需在 openrouter.ai 领免费 Key"),
    ProviderPreset("groq", "Groq 极速推理 (免费层)", "openai_compatible", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "需在 console.groq.com 领免费 Key"),
    ProviderPreset("deepseek", "DeepSeek 官方 API", "openai_compatible", "https://api.deepseek.com/v1", "deepseek-chat", "高性价比强推理"),
    ProviderPreset("openai", "OpenAI 官方 API", "openai_compatible", "https://api.openai.com/v1", "gpt-4o-mini", "多模态与工具调用旗舰"),
]


class SmartLLMRouter(LLMProvider):
    """Automatically selects and fails over across Cloud API, Local Ollama, and Free Public LLM."""

    def __init__(
        self,
        config: LLMConfig,
        *,
        on_route_change: Callable[[str], None] | None = None,
        ollama_provider: OllamaProvider | None = None,
        cloud_provider: OpenAICompatibleProvider | None = None,
        free_provider: PollinationsProvider | None = None,
        auto_start_ollama: bool = True,
    ) -> None:
        self.config = config
        self._on_route_change = on_route_change
        self._auto_start_ollama = auto_start_ollama
        self._ollama = ollama_provider or OllamaProvider(config)
        self._cloud = cloud_provider or (
            OpenAICompatibleProvider(config)
            if (config.api_key.strip() and config.base_url.strip())
            else None
        )
        self._free = free_provider or PollinationsProvider(config)
        self._active_route = f"{config.provider}/{config.model}"

    @property
    def active_route(self) -> str:
        return self._active_route

    @property
    def provider_name(self) -> str:
        return self._active_route.split("/", 1)[0]

    @property
    def model_name(self) -> str:
        parts = self._active_route.split("/", 1)
        return parts[1] if len(parts) > 1 else self.config.model

    def _set_route(self, route: str) -> None:
        if route != self._active_route:
            self._active_route = route
            if self._on_route_change:
                self._on_route_change(route)

    async def _probe_ollama_chat_models(self) -> list[str]:
        raw = await self._ollama.list_models()
        if not raw and self._auto_start_ollama and self._ollama._transport is None:
            started = await ensure_ollama_running(self.config.ollama_base_url)
            if started:
                raw = await self._ollama.list_models()
        return filter_chat_models(raw) if raw else []

    async def _build_candidates(self, *, has_images: bool = False) -> list[LLMProvider]:
        mode = self.config.provider
        if mode == "openai_compatible":
            return [self._cloud or OpenAICompatibleProvider(self.config)]
        if mode == "ollama":
            await self._probe_ollama_chat_models()
            return [self._ollama]
        if mode == "pollinations":
            return [self._free]

        chain: list[LLMProvider] = []
        if self._cloud is not None:
            chain.append(self._cloud)
        try:
            chat_models = await self._probe_ollama_chat_models()
            if chat_models:
                vision_m = self.config.vision_model.strip()
                if has_images and vision_m and vision_m in chat_models:
                    chosen = vision_m
                elif self.config.model in chat_models:
                    chosen = self.config.model
                else:
                    chosen = chat_models[0]
                self._ollama.config.model = chosen
                chain.append(self._ollama)
        except Exception:
            pass
        if self.config.enable_pollinations_fallback:
            chain.append(self._free)
        if not chain:
            chain.append(self._ollama)
        return chain

    @staticmethod
    def _messages_have_images(messages: list[dict[str, Any]]) -> bool:
        for m in messages:
            c = m.get("content")
            if isinstance(c, list) and any(isinstance(p, dict) and p.get("type") == "image_url" for p in c):
                return True
        return False

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        top_p: float = 0.9,
        token: CancellationToken | None = None,
    ) -> AsyncIterator[StreamChunk]:
        candidates = await self._build_candidates(has_images=self._messages_have_images(messages))
        last_err: Exception | None = None
        for prov in candidates:
            route = f"{prov.provider_name}/{prov.model_name}"
            emitted_any = False
            try:
                async for chunk in prov.stream_chat(
                    messages,
                    tools=tools if prov.provider_name != "pollinations" else None,
                    temperature=temperature,
                    top_p=top_p,
                    token=token,
                ):
                    if not emitted_any:
                        self._set_route(route)
                        emitted_any = True
                    yield chunk
                return
            except Exception as exc:
                last_err = exc
                if emitted_any or (token is not None and token.is_cancelled):
                    raise
                continue
        if last_err is not None:
            raise last_err
        raise LLMError("没有可用的 LLM 后端。")

    async def list_models(self) -> list[str]:
        chat_models = await self._probe_ollama_chat_models()
        if chat_models:
            return chat_models
        return await self._free.list_models()

    async def health_check(self) -> dict[str, Any]:
        chat_models = await self._probe_ollama_chat_models()
        ollama_online = bool(chat_models)
        cloud_configured = self._cloud is not None
        free_ok = self.config.enable_pollinations_fallback

        if cloud_configured:
            active = f"openai_compatible/{self.config.model}"
        elif ollama_online:
            chosen = self.config.model if self.config.model in chat_models else chat_models[0]
            self._ollama.config.model = chosen
            active = f"ollama/{chosen}"
        elif free_ok:
            active = f"pollinations/{self._free.model_name}"
        else:
            active = f"{self.config.provider}/{self.config.model}"
        self._set_route(active)

        return {
            "provider": self.provider_name,
            "model": self.model_name,
            "active_route": active,
            "base_url": self.config.effective_base_url(),
            "online": cloud_configured or ollama_online or free_ok,
            "ollama_online": ollama_online,
            "ollama_models": chat_models,
            "cloud_configured": cloud_configured,
            "pollinations_fallback": free_ok,
        }

    async def aclose(self) -> None:
        await self._ollama.aclose()
        if self._cloud is not None:
            await self._cloud.aclose()
        await self._free.aclose()
