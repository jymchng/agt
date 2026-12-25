"""Extension points: named moments plugins observe, filter or run around.

Three shapes cover every behaviour that is not a table lookup:

``emit``/``emit_async``
    Something happened. Handlers observe; what they return is ignored.
``apply``/``apply_async``
    A value is about to be used. Each handler takes it and returns the value to
    use instead (``None`` means "unchanged"; return :data:`NONE` to mean None).
``call``
    An operation is about to run. Each handler gets ``call_next`` and may
    change the arguments, change the result, retry, or never call it at all.

A failing observer or filter is reported against its plugin and skipped, so a
broken plugin costs its own feature and not the turn. An ``around`` handler
*owns* the operation, so what it raises propagates, exactly as if the operation
had raised it. :class:`PluginVeto` always propagates.

With no handler registered each of these is one dictionary lookup.
"""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

__all__ = ["NONE", "PluginVeto", "Point", "Points", "points"]

logger = logging.getLogger(__name__)

#: Returned by a filter that wants the value to *be* ``None``.
NONE: Any = object()


class PluginVeto(Exception):
    """Raised by any handler to refuse the operation; never swallowed."""


@dataclass(frozen=True)
class Point:
    """A declared extension point, for ``agt plugins points`` and the docs."""

    name: str
    kind: str  # "event" | "filter" | "around"
    doc: str = ""


@dataclass
class _Handler:
    owner: str
    fn: Callable[..., Any]
    priority: int
    seq: int


class Points:
    """The process-wide table of extension points and their handlers."""

    def __init__(self) -> None:
        self.declared: dict[tuple[str, str], Point] = {}
        self._handlers: dict[tuple[str, str], list[_Handler]] = {}
        self._seq = 0
        #: ``(owner, where, exception)`` sink; the host records it per plugin.
        self.report: Callable[[str, str, BaseException], None] = self._log

    @staticmethod
    def _log(owner: str, where: str, exc: BaseException) -> None:
        logger.warning("plugin %s failed at %s: %s", owner, where, exc, exc_info=exc)

    def declare(self, name: str, kind: str, doc: str = "") -> str:
        """Document a point where it is fired. Returns *name*, for use as a constant."""
        if kind not in {"event", "filter", "around"}:
            raise ValueError(f"unknown point kind {kind!r}")
        self.declared[(kind, name)] = Point(name, kind, doc)
        return name

    def add(
        self, owner: str, kind: str, name: str, fn: Callable[..., Any], *, priority: int = 0
    ) -> Callable[[], None]:
        self._seq += 1
        handler = _Handler(owner, fn, priority, self._seq)
        key = (kind, name)
        # Copy-on-write: a handler that (un)registers while a point is firing
        # must not disturb the iteration in progress.
        self._handlers[key] = sorted(
            [*self._handlers.get(key, ()), handler], key=lambda item: (item.priority, item.seq)
        )

        def dispose() -> None:
            left = [item for item in self._handlers.get(key, ()) if item is not handler]
            if left:
                self._handlers[key] = left
            else:
                self._handlers.pop(key, None)

        return dispose

    def has(self, kind: str, name: str) -> bool:
        return (kind, name) in self._handlers

    def handlers(self) -> dict[tuple[str, str], list[str]]:
        """Who handles what: ``(kind, name)`` -> the owners, lowest priority first.

        Events and filters run in that order. Around handlers nest in it: the
        last owner is the outermost.
        """
        return {key: [item.owner for item in items] for key, items in list(self._handlers.items())}

    # ── events ───────────────────────────────────────────────────────────────
    def emit(self, name: str, /, **context: Any) -> None:
        for handler in self._handlers.get(("event", name), ()):
            self._run_sync(handler, name, context)

    async def emit_async(self, name: str, /, **context: Any) -> None:
        for handler in self._handlers.get(("event", name), ()):
            await self._run_async(handler, name, context)

    # ── filters ──────────────────────────────────────────────────────────────
    def apply[T](self, name: str, value: T, /, **context: Any) -> T:
        for handler in self._handlers.get(("filter", name), ()):
            result = self._run_sync(handler, name, context, value)
            if result is not None:
                value = None if result is NONE else result  # ty: ignore[invalid-assignment]
        return value

    async def apply_async[T](self, name: str, value: T, /, **context: Any) -> T:
        for handler in self._handlers.get(("filter", name), ()):
            result = await self._run_async(handler, name, context, value)
            if result is not None:
                value = None if result is NONE else result  # ty: ignore[invalid-assignment]
        return value

    # ── around ───────────────────────────────────────────────────────────────
    def call(self, name: str, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        """Run ``fn`` through every around handler; the highest priority is outermost.

        Works for sync, ``async`` and async-generator operations alike: the
        chain returns whatever the outermost callable returns, and the caller
        awaits or iterates it as it would have done with ``fn``'s own result.
        """
        chain = fn
        for handler in self._handlers.get(("around", name), ()):
            chain = functools.partial(handler.fn, chain)
        return chain(*args, **kwargs)

    # ── running one handler ──────────────────────────────────────────────────
    def _run_sync(self, handler: _Handler, name: str, context: dict[str, Any], *args: Any) -> Any:
        try:
            result = handler.fn(*args, **context)
            if inspect.iscoroutine(result):
                result.close()
                raise TypeError(f"{name} is a synchronous point; its handler must not be async")
            return result
        except PluginVeto:
            raise
        except Exception as exc:
            self.report(handler.owner, name, exc)
            return None

    async def _run_async(self, handler: _Handler, name: str, context: dict[str, Any], *args: Any) -> Any:
        try:
            result = handler.fn(*args, **context)
            return await result if inspect.isawaitable(result) else result
        except PluginVeto:
            raise
        except Exception as exc:
            self.report(handler.owner, name, exc)
            return None


#: The process-wide instance every seam in agt fires through.
points = Points()
