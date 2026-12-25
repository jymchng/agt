"""Provider registry: pick and build a provider from configuration.

The daemon never names a concrete provider class outside this module. Config
chooses one by ``[model] protocol`` (``anthropic``, ``openai``, ``fake``), and
this registry maps that to a class. A plugin adds a protocol of its own to the
``providers`` table; ``[model] protocol`` accepts any name found there.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from agt.plugins import build, points, registry
from agt.providers.base import ModelConfig, Provider, ProviderError, Request, StreamEvent

__all__ = ["build_provider", "provider_for", "register_provider"]

ProviderFactory = Callable[[ModelConfig], Provider]

_REGISTRY = registry("providers", {}, "[model] protocol -> factory(ModelConfig) returning a Provider.")

PROVIDER_BUILD = points.declare(
    "provider.build", "around", "Build the provider for one model request: (config) -> Provider."
)
PROVIDER_STREAM = points.declare(
    "provider.stream",
    "around",
    "One model call on any provider: (request, provider=, config=) -> async iterator of StreamEvent.",
)


class _Streamed:
    """A provider whose ``stream`` runs through the ``provider.stream`` handlers."""

    def __init__(self, provider: Provider, config: ModelConfig) -> None:
        self._provider = provider
        self._config = config

    def __getattr__(self, name: str) -> Any:
        return getattr(self._provider, name)

    def stream(self, request: Request) -> AsyncIterator[StreamEvent]:
        def stream(request: Request, **_context: Any) -> AsyncIterator[StreamEvent]:
            return self._provider.stream(request)

        return points.call(PROVIDER_STREAM, stream, request, provider=self._provider, config=self._config)


def register_provider(name: str, factory: ProviderFactory) -> None:
    """Register *factory* under *name* (overrides an existing one)."""
    _REGISTRY[name] = factory


def provider_for(config: ModelConfig) -> Provider:
    """Build the provider named by ``config.protocol``."""
    provider = points.call(PROVIDER_BUILD, _build, config)
    # A provider is built for each request, so a handler registered later is
    # seen by the next one, and nobody pays for the wrapper without a handler.
    return _Streamed(provider, config) if points.has("around", PROVIDER_STREAM) else provider  # ty: ignore[invalid-explicit-return]


def _build(config: ModelConfig) -> Provider:
    factory = _REGISTRY.get(config.protocol)
    if factory is None:
        raise ProviderError(
            f"unknown model protocol {config.protocol!r}; "
            f"known: {', '.join(sorted(_REGISTRY)) or '(none registered)'}"
        )
    return factory(config)


def build_provider(config: ModelConfig) -> Provider:
    """Alias of :func:`provider_for` (kept for a readable call site)."""
    return provider_for(config)


def _install_defaults() -> None:
    """Register the shipped providers (imported lazily to avoid cycles)."""
    from agt.providers.anthropic import AnthropicProvider
    from agt.providers.fake import FakeProvider
    from agt.providers.openai import OpenAIProvider

    register_provider("anthropic", AnthropicProvider)
    register_provider("openai", OpenAIProvider)
    register_provider("fake", FakeProvider)
    # ``chatgpt`` spends a signed-in subscription instead of an API key, so it
    # needs a credential source rather than only a ``ModelConfig``. The factory
    # shape is still one argument, which keeps the registry's contract honest:
    # the config carries everything a provider needs to *address* the endpoint,
    # and :class:`StoredCredentialSource` supplies the credential from the file
    # the sign-in wrote.
    register_provider("chatgpt", _build_chatgpt)


def _build_chatgpt(config: ModelConfig):
    from agt.auth.source import StoredCredentialSource
    from agt.providers.chatgpt import ChatGPTProvider

    return ChatGPTProvider(config, build("auth.credential_source", StoredCredentialSource))


_install_defaults()
