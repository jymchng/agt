"""Acknowledgement tracking, visibility timeouts and redelivery."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from agt.broker.consumers import Consumer
from agt.broker.queues import Message
from agt.persistence.repositories.broker import BrokerRepository
from agt.utils import iso_now, new_id

logger = logging.getLogger(__name__)


@dataclass
class Delivery:
    delivery_id: str
    message: Message
    consumer: Consumer
    delivered_at: str = field(default_factory=iso_now)
    expires_at: float = 0.0


class AckManager:
    """Tracks in-flight deliveries and enforces at-least-once semantics.

    Durable messages remain recoverable (persisted in ``inflight`` state)
    until they are acknowledged or expire according to policy. Exactly-once
    delivery is explicitly NOT provided; consumers deduplicate using the
    stable ``message_id``.
    """

    def __init__(self, repo: BrokerRepository) -> None:
        self.repo = repo
        self.inflight: dict[str, Delivery] = {}

    async def start_delivery(self, message: Message, consumer: Consumer, visibility_timeout: float) -> Delivery:
        loop = asyncio.get_running_loop()
        delivery = Delivery(
            delivery_id=new_id("dlv"),
            message=message,
            consumer=consumer,
            expires_at=loop.time() + visibility_timeout,
        )
        message.state = message.state.__class__.INFLIGHT
        self.inflight[delivery.delivery_id] = delivery
        consumer.deliveries += 1
        if message.durable:
            await self.repo.update_message(
                message.message_id, message.queue, state="inflight"
            )
        return delivery

    async def ack(self, delivery_id: str) -> bool:
        delivery = self.inflight.pop(delivery_id, None)
        if delivery is None:
            return False
        if delivery.message.durable:
            await self.repo.delete_message(delivery.message.message_id, delivery.message.queue)
        delivery.message.state = delivery.message.state.__class__.ACKED
        return True

    async def release(
        self, delivery_id: str, *, increment_retry: bool = True
    ) -> tuple[Message, bool]:
        """Return a message to pending state; returns (message, requeued).

        The caller decides whether the message must be dead-lettered based
        on its retry count.
        """
        delivery = self.inflight.pop(delivery_id, None)
        if delivery is None:
            raise KeyError(delivery_id)
        message = delivery.message
        if increment_retry:
            message.retries += 1
        message.state = message.state.__class__.PENDING
        if message.durable:
            await self.repo.update_message(
                message.message_id,
                message.queue,
                state="pending",
                retries=message.retries,
            )
        return message, True

    async def abandon(self, delivery_id: str) -> Message | None:
        """Mark inflight message dead without redelivery (dead-letter path)."""
        delivery = self.inflight.pop(delivery_id, None)
        if delivery is None:
            return None
        message = delivery.message
        message.state = message.state.__class__.DEAD
        if message.durable:
            await self.repo.update_message(
                message.message_id, message.queue, state="dead"
            )
        return message

    def forget(self, message: Message) -> None:
        """Drop the in-flight record of a hand-over that failed half-way."""
        for delivery_id in [key for key, item in self.inflight.items() if item.message is message]:
            del self.inflight[delivery_id]

    def expired_deliveries(self, now: float) -> list[Delivery]:
        return [d for d in self.inflight.values() if d.expires_at <= now]

    def inflight_for_connection(self, connection_id: str) -> list[Delivery]:
        return [d for d in self.inflight.values() if d.consumer.connection_id == connection_id]

    def inflight_count(self) -> int:
        return len(self.inflight)
