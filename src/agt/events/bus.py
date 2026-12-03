"""In-process event bus for runtime components.

The internal event bus and the external MPMC broker are deliberately
separate abstractions: the bus coordinates in-process components, while the
broker coordinates independent processes over Unix sockets (PRD section 7).
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
from dataclasses import dataclass, field

from agt.events.models import EventEnvelope

logger = logging.getLogger(__name__)


@dataclass
class Subscription:
    subscriber_id: str
    patterns: list[str]
    queue: asyncio.Queue[EventEnvelope]
    dropped: int = 0
    metadata: dict = field(default_factory=dict)


class EventBus:
    """Asynchronous publish/subscribe bus with bounded subscriber queues.

    A slow subscriber never blocks publishers: when its bounded queue is
    full, the oldest event is dropped and a counter is incremented.
    """

    def __init__(self, max_queue_size: int = 2048) -> None:
        self._max_queue_size = max_queue_size
        self._subs: dict[str, Subscription] = {}
        self._lock = asyncio.Lock()

    async def subscribe(
        self,
        patterns: list[str] | None = None,
        *,
        subscriber_id: str | None = None,
        metadata: dict | None = None,
    ) -> Subscription:
        sub = Subscription(
            subscriber_id=subscriber_id or f"sub_{id(object()):x}",
            patterns=patterns or ["*"],
            queue=asyncio.Queue(maxsize=self._max_queue_size),
            metadata=metadata or {},
        )
        async with self._lock:
            self._subs[sub.subscriber_id] = sub
        return sub

    async def unsubscribe(self, subscriber_id: str) -> bool:
        async with self._lock:
            return self._subs.pop(subscriber_id, None) is not None

    async def publish(self, event: EventEnvelope) -> int:
        """Fan an event out to all matching subscribers. Returns delivered count."""
        async with self._lock:
            subs = list(self._subs.values())
        delivered = 0
        for sub in subs:
            if not any(self._match(event.event_type, pattern) for pattern in sub.patterns):
                continue
            if self._offer(sub, event):
                delivered += 1
        return delivered

    @staticmethod
    def _match(event_type: str, pattern: str) -> bool:
        if pattern == "*" or pattern == event_type:
            return True
        if pattern.endswith(".*"):
            return event_type.startswith(pattern[:-1])
        return fnmatch.fnmatchcase(event_type, pattern)

    def _offer(self, sub: Subscription, event: EventEnvelope) -> bool:
        try:
            sub.queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            # Slow-consumer policy: drop oldest, then enqueue newest.
            try:
                sub.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            sub.dropped += 1
            try:
                sub.queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning(
                    "event bus queue full for subscriber %s; event %s discarded",
                    sub.subscriber_id,
                    event.event_type,
                )
            logger.warning(
                "event bus queue full for subscriber %s; oldest event dropped",
                sub.subscriber_id,
            )
            return False

    async def subscriber_ids(self) -> list[str]:
        async with self._lock:
            return list(self._subs.keys())

    async def stats(self) -> dict:
        async with self._lock:
            return {
                "subscribers": len(self._subs),
                "dropped_total": sum(s.dropped for s in self._subs.values()),
            }
