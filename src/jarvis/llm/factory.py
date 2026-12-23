"""Factory for creating LLMProvider instances from configuration."""

from __future__ import annotations

from collections.abc import Callable

from jarvis.config import LLMConfig
from jarvis.llm.base import LLMProvider
from jarvis.llm.ollama_provider import OllamaProvider
from jarvis.llm.openai_provider import OpenAICompatibleProvider
from jarvis.llm.pollinations_provider import PollinationsProvider
from jarvis.llm.router import SmartLLMRouter


def create_llm_provider(
    config: LLMConfig,
    *,
    on_route_change: Callable[[str], None] | None = None,
) -> LLMProvider:
    if config.provider == "auto":
        return SmartLLMRouter(config, on_route_change=on_route_change)
    if config.provider == "pollinations":
        return PollinationsProvider(config)
    if config.provider == "openai_compatible":
        return OpenAICompatibleProvider(config)
    return OllamaProvider(config)
