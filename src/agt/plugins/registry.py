"""Layered registries: the tables plugins add to, replace in, wrap and remove from.

Every table agt looks something up in (tools, providers, commands, themes, IPC
routes, …) is a :class:`Registry`. It reads like a ``dict``, so existing code
keeps working, but each entry is a stack of *layers*: agt's own value at the
bottom and one layer per plugin above it. Removing a plugin removes its layers,
which restores exactly what was underneath, in whatever order plugins unload.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping
from typing import Any

from agt.plugins.points import points

__all__ = ["BASE_OWNER", "Registry", "registries", "registry"]

logger = logging.getLogger(__name__)

#: The owner name of everything agt itself puts in a registry.
BASE_OWNER = "agt"

_MISSING: Any = object()


class _Layer:
    # Not a dataclass: generating one costs every ``agt`` start more than the
    # rest of this module does.
    def __init__(self, owner: str, kind: str, value: Any, priority: int, seq: int) -> None:
        self.owner = owner
        self.kind = kind  # "set" | "wrap" | "remove"
        self.value = value
        self.priority = priority
        self.seq = seq
        #: The last value a wrap was given, and what it made of it. An unchanged
        #: value is not wrapped again, so what is looked up twice is one object.
        self.given: Any = None
        self.made: Any = _MISSING

    def wrap(self, value: Any, where: str) -> Any:
        if self.made is _MISSING or self.given is not value:
            try:
                made = self.value(value)
            except Exception as exc:
                # The entry stays as it was below this plugin: one bad wrapper
                # must not make the whole table unreadable.
                points.report(self.owner, where, exc)
                made = value
            self.given, self.made = value, made
        return self.made


class Registry[V](MutableMapping[str, V]):
    """A mapping whose entries can be overridden per owner and restored."""

    def __init__(self, name: str, base: Mapping[str, V] | None = None, doc: str = "") -> None:
        self.name = name
        self.doc = doc
        self._base: dict[str, V] = dict(base or {})
        self._layers: dict[str, list[_Layer]] = {}
        self._cache: dict[str, V] | None = None
        self._seq = 0
        self._lock = threading.RLock()
        self._listeners: list[Callable[[], None]] = []

    # ── reading ──────────────────────────────────────────────────────────────
    def resolve(self, key: str, default: Any = _MISSING) -> Any:
        """The effective value of *key*, layering plugins over *default*.

        *default* stands in for agt's own value, for a caller that knows it at
        the call site (components do). Raises ``KeyError`` when nothing at all
        provides *key*, or a plugin removed it.
        """
        with self._lock:
            value = default if default is not _MISSING else self._base.get(key, _MISSING)
            for layer in self._layers.get(key, ()):
                if layer.kind == "set":
                    value = layer.value
                elif layer.kind == "remove":
                    value = _MISSING
                elif value is not _MISSING:
                    value = layer.wrap(value, f"{self.name}[{key}]")
        if value is _MISSING:
            raise KeyError(key)
        return value

    def _view(self) -> dict[str, V]:
        cache = self._cache
        if cache is None:
            with self._lock:
                cache = {}
                for key in (*self._base, *(k for k in self._layers if k not in self._base)):
                    try:
                        cache[key] = self.resolve(key)
                    except KeyError:
                        continue
                self._cache = cache
        return cache

    def __getitem__(self, key: str) -> V:
        return self._view()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._view())

    def __len__(self) -> int:
        return len(self._view())

    def __contains__(self, key: object) -> bool:
        return key in self._view()

    def __repr__(self) -> str:
        return f"Registry({self.name!r}, {self._view()!r})"

    def __or__(self, other: Mapping[str, V]) -> dict[str, V]:
        return {**self._view(), **other}

    def owners(self, key: str) -> list[str]:
        """Who provides *key*, bottom layer first."""
        with self._lock:
            base = [BASE_OWNER] if key in self._base else []
            return base + [layer.owner for layer in self._layers.get(key, ())]

    def layers(self, key: str) -> list[tuple[str, str]]:
        """What plugins did to *key*, bottom first: ``(owner, "set" | "wrap" | "remove")``."""
        with self._lock:
            return [(layer.owner, layer.kind) for layer in self._layers.get(key, ())]

    def layered(self, key: str | None = None) -> bool:
        """Whether a plugin has a say in *key*, or in any entry (cheap: for code that draws)."""
        return bool(self._layers) if key is None else key in self._layers

    def own(self, key: str, default: Any = None) -> Any:
        """agt's own value of *key*, whatever plugins made of it."""
        return self._base.get(key, default)

    def all_keys(self) -> list[str]:
        """Every key anyone provides or touched, those a plugin removed included."""
        with self._lock:
            return list(dict.fromkeys((*self._base, *self._layers)))

    # ── agt's own layer ──────────────────────────────────────────────────────
    def __setitem__(self, key: str, value: V) -> None:
        with self._lock:
            self._base[key] = value
        self._changed()

    def __delitem__(self, key: str) -> None:
        with self._lock:
            del self._base[key]
        self._changed()

    def set_base(self, base: Mapping[str, V]) -> None:
        """Install agt's own entries (a plugin may have layered onto the name first)."""
        with self._lock:
            self._base = dict(base)
        self._changed()

    # ── plugin layers ────────────────────────────────────────────────────────
    def _push(self, owner: str, key: str, kind: str, value: Any, priority: int) -> Callable[[], None]:
        with self._lock:
            self._seq += 1
            layer = _Layer(owner, kind, value, priority, self._seq)
            stack = self._layers.setdefault(key, [])
            stack.append(layer)
            stack.sort(key=lambda item: (item.priority, item.seq))
        self._changed()

        def dispose() -> None:
            with self._lock:
                current = self._layers.get(key, [])
                if layer not in current:
                    return
                current.remove(layer)
                if not current:
                    del self._layers[key]
            self._changed()

        return dispose

    def add(self, owner: str, key: str, value: V, *, priority: int = 0) -> Callable[[], None]:
        """Add *key*, or replace what is there. Returns the undo."""
        return self._push(owner, key, "set", value, priority)

    def wrap(self, owner: str, key: str, wrapper: Callable[[V], V], *, priority: int = 0) -> Callable[[], None]:
        """Derive the entry from the value below: ``wrapper(previous) -> value``."""
        return self._push(owner, key, "wrap", wrapper, priority)

    def remove(self, owner: str, key: str, *, priority: int = 0) -> Callable[[], None]:
        """Hide *key* until the owner unloads."""
        return self._push(owner, key, "remove", None, priority)

    # ── change notification ──────────────────────────────────────────────────
    def on_change(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def _changed(self) -> None:
        self._cache = None
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                # The change has been made: whoever made it must get its undo.
                logger.exception("a listener of the table %s failed", self.name)


_REGISTRIES: dict[str, Registry[Any]] = {}
_REGISTRIES_LOCK = threading.Lock()


def registry(name: str, base: Mapping[str, Any] | None = None, doc: str = "") -> Registry[Any]:
    """The process-wide registry called *name*, created on first mention.

    A module that owns a table passes *base*; a plugin that names it first gets
    the same object, and its layers sit on top once the module is imported.
    """
    with _REGISTRIES_LOCK:
        found = _REGISTRIES.get(name)
        if found is None:
            found = _REGISTRIES[name] = Registry(name)
    if base is not None:
        found.set_base(base)
    if doc:
        found.doc = doc
    return found


def registries() -> Iterable[Registry[Any]]:
    """Every registry created so far, by name."""
    return [_REGISTRIES[name] for name in sorted(_REGISTRIES)]
