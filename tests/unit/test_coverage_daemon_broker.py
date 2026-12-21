"""Coverage for the broker's in-process paths (``broker.broker``)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from agt.broker.broker import Broker, _iso_in
from agt.broker.queues import Message, MessageState
from agt.config.models import BrokerSection
from agt.exceptions import BrokerError, NotFoundError
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.repositories.broker import BrokerRepository


class _Conn:
    def __init__(self, connection_id="conn1"):
        self.connection_id = connection_id
        self.closed = False
        self.sent = []
        self.events = []
        self.send_ok = True
        self.event_ok = True

    def send(self, frame):
        self.sent.append(frame)
        return self.send_ok

    def send_event(self, frame):
        self.events.append(frame)
        return self.event_ok


@pytest.fixture()
async def broker(tmp_path):
    db = Database(tmp_path / "broker.db")
    await db.connect()
    await Migrator(db).migrate()
    connections: dict[str, _Conn] = {}
    instance = Broker(
        BrokerSection(sweep_interval=0.01, default_visibility_timeout=0.05),
        BrokerRepository(db),
        connection_provider=lambda cid: connections.get(cid),
        event_emitter=_emitter,
    )
    instance.connections = connections
    yield instance
    instance._running = False
    if instance._sweep_task is not None:
        instance._sweep_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await instance._sweep_task
        instance._sweep_task = None
    await db.close()


_emitted: list[tuple] = []


async def _emitter(event_type, **payload):
    _emitted.append((event_type, payload))


def _message(queue="jobs", *, retries=0, max_retries=5, durable=False, **overrides):
    return Message(
        message_id=overrides.pop("message_id", "msg_1"),
        queue=queue,
        payload={"n": 1},
        durable=durable,
        retries=retries,
        max_retries=max_retries,
        **overrides,
    )


def test_iso_in_formats_a_future_utc_stamp():
    text = _iso_in(90)
    assert text.endswith("Z")
    parsed = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    delta = (parsed - datetime.now(UTC)).total_seconds()
    assert 85 <= delta <= 95


async def test_start_and_stop_own_the_sweep_loop(broker):
    broker.settings.sweep_interval = 0.01
    await broker.start()
    assert broker._running is True
    assert broker._sweep_task is not None
    await broker.stop()
    assert broker._running is False
    assert broker._sweep_task is None
    with pytest.raises(BrokerError, match="not running"):
        broker.require_running()


async def test_the_sweep_loop_survives_a_failing_sweep(broker):
    ran = asyncio.Event()

    async def explode():
        ran.set()
        raise RuntimeError("sweep broke")

    broker.sweep = explode
    broker.settings.sweep_interval = 0.01
    await broker.start()
    await asyncio.wait_for(ran.wait(), timeout=5)
    await asyncio.sleep(0.05)  # a second iteration: the loop did not die
    await broker.stop()


async def test_publish_delivers_to_a_subscribed_consumer(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    subscription = await broker.subscribe_queue(conn, "jobs", consumer_tag="ctag_1")
    assert subscription == {"consumer_tag": "ctag_1", "queue": "jobs"}
    result = await broker.publish(queue="jobs", payload={"hello": 1})
    assert result["duplicate"] is False
    assert len(conn.sent) == 1
    frame = conn.sent[0]
    assert frame.type == "broker.push.deliver" or "deliver" in frame.type
    delivery_id = frame.payload["delivery_id"]
    assert frame.payload["message"]["payload"] == {"hello": 1}
    assert (await broker.ack(delivery_id))["acked"] is True
    assert broker.stats_counters["acked"] == 1
    assert broker.stats_counters["delivered"] == 1
    with pytest.raises(NotFoundError, match="not in flight"):
        await broker.ack(delivery_id)


async def test_publish_deduplicates_by_message_id(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    first = await broker.publish(queue="jobs", payload={"a": 1}, message_id="fixed")
    second = await broker.publish(queue="jobs", payload={"a": 1}, message_id="fixed")
    assert first["duplicate"] is False
    assert second == {"message_id": "fixed", "duplicate": True}
    assert len(conn.sent) == 1


async def test_topic_fanout_reaches_open_subscribers_only(broker):
    open_conn = _Conn("conn-open")
    closed_conn = _Conn("conn-closed")
    closed_conn.closed = True
    failing_conn = _Conn("conn-failing")
    failing_conn.event_ok = False
    broker.connections.update(
        {"conn-open": open_conn, "conn-closed": closed_conn, "conn-failing": failing_conn}
    )
    broker.subscribe_topic(open_conn, "news")
    broker.subscribe_topic(closed_conn, "news")
    broker.subscribe_topic(failing_conn, "news")
    await broker.publish(topic="news", payload={"x": 1})
    assert len(open_conn.events) == 1
    assert open_conn.events[0].payload["topic"] == "news"
    assert closed_conn.events == []
    assert failing_conn.events  # tried, but the send failed so it is not counted
    # A wildcard publish reaches every subscription.
    await broker.publish(topic="*", payload={"x": 2})
    assert len(open_conn.events) == 2
    assert broker._fanout_topic("news", "msg_x", {}, None) == 1


async def test_unsubscribe_queue_and_topic_errors(broker):
    with pytest.raises(NotFoundError, match="not registered"):
        await broker.unsubscribe_queue("missing")
    conn = _Conn()
    broker.connections["conn1"] = conn
    tag = (await broker.subscribe_queue(conn, "q"))["consumer_tag"]
    assert await broker.unsubscribe_queue(tag) == {"consumer_tag": tag}

    with pytest.raises(NotFoundError, match="not found"):
        broker.unsubscribe_topic("missing")
    sub = broker.subscribe_topic(conn, "pat")
    assert broker.unsubscribe_topic(sub["subscription_id"]) == {"subscription_id": sub["subscription_id"]}


async def test_try_deliver_unregisters_a_consumer_whose_connection_closed(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    await broker.publish(queue="jobs", payload={})  # delivered while open
    conn.closed = True
    broker.queues.get("jobs").pending.append(_message("jobs"))
    assert await broker.try_deliver("jobs") == 0
    assert broker.consumers.consumer_count("jobs") == 0


async def test_try_deliver_requeues_when_the_send_fails(broker):
    conn = _Conn()
    conn.send_ok = False
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    await broker.publish(queue="jobs", payload={})
    queue = broker.queues.get("jobs")
    assert len(queue.pending) == 1
    assert queue.pending[0].retries == 1
    # One failed send is one redelivery: ``_requeue`` is the only place that
    # counts it.
    assert broker.stats_counters["redelivered"] == 1


async def test_try_deliver_expires_a_pending_message(broker):
    await broker.queues.ensure("jobs")
    expired = _message("jobs", expire_at="2000-01-01T00:00:00.000Z")
    broker.queues.get("jobs").pending.append(expired)
    assert await broker.try_deliver("jobs") == 0
    assert expired.state is MessageState.EXPIRED


async def test_requeue_dead_letters_when_retries_are_exhausted(broker):
    await broker.queues.ensure("jobs")
    # the DLQ publish goes through the real repository
    message = _message("jobs", retries=5, max_retries=5)
    assert await broker._requeue(message, increment=True) is False
    assert message.state is MessageState.DEAD
    assert broker.stats_counters["dead_lettered"] == 1
    dlq = broker.queues.get("jobs.dlq")
    assert dlq is not None and len(dlq.pending) == 1
    assert dlq.pending[0].payload["original_queue"] == "jobs"


async def test_requeue_increments_and_persists_a_durable_message(broker):
    await broker.queues.ensure("jobs")
    message = _message("jobs", retries=0, max_retries=5, durable=True)
    await broker.repo.save_message(
        message_id=message.message_id, queue="jobs", payload={"n": 1}, max_retries=5, expire_at=None
    )
    assert await broker._requeue(message, increment=True) is True
    assert message.retries == 1
    assert broker.queues.get("jobs").pending[0] is message
    rows = await broker.repo.pending_messages("jobs")
    assert rows[0]["message_id"] == "msg_1"
    assert rows[0]["retries"] == 1


async def test_nack_requeues_or_dead_letters(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    await broker.publish(queue="jobs", payload={})
    delivery_id = conn.sent[0].payload["delivery_id"]
    result = await broker.nack(delivery_id)
    assert result["requeued"] is True
    assert len(conn.sent) == 2  # requeued and delivered again

    conn.sent.clear()
    await broker.publish(queue="jobs", payload={})
    delivery_id = conn.sent[0].payload["delivery_id"]
    result = await broker.nack(delivery_id, requeue=False)
    assert result == {"delivery_id": delivery_id, "requeued": False}
    assert broker.stats_counters["dead_lettered"] >= 1

    with pytest.raises(NotFoundError):
        await broker.nack("missing")


async def test_reject_dead_letters_and_reports_the_dlq_id(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    await broker.publish(queue="jobs", payload={})
    delivery_id = conn.sent[0].payload["delivery_id"]
    result = await broker.reject(delivery_id, "bad payload")
    assert result["dead_lettered"] is True
    assert result["dlq_message_id"]
    with pytest.raises(NotFoundError):
        await broker.reject("missing")


async def test_on_connection_closed_redelivers_in_flight(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    await broker.publish(queue="jobs", payload={})
    consumer = broker.consumers.next_consumer("jobs")
    delivery = await broker.acks.start_delivery(_message("jobs"), consumer, 30.0)
    conn.closed = True
    assert broker.on_connection_closed("conn1") == 2
    await asyncio.sleep(0.05)
    assert broker.queues.get("jobs").pending
    assert broker.stats_counters["redelivered"] >= 1
    assert delivery.delivery_id not in broker.acks.inflight


async def test_redeliver_after_disconnect_edge_branches(broker):
    await broker._redeliver_after_disconnect("missing")  # KeyError: silently ignored

    async def explode(delivery_id, *, increment_retry):
        raise RuntimeError("db down")

    original = broker.acks.release
    broker.acks.release = explode
    try:
        await broker._redeliver_after_disconnect("whatever")
    finally:
        broker.acks.release = original

    async def to_a_gone_queue(delivery_id, *, increment_retry):
        return _message("no-such-queue"), True

    broker.acks.release = to_a_gone_queue
    try:
        await broker._redeliver_after_disconnect("whatever")
    finally:
        broker.acks.release = original
    assert broker.stats_counters["redelivered"] == 1


async def test_sweep_redelivers_visibility_timeouts_and_expires_pending(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    await broker.publish(queue="jobs", payload={})
    # The delivery's visibility window has passed.
    await asyncio.sleep(0.06)
    await broker.sweep()
    assert conn.sent  # delivered again rather than lost
    assert broker.stats_counters["redelivered"] >= 1

    await broker.queues.ensure("other")
    expired = _message("other", expire_at="2000-01-01T00:00:00.000Z")
    broker.queues.get("other").pending.append(expired)
    await broker.sweep()
    assert expired.state is MessageState.EXPIRED


async def test_sweep_skips_a_released_delivery_that_vanished(broker):
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    consumer = broker.consumers.next_consumer("jobs")
    delivery = await broker.acks.start_delivery(_message("jobs"), consumer, 0.0)
    broker.acks.inflight.pop(delivery.delivery_id)  # acked between the scan and the release
    await broker.sweep()


async def test_inspection_helpers(broker):
    await broker.queues.ensure("jobs")
    broker.connections["conn1"] = _Conn()
    broker.subscribe_topic(broker.connections["conn1"], "news")
    status = broker.status()
    assert status["queues"] == 1
    assert status["topic_subscriptions"] == 1
    assert status["published"] == 0
    info = broker.queue_inspect("jobs")
    assert info["name"] == "jobs"
    assert info["consumers"] == 0
    assert broker.list_queues()[0]["name"] == "jobs"
    with pytest.raises(NotFoundError):
        broker.queue_inspect("missing")


async def test_dead_letter_events_go_through_the_emitter(broker):
    _emitted.clear()
    conn = _Conn()
    broker.connections["conn1"] = conn
    await broker.subscribe_queue(conn, "jobs")
    await broker.publish(queue="jobs", payload={})
    await broker.reject(conn.sent[0].payload["delivery_id"], "nope")
    assert _emitted[-1][0] == "broker.dead_lettered"
    assert _emitted[-1][1]["reason"] == "nope"
