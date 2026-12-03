"""Unit tests: broker queue primitives, router, consumer registry and DLQ logic."""

from __future__ import annotations

import pytest

from agt.broker.consumers import ConsumerRegistry
from agt.broker.queues import Message, Queue, QueueManager, dlq_name
from agt.broker.retries import attempts_left, should_dead_letter
from agt.broker.router import Router
from agt.config.models import BrokerSection
from agt.exceptions import BrokerError, NotFoundError, QueueFullError
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.repositories.broker import BrokerRepository


def make_message(queue="q", retries=0, max_retries=3) -> Message:
    return Message(message_id=f"m_{retries}", queue=queue, payload={}, retries=retries, max_retries=max_retries)


def test_should_dead_letter():
    assert not should_dead_letter(make_message(retries=0, max_retries=3))
    assert not should_dead_letter(make_message(retries=3, max_retries=3))
    assert should_dead_letter(make_message(retries=4, max_retries=3))


def test_attempts_left():
    assert attempts_left(make_message(retries=0, max_retries=3)) == 4
    assert attempts_left(make_message(retries=4, max_retries=3)) == 0


def test_dlq_name():
    assert dlq_name("jobs") == "jobs.dlq"


def test_message_expiry():
    from agt.utils import iso_now

    expired = Message(message_id="m", queue="q", payload={}, expire_at=iso_now())
    assert expired.is_expired()
    live = Message(message_id="m", queue="q", payload={}, expire_at=None)
    assert not live.is_expired()


def test_queue_capacity_wait(tmp_path):
    queue = Queue(name="q", durable=False, capacity=1, visibility_timeout=1.0, max_retries=1)
    queue.pending.append(make_message())
    with pytest.raises(QueueFullError):
        import asyncio

        asyncio.run(queue.wait_for_space(timeout=0.05))


async def test_queue_manager_lifecycle(tmp_path):
    db = Database(tmp_path / "q.db")
    await db.connect()
    await Migrator(db).migrate()
    repo = BrokerRepository(db)
    manager = QueueManager(
        repo,
        {"capacity": 5, "visibility_timeout": 1.0, "max_retries": 2},
    )
    queue = await manager.create("jobs", durable=True)
    assert queue.capacity == 5
    again = await manager.create("jobs", durable=True)
    assert again is queue
    with pytest.raises(NotFoundError):
        manager.require("missing")
    await repo.save_message(message_id="m1", queue="jobs", payload={}, max_retries=2, expire_at=None)
    manager.queues.get("jobs").pending.append(Message(message_id="m1", queue="jobs", payload={}))
    drained = await manager.drain("jobs")
    assert drained >= 1
    await manager.delete("jobs")
    assert manager.get("jobs") is None
    await db.close()


def test_router_topic_matching():
    assert Router.matches("*", "anything")
    assert Router.matches("agent.*", "agent.progress")
    assert Router.matches("agent.*", "agentx") is False
    assert Router.matches("session.1.#", "session.1.2.3") is False  # no # support, documented


async def test_router_subscriptions():
    router = Router()
    sub = router.subscribe("conn1", "agent.*")
    assert len(router.subscribers("agent.progress")) == 1
    router.unsubscribe(sub.subscription_id)
    assert router.subscribers("agent.progress") == []
    router.subscribe("conn2", "a")
    router.subscribe("conn3", "b")
    assert router.remove_connection("conn2") == 1
    assert router.subscription_count() == 1


def test_consumer_registry_round_robin():
    registry = ConsumerRegistry()
    c1 = registry.register("conn1", "q")
    c2 = registry.register("conn2", "q")
    seen = [registry.next_consumer("q").connection_id for _ in range(4)]
    assert seen == ["conn1", "conn2", "conn1", "conn2"]
    registry.unregister(c1.consumer_tag)
    assert registry.next_consumer("q").connection_id == c2.connection_id
    with pytest.raises(BrokerError):
        registry.register("conn1", "q", consumer_tag=c2.consumer_tag)
    registry.remove_connection("conn2")
    assert registry.next_consumer("q") is None


def test_broker_settings_defaults():
    settings = BrokerSection()
    assert settings.max_retries == 5
    assert settings.sweep_interval > 0
