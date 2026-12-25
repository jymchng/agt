"""The MPMC message broker coordinating queues, consumers, topics and durability.

Delivery semantics (PRD section 6.5):

* Durable messages provide **at-least-once** delivery and remain recoverable
  until acknowledged or expired by policy.
* Duplicate delivery is possible and documented; consumers deduplicate with
  the stable ``message_id``. Exactly-once is explicitly not claimed.
* Topic subscriptions are ephemeral fan-out; durable delivery requires a
  named queue with competing consumers.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from agt.broker.acknowledgements import AckManager
from agt.broker.consumers import Consumer, ConsumerRegistry
from agt.broker.dead_letter import DeadLetterEmitter, DeadLetterHandler
from agt.broker.producers import Producer
from agt.broker.queues import Message, MessageState, Queue, QueueManager, dlq_name
from agt.broker.router import Router
from agt.config.models import BrokerSection
from agt.exceptions import BrokerError, NotFoundError
from agt.ipc.connection import Connection
from agt.ipc.messages import new_frame
from agt.ipc.protocol import PUSH_DELIVER
from agt.persistence.repositories.broker import BrokerRepository
from agt.plugins import build, points
from agt.utils import iso_now

logger = logging.getLogger(__name__)

PUBLISH = points.declare("broker.publish", "around", "A message is published: the keywords of Broker.publish.")
DELIVER = points.declare(
    "broker.deliver",
    "around",
    "A message is handed to a consumer: (message, consumer, connection, queue) -> bool; False requeues it.",
)
SELECT = points.declare(
    "broker.select_consumer", "around", "Which consumer gets the next message: (queue_name) -> Consumer | None."
)
FANOUT = points.declare(
    "broker.fanout", "around", "A topic message goes to its subscribers: (topic, message_id, payload, sender)."
)
SETTLE = points.declare(
    "broker.settle", "around", "A delivery is settled: ('ack' | 'nack' | 'reject', delivery_id, **options)."
)
EXHAUSTED = points.declare(
    "broker.exhausted", "filter", "Is a message out of retries, so it is dead-lettered (context: message)."
)


def _iso_in(seconds: float) -> str:
    dt = datetime.now(UTC) + timedelta(seconds=seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Broker:
    """Owns all messaging state; runs inside the runtime daemon process."""

    def __init__(
        self,
        settings: BrokerSection,
        repo: BrokerRepository,
        *,
        connection_provider: Callable[[str], Connection | None] | None = None,
        event_emitter: DeadLetterEmitter | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.queues = build(
            "broker.queues",
            QueueManager,
            repo,
            {
                "capacity": settings.default_queue_capacity,
                "visibility_timeout": settings.default_visibility_timeout,
                "max_retries": settings.max_retries,
            },
        )
        self.producer = build("broker.producer", Producer, self.queues, repo, settings.max_message_size)
        self.consumers = build("broker.consumers", ConsumerRegistry)
        self.router = build("broker.router", Router)
        self.acks = build("broker.acks", AckManager, repo)
        self.dead_letter = build("broker.dead_letter", DeadLetterHandler, self.publish, event_emitter)
        self._connection_provider = connection_provider or (lambda _cid: None)
        self._sweep_task: asyncio.Task | None = None
        self._running = False
        self.stats_counters = {
            "published": 0,
            "delivered": 0,
            "acked": 0,
            "redelivered": 0,
            "dead_lettered": 0,
        }

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        await self.queues.restore()
        self._running = True
        self._sweep_task = asyncio.get_running_loop().create_task(self._sweep_loop())
        logger.info("broker started (%d queues restored)", len(self.queues.queues))

    async def stop(self) -> None:
        self._running = False
        if self._sweep_task is not None:
            self._sweep_task.cancel()
            try:
                await self._sweep_task
            except asyncio.CancelledError:
                pass
            self._sweep_task = None
        logger.info("broker stopped")

    # ------------------------------------------------------------ publishing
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
        backpressure: str = "reject",
        wait_timeout: float = 10.0,
        force: bool = False,
    ) -> dict:
        """Publish a message to a queue (durable) and/or a topic (fan-out)."""
        return await points.call(
            PUBLISH,
            self._publish,
            queue=queue,
            topic=topic,
            payload=payload,
            durable=durable,
            message_id=message_id,
            expire_seconds=expire_seconds,
            correlation_id=correlation_id,
            sender_agent_id=sender_agent_id,
            backpressure=backpressure,
            wait_timeout=wait_timeout,
            force=force,
        )

    async def _publish(
        self, *, payload: dict, sender_agent_id: str | None = None, **options: Any
    ) -> dict:
        result = await self.producer.publish(payload=payload, sender_agent_id=sender_agent_id, **options)
        self.stats_counters["published"] += 1
        queue_name = result.get("queue")
        if queue_name and not result.get("duplicate"):
            await self.try_deliver(queue_name)
        topic_name = result.get("topic")
        if topic_name:
            points.call(
                FANOUT, self._fanout_topic, topic_name, result["message_id"], payload, sender_agent_id
            )
        return result

    def _fanout_topic(
        self, topic: str, message_id: str, payload: dict, sender: str | None
    ) -> int:
        delivered = 0
        subs = (
            self.router.all_subscriptions()
            if topic == "*"
            else self.router.subscribers(topic)
        )
        for sub in subs:
            conn = self._connection_provider(sub.connection_id)
            if conn is None or conn.closed:
                continue
            frame = new_frame(
                "broker.message",
                {
                    "topic": topic,
                    "message_id": message_id,
                    "sender_agent_id": sender,
                    "payload": payload,
                },
            )
            if conn.send_event(frame):
                delivered += 1
        return delivered

    # ------------------------------------------------------------ consuming
    async def subscribe_queue(
        self, conn: Connection, queue_name: str, consumer_tag: str | None = None
    ) -> dict:
        await self.queues.ensure(queue_name)
        consumer = self.consumers.register(conn.connection_id, queue_name, consumer_tag)
        await self.try_deliver(queue_name)
        return {"consumer_tag": consumer.consumer_tag, "queue": queue_name}

    async def unsubscribe_queue(self, consumer_tag: str) -> dict:
        if not self.consumers.unregister(consumer_tag):
            raise NotFoundError(f"consumer_tag {consumer_tag!r} not registered")
        return {"consumer_tag": consumer_tag}

    def subscribe_topic(self, conn: Connection, pattern: str) -> dict:
        sub = self.router.subscribe(conn.connection_id, pattern)
        return {"subscription_id": sub.subscription_id, "pattern": pattern}

    def unsubscribe_topic(self, subscription_id: str) -> dict:
        if not self.router.unsubscribe(subscription_id):
            raise NotFoundError(f"subscription {subscription_id!r} not found")
        return {"subscription_id": subscription_id}

    # ------------------------------------------------------------ delivery
    async def try_deliver(self, queue_name: str) -> int:
        """Dispatch pending messages to competing consumers (round-robin).

        Returns the number of messages handed to consumers. Messages whose
        target connection overflows are requeued with a retry increment.
        """
        delivered = 0
        while True:
            queue = self.queues.get(queue_name)
            if queue is None or not queue.pending:
                break
            message = queue.pending[0]
            if message.is_expired():
                queue.pending.popleft()
                await self._expire_message(message)
                continue
            consumer = points.call(SELECT, self.consumers.next_consumer, queue_name)
            if consumer is None:
                break
            conn = self._connection_provider(consumer.connection_id)
            if conn is None or conn.closed:
                self.consumers.unregister(consumer.consumer_tag)
                continue
            queue.pending.popleft()
            try:
                sent = await points.call(DELIVER, self._deliver, message, consumer, conn, queue)
            except Exception:
                # The message left the queue and nothing holds it any more.
                self.acks.forget(message)
                queue.pending.appendleft(message)
                raise
            if not sent:
                # _requeue counts the redelivery (or the dead letter); counting
                # it here too incremented the stat twice for one failed send.
                await self._requeue(message, increment=True)
                break
            delivered += 1
            self.stats_counters["delivered"] += 1
        return delivered

    async def _deliver(self, message: Message, consumer: Consumer, conn: Connection, queue: Queue) -> bool:
        """Mark *message* in flight and push it; False when the connection overflows."""
        delivery = await self.acks.start_delivery(
            message, consumer, queue.visibility_timeout
        )
        frame = new_frame(
            PUSH_DELIVER,
            {
                "delivery_id": delivery.delivery_id,
                "queue": message.queue,
                "consumer_tag": consumer.consumer_tag,
                "message": {
                    "message_id": message.message_id,
                    "payload": message.payload,
                    "correlation_id": message.correlation_id,
                    "sender_agent_id": message.sender_agent_id,
                    "created_at": message.created_at,
                    "retries": message.retries,
                    "durable": message.durable,
                },
            },
        )
        return conn.send(frame)

    async def _requeue(self, message: Message, *, increment: bool) -> bool:
        """Return a message to pending (or dead-letter when exhausted)."""
        if increment:
            message.retries += 1
        if points.apply(EXHAUSTED, message.retries > message.max_retries, message=message):
            message.state = MessageState.DEAD
            await self.dead_letter.dead_letter(message, "max retries exceeded")
            self.stats_counters["dead_lettered"] += 1
            dlq = dlq_name(message.queue)
            if self.queues.get(dlq):
                await self.try_deliver(dlq)
            return False
        message.state = MessageState.PENDING
        if message.durable:
            await self.repo.update_message(
                message.message_id, message.queue, state="pending", retries=message.retries
            )
        queue = self.queues.get(message.queue)
        if queue is not None:
            queue.pending.appendleft(message)
        self.stats_counters["redelivered"] += 1
        return True

    # ------------------------------------------------------------ ack paths
    async def ack(self, delivery_id: str) -> dict:
        return await self._settle("ack", delivery_id)

    async def nack(self, delivery_id: str, *, requeue: bool = True) -> dict:
        return await self._settle("nack", delivery_id, requeue=requeue)

    async def reject(self, delivery_id: str, reason: str = "") -> dict:
        return await self._settle("reject", delivery_id, reason=reason)

    async def _settle(self, action: str, delivery_id: str, **options: Any) -> dict:
        def settle(action: str, delivery_id: str, **options: Any) -> Any:
            return {"ack": self._ack, "nack": self._nack, "reject": self._reject}[action](delivery_id, **options)

        return await points.call(SETTLE, settle, action, delivery_id, **options)

    async def _ack(self, delivery_id: str) -> dict:
        ok = await self.acks.ack(delivery_id)
        if not ok:
            raise NotFoundError(f"delivery {delivery_id!r} not in flight")
        self.stats_counters["acked"] += 1
        for queue in self.queues.queues.values():
            queue.notify_space()
        return {"delivery_id": delivery_id, "acked": True}

    async def _nack(self, delivery_id: str, *, requeue: bool = True) -> dict:
        delivery = self.acks.inflight.pop(delivery_id, None)
        if delivery is None:
            raise NotFoundError(f"delivery {delivery_id!r} not in flight")
        message = delivery.message
        if not requeue:
            message.state = MessageState.DEAD
            if message.durable:
                await self.repo.update_message(
                    message.message_id, message.queue, state="dead"
                )
            await self.dead_letter.dead_letter(message, "negative acknowledgement")
            self.stats_counters["dead_lettered"] += 1
            return {"delivery_id": delivery_id, "requeued": False}
        requeued = await self._requeue(message, increment=True)
        if requeued:
            await self.try_deliver(message.queue)
        return {"delivery_id": delivery_id, "requeued": requeued}

    async def _reject(self, delivery_id: str, *, reason: str = "") -> dict:
        message = await self.acks.abandon(delivery_id)
        if message is None:
            raise NotFoundError(f"delivery {delivery_id!r} not in flight")
        result = await self.dead_letter.dead_letter(message, reason or "rejected")
        self.stats_counters["dead_lettered"] += 1
        dlq = dlq_name(message.queue)
        if self.queues.get(dlq):
            await self.try_deliver(dlq)
        return {
            "delivery_id": delivery_id,
            "dead_lettered": True,
            "dlq_message_id": result.get("message_id"),
        }

    # ------------------------------------------------------------ disconnect
    def on_connection_closed(self, connection_id: str) -> int:
        """Requeue everything a disconnected consumer had in flight.

        Disconnection redelivery does not count against the retry budget;
        visibility-timeout and NACK redeliveries do.
        """
        self.consumers.remove_connection(connection_id)
        self.router.remove_connection(connection_id)
        requeued = 0
        for delivery in self.acks.inflight_for_connection(connection_id):
            delivery_id = delivery.delivery_id
            asyncio.get_running_loop().create_task(self._redeliver_after_disconnect(delivery_id))
            requeued += 1
        if requeued:
            logger.info("requeued %d in-flight deliveries after disconnect", requeued)
        return requeued

    async def _redeliver_after_disconnect(self, delivery_id: str) -> None:
        try:
            message, _ = await self.acks.release(delivery_id, increment_retry=False)
        except KeyError:
            return
        except Exception:
            logger.debug("redelivery after disconnect aborted for %s", delivery_id)
            return
        queue = self.queues.get(message.queue)
        if queue is not None:
            queue.pending.appendleft(message)
            await self.try_deliver(message.queue)
        self.stats_counters["redelivered"] += 1

    # ------------------------------------------------------------ sweeps
    async def _expire_message(self, message: Message) -> None:
        message.state = MessageState.EXPIRED
        if message.durable:
            await self.repo.update_message(
                message.message_id, message.queue, state="expired"
            )
        logger.info("message %s expired", message.message_id)

    async def _sweep_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self.settings.sweep_interval)
            try:
                await self.sweep()
            except Exception:
                logger.exception("broker sweep failed")

    async def sweep(self) -> None:
        """Redeliver visibility-timeout expirations and drop expired messages."""
        loop = asyncio.get_running_loop()
        now = loop.time()
        for delivery in self.acks.expired_deliveries(now):
            delivery_id = delivery.delivery_id
            logger.info("visibility timeout for delivery %s", delivery_id)
            try:
                message, _ = await self.acks.release(delivery_id, increment_retry=True)
            except KeyError:
                continue
            await self._requeue(message, increment=False)
            await self.try_deliver(message.queue)
        for queue in list(self.queues.queues.values()):
            expired = [m for m in queue.pending if m.is_expired()]
            for message in expired:
                queue.pending.remove(message)
                await self._expire_message(message)

    # ------------------------------------------------------------ inspection
    def status(self) -> dict:
        return {
            "running": self._running,
            "queues": len(self.queues.queues),
            "consumers": len(self.consumers._by_tag),
            "topic_subscriptions": self.router.subscription_count(),
            "inflight": self.acks.inflight_count(),
            **self.stats_counters,
        }

    def queue_inspect(self, name: str) -> dict:
        queue = self.queues.require(name)
        info = self.queues.depth(name)
        info.update(
            {
                "name": queue.name,
                "durable": queue.durable,
                "consumers": self.consumers.consumer_count(name),
                "max_retries": queue.max_retries,
                "visibility_timeout": queue.visibility_timeout,
            }
        )
        return info

    def list_queues(self) -> list[dict]:
        return self.queues.snapshot()

    def require_running(self) -> None:
        if not self._running:
            raise BrokerError("broker is not running")


_ = iso_now  # re-exported for tests
