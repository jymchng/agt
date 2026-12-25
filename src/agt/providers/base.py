"""Provider contracts: requests, stream events, content blocks and usage.

Everything here is deliberately provider-neutral. The shapes mirror the
Anthropic Messages API closely enough that the Anthropic provider is a thin
translation and the OpenAI provider a slightly thicker one, while the tool
loop, the transcript and the usage accounting work on these types only.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

from agt.plugins import points

__all__ = [
    "ContentBlock",
    "ModelConfig",
    "Provider",
    "ProviderError",
    "Request",
    "StreamEvent",
    "ToolSpec",
    "Usage",
]


class ProviderError(Exception):
    """A provider call failed; ``retryable`` marks transient failures."""

    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status = status


@dataclass(frozen=True)
class ModelConfig:
    """Everything needed to address one model at one endpoint."""

    name: str
    base_url: str
    #: Out of the repr: a config ends up in log lines and tracebacks.
    api_key: str | None = field(default=None, repr=False)
    timeout: float = 120.0
    temperature: float = 0.0
    max_tokens: int = 8192
    context_window: int = 200_000
    #: ``anthropic``, ``openai`` or ``fake``. Selected from config or inferred.
    protocol: str = "anthropic"
    #: Anthropic ``thinking`` budget; ``None`` disables extended thinking.
    thinking_budget: int | None = None
    #: The effort level this request runs at (``low``…``max``, or ``auto``).
    #: agt's wire protocols carry no effort parameter, so the level is realised
    #: as :attr:`thinking_budget`; the field is kept so every surface can report
    #: the level that actually applied (CMD-06/REND-23).
    effort: str = ""
    #: Per-model price in USD per million tokens, used to price usage.
    input_price: float | None = None
    output_price: float | None = None
    cache_read_price: float | None = None
    cache_write_price: float | None = None

    def priced(self) -> bool:
        return self.input_price is not None and self.output_price is not None


API_KEY = points.declare(
    "provider.api_key",
    "filter",
    "The API key for one model request (context: config). Awaited, so it may come from a keyring or a token service.",
)


async def with_api_key(config: ModelConfig) -> ModelConfig:
    """*config* carrying the key to use now. Called per request: a key may rotate."""
    if not points.has("filter", API_KEY):
        return config
    return replace(config, api_key=await points.apply_async(API_KEY, config.api_key, config=config))


@dataclass
class Usage:
    """Token counts reported by the provider for one model call."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: Usage) -> Usage:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens
        return self


@dataclass
class ContentBlock:
    """One block of a message: text, an image, a tool call or a tool result."""

    type: Literal["text", "image", "tool_use", "tool_result", "thinking"]
    text: str = ""
    #: Tool-call id (``tool_use``/``tool_result``).
    id: str = ""
    name: str = ""
    input: dict[str, Any] = field(default_factory=dict)
    #: Tool result content (a string) or an image's base64 data + media type.
    content: str = ""
    media_type: str = ""
    data: str = ""
    #: A tool result flags an error.
    is_error: bool = False
    #: Extended-thinking signature (opaque, echoed back unchanged).
    signature: str = ""

    def to_wire(self) -> dict[str, Any]:
        if self.type == "text":
            return {"type": "text", "text": self.text}
        if self.type == "image":
            return {
                "type": "image",
                "source": {"type": "base64", "media_type": self.media_type, "data": self.data},
            }
        if self.type == "tool_use":
            return {"type": "tool_use", "id": self.id, "name": self.name, "input": self.input}
        if self.type == "tool_result":
            return {
                "type": "tool_result",
                "tool_use_id": self.id,
                "content": self.content,
                "is_error": self.is_error,
            }
        if self.type == "thinking":
            return {"type": "thinking", "thinking": self.text, "signature": self.signature}
        raise ProviderError(f"unknown content block type {self.type!r}")


@dataclass
class ToolSpec:
    """A tool offered to the model."""

    name: str
    description: str
    input_schema: dict[str, Any]

    def to_anthropic(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


@dataclass
class Request:
    """One model call: system prompt, messages, tools and sampling knobs."""

    system: str
    messages: list[dict[str, Any]]
    tools: list[ToolSpec] = field(default_factory=list)
    max_tokens: int = 8192
    temperature: float = 0.0
    thinking_budget: int | None = None
    stop: list[str] = field(default_factory=list)
    #: An optional total-output-token budget for the whole turn (HEAD-03).
    budget_tokens: int | None = None


@dataclass
class StreamEvent:
    """One event from a provider stream.

    ``kind`` is one of ``text``, ``thinking``, ``tool_use``, ``usage``, ``error``
    and ``done``. Text and thinking carry ``text``; ``tool_use`` carries the
    ``id``, ``name`` and parsed ``input``; ``usage`` carries :attr:`usage`;
    ``done`` carries :attr:`stop_reason` (``end_turn``, ``tool_use``,
    ``max_tokens``, ``stop_sequence``, ``refusal``).
    """

    kind: str
    text: str = ""
    id: str = ""
    name: str = ""
    input: dict[str, Any] = field(default_factory=dict)
    usage: Usage | None = None
    stop_reason: str = ""
    error: str = ""
    signature: str = ""


class Provider(Protocol):
    """The one method the daemon needs: stream one model call."""

    name: str

    def stream(self, request: Request) -> AsyncIterator[StreamEvent]:  # pragma: no cover - protocol
        ...
