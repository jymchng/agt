"""Model provider layer.

The daemon talks to language models through this package and nothing else.
A provider turns a :class:`~agt.providers.base.Request` into a stream of
:class:`~agt.providers.base.StreamEvent` values: text deltas, tool-call
requests, usage reports and a terminal ``done`` event.

Two concrete providers ship:

* :class:`~agt.providers.anthropic.AnthropicProvider` — Anthropic-compatible
  ``/v1/messages`` over HTTP with SSE streaming. Any gateway that speaks the
  Messages API works by pointing ``[model] base_url`` at it.
* :class:`~agt.providers.openai.OpenAIProvider` — an OpenAI-compatible
  ``/chat/completions`` endpoint (the historical default gateway).
* :class:`~agt.providers.fake.FakeProvider` — deterministic scripted responses
  for tests and for running the whole daemon without network access.

The provider is chosen from configuration; the rest of the daemon never
branches on which one is active.
"""

from __future__ import annotations

from agt.providers.base import (
    ContentBlock,
    ModelConfig,
    Provider,
    ProviderError,
    Request,
    StreamEvent,
    ToolSpec,
    Usage,
)
from agt.providers.registry import (
    build_provider,
    provider_for,
    register_provider,
)

__all__ = [
    "ContentBlock",
    "ModelConfig",
    "Provider",
    "ProviderError",
    "Request",
    "StreamEvent",
    "ToolSpec",
    "Usage",
    "build_provider",
    "provider_for",
    "register_provider",
]
