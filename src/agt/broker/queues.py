"""Broker queue primitives and management."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum

from agt.exceptions import BrokerError, NotFoundError, QueueFullError
from agt.persistence.repositories.broker import BrokerRepository
from agt.plugins import points
from agt.utils import iso_now

logger = logging.getLogger(__name__)

CREATE = points.declare("broker.queue.create", "around", "A queue is created: (name, **options) -> Queue.")
DLQ_NAME = points.declare("broker.dlq_name", "filter", "The dead-letter queue of a queue (context: queue).")

DLQ_SUFFIX = ".dlq"


class MessageState(StrEnum):
    PENDING = "pending"
    INFLIGHT = "inflight"
    ACKED = "acked"
    DEAD = "dead"
    EXPIRED = "expired"


@dataclass
class Message:
    """A broker message (durable messages mirror a row in SQLite)."""

    message_id: str
    queue: str
    payload: dict
    durable: bool = True
    state: MessageState = MessageState.PENDING
    retries: int = 0
    max_retries: int = 5
    created_at: str = field(default_factory=iso_now)
    expire_at: str | None = None
    correlation_id: str | None = None
    sender_agent_id: str | None = None

    def is_expired(self) -> bool:
        if not self.expire_at:
            return False
        return self.expire_at <= iso_now()


@dataclass
class Queue:
    name: str
    durable: bool
    capacity: int
    visibility_timeout: float
    max_retries: int
    created_at: str = field(default_factory=iso_now)
    pending: deque[Message] = field(default_factory=deque)
    _space: asyncio.Condition = field(default_factory=asyncio.Condition)

    def depth(self) -> int:
        return len(self.pending)

    async def wait_for_space(self, timeout: float | None) -> None:
        """Block until pending depth drops below capacity or timeout elapses."""
        async with self._space:
            try:
                await asyncio.wait_for(
                    self._space.wait_for(lambda: len(self.pending) < self.capacity),
                    timeout=timeout,
                )
            except TimeoutError:
                raise QueueFullError(
                    f"queue {self.name!r} is at capacity ({self.capacity})"
                ) from None

    def notify_space(self) -> None:
        async def _notify() -> None:
            async with self._space:
                self._space.notify_all()

        try:
            asyncio.get_running_loop().create_task(_notify())
        except RuntimeError:
            pass


class QueueManager:
    """Creates, inspects and restores queues; durable metadata lives in SQLite."""

    def __init__(self, repo: BrokerRepository, defaults: dict) -> None:
        self.repo = repo
        self.defaults = defaults
        self.queues: dict[str, Queue] = {}

    async def create(
        self,
        name: str,
        *,
        durable: bool = True,
        capacity: int | None = None,
        visibility_timeout: float | None = None,
        max_retries: int | None = None,
    ) -> Queue:
        if name in self.queues:
            return self.queues[name]
        return await points.call(
            CREATE,
            self._create,
            name,
            durable=durable,
            capacity=capacity,
            visibility_timeout=visibility_timeout,
            max_retries=max_retries,
        )

    async def _create(
        self,
        name: str,
        *,
        durable: bool = True,
        capacity: int | None = None,
        visibility_timeout: float | None = None,
        max_retries: int | None = None,
    ) -> Queue:
        queue = Queue(
            name=name,
            durable=durable,
            capacity=capacity or self.defaults["capacity"],
            visibility_timeout=visibility_timeout or self.defaults["visibility_timeout"],
            max_retries=max_retries if max_retries is not None else self.defaults["max_retries"],
        )
        self.queues[name] = queue
        if durable:
            await self.repo.save_queue(
                name,
                durable=True,
                capacity=queue.capacity,
                visibility_timeout=queue.visibility_timeout,
                max_retries=queue.max_retries,
            )
        logger.info("queue created: %s (durable=%s)", name, durable)
        return queue

    def get(self, name: str) -> Queue | None:
        return self.queues.get(name)

    def require(self, name: str) -> Queue:
        queue = self.queues.get(name)
        if queue is None:
            raise NotFoundError(f"queue {name!r} does not exist")
        return queue

    async def ensure(self, name: str, **kwargs) -> Queue:
        """Get or create a queue, passing creation kwargs through."""
        queue = self.queues.get(name)
        if queue is not None:
            return queue
        return await self.create(name, **kwargs)

    async def delete(self, name: str) -> None:
        queue = self.queues.pop(name, None)
        if queue and queue.durable:
            await self.repo.delete_queue(name)
        logger.info("queue deleted: %s", name)

    async def drain(self, name: str) -> int:
        queue = self.require(name)
        removed = len(queue.pending)
        queue.pending.clear()
        if queue.durable:
            removed = max(removed, await self.repo.drain_queue(name))
        queue.notify_space()
        return removed

    async def restore(self) -> int:
        """Restore durable queue metadata and pending messages after restart."""
        restored = 0
        for row in await self.repo.load_queues():
            queue = Queue(
                name=row["name"],
                durable=bool(row["durable"]),
                capacity=row["capacity"],
                visibility_timeout=row["visibility_timeout"] or self.defaults["visibility_timeout"],
                max_retries=row["max_retries"] if row["max_retries"] is not None else self.defaults["max_retries"],
                created_at=row["created_at"],
            )
            self.queues[queue.name] = queue
        for row in await self.repo.pending_messages_all():
            queue = self.queues.get(row["queue"])
            if queue is None:
                continue
            message = Message(
                message_id=row["message_id"],
                queue=row["queue"],
                payload=row["payload"],
                durable=True,
                state=MessageState.PENDING,
                retries=row["retries"],
                max_retries=row["max_retries"] if row["max_retries"] is not None else queue.max_retries,
                created_at=row["created_at"],
                expire_at=row["expire_at"],
            )
            queue.pending.append(message)
            restored += 1
        logger.info("broker restored %d durable messages across %d queues", restored, len(self.queues))
        return restored

    def snapshot(self) -> list[dict]:
        return [
            {
                "name": q.name,
                "durable": q.durable,
                "capacity": q.capacity,
                "pending": q.depth(),
                "visibility_timeout": q.visibility_timeout,
                "max_retries": q.max_retries,
                "created_at": q.created_at,
            }
            for q in self.queues.values()
        ]

    def depth(self, name: str) -> dict:
        queue = self.require(name)
        return {"pending": queue.depth(), "capacity": queue.capacity}


def dlq_name(queue_name: str) -> str:
    return points.apply(DLQ_NAME, f"{queue_name}{DLQ_SUFFIX}", queue=queue_name)


__all__ = ["DLQ_SUFFIX", "BrokerError", "Message", "MessageState", "Queue", "QueueManager", "dlq_name"]
