"""Coverage for the schedule service and its tick (``schedules.service``)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from agt.exceptions import NotFoundError, ProtocolError
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.schedules.service import (
    ScheduleService,
    _parse_interval,
    _parse_when,
    describe,
)


class _Dispatcher:
    def __init__(self):
        self.events = []

    async def emit(self, event_type, **payload):
        self.events.append((event_type, payload))
        return True


class _Engine:
    def __init__(self, fail=False):
        self.submitted = []
        self.fail = fail

    async def submit(self, session_id, prompt, *, source, payload):
        if self.fail:
            raise RuntimeError("engine exploded")
        self.submitted.append((session_id, prompt, source, payload))
        return {"id": "turn_1"}


class _Items:
    def __init__(self):
        self.appended = []

    async def append(self, session_id, kind, **kwargs):
        self.appended.append((session_id, kind, kwargs))
        return SimpleNamespace(id="item_1")


@pytest.fixture()
async def runtime(tmp_path):
    db = Database(tmp_path / "schedules.db")
    await db.connect()
    await Migrator(db).migrate()
    yield SimpleNamespace(
        db=db, dispatcher=_Dispatcher(), turn_engine=_Engine(), items=_Items()
    )
    await db.close()


async def _service(runtime):
    return ScheduleService(runtime)


# ── spec helpers ───────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("spec", "delta"),
    [
        ("5m", timedelta(minutes=5)),
        ("every 2 hours", timedelta(hours=2)),
        ("30s", timedelta(seconds=30)),
        ("1d", timedelta(days=1)),
        (" 10 min ", timedelta(minutes=10)),
        ("15", timedelta(minutes=15)),  # no unit means minutes
    ],
)
def test_parse_interval_units(spec, delta):
    assert _parse_interval(spec) == delta


@pytest.mark.parametrize("spec", ["m", "5w", "0m", "every"])
def test_parse_interval_rejects_bad_specs(spec):
    with pytest.raises(ProtocolError):
        _parse_interval(spec)


def test_parse_when_accepts_every_documented_format():
    expected = datetime(2026, 12, 6, 9, 30)
    for text in ("2026-12-06T09:30:00", "2026-12-06T09:30", "2026-12-06 09:30:00", "2026-12-06 09:30"):
        assert _parse_when(text) == expected
    with pytest.raises(ProtocolError, match="could not read"):
        _parse_when("tomorrow")


def test_describe_sentences():
    assert describe("interval", "5m", True) == "every 5m"
    assert describe("once", "2026-12-06T09:30", False) == "once at 2026-12-06T09:30"
    assert describe("cron", "*/5 * * * *", True) == "every */5 * * * *"
    assert describe("cron", "0 9 * * *", False) == "at 0 9 * * *"


# ── create ────────────────────────────────────────────────────────────────
async def test_create_rejects_an_empty_prompt(runtime):
    service = await _service(runtime)
    with pytest.raises(ProtocolError, match="needs a prompt"):
        await service.create("s1", "   ", every="5m")


async def test_create_needs_exactly_one_spec(runtime):
    service = await _service(runtime)
    with pytest.raises(ProtocolError, match="exactly one"):
        await service.create("s1", "go")
    with pytest.raises(ProtocolError, match="exactly one"):
        await service.create("s1", "go", cron="* * * * *", every="5m")


async def test_create_cron_persists_and_announces(runtime):
    service = await _service(runtime)
    row = await service.create("s1", "review", cron="0 9 * * *")
    assert row["kind"] == "cron"
    assert row["spec"] == "0 9 * * *"
    assert row["recurring"] == 1
    assert row["paused"] == 0
    assert row["next_run_at"] is not None
    event, payload = runtime.dispatcher.events[-1]
    assert event == "schedule.created"
    assert payload["schedule_id"] == row["id"]
    assert payload["description"] == "every 0 9 * * *"


async def test_create_interval_and_once(runtime):
    service = await _service(runtime)
    interval = await service.create("s1", "poll", every="10m")
    assert interval["kind"] == "interval"
    future = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    once = await service.create("s1", "later", at=future)
    assert once["kind"] == "once"
    assert once["recurring"] == 0


async def test_create_rejects_a_time_in_the_past(runtime):
    service = await _service(runtime)
    past = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    with pytest.raises(ProtocolError, match="in the past"):
        await service.create("s1", "too late", at=past)


# ── queries and mutations ─────────────────────────────────────────────────
async def test_get_list_and_descriptions(runtime):
    service = await _service(runtime)
    first = await service.create("s1", "one", every="5m")
    second = await service.create("s2", "two", cron="0 9 * * *")
    assert (await service.get(first["id"]))["prompt"] == "one"
    assert await service.get("sched_missing") is None
    assert [row["id"] for row in await service.list("s1")] == [first["id"]]
    everything = {row["id"]: row for row in await service.list()}
    assert set(everything) == {first["id"], second["id"]}
    assert everything[first["id"]]["description"] == "every 5m"
    assert everything[second["id"]]["description"] == "every 0 9 * * *"


async def test_delete_respects_the_owning_session(runtime):
    service = await _service(runtime)
    row = await service.create("s1", "one", every="5m")
    assert await service.delete(row["id"], session_id="s2") is False
    assert await service.delete("sched_missing") is False
    assert await service.delete(row["id"], session_id="s1") is True
    assert await service.get(row["id"]) is None
    assert runtime.dispatcher.events[-1] == (
        "schedule.deleted",
        {"session_id": "s1", "schedule_id": row["id"]},
    )


async def test_set_paused_toggles_and_missing_raises(runtime):
    service = await _service(runtime)
    row = await service.create("s1", "one", every="5m")
    assert (await service.set_paused(row["id"], True))["paused"] == 1
    assert (await service.set_paused(row["id"], False))["paused"] == 0
    with pytest.raises(NotFoundError, match="not found"):
        await service.set_paused("sched_missing", True)


# ── the tick ──────────────────────────────────────────────────────────────
async def _force_due(runtime, schedule_id, when="2026-12-06T09:00:00"):
    await runtime.db.execute(
        "UPDATE schedules SET next_run_at = ? WHERE id = ?", (when, schedule_id)
    )


async def test_tick_fires_a_due_recurring_schedule(runtime):
    service = await _service(runtime)
    row = await service.create("s1", "check the build", cron="*/5 * * * *")
    now = datetime(2026, 12, 6, 9, 0)
    await _force_due(runtime, row["id"], now.isoformat(timespec="seconds"))
    assert await service.tick(now=now) == 1
    assert runtime.turn_engine.submitted == [
        (
            "s1",
            "check the build",
            "schedule",
            {"schedule_id": row["id"], "spec": "*/5 * * * *"},
        )
    ]
    updated = await service.get(row["id"])
    assert updated["last_run_at"] == now.isoformat(timespec="seconds")
    assert updated["next_run_at"] == "2026-12-06T09:05:00"
    events = [event for event, _ in runtime.dispatcher.events]
    assert "schedule.fired" in events
    assert runtime.items.appended[-1][1] == "schedule"
    assert runtime.items.appended[-1][2]["content"] == "check the build"


async def test_tick_fires_a_once_schedule_then_deletes_it(runtime):
    service = await _service(runtime)
    future = (datetime.now() + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
    row = await service.create("s1", "one shot", at=future)
    now = datetime.now() + timedelta(minutes=2)
    await _force_due(runtime, row["id"], "2000-01-01T00:00:00")
    assert await service.tick(now=now) == 1
    assert await service.get(row["id"]) is None
    assert len(runtime.turn_engine.submitted) == 1


async def test_tick_skips_paused_and_future_schedules(runtime):
    service = await _service(runtime)
    paused = await service.create("s1", "paused", every="5m")
    await service.set_paused(paused["id"], True)
    await _force_due(runtime, paused["id"], "2000-01-01T00:00:00")
    future = await service.create("s1", "future", every="5m")
    assert await service.tick(now=datetime(2026, 12, 6, 9, 0)) == 0
    assert runtime.turn_engine.submitted == []
    assert (await service.get(future["id"])) is not None


async def test_tick_deletes_an_expired_schedule_without_firing(runtime):
    service = await _service(runtime)
    row = await service.create("s1", "expired", every="5m", expires_at="2026-12-06T08:00:00")
    now = datetime(2026, 12, 6, 9, 0)
    await _force_due(runtime, row["id"], now.isoformat(timespec="seconds"))
    assert await service.tick(now=now) == 0
    assert await service.get(row["id"]) is None
    assert runtime.turn_engine.submitted == []


async def test_tick_counts_nothing_when_submission_fails(runtime):
    runtime.turn_engine = _Engine(fail=True)
    service = await _service(runtime)
    row = await service.create("s1", "boom", every="5m")
    now = datetime(2026, 12, 6, 9, 0)
    await _force_due(runtime, row["id"], now.isoformat(timespec="seconds"))
    assert await service.tick(now=now) == 0
    assert (await service.get(row["id"]))["next_run_at"] == now.isoformat(timespec="seconds")


async def test_tick_drops_a_recurring_schedule_whose_spec_became_invalid(runtime):
    service = await _service(runtime)
    row = await service.create("s1", "broken", every="5m")
    await runtime.db.execute(
        "UPDATE schedules SET spec = 'not-a-cron', kind = 'cron' WHERE id = ?", (row["id"],)
    )
    now = datetime(2026, 12, 6, 9, 0)
    await _force_due(runtime, row["id"], now.isoformat(timespec="seconds"))
    assert await service.tick(now=now) == 1
    assert await service.get(row["id"]) is None


async def test_tick_is_not_reentrant(runtime):
    service = await _service(runtime)
    service._ticking = True
    assert await service.tick(now=datetime(2026, 12, 6, 9, 0)) == 0


# ── cron parsing edge cases ─────────────────────────────────────────────
from agt.schedules.service import next_run_after, parse_cron  # noqa: E402


@pytest.mark.parametrize(
    "expression",
    [
        "1,,2 * * * *",  # an empty list element
        "*/x * * * *",  # non-numeric step
        "*/0 * * * *",  # step below one
        "20-10 * * * *",  # reversed range
        "foo * * * *",  # unreadable value
        "0 0 * * mon-fri",  # ranges accept names on both ends
    ],
)
def test_parse_cron_edge_cases(expression):
    if expression == "0 0 * * mon-fri":
        assert parse_cron(expression)[4] == {1, 2, 3, 4, 5}
        return
    with pytest.raises(ProtocolError):
        parse_cron(expression)


def test_next_run_after_gives_up_on_an_impossible_date():
    with pytest.raises(ProtocolError, match="never matches"):
        next_run_after("0 0 31 2 *", datetime(2026, 1, 1))
