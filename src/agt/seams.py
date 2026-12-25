"""Small helpers that turn ordinary code into plugin seams (``docs/plugins/domains.md``).

``operation`` makes a method an *around* point, ``limit`` and ``wording`` look a
number or a text up in a table while keeping agt's own value at the place that
uses it, and ``plugin_state`` lets a plugin add states to a status enum.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, cast

from agt.plugins import Registry, points, registry

__all__ = ["LIMITS", "PROMPTS", "limit", "operation", "plugin_state", "table_limit", "wording"]

_UNSET: Any = object()

LIMITS = registry("limits", doc="Name -> number: how much, how many, how long. Read at each use.")
PROMPTS = registry(
    "prompts",
    doc="Name -> text agt sends to a model or shows as its own words: a str.format template, or a function"
    " taking the same values.",
)


def operation[F: Callable[..., Any]](name: str, doc: str = "") -> Callable[[F], F]:
    """Run the decorated function through the *around* handlers of *name*.

    A handler gets ``(call_next, *args, **kwargs)`` exactly as the function was
    called; for a method the first argument is therefore the object.
    """
    points.declare(name, "around", doc)

    def decorate(fn: F) -> F:
        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> Any:
            return points.call(name, fn, *args, **kwargs)

        if inspect.iscoroutinefunction(fn):
            inspect.markcoroutinefunction(run)
        return cast(F, run)

    return decorate


def limit(name: str, default: Any, /) -> Any:
    """The ``limits`` entry *name*, over the caller's own *default*."""
    if LIMITS.own(name, _UNSET) is _UNSET:
        LIMITS[name] = default
    return table_limit(LIMITS, name, default)


def table_limit(table: Registry[Any], name: str, default: Any) -> Any:
    """The same from an area's own table of limits."""
    try:
        return table.resolve(name, default)
    except KeyError:  # removed: there is always a limit
        return default


def wording(name: str, default: str, /, **values: Any) -> str:
    """The ``prompts`` entry *name*, filled in with *values*."""
    if PROMPTS.own(name) is None:
        PROMPTS[name] = default
    try:
        text = PROMPTS.resolve(name, default)
        if text is not default:
            return text(**values) if callable(text) else text.format(**values) if values else str(text)
    except Exception as exc:  # a broken template costs its wording, not the turn
        points.report(PROMPTS.owners(name)[-1], f"prompts[{name}]", exc)
    return default.format(**values) if values else default


def plugin_state[E](cls: type[E], value: object, table: str) -> E | None:
    """An enum's ``_missing_``: a member for a state a plugin added to *table*."""
    if not isinstance(value, str) or value not in registry(table):
        return None
    member = str.__new__(cast(Any, cls), value)
    member._name_ = value.upper()
    member._value_ = value
    return cast(E, member)
