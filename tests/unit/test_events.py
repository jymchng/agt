"""Unit tests: event bus, store, dispatcher and envelope matching."""

from __future__ import annotations

import asyncio

from agt.events.bus import EventBus
from agt.events.dispatcher import EventDispatcher
from agt.events.models import EventEnvelope, make_event
from agt.events.store import EventStore
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.repositories.events import EventRepository


def test_envelope_matching():
    event = make_event("agent.progress", agent_id="a1")
    assert event.matches("*")
    assert event.matches("agent.progress")
    assert event.matches("agent.*")
    assert not event.matches("task.*")
    assert not event.matches("agent")


async def test_bus_subscribe_publish_unsubscribe():
    bus = EventBus()
    sub = await bus.subscribe(["agent.*"])
    event = make_event("agent.progress")
    delivered = await bus.publish(event)
    assert delivered == 1
    received = await asyncio.wait_for(sub.queue.get(), timeout=1)
    assert received.event_type == "agent.progress"
    await bus.unsubscribe(sub.subscriber_id)
    assert await bus.publish(event) == 0


async def test_bus_wildcard_subscriber_receives_all():
    bus = EventBus()
    sub = await bus.subscribe(["*"])
    await bus.publish(make_event("runtime.started"))
    await bus.publish(make_event("session.created"))
    assert (await asyncio.wait_for(sub.queue.get(), timeout=1)).event_type == "runtime.started"
    assert (await asyncio.wait_for(sub.queue.get(), timeout=1)).event_type == "session.created"


async def test_bus_slow_consumer_drops_oldest():
    bus = EventBus(max_queue_size=2)
    sub = await bus.subscribe(["*"])
    for i in range(5):
        await bus.publish(make_event("test.overflow", n=i))
    assert sub.dropped >= 1
    assert sub.queue.qsize() == 2


async def test_store_persists_and_replays(tmp_path):
    db = Database(tmp_path / "events.db")
    await db.connect()
    await Migrator(db).migrate()
    store = EventStore(EventRepository(db))
    dispatcher = EventDispatcher(store, EventBus())
    for i in range(10):
        await dispatcher.emit("test.tick", session_id="s1", n=i)
    events = await store.replay(from_seq=5)
    assert [e.payload["n"] for e in events] == list(range(5, 10))
    page = await store.query(session_id="s1", limit=3, page=2)
    assert page["page"] == 2
    assert len(page["items"]) == 3
    await db.close()


async def test_dispatcher_assigns_monotonic_seq(tmp_path):
    db = Database(tmp_path / "events.db")
    await db.connect()
    await Migrator(db).migrate()
    store = EventStore(EventRepository(db))
    bus = EventBus()
    dispatcher = EventDispatcher(store, bus)
    sub = await bus.subscribe(["*"])
    first = await dispatcher.emit("a")
    second = await dispatcher.emit("b")
    assert second.seq == first.seq + 1
    received = [await asyncio.wait_for(sub.queue.get(), timeout=1) for _ in range(2)]
    assert received[0].seq == first.seq
    assert received[1].seq == second.seq
    await db.close()


def test_envelope_serialization():
    envelope = EventEnvelope(event_type="x.y", payload={"deep": {"a": 1}})
    dumped = envelope.model_dump()
    assert dumped["event_id"].startswith("evt_")
    restored = EventEnvelope.model_validate(dumped)
    assert restored == envelope
