"""Cron/interval/one-shot schedules and the daemon tick that fires them."""

from __future__ import annotations

import builtins
import logging
from datetime import datetime, timedelta

from agt.exceptions import NotFoundError, ProtocolError
from agt.utils import iso_now, new_id

__all__ = ["ScheduleService", "describe", "next_run_after", "parse_cron"]

logger = logging.getLogger(__name__)

_FIELD_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))
_FIELD_NAMES = ("minute", "hour", "day-of-month", "month", "day-of-week")
_DAY_NAMES = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


# ── cron parsing ─────────────────────────────────────────────────────────────
def parse_cron(expression: str) -> list[set[int]]:
    """Parse a 5-field cron expression into the set of allowed values."""
    fields = expression.split()
    if len(fields) != 5:
        raise ProtocolError(
            f"cron expression needs 5 fields (minute hour day month weekday), got {len(fields)}"
        )
    parsed: list[set[int]] = []
    for index, field in enumerate(fields):
        low, high = _FIELD_RANGES[index]
        parsed.append(_parse_field(field, low, high, index))
    return parsed


def _parse_field(field: str, low: int, high: int, index: int) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            raise ProtocolError(f"empty {_FIELD_NAMES[index]} field")
        step = 1
        if "/" in part:
            part, _, raw_step = part.partition("/")
            try:
                step = int(raw_step)
            except ValueError as exc:
                raise ProtocolError(f"bad step {raw_step!r} in {_FIELD_NAMES[index]}") from exc
            if step < 1:
                raise ProtocolError(f"step must be at least 1 in {_FIELD_NAMES[index]}")
        if part in ("*", ""):
            start, end = low, high
        elif "-" in part:
            raw_start, _, raw_end = part.partition("-")
            start = _value(raw_start, index)
            end = _value(raw_end, index)
        else:
            start = _value(part, index)
            end = high if step > 1 else start
        if start < low or end > high or start > end:
            raise ProtocolError(
                f"{_FIELD_NAMES[index]} value {part!r} outside {low}-{high}"
            )
        values.update(range(start, end + 1, step))
    if not values:
        raise ProtocolError(f"{_FIELD_NAMES[index]} field matches nothing")
    return values


def _value(raw: str, index: int) -> int:
    token = raw.strip().lower()
    if index == 4 and token in _DAY_NAMES:
        return _DAY_NAMES[token]
    if index == 3 and token in _MONTH_NAMES:
        return _MONTH_NAMES[token]
    try:
        return int(token)
    except ValueError as exc:
        raise ProtocolError(f"bad value {raw!r} in {_FIELD_NAMES[index]}") from exc


def next_run_after(expression: str, after: datetime) -> datetime:
    """The first matching minute strictly after *after* (local time)."""
    allowed = parse_cron(expression)
    minutes, hours, days, months, weekdays = allowed
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    # A cron expression matches at most a year ahead; the search is bounded.
    limit = candidate + timedelta(days=366)
    while candidate <= limit:
        if (
            candidate.month in months
            and candidate.day in days
            and candidate.hour in hours
            and candidate.minute in minutes
            and (candidate.weekday() + 1) % 7 in weekdays
        ):
            return candidate
        candidate += timedelta(minutes=1)
    raise ProtocolError(f"cron expression {expression!r} never matches")


def describe(kind: str, spec: str, recurring: bool) -> str:
    """A short human sentence for a schedule (shown dimmed in the TUI)."""
    if kind == "interval":
        return f"every {spec}"
    if kind == "once":
        return f"once at {spec}"
    when = "every" if recurring else "at"
    return f"{when} {spec}"


# ── service ──────────────────────────────────────────────────────────────────
class ScheduleService:
    """Durable scheduled prompts and the tick that fires them."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self._ticking = False

    async def create(
        self,
        session_id: str,
        prompt: str,
        *,
        cron: str | None = None,
        every: str | None = None,
        at: str | None = None,
        recurring: bool = True,
        expires_at: str | None = None,
    ) -> dict:
        if not prompt.strip():
            raise ProtocolError("a schedule needs a prompt")
        if sum(1 for value in (cron, every, at) if value) != 1:
            raise ProtocolError("give exactly one of cron, every or at")
        now = datetime.now()
        if cron:
            kind, spec = "cron", cron.strip()
            next_at = next_run_after(spec, now)
            recurring = True
        elif every:
            kind, spec = "interval", every.strip()
            delta = _parse_interval(spec)
            next_at = now + delta
            recurring = True
        else:
            kind, spec = "once", str(at).strip()
            next_at = _parse_when(spec)
            recurring = False
            if next_at <= now:
                raise ProtocolError(f"scheduled time {spec} is in the past")
        schedule_id = new_id("sched")
        await self.runtime.db.execute(
            "INSERT INTO schedules (id, session_id, kind, spec, prompt, recurring, created_at,"
            " next_run_at, expires_at, paused) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (
                schedule_id,
                session_id,
                kind,
                spec,
                prompt,
                1 if recurring else 0,
                iso_now(),
                next_at.isoformat(timespec="seconds"),
                expires_at,
            ),
        )
        row = await self.get(schedule_id)
        assert row is not None
        await self.runtime.dispatcher.emit(
            "schedule.created",
            session_id=session_id,
            schedule_id=schedule_id,
            description=describe(kind, spec, recurring),
            next_run_at=row["next_run_at"],
        )
        return row

    async def get(self, schedule_id: str) -> dict | None:
        return await self.runtime.db.fetch_one(
            "SELECT * FROM schedules WHERE id = ?", (schedule_id,)
        )

    async def list(self, session_id: str | None = None) -> builtins.list[dict]:
        rows = await self.runtime.db.fetch_all(
            "SELECT * FROM schedules"
            + (" WHERE session_id = ?" if session_id else "")
            + " ORDER BY created_at",
            (session_id,) if session_id else (),
        )
        return [
            {**row, "description": describe(row["kind"], row["spec"], bool(row["recurring"]))}
            for row in rows
        ]

    async def delete(self, schedule_id: str, *, session_id: str | None = None) -> bool:
        row = await self.get(schedule_id)
        if row is None or (session_id and row["session_id"] != session_id):
            return False
        await self.runtime.db.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        await self.runtime.dispatcher.emit(
            "schedule.deleted", session_id=row["session_id"], schedule_id=schedule_id
        )
        return True

    async def set_paused(self, schedule_id: str, paused: bool) -> dict:
        row = await self.get(schedule_id)
        if row is None:
            raise NotFoundError(f"schedule {schedule_id!r} not found")
        await self.runtime.db.execute(
            "UPDATE schedules SET paused = ? WHERE id = ?", (1 if paused else 0, schedule_id)
        )
        updated = await self.get(schedule_id)
        assert updated is not None
        return updated

    # ── the tick ────────────────────────────────────────────────────────────
    async def tick(self, now: datetime | None = None) -> int:
        """Fire every due schedule; return how many ran."""
        if self._ticking:  # pragma: no cover - a second tick cannot overlap
            return 0
        self._ticking = True
        fired = 0
        try:
            now = (now or datetime.now()).replace(second=0, microsecond=0)
            rows = await self.runtime.db.fetch_all(
                "SELECT * FROM schedules WHERE paused = 0 AND next_run_at IS NOT NULL"
                " AND next_run_at <= ?",
                (now.isoformat(timespec="seconds"),),
            )
            for row in rows:
                if await self._fire(row, now):
                    fired += 1
        finally:
            self._ticking = False
        return fired

    async def _fire(self, row: dict, now: datetime) -> bool:
        if row["expires_at"] and row["expires_at"] <= now.isoformat(timespec="seconds"):
            await self.delete(row["id"])
            return False
        engine = getattr(self.runtime, "turn_engine", None)
        if engine is None:  # pragma: no cover - engine is always wired
            return False
        try:
            await engine.submit(
                row["session_id"],
                row["prompt"],
                source="schedule",
                payload={"schedule_id": row["id"], "spec": row["spec"]},
            )
        except Exception:
            logger.exception("schedule %s failed to submit", row["id"])
            return False
        fired_at = now.isoformat(timespec="seconds")
        if row["recurring"]:
            try:
                if row["kind"] == "cron":
                    following = next_run_after(row["spec"], now)
                else:
                    following = now + _parse_interval(row["spec"])
            except ProtocolError:
                await self.delete(row["id"])
                return True
            await self.runtime.db.execute(
                "UPDATE schedules SET last_run_at = ?, next_run_at = ? WHERE id = ?",
                (fired_at, following.isoformat(timespec="seconds"), row["id"]),
            )
        else:
            await self.delete(row["id"])
        await self.runtime.dispatcher.emit(
            "schedule.fired", session_id=row["session_id"], schedule_id=row["id"]
        )
        await self.runtime.items.append(
            row["session_id"],
            "schedule",
            content=row["prompt"],
            payload={"schedule_id": row["id"], "spec": row["spec"]},
        )
        return True


# ── spec helpers ─────────────────────────────────────────────────────────────
_INTERVAL_UNITS = {
    "s": "seconds",
    "m": "minutes",
    "h": "hours",
    "d": "days",
    "sec": "seconds",
    "secs": "seconds",
    "second": "seconds",
    "seconds": "seconds",
    "min": "minutes",
    "mins": "minutes",
    "minute": "minutes",
    "minutes": "minutes",
    "hour": "hours",
    "hours": "hours",
    "day": "days",
    "days": "days",
}


def _parse_interval(spec: str) -> timedelta:
    text = spec.strip().lower().replace("every", "", 1).strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    unit = text[len(digits) :].strip() or "m"
    if not digits:
        raise ProtocolError(f"interval {spec!r} needs a number, e.g. 5m")
    unit = _INTERVAL_UNITS.get(unit)
    if unit is None:
        raise ProtocolError(f"unknown interval unit in {spec!r}; use s, m, h or d")
    amount = int(digits)
    if amount < 1:
        raise ProtocolError("interval must be at least one unit")
    return timedelta(**{unit: amount})


def _parse_when(spec: str) -> datetime:
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(spec, fmt)
        except ValueError:
            continue
    raise ProtocolError(f"could not read scheduled time {spec!r}; use YYYY-MM-DDTHH:MM")
