"""Abstract interfaces for streaming LLM providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from jarvis.core.cancellation import CancellationToken


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class StreamChunk:
    delta_text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    done: bool = False
    usage: dict[str, Any] = field(default_factory=dict)


class LLMError(Exception):
    """Raised when an LLM request fails."""

    def __init__(self, message: str, *, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMProvider(ABC):
    """Base contract for streaming LLM chat providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Short identifier (e.g. 'ollama', 'openai_compatible')."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Configured model identifier."""

    @abstractmethod
    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        top_p: float = 0.9,
        token: CancellationToken | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Yield streaming response chunks."""
        raise NotImplementedError
        yield StreamChunk()  # pragma: no cover

    @abstractmethod
    async def list_models(self) -> list[str]:
        """Return available models if supported."""

    @abstractmethod
    async def health_check(self) -> dict[str, Any]:
        """Check endpoint reachability and return diagnostics dict."""

    async def aclose(self) -> None:
        """Release underlying HTTP resources."""
        return None
