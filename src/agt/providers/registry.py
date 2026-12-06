"""Provider registry: pick and build a provider from configuration.

The daemon never names a concrete provider class outside this module. Config
chooses one by ``[model] protocol`` (``anthropic``, ``openai``, ``fake``), and
this registry maps that to a class. Tests may register a custom provider for
a name so the whole turn engine can run against a scripted model.
"""

from __future__ import annotations

from collections.abc import Callable

from agt.providers.base import ModelConfig, Provider, ProviderError

__all__ = ["build_provider", "provider_for", "register_provider"]

ProviderFactory = Callable[[ModelConfig], Provider]

_REGISTRY: dict[str, ProviderFactory] = {}


def register_provider(name: str, factory: ProviderFactory) -> None:
    """Register *factory* under *name* (overrides an existing one)."""
    _REGISTRY[name] = factory


def provider_for(config: ModelConfig) -> Provider:
    """Build the provider named by ``config.protocol``."""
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

    return ChatGPTProvider(config, StoredCredentialSource())


_install_defaults()
