"""Message production: validation, duplicate detection, capacity/backpressure."""

from __future__ import annotations

import logging

from agt.broker.queues import Message, QueueManager
from agt.exceptions import QueueFullError
from agt.persistence.repositories.broker import BrokerRepository
from agt.utils import iso_now, new_id

logger = logging.getLogger(__name__)

BACKPRESSURE_REJECT = "reject"
BACKPRESSURE_WAIT = "wait"


class Producer:
    """Validates and enqueues messages into queues / topics."""

    def __init__(self, queue_manager: QueueManager, repo: BrokerRepository, max_message_size: int) -> None:
        self.queues = queue_manager
        self.repo = repo
        self.max_message_size = max_message_size

    async def publish(
        self,
        *,
        queue: str | None = None,
        topic: str | None = None,
        payload: dict,
        durable: bool = True,
        message_id: str | None = None,
        expire_seconds: float | None = None,
        correlation_id: str | None = None,
        sender_agent_id: str | None = None,
        backpressure: str = BACKPRESSURE_REJECT,
        wait_timeout: float = 10.0,
        force: bool = False,
        visibility_timeout: float | None = None,
        max_retries: int | None = None,
    ) -> dict:
        """Publish a message; returns ``{"message_id", "duplicate"}``.

        Durable queue publishes are persisted and deduplicated by
        ``message_id``. Capacity breaches raise :class:`QueueFullError`
        (policy ``reject``) or wait for space (policy ``wait``).
        """
        if not queue and not topic:
            raise ValueError("publish requires a queue or a topic")
        self._validate_size(payload)
        final_id = message_id or new_id("msg")

        if queue:
            broker_queue = await self.queues.ensure(queue)
            if broker_queue.durable and durable and await self.repo.message_exists(final_id, queue):
                return {"message_id": final_id, "duplicate": True}
            if not force and broker_queue.depth() >= broker_queue.capacity:
                if backpressure == BACKPRESSURE_WAIT:
                    await broker_queue.wait_for_space(wait_timeout)
                else:
                    raise QueueFullError(
                        f"queue {queue!r} reached capacity {broker_queue.capacity}"
                    )
            expire_at: str | None = None
            if expire_seconds is not None:
                from datetime import UTC, datetime, timedelta

                if expire_seconds <= 0:
                    expire_at = iso_now()
                else:
                    dt = datetime.now(UTC) + timedelta(seconds=expire_seconds)
                    expire_at = dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            message = Message(
                message_id=final_id,
                queue=queue,
                payload=payload,
                durable=broker_queue.durable and durable,
                max_retries=max_retries if max_retries is not None else broker_queue.max_retries,
                expire_at=expire_at,
                correlation_id=correlation_id,
                sender_agent_id=sender_agent_id,
            )
            if message.durable:
                await self.repo.save_message(
                    message_id=message.message_id,
                    queue=queue,
                    payload=payload,
                    max_retries=message.max_retries,
                    expire_at=message.expire_at,
                )
            broker_queue.pending.append(message)
            logger.debug(
                "published %s to queue %s (depth=%d)", final_id, queue, broker_queue.depth()
            )
            return {"message_id": final_id, "duplicate": False, "queue": queue}

        # Topic-only publish is ephemeral fan-out; the caller receives an id
        # but nothing is persisted (durable delivery requires a queue).
        return {"message_id": final_id, "duplicate": False, "topic": topic}

    def _validate_size(self, payload: dict) -> None:
        import json

        size = len(json.dumps(payload, default=str).encode())
        if size > self.max_message_size:
            raise ValueError(
                f"payload size {size} exceeds broker limit {self.max_message_size}"
            )
