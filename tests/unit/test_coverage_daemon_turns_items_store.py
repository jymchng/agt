"""Coverage for the durable transcript and turn log (``turns.items``/``turns.store``)."""

from __future__ import annotations

import json

import pytest

from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.turns.items import ITEM_KINDS, Item, ItemStore
from agt.turns.store import TURN_STATUSES, TurnRecord, TurnStore


@pytest.fixture()
async def db(tmp_path) -> Database:
    database = Database(tmp_path / "items.db")
    await database.connect()
    await Migrator(database).migrate()
    yield database
    await database.close()


def test_item_kinds_are_the_documented_transcript_vocabulary():
    for kind in ("user", "assistant", "tool_use", "tool_result", "turn_summary", "plan", "goal"):
        assert kind in ITEM_KINDS
    assert len(ITEM_KINDS) == len(set(ITEM_KINDS))


def test_item_to_dict_round_trips_every_field():
    item = Item(
        id="item_1",
        session_id="s1",
        seq=4,
        kind="assistant",
        role="assistant",
        content="hi",
        payload={"x": 1},
        agent_id="a1",
        turn_id="t1",
        created_at="2026-12-06T00:00:00.000Z",
        rewound_at="2026-12-06T00:01:00.000Z",
        compacted_at=None,
    )
    assert item.to_dict() == {
        "id": "item_1",
        "session_id": "s1",
        "seq": 4,
        "kind": "assistant",
        "role": "assistant",
        "content": "hi",
        "payload": {"x": 1},
        "agent_id": "a1",
        "turn_id": "t1",
        "created_at": "2026-12-06T00:00:00.000Z",
        "rewound_at": "2026-12-06T00:01:00.000Z",
        "compacted_at": None,
    }


async def test_append_assigns_increasing_sequence_numbers(db):
    store = ItemStore(db)
    first = await store.append("s1", "user", content="one", role="user")
    second = await store.append("s1", "assistant", content="two", payload={"k": "v"}, turn_id="t1")
    other = await store.append("s2", "user", content="other session")
    assert (first.seq, second.seq) == (1, 2)
    assert other.seq == 1  # per-session sequence, not global
    assert first.id.startswith("item_")
    assert second.payload == {"k": "v"}
    assert second.turn_id == "t1"
    assert second.created_at.endswith("Z")


async def test_append_accepts_explicit_id_and_timestamp(db):
    store = ItemStore(db)
    item = await store.append(
        "s1", "notice", item_id="item_fixed", created_at="2026-01-01T00:00:00.000Z"
    )
    assert item.id == "item_fixed"
    assert item.created_at == "2026-01-01T00:00:00.000Z"
    assert (await store.get("item_fixed"))["kind"] == "notice"


async def test_list_decodes_payload_filters_hidden_and_honours_after_seq(db):
    store = ItemStore(db)
    await store.append("s1", "user", content="a", payload={"n": 1})
    second = await store.append("s1", "assistant", content="b", payload={"n": 2})
    await store.append("s1", "user", content="c")
    await store.hide_after("s1", second.seq)
    visible = await store.list("s1")
    assert [row["content"] for row in visible] == ["a", "b"]
    assert visible[0]["payload"] == {"n": 1}
    everything = await store.list("s1", include_hidden=True)
    assert [row["content"] for row in everything] == ["a", "b", "c"]
    assert [row["content"] for row in await store.list("s1", after_seq=2)] == []


async def test_list_survives_a_malformed_payload_column(db):
    store = ItemStore(db)
    item = await store.append("s1", "user", content="x")
    await db.execute(
        "UPDATE conversation_items SET payload = ? WHERE id = ?", ("{not json", item.id)
    )
    rows = await store.list("s1")
    assert rows[0]["payload"] == {}
    assert (await store.get(item.id))["payload"] == {}


async def test_get_missing_item_is_none(db):
    assert await ItemStore(db).get("item_nope") is None


async def test_set_payload_rewrites_existing_rows_and_returns_the_count(db):
    store = ItemStore(db)
    plan = await store.append("s1", "plan", content="do it", payload={"decision": "pending"}, turn_id="t1")
    await store.append("s1", "plan", content="later", payload={"decision": "pending"}, turn_id="t2")
    await store.append("s1", "user", content="unrelated")
    count = await store.set_payload("s1", "plan", {"decision": "approved"}, turn_id="t1")
    assert count == 1
    assert (await store.get(plan.id))["payload"] == {"decision": "approved"}
    assert await store.set_payload("s1", "plan", {"decision": "rejected"}) == 2


async def test_hide_after_returns_the_number_hidden_once(db):
    store = ItemStore(db)
    first = await store.append("s1", "user", content="a")
    await store.append("s1", "assistant", content="b")
    await store.append("s1", "assistant", content="c")
    assert await store.hide_after("s1", first.seq) == 2
    assert await store.hide_after("s1", first.seq) == 0  # already hidden
    assert (await store.count("s1")) == 1
    assert (await store.count("s1", include_hidden=True)) == 3


async def test_mark_compacted_counts_only_newly_compacted_rows(db):
    store = ItemStore(db)
    await store.append("s1", "user", content="a")
    await store.append("s1", "assistant", content="b")
    await store.append("s1", "assistant", content="c")
    assert await store.mark_compacted("s1", 2) == 2
    assert await store.mark_compacted("s1", 2) == 0
    rows = await db.fetch_all("SELECT compacted_at FROM conversation_items ORDER BY seq")
    assert [row["compacted_at"] is None for row in rows] == [False, False, True]


async def test_clear_removes_the_session_and_reports_the_count(db):
    store = ItemStore(db)
    await store.append("s1", "user", content="a")
    await store.append("s1", "user", content="b")
    await store.append("s2", "user", content="c")
    assert await store.clear("s1") == 2
    assert await store.count("s1", include_hidden=True) == 0
    assert await store.count("s2") == 1


# ── turn records ────────────────────────────────────────────────────────────
def test_turn_statuses_are_the_lifecycle():
    assert TURN_STATUSES == ("queued", "running", "completed", "failed", "cancelled")


def test_turn_record_to_dict_round_trips_every_field():
    record = TurnRecord(
        id="turn_1",
        session_id="s1",
        prompt="do it",
        source="schedule",
        status="running",
        agent_id="a1",
        permission_mode="plan",
        model="m",
        effort="high",
        input_tokens=1,
        output_tokens=2,
        cache_read_tokens=3,
        cache_write_tokens=4,
        cost_micro_usd=5,
        stop_reason="end_turn",
        error=None,
        queued_at="q",
        started_at="s",
        ended_at=None,
        payload={"refs": ["file.py"]},
    )
    data = record.to_dict()
    assert data["id"] == "turn_1"
    assert data["payload"] == {"refs": ["file.py"]}
    assert data["permission_mode"] == "plan"
    assert set(data) == set(record.__dataclass_fields__)


async def test_enqueue_persists_the_full_record(db):
    store = TurnStore(db)
    row = await store.enqueue(
        session_id="s1",
        prompt="hello",
        source="user",
        agent_id="a1",
        permission_mode="acceptEdits",
        model="m1",
        effort="low",
        turn_id="turn_fixed",
        payload={"refs": [{"path": "x.py"}]},
    )
    assert row["id"] == "turn_fixed"
    assert row["status"] == "queued"
    fetched = await store.get("turn_fixed")
    assert fetched["prompt"] == "hello"
    assert fetched["payload"] == {"refs": [{"path": "x.py"}]}
    raw = await db.fetch_one("SELECT status, payload FROM turns WHERE id = ?", ("turn_fixed",))
    assert raw["status"] == "queued"
    assert json.loads(raw["payload"]) == {"refs": [{"path": "x.py"}]}


async def test_get_unknown_turn_is_none_and_decode_handles_bad_payload(db):
    store = TurnStore(db)
    assert await store.get("turn_nope") is None
    await store.enqueue(session_id="s1", prompt="p", turn_id="turn_bad")
    await db.execute("UPDATE turns SET payload = ? WHERE id = ?", ("[broken", "turn_bad"))
    assert (await store.get("turn_bad"))["payload"] == {}
    assert TurnStore._decode(None) is None
    assert TurnStore._decode({"payload": None}) == {"payload": None}


async def test_list_filters_by_status_and_limit(db):
    store = TurnStore(db)
    await store.enqueue(session_id="s1", prompt="a", turn_id="t1")
    await store.enqueue(session_id="s1", prompt="b", turn_id="t2")
    await store.enqueue(session_id="s2", prompt="c", turn_id="t3")
    await store.mark_running("t2")
    assert [row["id"] for row in await store.list("s1")] == ["t1", "t2"]
    assert [row["id"] for row in await store.list("s1", status="running")] == ["t2"]
    assert [row["id"] for row in await store.list("s1", limit=1)] == ["t1"]


async def test_next_queued_and_running_track_the_queue(db):
    store = TurnStore(db)
    assert await store.next_queued("s1") is None
    assert await store.running("s1") is None
    await store.enqueue(session_id="s1", prompt="first", turn_id="t1")
    await store.enqueue(session_id="s1", prompt="second", turn_id="t2")
    assert (await store.next_queued("s1"))["id"] == "t1"
    await store.mark_running("t1")
    assert (await store.next_queued("s1"))["id"] == "t2"
    running = await store.running("s1")
    assert running["id"] == "t1"
    assert running["started_at"] is not None


async def test_update_with_no_fields_is_a_no_op(db):
    store = TurnStore(db)
    await store.enqueue(session_id="s1", prompt="p", turn_id="t1")
    await store.update("t1")
    assert (await store.get("t1"))["status"] == "queued"
    await store.update("t1", model="m2")
    assert (await store.get("t1"))["model"] == "m2"


async def test_finish_records_outcome_and_usage(db):
    store = TurnStore(db)
    await store.enqueue(session_id="s1", prompt="p", turn_id="t1")
    await store.finish(
        "t1",
        status="failed",
        stop_reason="max_tokens",
        error="boom",
        usage={
            "input_tokens": 10,
            "output_tokens": 5,
            "cache_read_tokens": 3,
            "cache_write_tokens": 2,
            "cost_micro_usd": 99,
            "ignored": 1,
        },
    )
    row = await store.get("t1")
    assert row["status"] == "failed"
    assert row["stop_reason"] == "max_tokens"
    assert row["error"] == "boom"
    assert (row["input_tokens"], row["output_tokens"]) == (10, 5)
    assert (row["cache_read_tokens"], row["cache_write_tokens"]) == (3, 2)
    assert row["cost_micro_usd"] == 99
    assert row["ended_at"] is not None


async def test_finish_without_usage_or_reason_leaves_those_columns_empty(db):
    store = TurnStore(db)
    await store.enqueue(session_id="s1", prompt="p", turn_id="t1")
    await store.finish("t1")
    row = await store.get("t1")
    assert row["status"] == "completed"
    assert row["stop_reason"] is None
    assert row["input_tokens"] is None


async def test_remove_only_takes_back_queued_turns(db):
    store = TurnStore(db)
    await store.enqueue(session_id="s1", prompt="p", turn_id="t1")
    await store.enqueue(session_id="s1", prompt="q", turn_id="t2")
    await store.mark_running("t2")
    assert (await store.remove("t2")) is None
    assert (await store.remove("missing")) is None
    removed = await store.remove("t1")
    assert removed["id"] == "t1"
    assert await store.get("t1") is None


async def test_queued_count_and_queued_list_can_filter_by_source(db):
    store = TurnStore(db)
    await store.enqueue(session_id="s1", prompt="user", source="user", turn_id="t1")
    await store.enqueue(session_id="s1", prompt="notice", source="monitor", turn_id="t2")
    await store.enqueue(session_id="s2", prompt="elsewhere", source="user", turn_id="t3")
    assert await store.queued_count("s1") == 2
    assert await store.queued_count("s1", source="user") == 1
    assert [row["id"] for row in await store.queued("s1")] == ["t1", "t2"]
    assert [row["id"] for row in await store.queued("s1", source="monitor")] == ["t2"]
