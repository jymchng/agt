"""The named pieces every row of the TUI is assembled from, open to plugins.

Two tables cover what a renderer decides:

* ``tui.parts`` holds the row builders and wordings themselves, by name. A
  function joins it with :func:`part` and keeps being called as before; a plugin
  replaces, wraps or removes it (``docs/plugins/tui-rendering.md``).
* ``tui.limits`` holds the numbers: how many rows, how wide, how often.

Rendering is hot and must never fail, so both are read through one rule: with no
plugin layered on a name the cost is one dictionary lookup, and a plugin's
renderer that raises, or returns something that is not rows, is reported once
and agt's own drawing takes its place.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from rich.console import Console
from rich.text import Text

from agt.plugins import Registry, build, component, points, registry
from agt.plugins.components import BUILT, COMPONENTS

__all__ = [
    "LIMITS",
    "PARTS",
    "Section",
    "a_string",
    "as_rows",
    "construct",
    "declare_limit",
    "entries",
    "filter_rows",
    "filtered",
    "guarded",
    "layered",
    "limit",
    "list_of",
    "lookup",
    "part",
    "report",
    "report_point",
    "say",
    "sections",
]

PARTS = registry("tui.parts", doc="Row builders and wordings of the TUI, by name; same signature as agt's own.")
LIMITS = registry("tui.limits", doc="Row counts, widths and intervals the TUI renders with.")

#: Failures already reported, so a renderer that fails on every frame is one
#: entry in the log rather than twenty a second. The last field is the table's
#: change count: a plugin that is loaded again is heard again.
_REPORTED: set[tuple[str, str, type, int]] = set()


def layered(table: Registry[Any], key: str) -> bool:
    """Whether a plugin has a say in *key*."""
    return key in table._layers


def report(table: Registry[Any], key: str, exc: BaseException) -> None:
    """Record a plugin renderer's failure against its plugin, once per kind."""
    owner = table.owners(key)[-1] if table.owners(key) else "?"
    _report(owner, f"{table.name}:{key}", exc, table._seq)


def report_point(name: str, exc: BaseException) -> None:
    """Record that the answer of *name*'s filters, taken together, was unusable."""
    _report("?", name, exc, points._seq)


def _report(owner: str, where: str, exc: BaseException, change: int) -> None:
    seen = (owner, where, type(exc), change)
    if seen not in _REPORTED:
        _REPORTED.add(seen)
        points.report(owner, where, exc)


# ── tables of data ───────────────────────────────────────────────────────────


def lookup(table: Registry[Any], key: str, default: Any, valid: type | tuple[type, ...]) -> Any:
    """``table.get(key, default)``, passing over a plugin's value of the wrong type."""
    if key not in table._layers:
        return table._base.get(key, default)
    try:
        value = table.resolve(key)
        if not isinstance(value, valid):
            raise TypeError(f"unexpected {type(value).__name__}")
        return value
    except KeyError:
        return default
    except Exception as exc:
        report(table, key, exc)
        return table._base.get(key, default)


def entries(table: Registry[Any], valid: type | tuple[type, ...]) -> list[tuple[str, Any]]:
    """``table.items()`` with the same care as :func:`lookup`."""
    if not table._layers:
        return list(table._base.items())
    missing = object()
    keys = (*table._base, *(key for key in list(table._layers) if key not in table._base))
    found = ((key, lookup(table, key, missing, valid)) for key in keys)
    return [(key, value) for key, value in found if value is not missing]


# ── limits ───────────────────────────────────────────────────────────────────


def declare_limit[N: (int, float)](name: str, value: N) -> N:
    """List a number in ``tui.limits``. Returns *value*, for use as a constant."""
    LIMITS[name] = value
    return value


def limit[N: (int, float)](name: str, default: N) -> N:
    """The number in effect for *name*; *default* is agt's own."""
    if name not in LIMITS._layers:
        return default
    try:
        value = LIMITS.resolve(name, default)
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TypeError(f"expected a number, got {value!r}")
        return type(default)(value)
    except KeyError:
        return default
    except Exception as exc:
        report(LIMITS, name, exc)
        return default


# ── what a renderer may return ───────────────────────────────────────────────


def as_rows(value: Any, width: int) -> list[Text]:
    """*value* as one :class:`Text` per terminal row.

    A renderer may return rows, a string, or any Rich renderable (a table, a
    panel), alone or in a list; everything that is not already a ``Text`` is laid
    out at *width* here. Anything else raises ``TypeError``.
    """
    if isinstance(value, Text):
        return list(value.split("\n", allow_blank=True)) if "\n" in value.plain else [value]
    if isinstance(value, str):
        return [Text(line) for line in value.split("\n")]
    if hasattr(value, "__rich_console__") or hasattr(value, "__rich__"):
        width = max(1, width)
        console = Console(width=width, color_system="truecolor", force_terminal=True, legacy_windows=False)
        rows = []
        for line in console.render_lines(value, console.options.update(width=width), pad=False):
            row = Text(no_wrap=True, overflow="crop")
            for segment in line:
                row.append(segment.text, style=segment.style)
            rows.append(row)
        return rows
    if isinstance(value, Iterable) and not isinstance(value, bytes | dict):
        return [row for item in value for row in as_rows(item, width)]
    raise TypeError(f"expected rows of text, got {type(value).__name__}")


def _one_row(value: Any, width: int) -> Text:
    rows = as_rows(value, width)
    if len(rows) != 1:
        raise TypeError(f"expected one row, got {len(rows)}")
    return rows[0]


def _string(value: Any, _width: int) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected a string, got {type(value).__name__}")
    return value


def _flag(value: Any, _width: int) -> bool:
    return bool(value)


#: What a part returns → how a plugin's answer is checked, and what a *removed*
#: part draws.
_KINDS: dict[str, tuple[Callable[[Any, int], Any], Callable[[], Any]]] = {
    "rows": (as_rows, list),
    "row": (_one_row, Text),
    "text": (_string, str),
    "flag": (_flag, bool),
    "any": (lambda value, _width: value, lambda: None),
}


def _width_of(fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> int:
    """The ``width`` this call was given, whichever way it was passed."""
    try:
        width = inspect.signature(fn).bind(*args, **kwargs).arguments.get("width")
    except (TypeError, ValueError):
        width = None
    return width if isinstance(width, int) and width > 0 else 80


def guarded(
    table: Registry[Any], key: str, own: Callable[..., Any], returns: str, /, *args: Any, **kwargs: Any
) -> Any:
    """Call *table*'s renderer for *key*, or *own* when it has none or it fails."""
    if key not in table._layers:
        return own(*args, **kwargs)
    check, empty = _KINDS[returns]
    try:
        try:
            renderer = table.resolve(key, own)
        except KeyError:
            return empty()
        return check(renderer(*args, **kwargs), _width_of(own, args, kwargs))
    except Exception as exc:
        report(table, key, exc)
        return own(*args, **kwargs)


def part[**P, R](name: str, returns: str = "rows") -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Make a row builder replaceable as ``tui.parts[name]``.

    *returns* says what it draws: ``rows``, one ``row``, a ``text`` (a string) or
    a ``flag``.
    """

    def register(fn: Callable[P, R]) -> Callable[P, R]:
        PARTS[name] = fn

        @functools.wraps(fn)
        def draw(*args: P.args, **kwargs: P.kwargs) -> R:
            if name not in PARTS._layers:
                return fn(*args, **kwargs)
            return guarded(PARTS, name, fn, returns, *args, **kwargs)

        return draw

    return register


def filter_rows(point: str, rows: list[Text], width: int, /, **context: Any) -> list[Text]:
    """Offer *rows* to the filters of *point*; an answer that is not rows is dropped."""
    if not points.has("filter", point):
        return rows
    try:
        changed = points.apply(point, list(rows), width=width, **context)
        return as_rows([] if changed is None else changed, width)
    except Exception as exc:
        report_point(point, exc)
        return rows


def filtered[T](point: str, value: T, check: Callable[[Any], T], /, **context: Any) -> T:
    """*value* after the filters of *point*, or as it was when *check* refuses the answer.

    *check* gets ``None`` for a filter that answered ``NONE``; it returns the value
    to use, or raises.
    """
    if not points.has("filter", point):
        return value
    try:
        return check(points.apply(point, value, **context))
    except Exception as exc:
        report_point(point, exc)
        return value


def list_of[T](kind: type[T]) -> Callable[[Any], list[T]]:
    """A check for :func:`filtered`: a list or tuple whose items are all *kind*."""

    def check(value: Any) -> list[T]:
        items = [] if value is None else value
        if not isinstance(items, list | tuple) or not all(isinstance(item, kind) for item in items):
            raise TypeError(f"expected a list of {kind.__name__}")
        return list(items)

    return check


def a_string(value: Any) -> str:
    """A check for :func:`filtered`: a string, ``NONE`` meaning an empty one."""
    return "" if value is None else _string(value, 0)


TEXT = points.declare(
    "tui.text",
    "filter",
    "A string of the interface about to be drawn (context: where); return another, for wording or translation.",
)


def say(text: str, where: str) -> str:
    """*text* as the user should read it. *where* names the surface it is on."""
    return filtered(TEXT, text, a_string, where=where) if text else text


def construct(name: str, own: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """The component *name*, or agt's *own* when a plugin's cannot be constructed.

    What a plugin puts in agt's place must subclass it: the code around it finds
    it by type and calls its methods.
    """
    try:
        made = build(name, own, *args, **kwargs)
        if isinstance(own, type) and not isinstance(made, own):
            raise TypeError(f"expected a {own.__name__}, got {type(made).__name__}")
        return made
    except Exception as exc:
        if component(name, own) is own and not points.has("filter", BUILT):
            raise
        report(COMPONENTS, name, exc)
        return own(*args, **kwargs)


# ── ordered blocks ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Section:
    """One block of a surface built from an ordered table; low *order* comes first."""

    order: float
    render: Callable[..., Any]


def sections(table: Registry[Any]) -> list[tuple[str, Any]]:
    """The sections of *table* in drawing order."""
    return sorted(entries(table, Section), key=lambda item: item[1].order)
