"""Consumer registration: named subscriptions, competing consumers, round-robin."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from agt.exceptions import BrokerError
from agt.utils import iso_now, new_id

logger = logging.getLogger(__name__)


@dataclass
class Consumer:
    consumer_tag: str
    queue_name: str
    connection_id: str
    created_at: str = field(default_factory=iso_now)
    deliveries: int = 0


class ConsumerRegistry:
    """Tracks queue consumers; multiple consumers on one queue compete."""

    def __init__(self) -> None:
        self._by_queue: dict[str, list[Consumer]] = {}
        self._by_tag: dict[str, Consumer] = {}
        self._rr_index: dict[str, int] = {}

    def register(
        self, connection_id: str, queue_name: str, consumer_tag: str | None = None
    ) -> Consumer:
        if consumer_tag and consumer_tag in self._by_tag:
            raise BrokerError(f"consumer_tag {consumer_tag!r} already registered")
        consumer = Consumer(
            consumer_tag=consumer_tag or new_id("ctag"),
            queue_name=queue_name,
            connection_id=connection_id,
        )
        self._by_queue.setdefault(queue_name, []).append(consumer)
        self._by_tag[consumer.consumer_tag] = consumer
        logger.info(
            "consumer registered: %s on queue %s (conn=%s)",
            consumer.consumer_tag,
            queue_name,
            connection_id,
        )
        return consumer

    def unregister(self, consumer_tag: str) -> bool:
        consumer = self._by_tag.pop(consumer_tag, None)
        if consumer is None:
            return False
        consumers = self._by_queue.get(consumer.queue_name, [])
        if consumer in consumers:
            consumers.remove(consumer)
        return True

    def next_consumer(self, queue_name: str) -> Consumer | None:
        """Round-robin selection among competing consumers."""
        consumers = self._by_queue.get(queue_name)
        if not consumers:
            return None
        index = self._rr_index.get(queue_name, 0)
        if index >= len(consumers):
            index = 0
        consumer = consumers[index]
        self._rr_index[queue_name] = index + 1
        return consumer

    def consumer_count(self, queue_name: str) -> int:
        return len(self._by_queue.get(queue_name, []))

    def consumers_for_connection(self, connection_id: str) -> list[Consumer]:
        return [c for c in self._by_tag.values() if c.connection_id == connection_id]

    def remove_connection(self, connection_id: str) -> list[Consumer]:
        removed = self.consumers_for_connection(connection_id)
        for consumer in removed:
            self.unregister(consumer.consumer_tag)
        if removed:
            logger.info(
                "removed %d consumers for disconnected connection %s", len(removed), connection_id
            )
        return removed

    def snapshot(self) -> list[dict]:
        return [
            {
                "consumer_tag": c.consumer_tag,
                "queue": c.queue_name,
                "connection_id": c.connection_id,
                "deliveries": c.deliveries,
                "created_at": c.created_at,
            }
            for c in self._by_tag.values()
        ]
