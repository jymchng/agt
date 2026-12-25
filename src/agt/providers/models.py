"""What agt knows about particular models, and the request configuration it gives them.

``[model]`` describes one model at one endpoint. The ``models`` table describes
any number of others: a name offered by ``/model`` with its own context window
and prices, and, when it needs them, its own protocol, endpoint and credential.
It is empty until a plugin fills it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, replace
from types import SimpleNamespace
from typing import Any

from agt.plugins import points, registry
from agt.providers.base import ModelConfig

__all__ = ["MODELS", "PRICE_FIELDS", "PUBLIC_FACTS", "effective_config", "rates_for", "window_for"]

MODELS = registry(
    "models",
    {},
    "Model name -> facts: any ModelConfig field (context_window, input_price, protocol, base_url, ...)"
    " plus provider (a label).",
)

MODEL_CONFIG = points.declare(
    "model.config", "filter", "The ModelConfig one model request will use, after the models table was applied."
)
MODEL_PRICES = points.declare(
    "model.prices", "filter", "The prices (a dict, USD per million tokens) one model's usage is costed at (context: model)."
)

PRICE_FIELDS = ("input_price", "output_price", "cache_read_price", "cache_write_price")
#: The facts that may leave the daemon; an ``api_key`` in the table must not.
PUBLIC_FACTS = ("provider", "context_window", *PRICE_FIELDS)

_CONFIG_FIELDS = frozenset(field.name for field in fields(ModelConfig)) - {"name"}


def effective_config(config: ModelConfig) -> ModelConfig:
    """*config* with what the ``models`` table says about its model."""
    facts = MODELS.get(config.name) or {}
    known = {key: value for key, value in facts.items() if key in _CONFIG_FIELDS}
    return points.apply(MODEL_CONFIG, replace(config, **known) if known else config)


def window_for(model: str | None, section: Any) -> int:
    """The context window of *model*; ``[model]``'s where the table does not name one."""
    facts = MODELS.get(model or "") or {}
    return int(facts.get("context_window") or getattr(section, "context_window", 0) or 0)


def rates_for(model: str | None, section: Any) -> Any:
    """An object with the four prices for *model*; ``[model]``'s where nothing else is known."""
    own: Mapping[str, Any] = {key: getattr(section, key, None) for key in PRICE_FIELDS}
    facts = MODELS.get(model or "") or {}
    if any(key in facts for key in PRICE_FIELDS):
        # Another model's prices are not this one's: unnamed ones stay unknown.
        own = {key: facts.get(key) for key in PRICE_FIELDS}
    prices = points.apply(MODEL_PRICES, dict(own), model=model or "")
    return SimpleNamespace(**{key: prices.get(key) for key in PRICE_FIELDS})
