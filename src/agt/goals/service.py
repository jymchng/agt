"""The goal evaluator and its durable record.

The engine calls :meth:`GoalService.evaluate` after a turn completes. The
evaluator runs one short, tool-less model call that answers ``met`` or
``not met`` plus a next step; ``not met`` queues a continuation turn. Three
guards keep it honest:

* the user's own messages always win — a goal turn is only queued when no
  user turn is queued or running;
* ``MAX_ATTEMPTS`` bounds the loop, after which the goal is marked
  ``blocked`` and reported instead of silently spinning;
* an evaluation failure is *not* treated as "not met": a provider error
  leaves the goal ``active`` and does nothing.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from agt.exceptions import NotFoundError
from agt.providers.base import Request
from agt.utils import iso_now

__all__ = ["MAX_ATTEMPTS", "GoalService"]

logger = logging.getLogger(__name__)

#: How many continuation turns one goal may queue before it is marked blocked.
MAX_ATTEMPTS = 10

EVALUATOR_PROMPT = """You are checking whether a session goal has been met.
Answer with JSON only, no prose, in this shape:
{"met": true|false, "reason": "<one short sentence>", "next": "<the single next action if not met>"}"""


class GoalService:
    """Create, evaluate and clear the goal attached to a session."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime

    # ── records ─────────────────────────────────────────────────────────────
    async def set(self, session_id: str, condition: str, *, replace: bool = True) -> dict:
        condition = condition.strip()
        if not condition:
            raise ValueError("a goal needs a condition")
        now = iso_now()
        existing = await self.get(session_id)
        if existing is not None and not replace:
            return existing
        if existing is None:
            await self.runtime.db.execute(
                "INSERT INTO goals (session_id, condition, state, created_at, updated_at,"
                " attempts) VALUES (?, ?, 'active', ?, ?, 0)",
                (session_id, condition, now, now),
            )
        else:
            await self.runtime.db.execute(
                "UPDATE goals SET condition = ?, state = 'active', attempts = 0,"
                " last_verdict = NULL, updated_at = ? WHERE session_id = ?",
                (condition, now, session_id),
            )
        await self.runtime.dispatcher.emit(
            "goal.set", session_id=session_id, condition=condition
        )
        row = await self.get(session_id)
        assert row is not None
        return row

    async def get(self, session_id: str) -> dict | None:
        return await self.runtime.db.fetch_one(
            "SELECT * FROM goals WHERE session_id = ?", (session_id,)
        )

    async def clear(self, session_id: str) -> bool:
        row = await self.get(session_id)
        if row is None:
            return False
        await self.runtime.db.execute("DELETE FROM goals WHERE session_id = ?", (session_id,))
        await self.runtime.dispatcher.emit("goal.cleared", session_id=session_id)
        return True

    async def pause(self, session_id: str, state: str = "paused") -> dict:
        if state not in {"active", "paused", "blocked", "met"}:
            raise ValueError(f"unknown goal state {state!r}")
        await self.runtime.db.execute(
            "UPDATE goals SET state = ?, updated_at = ? WHERE session_id = ?",
            (state, iso_now(), session_id),
        )
        row = await self.get(session_id)
        if row is None:
            raise NotFoundError(f"no goal for session {session_id!r}")
        return row

    # ── evaluation ──────────────────────────────────────────────────────────
    async def evaluate(self, session_id: str, *, engine: Any) -> dict:
        """Judge the goal and queue the next turn when it is not yet met."""
        goal = await self.get(session_id)
        if goal is None or goal["state"] != "active":
            return {"attempted": False, "reason": "no active goal"}
        if await self._user_is_waiting(session_id):
            # The user has work queued; their turn goes first and the goal is
            # re-evaluated after it.
            return {"attempted": False, "reason": "user turn queued"}
        try:
            verdict = await self._judge(session_id, goal, engine)
        except Exception as exc:  # provider hiccup: leave the goal alone
            logger.debug("goal evaluation failed: %s", exc)
            return {"attempted": False, "reason": f"evaluation error: {exc}"}

        attempts = int(goal["attempts"]) + 1
        await self.runtime.db.execute(
            "UPDATE goals SET last_verdict = ?, attempts = ?, updated_at = ? WHERE session_id = ?",
            (json.dumps(verdict), attempts, iso_now(), session_id),
        )
        if verdict.get("met"):
            await self.pause(session_id, "met")
            await self.runtime.items.append(
                session_id,
                "goal",
                content=f"Goal met: {goal['condition']}",
                payload={"condition": goal["condition"], "verdict": verdict},
            )
            await self.runtime.dispatcher.emit(
                "goal.met", session_id=session_id, condition=goal["condition"]
            )
            return {"attempted": False, "met": True, "verdict": verdict}

        if attempts >= MAX_ATTEMPTS:
            await self.pause(session_id, "blocked")
            await self.runtime.items.append(
                session_id,
                "goal",
                content=(
                    f"Goal not met after {attempts} attempts: {goal['condition']}\n"
                    f"Last verdict: {verdict.get('reason', '')}"
                ),
                payload={"condition": goal["condition"], "verdict": verdict, "blocked": True},
            )
            await self.runtime.dispatcher.emit(
                "goal.blocked", session_id=session_id, condition=goal["condition"], attempts=attempts
            )
            return {"attempted": False, "blocked": True, "verdict": verdict}

        step = verdict.get("next") or verdict.get("reason") or "continue"
        await engine.submit(
            session_id,
            f"Continue working towards the goal: {goal['condition']}\n"
            f"Still to do: {step}",
            source="goal",
            payload={"goal": goal["condition"], "attempt": attempts},
        )
        return {"attempted": True, "verdict": verdict, "attempt": attempts}

    async def _judge(self, session_id: str, goal: dict, engine: Any) -> dict:
        provider = engine.provider_factory(await engine._model_config({}, await _agent_row(self.runtime, session_id)))
        items = await self.runtime.items.list(session_id, include_hidden=True)
        transcript = "\n\n".join(
            f"{item['kind']}: {item.get('content', '')[:4000]}" for item in items[-40:]
        )
        request = Request(
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Goal condition: {goal['condition']}\n\n"
                        f"Transcript so far:\n{transcript or '(empty)'}\n\n"
                        "Is the goal met?"
                    ),
                }
            ],
            system=EVALUATOR_PROMPT,
            tools=[],
            max_tokens=512,
            temperature=0.0,
        )
        text_parts: list[str] = []
        async for event in provider.stream(request):
            if event.kind == "text" and event.text:
                text_parts.append(event.text)
        return _parse_verdict("".join(text_parts))

    async def _user_is_waiting(self, session_id: str) -> bool:
        row = await self.runtime.db.fetch_one(
            "SELECT COUNT(*) AS n FROM turns WHERE session_id = ? AND source = 'user'"
            " AND status IN ('queued', 'running')",
            (session_id,),
        )
        return bool(row and int(row["n"]) > 0)


async def _agent_row(runtime, session_id: str) -> dict:
    row = await runtime.db.fetch_one(
        "SELECT * FROM agents WHERE session_id = ? AND parent_id IS NULL LIMIT 1", (session_id,)
    )
    return row or {}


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
