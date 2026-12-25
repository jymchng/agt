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

from agt.plugins.points import PluginVeto, points
from agt.plugins.registry import BASE_OWNER, registry

__all__ = ["COMPONENTS", "build", "component", "outdated_components"]

COMPONENTS = registry("components", doc="Factories agt constructs its own parts with.")

BUILT = points.declare(
    "component.built", "filter", "A component was just constructed (context: name). Return a stand-in to swap it."
)


#: Name -> the plugin layers its factory had when it was last built here.
_built_from: dict[str, tuple[int, ...]] = {}


def _layers(name: str) -> tuple[int, ...]:
    return tuple(layer.seq for layer in COMPONENTS._layers.get(name, ()))


def outdated_components() -> list[str]:
    """The components built in this process before a plugin changed how.

    Loading a plugin again counts: its class is a new one. What was built once
    stays as it is until the process starts again; what is built per use is
    listed too, and it is the caller who knows which is which.
    """
    return sorted(name for name, layers in _built_from.items() if layers != _layers(name))


def component(name: str, default: Callable[..., Any]) -> Callable[..., Any]:
    """The factory in effect for *name*; *default* is agt's own.

    A removed component falls back to agt's own: something is always built.
    """
    if BASE_OWNER not in COMPONENTS.owners(name):
        COMPONENTS[name] = default
    try:
        return COMPONENTS.resolve(name, default)
    except KeyError:
        return default


def build(name: str, default: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Construct *name* with the factory in effect, then let plugins decorate it.

    A plugin's factory that raises is recorded against the plugin, and agt's own
    is used. If that raises too, the arguments were at fault and not the plugin:
    the error is the caller's, as it would be without plugins.
    """
    factory = component(name, default)
    _built_from[name] = _layers(name)
    try:
        built = factory(*args, **kwargs)
    except PluginVeto:
        raise
    except Exception as exc:
        if factory is default:
            raise
        built = default(*args, **kwargs)
        for owner in _makers(name):
            points.report(owner, f"components[{name}]", exc)
    return points.apply(BUILT, built, name=name)


def _makers(name: str) -> list[str]:
    """The plugins whose code the factory in effect is made of."""
    makers: list[str] = []
    for owner, kind in COMPONENTS.layers(name):
        if kind != "wrap":
            makers.clear()
        if kind != "remove" and owner not in makers:
            makers.append(owner)
    return makers
