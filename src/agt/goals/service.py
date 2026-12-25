"""The goal evaluator and its durable record.

A goal is one condition the session keeps working toward. The engine calls
:meth:`GoalService.evaluate` after a turn completes. The evaluator runs one
short, tool-less model call that answers ``met`` or ``not met`` plus a next
step; ``not met`` queues a continuation turn. The guards:

* the user's own work always wins — no continuation is queued while a
  non-goal turn is queued or running, or while a goal turn already is;
* one evaluation per session at a time, and a verdict is discarded if the
  goal was cleared or replaced while the evaluator was thinking;
* ``MAX_ATTEMPTS`` bounds the loop, after which the goal is marked
  ``blocked`` and reported instead of silently spinning;
* an evaluation failure is *not* treated as "not met": a provider error
  leaves the goal ``active`` and does nothing, and three failures in a row
  pause the goal with the reason recorded rather than retrying forever.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

from agt.exceptions import NotFoundError
from agt.plugins import points, registry
from agt.providers.base import Request
from agt.seams import limit, operation, wording
from agt.utils import iso_now

__all__ = ["MAX_ATTEMPTS", "GoalService"]

logger = logging.getLogger(__name__)

#: How many continuation turns one goal may queue before it is marked blocked.
MAX_ATTEMPTS = 10

#: How many evaluations in a row may fail before the goal is paused and the
#: reason recorded. Each failure before that is retried with backoff.
MAX_EVALUATION_FAILURES = 3

#: The first retry delay; it doubles for each failure after that. A transient
#: provider error must not leave a goal active with nothing running, and a
#: retry storm against a down endpoint must not either.
RETRY_BASE_SECONDS = 2.0

#: The most transcript text the evaluator is shown, in characters. A long
#: session must not overflow the judge's context and take the goal down with it.
TRANSCRIPT_BUDGET = 24_000

#: Per-item cap inside the transcript excerpt.
TRANSCRIPT_ITEM_CHARS = 2_000

#: The most a goal condition may be, in characters.
MAX_CONDITION_CHARS = 4_000

EVALUATOR_PROMPT = """You are checking whether a session goal has been met.
Answer with JSON only, no prose, in this shape:
{"met": true|false, "reason": "<one short sentence>", "next": "<the single next action if not met>"}
Judge only from the transcript; do not assume work that is not shown."""

#: The event emitted for each state a goal can move to.
_STATE_EVENT = registry(
    "goal.state_events",
    {
        "active": "goal.resumed",
        "paused": "goal.paused",
        "blocked": "goal.blocked",
        "met": "goal.met",
    },
    "Goal state -> the event emitted on entering it. A new key is a new state.",
)

EXCERPT = points.declare(
    "goal.transcript", "filter", "The transcript text the goal evaluator judges from (context: session_id, items)."
)


class GoalService:
    """Create, evaluate and clear the goal attached to a session."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime
        #: Sessions whose evaluator is in flight. Kept in this process only:
        #: the daemon is the only writer of its database.
        self._evaluating: set[str] = set()
        #: One lock per session, held for the short read-check-write sections
        #: (never across a model call), so a clear cannot land between a
        #: verdict being accepted and its continuation being queued.
        self._locks: dict[str, asyncio.Lock] = {}
        #: Pending retry of a failed judge call, one per session. Cancelled
        #: when the goal is cleared or replaced (the retry would be about a
        #: goal that no longer exists).
        self._retries: dict[str, asyncio.Task] = {}

    def _lock(self, session_id: str) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    def _cancel_retry(self, session_id: str) -> None:
        """Drop a pending judge retry; never cancels the task that is running it."""
        task = self._retries.pop(session_id, None)
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    # ── records ─────────────────────────────────────────────────────────────
    @operation("goal.set", "(service, session_id, condition, replace=) -> row.")
    async def set(self, session_id: str, condition: str, *, replace: bool = True) -> dict:
        async with self._lock(session_id):
            return await self._set_locked(session_id, condition, replace=replace)

    async def _set_locked(self, session_id: str, condition: str, *, replace: bool) -> dict:
        """Record *condition* as the session's goal, restarting its counts.

        The session must exist: a goal row for an unknown session would be an
        orphan nothing can ever evaluate or clear.
        """
        await self.runtime.sessions.get(session_id)
        condition = condition.strip()
        if not condition:
            raise ValueError("a goal needs a condition")
        longest = limit("goal.max_condition_chars", MAX_CONDITION_CHARS)
        if len(condition) > longest:
            raise ValueError(f"a goal may be at most {longest} characters")
        # A retry for the previous goal must not fire against this one.
        self._cancel_retry(session_id)
        now = iso_now()
        existing = await self.get(session_id)
        if existing is not None and not replace:
            return existing
        # A new goal starts its own clock: the elapsed time and turn count a
        # status line reports belong to *this* condition, not to the one it
        # replaced.
        await self.runtime.db.execute(
            "INSERT INTO goals (session_id, condition, state, created_at, updated_at,"
            " attempts) VALUES (?, ?, 'active', ?, ?, 0)"
            " ON CONFLICT(session_id) DO UPDATE SET condition = excluded.condition,"
            " state = 'active', attempts = 0, last_verdict = NULL,"
            " created_at = excluded.created_at, updated_at = excluded.updated_at",
            (session_id, condition, now, now),
        )
        await self.runtime.dispatcher.emit(
            "goal.set",
            session_id=session_id,
            condition=condition,
            state="active",
            created_at=now,
            updated_at=now,
        )
        row = await self.get(session_id)
        assert row is not None
        return row

    async def get(self, session_id: str) -> dict | None:
        return await self.runtime.db.fetch_one(
            "SELECT * FROM goals WHERE session_id = ?", (session_id,)
        )

    @operation("goal.clear", "(service, session_id) -> whether there was one.")
    async def clear(self, session_id: str) -> bool:
        async with self._lock(session_id):
            row = await self.get(session_id)
            if row is None:
                return False
            self._cancel_retry(session_id)
            await self.runtime.db.execute(
                "DELETE FROM goals WHERE session_id = ?", (session_id,)
            )
            await self.runtime.dispatcher.emit(
                "goal.cleared", session_id=session_id, condition=row["condition"]
            )
            return True

    async def pause(self, session_id: str, state: str = "paused") -> dict:
        """Move the goal to *state* and announce it (``active`` resumes)."""
        async with self._lock(session_id):
            return await self._transition(session_id, state)

    @operation("goal.transition", "(service, session_id, state, verdict=, reason=) -> row.")
    async def _transition(
        self,
        session_id: str,
        state: str,
        *,
        verdict: dict | None = None,
        reason: str = "",
    ) -> dict:
        if state not in _STATE_EVENT:
            raise ValueError(f"unknown goal state {state!r}")
        await self.runtime.db.execute(
            "UPDATE goals SET state = ?, last_verdict = COALESCE(?, last_verdict),"
            " updated_at = ? WHERE session_id = ?",
            (
                state,
                json.dumps(verdict) if verdict is not None else None,
                iso_now(),
                session_id,
            ),
        )
        row = await self.get(session_id)
        if row is None:
            raise NotFoundError(f"no goal for session {session_id!r}")
        await self.runtime.dispatcher.emit(
            _STATE_EVENT[state],
            session_id=session_id,
            condition=row["condition"],
            state=state,
            attempts=int(row["attempts"] or 0),
            updated_at=row["updated_at"],
            **({"reason": reason} if reason else {}),
        )
        return row

    # ── evaluation ──────────────────────────────────────────────────────────
    @operation(
        "goal.evaluate", "Judge the goal after a turn and queue the next one: (service, session_id, engine=) -> outcome."
    )
    async def evaluate(self, session_id: str, *, engine: Any) -> dict:
        """Judge the goal and queue the next turn when it is not yet met.

        The model call happens outside any lock so a ``/goal clear`` is not
        held up by it; the verdict is applied only if the goal is still the
        same active goal afterwards.
        """
        if session_id in self._evaluating:
            return {"attempted": False, "reason": "evaluation already running"}
        goal = await self.get(session_id)
        if goal is None or goal["state"] != "active":
            return {"attempted": False, "reason": "no active goal"}
        if await self._user_is_waiting(session_id):
            # The user has work queued; their turn goes first and the goal is
            # re-evaluated after it.
            return {"attempted": False, "reason": "user turn queued"}
        if await self._goal_turn_waiting(session_id):
            # One continuation at a time: a second would run the same goal twice.
            return {"attempted": False, "reason": "goal turn queued"}

        self._evaluating.add(session_id)
        try:
            try:
                verdict = await self._judge(session_id, goal, engine)
            except Exception as exc:  # provider hiccup: retry, then pause
                logger.debug("goal evaluation failed: %s", exc)
                return await self._evaluation_failed(session_id, goal, str(exc), engine)

            async with self._lock(session_id):
                # This evaluation answered (or is about to); a retry scheduled
                # for an earlier failure is no longer needed.
                self._cancel_retry(session_id)
                current = await self.get(session_id)
                if (
                    current is None
                    or current["state"] != "active"
                    or current["condition"] != goal["condition"]
                ):
                    # Cleared or replaced while the judge was thinking: the
                    # verdict is about a goal that no longer exists.
                    return {"attempted": False, "reason": "goal changed during evaluation"}
                if await self._goal_turn_waiting(session_id):
                    # Another evaluation applied its verdict first and queued
                    # the continuation; this one must not queue a second.
                    return {"attempted": False, "reason": "goal turn queued"}

                attempts = int(current["attempts"]) + 1
                if verdict.get("met"):
                    row = await self._transition(session_id, "met", verdict=verdict)
                    stats = await self.stats(row)
                    await self.runtime.items.append(
                        session_id,
                        "goal",
                        content=wording("goal.met", "✔ Goal achieved: {condition}", condition=row["condition"]),
                        payload={"condition": row["condition"], "verdict": verdict, **stats},
                    )
                    return {"attempted": False, "met": True, "verdict": verdict, "stats": stats}

                if attempts >= limit("goal.max_attempts", MAX_ATTEMPTS):
                    row = await self._transition(
                        session_id, "blocked", verdict=verdict, reason="attempt limit reached"
                    )
                    stats = await self.stats(row)
                    await self.runtime.items.append(
                        session_id,
                        "goal",
                        content=wording(
                            "goal.blocked",
                            "Goal not met after {attempts} attempts: {condition}\nLast verdict: {reason}",
                            attempts=attempts,
                            condition=row["condition"],
                            reason=verdict.get("reason", ""),
                        ),
                        payload={
                            "condition": row["condition"],
                            "verdict": verdict,
                            "blocked": True,
                            **stats,
                        },
                    )
                    return {
                        "attempted": False,
                        "blocked": True,
                        "verdict": verdict,
                        "stats": stats,
                    }

                await self.runtime.db.execute(
                    "UPDATE goals SET last_verdict = ?, attempts = ?, updated_at = ?"
                    " WHERE session_id = ? AND state = 'active'",
                    (json.dumps(verdict), attempts, iso_now(), session_id),
                )
                step = (
                    verdict.get("next")
                    or verdict.get("reason")
                    or wording("goal.default_step", "continue working on the condition")
                )
                # The continuation may start and finish before this coroutine
                # returns; drop the in-flight marker first so its own
                # evaluation is not turned away as a duplicate.
                self._evaluating.discard(session_id)
                await engine.submit(
                    session_id,
                    wording(
                        "goal.continue",
                        "Continue working towards the goal: {condition}\nStill to do: {step}",
                        condition=current["condition"],
                        step=step,
                    ),
                    source="goal",
                    payload={"goal": current["condition"], "attempt": attempts},
                    idempotency_key=f"goal-{current['created_at']}-{attempts}",
                )
                return {"attempted": True, "verdict": verdict, "attempt": attempts}
        finally:
            self._evaluating.discard(session_id)

    async def _evaluation_failed(
        self, session_id: str, goal: dict, error: str, engine: Any
    ) -> dict:
        """Count a failed evaluation; retry with backoff, then pause.

        A single provider hiccup must not leave the goal active with nothing
        running, and a down endpoint must not be hammered: the first failures
        schedule a retry at an exponential delay, and the last one pauses the
        goal with the reason recorded for ``/goal`` to show.
        """
        async with self._lock(session_id):
            current = await self.get(session_id)
            if current is None or current["state"] != "active":
                return {"attempted": False, "reason": f"evaluation error: {error}"}
            try:
                previous = json.loads(current.get("last_verdict") or "{}")
            except (TypeError, ValueError):
                previous = {}
            failures = int(previous.get("evaluation_failures") or 0) + 1
            record = json.dumps({"evaluation_failures": failures, "error": error[:400]})
            if failures >= limit("goal.max_evaluation_failures", MAX_EVALUATION_FAILURES):
                # No retry: the goal stops here, and the reason is kept for
                # ``/goal`` to show.
                self._cancel_retry(session_id)
                await self.runtime.db.execute(
                    "UPDATE goals SET state = 'paused', last_verdict = ?, updated_at = ?"
                    " WHERE session_id = ? AND state = 'active'",
                    (record, iso_now(), session_id),
                )
                row = await self.get(session_id)
                if row is not None and row["state"] == "paused":
                    await self.runtime.dispatcher.emit(
                        "goal.paused",
                        session_id=session_id,
                        condition=row["condition"],
                        state="paused",
                        reason=f"evaluation failed {failures} times: {error[:200]}",
                    )
                return {
                    "attempted": False,
                    "reason": f"evaluation error: {error}",
                    "paused": True,
                }
            await self.runtime.db.execute(
                "UPDATE goals SET last_verdict = ?, updated_at = ? WHERE session_id = ?",
                (record, iso_now(), session_id),
            )
            delay = limit("goal.retry_seconds", RETRY_BASE_SECONDS) * (2 ** (failures - 1))
            self._schedule_retry(session_id, engine, delay, str(current["condition"]))
            return {
                "attempted": False,
                "reason": f"evaluation error: {error}",
                "retry_in": delay,
            }

    def _schedule_retry(
        self, session_id: str, engine: Any, delay: float, condition: str
    ) -> None:
        """Retry a failed judge after *delay*, replacing any pending retry."""
        self._cancel_retry(session_id)
        task = asyncio.create_task(
            self._retry_after(session_id, engine, delay, condition),
            name=f"goal-retry-{session_id}",
        )
        self._retries[session_id] = task
        task.add_done_callback(
            lambda done, sid=session_id: self._retry_finished(sid, done)
        )

    def _retry_finished(self, session_id: str, task: asyncio.Task) -> None:
        if self._retries.get(session_id) is task:
            self._retries.pop(session_id, None)

    async def _retry_after(
        self, session_id: str, engine: Any, delay: float, condition: str
    ) -> None:
        try:
            await asyncio.sleep(delay)
            current = await self.get(session_id)
            if (
                current is None
                or current["state"] != "active"
                or current["condition"] != condition
            ):
                return
            if await self._user_is_waiting(session_id) or await self._goal_turn_waiting(
                session_id
            ):
                # A turn is queued or running; its own evaluation follows it.
                return
            await self.evaluate(session_id, engine=engine)
        except asyncio.CancelledError:
            raise
        except Exception:  # never let a retry take the daemon down
            logger.debug("goal retry failed", exc_info=True)

    async def reason(self, goal: dict | None) -> str:
        """Why a goal is paused or blocked, for the status dialog.

        Empty for an active or achieved goal: its summary already says where it
        stands, and an old verdict's reason would read as news.
        """
        if not goal or goal.get("state") not in {"paused", "blocked"}:
            return ""
        try:
            record = json.loads(goal.get("last_verdict") or "{}")
        except (TypeError, ValueError):
            return ""
        if not isinstance(record, dict):
            return ""
        return str(record.get("error") or record.get("reason") or "")

    @operation(
        "goal.judge", "The verdict itself: (service, session_id, goal, engine) -> {met, reason, next}. A test run can replace the model."
    )
    async def _judge(self, session_id: str, goal: dict, engine: Any) -> dict:
        config = await engine.model_config_for(session_id)
        provider = engine.provider_factory(config)
        items = await self.runtime.items.list(session_id, include_hidden=True)
        transcript = await points.apply_async(
            EXCERPT, _transcript_excerpt(items), session_id=session_id, items=items
        )
        request = Request(
            messages=[
                {
                    "role": "user",
                    "content": wording(
                        "goal.question",
                        "Goal condition: {condition}\n\nTranscript so far:\n{transcript}\n\nIs the goal met?",
                        condition=goal["condition"],
                        transcript=transcript or "(empty)",
                    ),
                }
            ],
            system=wording("goal.evaluator", EVALUATOR_PROMPT),
            tools=[],
            max_tokens=limit("goal.verdict_tokens", 512),
            temperature=0.0,
        )
        text_parts: list[str] = []
        async for event in provider.stream(request):
            if event.kind == "text" and event.text:
                text_parts.append(event.text)
        return _parse_verdict("".join(text_parts))

    async def stats(self, goal: dict) -> dict:
        """Turns, tokens and seconds since the goal was set, for the summary.

        Only what is recorded: a session whose turns carry no usage counts
        zero tokens, and the TUI leaves the token field out rather than
        claiming a number the daemon does not have.
        """
        row = await self.runtime.db.fetch_one(
            "SELECT COUNT(*) AS turns,"
            " COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)), 0) AS tokens"
            " FROM turns WHERE session_id = ? AND queued_at >= ?",
            (goal["session_id"], goal["created_at"]),
        )
        return {
            "turns": int(row["turns"]) if row else 0,
            "tokens": int(row["tokens"]) if row else 0,
            "elapsed_seconds": max(0, int(_seconds_since(goal.get("created_at")))),
        }

    async def _user_is_waiting(self, session_id: str) -> bool:
        row = await self.runtime.db.fetch_one(
            "SELECT COUNT(*) AS n FROM turns WHERE session_id = ? AND source != 'goal'"
            " AND status IN ('queued', 'running')",
            (session_id,),
        )
        return bool(row and int(row["n"]) > 0)

    async def _goal_turn_waiting(self, session_id: str) -> bool:
        row = await self.runtime.db.fetch_one(
            "SELECT COUNT(*) AS n FROM turns WHERE session_id = ? AND source = 'goal'"
            " AND status IN ('queued', 'running')",
            (session_id,),
        )
        return bool(row and int(row["n"]) > 0)


def _transcript_excerpt(items: list[dict], *, budget: int | None = None) -> str:
    """The newest items that fit *budget*, oldest first.

    A judge needs the end of the session (what was just tried and what is
    still missing) far more than its beginning, so the budget is spent from
    the back. Each item is capped so one huge tool result cannot crowd out
    everything else.
    """
    if budget is None:
        budget = limit("goal.transcript_chars", TRANSCRIPT_BUDGET)
    item_chars = limit("goal.transcript_item_chars", TRANSCRIPT_ITEM_CHARS)
    chunks: list[str] = []
    used = 0
    for item in reversed(items):
        content = str(item.get("content") or "")[:item_chars]
        chunk = f"{item.get('kind')}: {content}"
        if used + len(chunk) > budget and chunks:
            break
        chunks.append(chunk)
        used += len(chunk) + 2
    chunks.reverse()
    return "\n\n".join(chunks)


def _seconds_since(created_at: Any) -> float:
    text = str(created_at or "")
    if not text:
        return 0.0
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    # A clock that moved backwards (or a row written by a machine ahead of
    # this one) must not produce negative elapsed time.
    return max(0.0, (datetime.now(UTC) - moment).total_seconds())


def _parse_verdict(text: str) -> dict:
    """Read the evaluator's JSON, tolerating a fenced or chatty answer."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1] if "```" in cleaned[3:] else cleaned
        cleaned = cleaned.removeprefix("json").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict) and "met" in data:
            return {
                "met": bool(data.get("met")),
                "reason": str(data.get("reason") or ""),
                "next": str(data.get("next") or ""),
            }
    # Unparseable answer: do not pretend the goal is met, and do not spin.
    return {"met": False, "reason": cleaned[:400] or "no verdict", "next": "", "unparsed": True}
