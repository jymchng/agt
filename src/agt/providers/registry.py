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


_install_defaults()
