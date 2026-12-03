"""Background scheduler: periodically dispatches ready, unassigned tasks."""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)


class TaskScheduler:
    """Sweeps for ready-but-unassigned tasks and assigns them to idle agents.

    Independent agents already execute concurrently; this loop only makes
    sure nothing actionable is left waiting (PRD 9.3).
    """

    def __init__(self, tasks, agents, interval: float = 2.0) -> None:
        self.tasks = tasks
        self.agents = agents
        self.interval = interval
        self._task: asyncio.Task | None = None
        self._running = False
        self._rr_index = 0

    def start(self) -> None:
        self._running = True
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.sweep()
            except Exception:
                logger.exception("task scheduler sweep failed")
            await asyncio.sleep(self.interval)

    async def sweep(self) -> int:
        """Assign ready tasks without an agent; returns number assigned."""
        assigned = 0
        ready = await self.tasks.list_all(status="ready")
        for row in ready:
            if row.get("agent_id"):
                continue
            idle = [
                agent
                for agent in await self.agents.list(session_id=row["session_id"])
                if agent["status"] == "idle"
            ]
            if not idle:
                continue
            agent = idle[self._rr_index % len(idle)]
            self._rr_index += 1
            await self.tasks.assign(row["id"], agent["id"])
            assigned += 1
        if assigned:
            logger.info("scheduler assigned %d ready task(s)", assigned)
        return assigned
