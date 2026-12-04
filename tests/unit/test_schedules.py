"""Schedules: cron parsing, interval parsing and the daemon tick."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from agt.exceptions import ProtocolError
from agt.schedules.service import describe, next_run_after, parse_cron


# ── cron parsing ─────────────────────────────────────────────────────────────
def test_parse_every_minute():
    assert parse_cron("* * * * *") == [
        set(range(0, 60)),
        set(range(0, 24)),
        set(range(1, 32)),
        set(range(1, 13)),
        set(range(0, 7)),
    ]


def test_parse_fixed_values():
    minutes, hours, days, _months, _weekdays = parse_cron("30 9 * * *")
    assert minutes == {30}
    assert hours == {9}
    assert days == set(range(1, 32))


def test_parse_steps_and_ranges():
    minutes, _hours, *_rest = parse_cron("*/15 * * * *")
    assert minutes == {0, 15, 30, 45}
    minutes, _hours, *_rest = parse_cron("10-20/5 * * * *")
    assert minutes == {10, 15, 20}


def test_parse_lists():
    minutes, _hours, *_rest = parse_cron("5,10,20 * * * *")
    assert minutes == {5, 10, 20}


def test_parse_named_days_and_months():
    _m, _h, _d, months, weekdays = parse_cron("0 0 * jan mon")
    assert months == {1}
    assert weekdays == {1}


def test_parse_rejects_wrong_field_count():
    with pytest.raises(ProtocolError):
        parse_cron("* * * *")


def test_parse_rejects_out_of_range():
    with pytest.raises(ProtocolError):
        parse_cron("99 * * * *")
    with pytest.raises(ProtocolError):
        parse_cron("* 24 * * *")


def test_parse_rejects_bad_step():
    with pytest.raises(ProtocolError):
        parse_cron("*/0 * * * *")


# ── next run ─────────────────────────────────────────────────────────────────
def test_next_run_is_the_next_matching_minute():
    start = datetime(2026, 12, 4, 9, 0, 30)
    assert next_run_after("*/5 * * * *", start) == datetime(2026, 12, 4, 9, 5)


def test_next_run_skips_to_the_next_hour():
    start = datetime(2026, 12, 4, 9, 45)
    assert next_run_after("30 10 * * *", start) == datetime(2026, 12, 4, 10, 30)


def test_next_run_rolls_to_tomorrow():
    start = datetime(2026, 12, 4, 23, 50)
    assert next_run_after("0 1 * * *", start) == datetime(2026, 12, 5, 1, 0)


def test_next_run_honours_weekday():
    # 2026-12-04 is a Friday; the next Monday 09:00 is 2026-12-07.
    start = datetime(2026, 12, 4, 9, 0)
    assert next_run_after("0 9 * * mon", start) == datetime(2026, 12, 7, 9, 0)


def test_next_run_is_strictly_after():
    start = datetime(2026, 12, 4, 9, 5)
    assert next_run_after("*/5 * * * *", start) == datetime(2026, 12, 4, 9, 10)


# ── describe ─────────────────────────────────────────────────────────────────
def test_describe_speaks_like_the_tui():
    assert describe("cron", "*/5 * * * *", True) == "every */5 * * * *"
    assert describe("interval", "10m", True) == "every 10m"
    assert describe("once", "2026-12-04T10:00", False) == "once at 2026-12-04T10:00"


# ── the service (real runtime, real sqlite) ──────────────────────────────────
async def test_interval_schedule_is_created(runtime):
    session = await runtime.sessions.create("sched")
    row = await runtime.schedules.create(session["id"], "check the build", every="5m")
    assert row["kind"] == "interval"
    assert row["recurring"] == 1
    listed = await runtime.schedules.list(session["id"])
    assert len(listed) == 1
    assert listed[0]["description"] == "every 5m"


async def test_one_shot_schedule_is_not_recurring(runtime):
    session = await runtime.sessions.create("sched")
    later = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    row = await runtime.schedules.create(session["id"], "later", at=later)
    assert row["kind"] == "once"
    assert row["recurring"] == 0


async def test_past_one_shot_is_rejected(runtime):
    session = await runtime.sessions.create("sched")
    with pytest.raises(ProtocolError):
        await runtime.schedules.create(session["id"], "long ago", at="2020-01-01T00:00")


async def test_schedule_needs_exactly_one_spec(runtime):
    session = await runtime.sessions.create("sched")
    with pytest.raises(ProtocolError):
        await runtime.schedules.create(session["id"], "x")
    with pytest.raises(ProtocolError):
        await runtime.schedules.create(session["id"], "x", every="5m", cron="* * * * *")


async def test_bad_interval_unit_is_rejected(runtime):
    session = await runtime.sessions.create("sched")
    with pytest.raises(ProtocolError):
        await runtime.schedules.create(session["id"], "x", every="5 parsecs")


async def test_tick_fires_a_due_schedule(runtime):
    """A due schedule submits a turn with ``source='schedule'``."""
    session = await runtime.sessions.create("sched")
    row = await runtime.schedules.create(session["id"], "scheduled prompt", every="5m")
    # Force it due.
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    await runtime.db.execute(
        "UPDATE schedules SET next_run_at = ? WHERE id = ?", (past, row["id"])
    )
    fired = await runtime.schedules.tick()
    assert fired == 1
    turn = await runtime.db.fetch_one(
        "SELECT * FROM turns WHERE session_id = ? AND source = 'schedule'", (session["id"],)
    )
    assert turn is not None
    assert turn["prompt"] == "scheduled prompt"
    await runtime.turn_engine.cancel(session["id"])
    await runtime.turn_engine.wait_idle(session["id"])


async def test_tick_advances_a_recurring_schedule(runtime):
    session = await runtime.sessions.create("sched")
    row = await runtime.schedules.create(session["id"], "again", every="10m")
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    await runtime.db.execute(
        "UPDATE schedules SET next_run_at = ? WHERE id = ?", (past, row["id"])
    )
    await runtime.schedules.tick()
    updated = await runtime.schedules.get(row["id"])
    assert updated["last_run_at"] is not None
    assert updated["next_run_at"] > past
    await runtime.turn_engine.cancel(session["id"])
    await runtime.turn_engine.wait_idle(session["id"])


async def test_tick_deletes_a_one_shot_after_it_runs(runtime):
    session = await runtime.sessions.create("sched")
    later = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    row = await runtime.schedules.create(session["id"], "once only", at=later)
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    await runtime.db.execute(
        "UPDATE schedules SET next_run_at = ? WHERE id = ?", (past, row["id"])
    )
    await runtime.schedules.tick()
    assert await runtime.schedules.get(row["id"]) is None
    await runtime.turn_engine.cancel(session["id"])
    await runtime.turn_engine.wait_idle(session["id"])


async def test_paused_schedule_does_not_fire(runtime):
    session = await runtime.sessions.create("sched")
    row = await runtime.schedules.create(session["id"], "paused", every="5m")
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    await runtime.db.execute(
        "UPDATE schedules SET next_run_at = ? WHERE id = ?", (past, row["id"])
    )
    await runtime.schedules.set_paused(row["id"], True)
    assert await runtime.schedules.tick() == 0


async def test_expired_schedule_is_dropped(runtime):
    session = await runtime.sessions.create("sched")
    row = await runtime.schedules.create(
        session["id"], "expired", every="5m", expires_at="2020-01-01T00:00:00"
    )
    past = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
    await runtime.db.execute(
        "UPDATE schedules SET next_run_at = ? WHERE id = ?", (past, row["id"])
    )
    await runtime.schedules.tick()
    assert await runtime.schedules.get(row["id"]) is None


async def test_delete_is_session_scoped(runtime):
    first = await runtime.sessions.create("sched-a")
    second = await runtime.sessions.create("sched-b")
    row = await runtime.schedules.create(first["id"], "x", every="5m")
    assert await runtime.schedules.delete(row["id"], session_id=second["id"]) is False
    assert await runtime.schedules.delete(row["id"], session_id=first["id"]) is True


async def test_schedule_routes_over_ipc(client, runtime):
    session = await runtime.sessions.create("sched")
    created = await client.request(
        "schedule.create",
        {"session_id": session["id"], "prompt": "check", "every": "30m"},
    )
    schedule_id = created["schedule"]["id"]
    listed = await client.request("schedule.list", {"session_id": session["id"]})
    assert [row["id"] for row in listed["schedules"]] == [schedule_id]
    paused = await client.request("schedule.pause", {"schedule_id": schedule_id})
    assert paused["schedule"]["paused"] == 1
    deleted = await client.request("schedule.delete", {"schedule_id": schedule_id})
    assert deleted["deleted"] is True
