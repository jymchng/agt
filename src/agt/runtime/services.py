"""Background services plugins run inside the daemon.

A service is ``async def service(runtime)`` in the ``runtime.services`` table. It
starts once the runtime serves clients, is cancelled before anything it could be
using is stopped, and follows the table: a plugin loaded or unloaded while the
daemon runs starts and stops its services with it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from agt.persistence.plugin_data import apply_plugin_migrations
from agt.plugins import host, points, registry

__all__ = ["SERVICES", "ServiceRunner"]

logger = logging.getLogger(__name__)

Service = Callable[[Any], Awaitable[None]]

SERVICES = registry(
    "runtime.services", {}, "Background services of the daemon: name -> ``async def service(runtime)``."
)
RUN = points.declare("runtime.service", "around", "One service runs, start to end: (service, runtime, name).")


class ServiceRunner:
    """Keeps one task per entry of :data:`SERVICES` while the runtime runs."""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self._running: dict[str, tuple[Service, asyncio.Task[None]]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._unsubscribe: Callable[[], None] | None = None

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._unsubscribe = SERVICES.on_change(self._changed)
        self._reconcile()

    async def stop(self, grace: float = 5.0) -> None:
        self._loop = None
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        tasks = [task for _, task in self._running.values()]
        self._running.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            # Bounded: a service that swallows its cancellation must not hold a
            # shutdown open.
            await asyncio.wait(tasks, timeout=grace)

    def names(self) -> list[str]:
        """The services running now."""
        return [name for name, (_, task) in self._running.items() if not task.done()]

    def _changed(self) -> None:
        # A reload unloads and loads in one go: reconciling on the next turn of
        # the loop sees the outcome instead of every step. The change may also
        # come from another thread.
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._reconcile)

    def _reconcile(self) -> None:
        if self._loop is None:
            return
        wanted = dict(SERVICES)
        for name, (service, task) in list(self._running.items()):
            if wanted.get(name) is not service:
                task.cancel()
                del self._running[name]
        for name, service in wanted.items():
            if name not in self._running:
                self._running[name] = (service, self._loop.create_task(self._run(name, service)))

    async def _run(self, name: str, service: Service) -> None:
        """A service that fails costs its own feature, never the daemon."""
        owner = SERVICES.owners(name)[-1]
        logger.info("service %s started (%s)", name, owner)
        try:
            # A plugin loaded into a running daemon brings its tables with it.
            await apply_plugin_migrations(self.runtime.db)
            await points.call(RUN, _serve, service, self.runtime, name)
        except Exception as exc:
            host.report(owner, f"runtime.services[{name}]", exc)


async def _serve(service: Service, runtime: Any, name: str) -> None:
    await service(runtime)
