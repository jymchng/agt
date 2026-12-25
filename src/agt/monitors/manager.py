"""Monitors: watch a background process and wake the agent on new lines (WP5).

A monitor is a durable record that ties a session to a process's stdout. Each
batched burst of new lines becomes one *monitor event*, which the daemon turns
into a turn (so the model can react). Monitors outlive the client and the turn
that created them; they end when the stream ends, the script fails, the user
stops them, or the deadline expires (BG-11..BG-16).

The manager keeps an in-memory pump per running monitor and writes state to
``monitors`` so a reattach or a daemon restart can recover the records (a
restarted pump cannot reattach to a dead process, but the record survives so
the user sees why it stopped).
"""

from __future__ import annotations

import asyncio
import builtins
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from agt.monitors.filter import compile_filter, matches
from agt.seams import limit, operation, wording
from agt.utils import iso_now

logger = logging.getLogger(__name__)

__all__ = ["MonitorManager"]

TurnStarter = Callable[..., Awaitable[Any]]

#: Lines delivered per wake-up; the rest stay in the log (BG-16).
MAX_LINES_PER_EVENT = 200
#: Default coalescing window: lines arriving within this many seconds batch.
DEFAULT_BATCH_SECONDS = 0.5


class MonitorManager:
    """Start, track and stop durable line monitors."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self._tasks: dict[str, asyncio.Task] = {}
        self._stop: dict[str, asyncio.Event] = {}

    # ── lifecycle ───────────────────────────────────────────────────────────
    @operation("monitor.start", "(manager, session_id=, agent_id=, description=, command=, process_id=, ...) -> row.")
    async def start(
        self,
        *,
        session_id: str,
        agent_id: str | None,
        description: str,
        process_id: str | None = None,
        command: str | None = None,
        deadline: float | None = None,
        source: str = "process",
        batch_seconds: float = DEFAULT_BATCH_SECONDS,
        max_events: int | None = None,
        pattern: str | None = None,
        pattern_is_regex: bool = False,
    ) -> dict:
        monitor_id = f"mon_{uuid.uuid4().hex[:12]}"
        deadline_at = (
            iso_now_at(deadline) if deadline else None
        )
        await self.runtime.db.execute(
            "INSERT INTO monitors (id, session_id, agent_id, process_instance_id, description, source,"
            " state, deadline_at, batch_seconds, max_events, pattern, pattern_is_regex, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?)",
            (
                monitor_id,
                session_id,
                agent_id,
                process_id,
                description,
                source,
                deadline_at,
                batch_seconds,
                max_events,
                (str(pattern) if pattern else None),
                1 if pattern_is_regex else 0,
                iso_now(),
            ),
        )

        if command and not process_id:
            process_id = await self._spawn(process_id, command, session_id, agent_id)
            await self.runtime.db.execute(
                "UPDATE monitors SET process_instance_id = ? WHERE id = ?",
                (process_id, monitor_id),
            )

        task = asyncio.create_task(
            self._pump(monitor_id, process_id, deadline), name=f"monitor-{monitor_id}"
        )
        self._tasks[monitor_id] = task
        self._stop[monitor_id] = asyncio.Event()
        await self.runtime.dispatcher.emit(
            "monitor.started",
            session_id=session_id,
            agent_id=agent_id,
            monitor_id=monitor_id,
            description=description,
            deadline=deadline_at,
        )
        return await self.get(monitor_id) or {"id": monitor_id}

    @operation(
        "monitor.spawn", "Start the watched command: (manager, process_id, command, session_id, agent_id) -> process id."
    )
    async def _spawn(self, process_id, command, session_id, agent_id) -> str:
        from agt.processes.models import ProcessSpec

        spec = ProcessSpec(
            agent_id=agent_id or "monitor",
            session_id=session_id,
            argv=["/bin/sh", "-c", command],
            restart_policy="never",
        )
        instance = await self.runtime.supervisor.spawn(spec)
        return instance.instance_id

    @operation("monitor.stop", "(manager, monitor_id, reason=) -> row.")
    async def stop(self, monitor_id: str, *, reason: str = "stopped by user") -> dict:
        record = await self.get(monitor_id)
        if record is None:
            return {"id": monitor_id, "state": "missing"}
        event = self._stop.get(monitor_id)
        if event is not None:
            event.set()
        task = self._tasks.pop(monitor_id, None)
        if task is not None and not task.done():
            task.cancel()
        await self._end(monitor_id, "stopped", reason)
        return await self.get(monitor_id) or record

    async def _end(self, monitor_id: str, state: str, reason: str) -> None:
        await self.runtime.db.execute(
            "UPDATE monitors SET state = ?, ended_at = ?, end_reason = ? WHERE id = ? AND state = 'running'",
            (state, iso_now(), reason, monitor_id),
        )
        record = await self.get(monitor_id)
        if record is not None:
            await self.runtime.dispatcher.emit(
                "monitor.ended",
                session_id=record["session_id"],
                monitor_id=monitor_id,
                state=state,
                reason=reason,
            )

    # ── the pump ────────────────────────────────────────────────────────────
    async def _pump(self, monitor_id: str, process_id: str | None, deadline: float | None) -> None:
        stop = self._stop[monitor_id]
        # ``deadline`` is a duration in seconds (``start(deadline=60)`` is what
        # ``iso_now_at`` turns into the stored timestamp), so it is converted
        # once onto the monotonic clock the loop already reads. Comparing the
        # raw number with ``time.monotonic()`` expired every monitor at once.
        expires_at = time.monotonic() + deadline if deadline is not None else None
        offset = 0
        batch: list[str] = []
        try:
            while not stop.is_set():
                if expires_at is not None and time.monotonic() >= expires_at:
                    if batch:
                        await self._deliver(monitor_id, batch)
                    await self._end(monitor_id, "expired", "deadline expired")
                    return
                lines, offset, status = await self._read(process_id, offset)
                if lines:
                    batch.extend(lines)
                if batch:
                    # Coalesce for one batch window, then deliver.
                    await asyncio.sleep(limit("monitor.batch_seconds", DEFAULT_BATCH_SECONDS))
                    more, offset, status = await self._read(process_id, offset)
                    batch.extend(more)
                    await self._deliver(monitor_id, batch)
                    batch = []
                if status in ("exited", "missing"):
                    break
                await asyncio.sleep(limit("monitor.poll_seconds", 0.1))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("monitor %s pump failed: %s", monitor_id, exc)
            await self._end(monitor_id, "failed", str(exc))
            return
        finally:
            self._tasks.pop(monitor_id, None)
        record = await self.get(monitor_id)
        if record and record["state"] == "running":
            state, reason = ("failed", "script failed") if _exit_failed(process_id) else ("ended", "stream ended")
            await self._end(monitor_id, state, reason)

    async def _read(self, process_id: str | None, offset: int):
        if not process_id:
            return [], offset, "missing"
        try:
            result = await self.runtime.supervisor.read_logs(process_id, offset=offset)
        except Exception:
            return [], offset, "missing"
        lines = result.get("lines") or []
        return lines, result.get("next_offset", offset), result.get("status", "running")

    @operation(
        "monitor.deliver", "Wake the session with new lines: (manager, monitor_id, lines). Skip it to spend no turn."
    )
    async def _deliver(self, monitor_id: str, lines: builtins.list[str]) -> None:
        record = await self.get(monitor_id)
        if record is None:
            return
        # The line filter (STANCE-04) runs here, before anything is spent: the
        # whole point of a pattern is that an unmatched burst does not cost a
        # model turn. Filtering before trimming matters too — matching against a
        # burst that had already been truncated would hide matches past the cap.
        line_filter = compile_filter(
            record.get("pattern"), is_regex=bool(record.get("pattern_is_regex"))
        )
        if line_filter is not None:
            kept = [line for line in lines if matches(line_filter, line)]
            if not kept:
                return
            lines = kept
        trimmed = lines[: limit("monitor.max_lines", MAX_LINES_PER_EVENT)]
        dropped = len(lines) - len(trimmed)
        text = "\n".join(trimmed)
        if dropped:
            text += wording("monitor.dropped", "\n… +{count} more lines", count=dropped)
        await self.runtime.db.execute(
            "UPDATE monitors SET events_seen = events_seen + 1 WHERE id = ?", (monitor_id,)
        )
        await self.runtime.dispatcher.emit(
            "monitor.event",
            session_id=record["session_id"],
            monitor_id=monitor_id,
            description=record["description"],
            lines=trimmed,
            dropped=dropped,
        )
        await self.runtime.items.append(
            record["session_id"],
            "monitor",
            content=text,
            payload={"monitor_id": monitor_id, "description": record["description"]},
        )
        await self.runtime.turn_engine.submit(
            record["session_id"],
            wording(
                "monitor.event",
                'Monitor "{description}" produced output:\n{text}',
                description=record["description"],
                text=text,
            ),
            source="monitor",
            payload={"monitor_id": monitor_id},
        )

    # ── queries ─────────────────────────────────────────────────────────────
    async def get(self, monitor_id: str) -> dict | None:
        return await self.runtime.db.fetch_one("SELECT * FROM monitors WHERE id = ?", (monitor_id,))

    async def list(
        self, session_id: str | None = None, *, running_only: bool = False
    ) -> builtins.list[dict]:
        clauses, params = [], []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if running_only:
            clauses.append("state = 'running'")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return await self.runtime.db.fetch_all(
            f"SELECT * FROM monitors{where} ORDER BY created_at", tuple(params)
        )

    async def running_count(self, session_id: str) -> int:
        rows = await self.runtime.db.fetch_one(
            "SELECT COUNT(*) AS n FROM monitors WHERE session_id = ? AND state = 'running'",
            (session_id,),
        )
        return int(rows["n"]) if rows else 0

    async def recover(self) -> int:
        """Mark monitors whose pump is gone as ended after a daemon restart."""
        rows = await self.list(running_only=True)
        count = 0
        for row in rows:
            if row["id"] not in self._tasks:
                await self._end(row["id"], "ended", "daemon restarted")
                count += 1
        return count

    async def stop_all(self, session_id: str) -> int:
        rows = await self.list(session_id, running_only=True)
        for row in rows:
            await self.stop(row["id"])
        return len(rows)


def iso_now_at(seconds: float) -> str:
    """An ISO timestamp *seconds* from now (for a deadline column)."""
    from datetime import UTC, datetime, timedelta

    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


def _exit_failed(process_id: str | None) -> bool:  # pragma: no cover - resolved by the supervisor
    return False
