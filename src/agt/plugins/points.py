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
had raised it; :meth:`Points.raised_by` tells whose it was. :class:`PluginVeto`
always propagates.

With no handler registered each of these is one dictionary lookup.
"""

from __future__ import annotations

import contextlib
import functools
import inspect
import logging
import threading
from collections.abc import Callable, Iterable
from typing import Any

__all__ = ["NONE", "PluginVeto", "Point", "Points", "points"]

logger = logging.getLogger(__name__)

#: On an exception that passed around chains: point -> the plugin it started in, or None.
_RAISED_BY = "__agt_raised_by__"

#: Returned by a filter that wants the value to *be* ``None``.
NONE: Any = object()


class PluginVeto(Exception):
    """Raised by any handler to refuse the operation; never swallowed."""


# Plain classes: every agt process pays for generating a dataclass when it starts.
class Point:
    """A declared extension point, for ``agt plugins points`` and the docs."""

    def __init__(self, name: str, kind: str, doc: str = "") -> None:
        self.name = name
        self.kind = kind  # "event" | "filter" | "around"
        self.doc = doc


class _Handler:
    def __init__(self, owner: str, fn: Callable[..., Any], priority: int, seq: int) -> None:
        self.owner = owner
        self.fn = fn
        self.priority = priority
        self.seq = seq


class Points:
    """The process-wide table of extension points and their handlers."""

    def __init__(self) -> None:
        self.declared: dict[tuple[str, str], Point] = {}
        self._handlers: dict[tuple[str, str], list[_Handler]] = {}
        self._seq = 0
        #: For changes only; firing a point reads one list, which is never changed.
        self._lock = threading.Lock()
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
        key = (kind, name)
        with self._lock:
            self._seq += 1
            handler = _Handler(owner, fn, priority, self._seq)
            # Copy-on-write: a handler that (un)registers while a point is firing
            # must not disturb the iteration in progress.
            self._handlers[key] = sorted(
                [*self._handlers.get(key, ()), handler], key=lambda item: (item.priority, item.seq)
            )

        def dispose() -> None:
            with self._lock:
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
        handlers = self._handlers.get(("around", name))
        if not handlers:
            return fn(*args, **kwargs)
        return self._chain(name, handlers, None, fn)(*args, **kwargs)

    def call_checked(
        self, name: str, check: Callable[[Any], Any], fn: Callable[..., Any], /, *args: Any, **kwargs: Any
    ) -> Any:
        """:meth:`call` for an answer that has to be of a kind.

        ``check(answer) -> answer`` runs on what ``fn`` and each handler return.
        What it raises counts as raised by the handler that gave the answer.
        """
        return self._chain(name, self._handlers.get(("around", name), ()), check, fn)(*args, **kwargs)

    @staticmethod
    def raised_by(exc: BaseException, name: str) -> str | None:
        """The plugin whose handler around *name* raised *exc*, or None when the operation did.

        An error that a handler only let through stays its origin's. Not known
        for what an async generator raises while it is iterated.
        """
        return getattr(exc, _RAISED_BY, {}).get(name)

    def _chain(
        self,
        name: str,
        handlers: Iterable[_Handler],
        check: Callable[[Any], Any] | None,
        fn: Callable[..., Any],
    ) -> Callable[..., Any]:
        chain = functools.partial(self._step, (name, None), check, fn)
        for handler in handlers:
            link = functools.partial(handler.fn, chain)
            chain = functools.partial(self._step, (name, handler.owner), check, link)
        return chain

    def _step(
        self,
        source: tuple[str, str | None],
        check: Callable[[Any], Any] | None,
        fn: Callable[..., Any],
        /,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """One link of a chain: the innermost link an error passes signs it."""
        try:
            result = fn(*args, **kwargs)
            if inspect.iscoroutine(result):
                return self._finish_step(source, check, result)
            return result if check is None else check(result)
        except Exception as exc:
            _sign(exc, *source)
            raise

    @staticmethod
    async def _finish_step(
        source: tuple[str, str | None], check: Callable[[Any], Any] | None, running: Any
    ) -> Any:
        try:
            result = await running
            return result if check is None else check(result)
        except Exception as exc:
            _sign(exc, *source)
            raise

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
        except (Exception, SystemExit) as exc:  # exiting is not a handler's to decide
            self.report(handler.owner, name, exc)
            return None

    async def _run_async(self, handler: _Handler, name: str, context: dict[str, Any], *args: Any) -> Any:
        try:
            result = handler.fn(*args, **context)
            return await result if inspect.isawaitable(result) else result
        except PluginVeto:
            raise
        except (Exception, SystemExit) as exc:  # exiting is not a handler's to decide
            self.report(handler.owner, name, exc)
            return None


def _sign(exc: Exception, name: str, owner: str | None) -> None:
    signed = getattr(exc, _RAISED_BY, {})
    if name not in signed:
        with contextlib.suppress(AttributeError):  # an exception that takes no attributes
            setattr(exc, _RAISED_BY, {**signed, name: owner})


#: The process-wide instance every seam in agt fires through.
points = Points()
