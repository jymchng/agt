"""Replaceable components: the classes and factories agt builds itself from.

Wherever agt constructs a subsystem, a page or a widget it asks for it by name::

    self.broker = build("runtime.broker", Broker, cfg.broker, repo)

A plugin can replace the factory, wrap it (``wrapper(default) -> factory``, which
is how to subclass agt's own class without importing it), or decorate the
finished object with the ``component.built`` filter.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agt.plugins.points import points
from agt.plugins.registry import registry

__all__ = ["COMPONENTS", "build", "component"]

COMPONENTS = registry("components", doc="Factories agt constructs its own parts with.")

BUILT = points.declare(
    "component.built", "filter", "A component was just constructed (context: name). Return a stand-in to swap it."
)


def component(name: str, default: Callable[..., Any]) -> Callable[..., Any]:
    """The factory in effect for *name*; *default* is agt's own.

    A removed component falls back to agt's own: something is always built.
    """
    if name not in COMPONENTS._base:
        COMPONENTS[name] = default
    try:
        return COMPONENTS.resolve(name, default)
    except KeyError:
        return default


def build(name: str, default: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Construct *name* with the factory in effect, then let plugins decorate it."""
    return points.apply(BUILT, component(name, default)(*args, **kwargs), name=name)
