"""Coverage for dead-letter handling (``broker.dead_letter``)."""

from __future__ import annotations

from agt.broker.dead_letter import DeadLetterHandler
from agt.broker.queues import Message


def _message(queue="jobs", payload=None):
    return Message(
        message_id="msg_1",
        queue=queue,
        payload=payload if payload is not None else {"task": "work"},
        retries=4,
        max_retries=3,
        created_at="2026-12-06T00:00:00.000Z",
    )


async def test_dead_letter_publishes_durably_to_the_dlq():
    calls = []

    async def publish(**kwargs):
        calls.append(kwargs)
        return {"message_id": "dlq_1", "queue": kwargs["queue"]}

    handler = DeadLetterHandler(publish)
    result = await handler.dead_letter(_message(), "exhausted retries")
    assert result == {"message_id": "dlq_1", "queue": "jobs.dlq"}
    assert calls == [
        {
            "queue": "jobs.dlq",
            "payload": {
                "original_queue": "jobs",
                "message_id": "msg_1",
                "payload": {"task": "work"},
                "retries": 4,
                "reason": "exhausted retries",
                "created_at": "2026-12-06T00:00:00.000Z",
            },
            "durable": True,
            "force": True,
        }
    ]


async def test_dead_letter_emits_an_event():
    emitted = []

    async def publish(**kwargs):
        return {}

    async def emit(event_type, **kwargs):
        emitted.append((event_type, kwargs))
        return True

    handler = DeadLetterHandler(publish, emit)
    await handler.dead_letter(_message(), "boom")
    assert emitted == [
        (
            "broker.dead_lettered",
            {
                "session_id": None,
                "agent_id": None,
                "queue": "jobs.dlq",
                "original_queue": "jobs",
                "message_id": "msg_1",
                "reason": "boom",
            },
        )
    ]


async def test_a_failing_emitter_does_not_lose_the_dead_letter():
    async def publish(**kwargs):
        return {"ok": True}

    async def emit(event_type, **kwargs):
        raise RuntimeError("dispatcher down")

    handler = DeadLetterHandler(publish, emit)
    assert await handler.dead_letter(_message(), "boom") == {"ok": True}
