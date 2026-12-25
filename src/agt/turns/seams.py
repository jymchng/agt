"""Two shorthands for the plugin seams of the turn code (docs/plugins/writing-seams.md)."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from agt.plugins import Registry, points

__all__ = ["around", "limit"]


def around[F: Callable[..., Any]](name: str, doc: str) -> Callable[[F], F]:
    """Make every call of the function an ``around`` point called *name*.

    On a method the handler gets the instance too: ``fn(call_next, self, ...)``.
    """
    points.declare(name, "around", doc)

    def decorate(fn: F) -> F:
        @functools.wraps(fn)
        def call(*args: Any, **kwargs: Any) -> Any:
            return points.call(name, fn, *args, **kwargs)

        return call  # ty: ignore[invalid-explicit-return]

    return decorate


def limit(table: Registry[Any], name: str, default: Any) -> Any:
    """The limit in effect; *default* is agt's own, read from its constant now."""
    try:
        return table.resolve(name, default)
    except KeyError:
        return default
