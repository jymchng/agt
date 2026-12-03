"""Broker integration tests over real Unix sockets (PRD 25.2)."""

from __future__ import annotations

import asyncio

import pytest

from agt.ipc.client import RuntimeClient
from tests.fixtures.conftest import wait_for


async def connect(runtime) -> RuntimeClient:
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    return client


class Collector:
    def __init__(self) -> None:
        self.items: list[dict] = []
        self.event = asyncio.Event()

    def add(self, payload: dict) -> None:
        self.items.append(payload)
        self.event.set()

    async def wait(self, count: int, timeout: float = 5.0) -> list[dict]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while len(self.items) < count:
            if loop.time() > deadline:
                raise TimeoutError(f"expected {count} deliveries, got {len(self.items)}")
            await asyncio.sleep(0.05)
        return self.items


@pytest.fixture()
async def producer(runtime):
    client = await connect(runtime)
    yield client
    await client.close()


@pytest.fixture()
async def consumer(runtime):
    client = await connect(runtime)
    yield client
    await client.close()


async def test_point_to_point_delivery_and_ack(runtime, producer, consumer):
    await consumer.request("broker.subscribe_queue", {"queue": "jobs"})
    collector = Collector()
    consumer.on_push("broker.deliver", lambda frame: collector.add(frame.payload))
    await producer.request("broker.publish", {"queue": "jobs", "payload": {"n": 1}})
    deliveries = await collector.wait(1)
    await consumer.request("broker.ack", {"delivery_id": deliveries[0]["delivery_id"]})
    status = await producer.request("broker.status", {})
    assert status["acked"] >= 1


async def test_competing_consumers_exact_once_each(runtime, producer):
    consumer_a = await connect(runtime)
    consumer_b = await connect(runtime)
    pending_a: list = []
    pending_b: list = []

    def on_a(frame):
        pending_a.append(frame.payload)

    def on_b(frame):
        pending_b.append(frame.payload)

    consumer_a.on_push("broker.deliver", on_a)
    consumer_b.on_push("broker.deliver", on_b)
    await consumer_a.request("broker.subscribe_queue", {"queue": "shared"})
    await consumer_b.request("broker.subscribe_queue", {"queue": "shared"})
    for i in range(10):
        await producer.request("broker.publish", {"queue": "shared", "payload": {"i": i}})

    async def drain(consumer, pending):
        while pending:
            delivery = pending.pop(0)
            await consumer.request("broker.ack", {"delivery_id": delivery["delivery_id"]})

    deadline = asyncio.get_running_loop().time() + 3.0
    while len(pending_a) + len(pending_b) < 10 and asyncio.get_running_loop().time() < deadline:
        await drain(consumer_a, list(pending_a))
        await drain(consumer_b, list(pending_b))
        await asyncio.sleep(0.05)
    await drain(consumer_a, list(pending_a))
    await drain(consumer_b, list(pending_b))

    total = len(pending_a) + len(pending_b)
    assert total == 10, f"expected exactly 10 deliveries, saw {total}"
    ids_a = {d["message"]["message_id"] for d in pending_a}
    ids_b = {d["message"]["message_id"] for d in pending_b}
    assert not ids_a & ids_b  # each message delivered to exactly one competitor
    await consumer_a.close()
    await consumer_b.close()


async def test_pubsub_topic_fanout(runtime, producer, consumer):
    sub_client = await connect(runtime)
    seen = Collector()
    sub_client.on_push("broker.message", lambda frame: seen.add(frame.payload))
    result = await sub_client.request("broker.subscribe_topic", {"pattern": "agent.*"})
    assert result["pattern"] == "agent.*"
    await producer.request("broker.publish", {"topic": "agent.progress", "payload": {"p": 1}})
    await producer.request("broker.publish", {"topic": "task.progress", "payload": {"p": 2}})
    await asyncio.sleep(0.4)
    topics = [payload["topic"] for payload in seen.items]
    assert topics == ["agent.progress"]
    await sub_client.close()


async def test_broadcast_to_all_subscribers(runtime, producer):
    subs = [await connect(runtime) for _ in range(2)]
    collectors = []
    for sub in subs:
        collector = Collector()
        sub.on_push("broker.message", lambda frame, c=collector: c.add(frame.payload))
        await sub.request("broker.subscribe_topic", {"pattern": "news"})
        collectors.append(collector)
    await producer.request("broker.publish", {"topic": "*", "payload": {"hello": 1}})
    await asyncio.sleep(0.4)
    for collector in collectors:
        assert len(collector.items) == 1
    for sub in subs:
        await sub.close()


async def test_nack_requeues_message(runtime, producer, consumer):
    await consumer.request("broker.subscribe_queue", {"queue": "retry-q"})
    collector = Collector()
    consumer.on_push("broker.deliver", lambda frame: collector.add(frame.payload))
    await producer.request(
        "broker.publish", {"queue": "retry-q", "payload": {"x": 1}, "max_retries": 5}
    )
    deliveries = await collector.wait(1)
    delivery_id = deliveries[0]["delivery_id"]
    await consumer.request("broker.nack", {"delivery_id": delivery_id, "requeue": True})
    deliveries = await collector.wait(2)
    assert len(deliveries) == 2  # redelivered


async def test_max_retries_dead_letters(runtime, producer):
    dlq_client = await connect(runtime)
    dlq = Collector()
    dlq_client.on_push("broker.deliver", lambda frame: dlq.add(frame.payload))
    await dlq_client.request("broker.subscribe_queue", {"queue": "poison.dlq"})
    await producer.request("broker.subscribe_queue", {"queue": "poison"})
    handler = Collector()
    producer.on_push("broker.deliver", lambda frame: handler.add(frame.payload))
    # Message with max_retries=0 (single attempt), consumer nacks repeatedly.
    await producer.request("broker.publish", {"queue": "poison", "payload": {}, "max_retries": 0})
    deliveries = await handler.wait(1)
    await producer.request("broker.reject", {"delivery_id": deliveries[0]["delivery_id"], "reason": "poison"})
    dead = await dlq.wait(1)
    assert dead[0]["message"]["payload"]["original_queue"] == "poison"
    await dlq_client.close()


async def test_backpressure_rejects_when_full(runtime, producer):
    await producer.request("broker.create_queue", {"queue": "tiny", "capacity": 1, "durable": False})
    await producer.request(
        "broker.publish",
        {"queue": "tiny", "payload": {"fill": True}, "durable": False},
    )
    from agt.exceptions import AgtError

    with pytest.raises(AgtError, match="capacity"):
        await producer.request(
            "broker.publish",
            {
                "queue": "tiny",
                "payload": {"x": 1},
                "durable": False,
                "message_id": "m2",
            },
        )
    info = await producer.request("broker.inspect", {"queue": "tiny"})
    assert info["capacity"] == 1


async def test_backpressure_wait_policy_succeeds_after_drain(runtime, producer):
    await producer.request("broker.create_queue", {"queue": "waiting", "capacity": 1, "durable": False})
    await producer.request(
        "broker.publish", {"queue": "waiting", "payload": {"first": True}, "durable": False}
    )
    # The waiting publish blocks server-side until space frees up; the same
    # connection can still send the drain because handlers run concurrently.
    second = asyncio.create_task(
        producer.request(
            "broker.publish",
            {
                "queue": "waiting",
                "payload": {"second": True},
                "durable": False,
                "backpressure": "wait",
                "wait_timeout": 5,
            },
        )
    )
    await asyncio.sleep(0.3)
    assert not second.done()  # blocked by backpressure
    await producer.request("broker.drain", {"queue": "waiting"})
    result = await asyncio.wait_for(second, timeout=6)
    assert result["duplicate"] is False


async def test_duplicate_detection_durable_queue(runtime, producer):
    first = await producer.request(
        "broker.publish", {"queue": "dedup", "payload": {"a": 1}, "message_id": "fixed-id"}
    )
    second = await producer.request(
        "broker.publish", {"queue": "dedup", "payload": {"a": 1}, "message_id": "fixed-id"}
    )
    assert first["duplicate"] is False
    assert second["duplicate"] is True


async def test_message_size_limit_enforced(runtime, producer):
    from agt.exceptions import AgtError

    with pytest.raises(AgtError):
        await producer.request(
            "broker.publish",
            {"queue": "big", "payload": {"blob": "x" * (runtime.config.broker.max_message_size + 10)}},
        )


async def test_queue_inspection_and_drain(runtime, producer):
    await producer.request("broker.publish", {"queue": "inspect-me", "payload": {}})
    info = await producer.request("broker.inspect", {"queue": "inspect-me"})
    assert info["name"] == "inspect-me"
    assert info["pending"] >= 1
    queues = await producer.request("broker.queues", {})
    assert any(q["name"] == "inspect-me" for q in queues["queues"])
    drained = await producer.request("broker.drain", {"queue": "inspect-me"})
    assert drained["drained"] >= 1


async def test_request_response_correlation(runtime, producer):
    """Request/response: correlated response returns to the requester."""
    replier = await connect(runtime)
    await replier.request("broker.subscribe_queue", {"queue": "rpc"})

    async def reply_to_requests() -> None:
        pending_deliveries: list = []
        replier.on_push("broker.deliver", lambda frame: pending_deliveries.append(frame.payload))
        while True:
            await asyncio.sleep(0.05)
            while pending_deliveries:
                delivery = pending_deliveries.pop(0)
                message = delivery["message"]
                await replier.request(
                    "broker.publish",
                    {
                        "queue": f"reply:{message['payload']['correlation_id']}",
                        "payload": {"answer": 42},
                    },
                )
                await replier.request("broker.ack", {"delivery_id": delivery["delivery_id"]})

    task = asyncio.create_task(reply_to_requests())
    correlation_id = "corr-xyz"
    await producer.request(
        "broker.publish",
        {"queue": "rpc", "payload": {"correlation_id": correlation_id, "question": "?"}},
    )
    await producer.request("broker.subscribe_queue", {"queue": f"reply:{correlation_id}"})
    replies = Collector()
    producer.on_push("broker.deliver", lambda frame: replies.add(frame.payload))
    answer = await replies.wait(1)
    assert answer[0]["message"]["payload"]["answer"] == 42
    task.cancel()
    await replier.close()


async def test_direct_agent_inbox_messaging(runtime, client):
    """Agent inboxes are durable queues; messages wait for the agent to appear."""
    result = await client.request("session.create", {"name": "inbox-test"})
    session_id = result["session"]["id"]
    detail = await client.request("session.get", {"session_id": session_id})
    root_agent = detail["agents"][0]["id"]
    await wait_for(
        lambda: _agent_idle(client, root_agent), timeout=20
    )
    await client.request("agent.message", {"target_agent_id": root_agent, "content": "direct hello"})
    messages = await client.request("session.messages", {"session_id": session_id})
    assert any("direct hello" in m["content"] for m in messages["messages"])


async def _agent_idle(client: RuntimeClient, agent_id: str) -> bool:
    detail = await client.request("agent.get", {"agent_id": agent_id})
    return detail["agent"]["status"] in ("idle", "running")


async def test_durable_messages_recover_across_broker_restart(tmp_path, runtime_config):
    """Durable messages survive a full runtime restart (PRD 6.5, 6.8)."""
    from agt.runtime.lifecycle import Runtime

    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    first = RuntimeClient(str(runtime_config.runtime.socket_path))
    await first.connect(client_kind="cli")
    await first.request("broker.publish", {"queue": "durable-q", "payload": {"survive": True}})
    # Do not consume; shut the runtime down.
    await first.close()
    await runtime.shutdown(2.0)

    runtime2 = Runtime(runtime_config, monitor_enabled=False)
    await runtime2.start()
    try:
        second = RuntimeClient(str(runtime_config.runtime.socket_path))
        await second.connect(client_kind="cli")
        collector = Collector()
        second.on_push("broker.deliver", lambda frame: collector.add(frame.payload))
        await second.request("broker.subscribe_queue", {"queue": "durable-q"})
        deliveries = await collector.wait(1)
        assert deliveries[0]["message"]["payload"].get("survive") is True
        await second.close()
    finally:
        await runtime2.shutdown(2.0)


async def test_consumer_disconnect_redelivers(runtime, producer):
    consumer = await connect(runtime)
    await producer.request(
        "broker.publish", {"queue": "reconnect-q", "payload": {"keep": 1}}
    )
    await consumer.request("broker.subscribe_queue", {"queue": "reconnect-q"})
    # Take the message inflight but do not ack; disconnect instead.
    await asyncio.sleep(0.3)
    await consumer.close()

    collector = Collector()
    replacement = await connect(runtime)
    replacement.on_push("broker.deliver", lambda frame: collector.add(frame.payload))
    await replacement.request("broker.subscribe_queue", {"queue": "reconnect-q"})
    deliveries = await collector.wait(1)
    assert deliveries[0]["message"]["payload"] == {"keep": 1}
    await replacement.close()
