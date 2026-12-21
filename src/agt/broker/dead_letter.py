"""Dead-letter queue handling."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Protocol

from agt.broker.queues import Message, dlq_name
from agt.utils import truncate

logger = logging.getLogger(__name__)


class DeadLetterEmitter(Protocol):
    """Emit one dead-letter event; :meth:`EventDispatcher.emit` satisfies it."""

    def __call__(
        self,
        event_type: str,
        *,
        session_id: str | None = None,
        agent_id: str | None = None,
        **payload: object,
    ) -> Awaitable[object]: ...


class DeadLetterHandler:
    """Moves exhausted messages to ``<queue>.dlq`` (always durable)."""

    def __init__(self, publish_to_queue: Callable[..., Awaitable[dict]], emitter: DeadLetterEmitter | None = None) -> None:
        self._publish = publish_to_queue
        self._emitter = emitter

    async def dead_letter(self, message: Message, reason: str) -> dict:
        target = dlq_name(message.queue)
        result = await self._publish(
            queue=target,
            payload={
                "original_queue": message.queue,
                "message_id": message.message_id,
                "payload": message.payload,
                "retries": message.retries,
                "reason": reason,
                "created_at": message.created_at,
            },
            durable=True,
            force=True,
        )
        logger.warning(
            "message %s dead-lettered to %s (reason=%s)",
            message.message_id,
            target,
            truncate(reason, 300),
        )
        if self._emitter is not None:
            try:
                await self._emitter(
                    "broker.dead_lettered",
                    session_id=None,
                    agent_id=None,
                    queue=target,
                    original_queue=message.queue,
                    message_id=message.message_id,
                    reason=reason,
                )
            except Exception:
                logger.debug("dead-letter event emission failed", exc_info=True)
        return result
