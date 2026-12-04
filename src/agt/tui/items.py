"""Turn a session's durable *items* into transcript entries.

The daemon records a turn as a run of typed conversation items — ``user``,
``assistant``, ``tool_use``, ``tool_result``, ``thinking``, ``notice``,
``plan``, ``turn_summary`` — and that log is the record the TUI draws. It is
**not** ``session.messages``: that route reads the older ``conversations``
table, which only the agent-inbox path writes to, so a page built from it shows
the prompt and never the answer.

Two things the items carry that the old message rows did not, and that the
transcript needs to be truthful:

* the ``turn_summary`` item holds the turn's ``duration_ms``, ``stop_reason``
  and usage, which is where ``✻ Worked for 3s · done 3:30 PM`` comes from;
* the ``assistant`` item's payload holds the ``model`` and the round's usage,
  so the answer's footer names what actually answered rather than what the
  page guessed.

Nothing is invented: an item log with no summary yields ``✻ Done``, and a
missing model leaves the field out.
"""

from __future__ import annotations

from datetime import UTC, datetime

from agt.tui.transcript import Transcript

__all__ = [
    "PLAN_KINDS",
    "SPOKEN_KINDS",
    "fill_transcript",
    "plan_items",
    "spoken_items",
    "summaries_by_turn",
]

#: Item kinds that are *spoken*: what a reader sees as a prompt or an answer.
#: Tool calls, thinking, notices and the turn's closing summary are not speech;
#: each has its own row type. A ``plan`` item is not speech either, but it is
#: drawn — by :func:`fill_plans`.
SPOKEN_KINDS = ("user", "assistant", "agent")

#: Item kinds drawn as a plan block rather than as speech (PLAN-04).
PLAN_KINDS = ("plan",)


def spoken_items(items: list[dict]) -> list[dict]:
    """Only the items that are a message, in sequence order.

    An item with no content is skipped: the daemon writes empty assistant items
    when a round was all tool calls, and an empty band in the transcript would
    claim something was said.
    """
    return [
        item
        for item in items
        if item.get("kind") in SPOKEN_KINDS and str(item.get("content") or "")
    ]


def plan_items(items: list[dict]) -> list[dict]:
    """The plans in the item log, in order: a plan the model wrote out.

    Only a plan that was *not* approved is drawn: an approved one has already
    become work, and repeating it would push the answer the user is reading off
    the screen. ``payload["approved"]`` is the daemon's word for it.
    """
    return [
        item
        for item in items
        if item.get("kind") in PLAN_KINDS
        and str(item.get("content") or "").strip()
        and not (item.get("payload") or {}).get("approved", False)
    ]


def summaries_by_turn(items: list[dict]) -> dict[str, dict]:
    """``turn_id → turn_summary item``, so an answer can find its own closing line."""
    return {
        str(item.get("turn_id")): item
        for item in items
        if item.get("kind") == "turn_summary"
    }


def _seconds_of(duration_ms) -> float | None:
    """``4300`` → ``4.3``; ``None`` when the turn reported no duration.

    The closing line says ``✻ Done`` rather than ``Worked for 0s`` when the
    runtime did not record how long the turn took.
    """
    try:
        value = float(duration_ms)
    except (TypeError, ValueError):
        return None
    return value / 1000.0 if value >= 0 else None


def _stamp(created_at) -> float:
    """Parse a daemon ISO timestamp into a unix time; ``0.0`` when unreadable."""
    text = str(created_at or "")
    if not text:
        return 0.0
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def fill_transcript(
    transcript: Transcript,
    items: list[dict],
    *,
    agents: dict[str, dict] | None = None,
    mode: str = "",
    hidden: int = 0,
) -> int:
    """Draw *items* into *transcript*; return how many spoken items there were.

    The transcript is cleared first: the item log is the source of truth, so a
    rebuild from it is cheaper to reason about than appending a diff — and it
    is what keeps a rewind, a compaction or an edited history honest.
    """
    rows = spoken_items(items)
    plans = plan_items(items)
    if not rows and not plans:
        return 0
    summaries = summaries_by_turn(items)
    known = agents or {}
    transcript.clear()
    plans_by_turn = {str(item.get("turn_id")): item for item in plans}
    for item in rows[hidden:]:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")
        if item.get("kind") == "user" or role == "user":
            transcript.add_user(content)
            continue
        agent_id = str(item.get("agent_id") or "")
        agent = known.get(agent_id) or {}
        payload = item.get("payload") or {}
        summary_item = summaries.get(str(item.get("turn_id"))) or {}
        summary = summary_item.get("payload") or {}
        usage = payload.get("usage") or {}
        entry = transcript.add_agent(
            content,
            agent=str(agent.get("name") or ("assistant" if role == "assistant" else role)),
            model=str(payload.get("model") or agent.get("model") or ""),
            mode=mode,
            seconds=_seconds_of(summary.get("duration_ms")),
            tokens_out=int(usage.get("output_tokens") or 0),
        )
        # The closing line names when the turn *finished*, which is when its
        # summary item was written (Claude Code: ``done 12:58 PM``).
        entry.timestamp = _stamp(summary_item.get("created_at")) or entry.timestamp
        plan = plans_by_turn.pop(str(item.get("turn_id")), None)
        if plan is not None:
            transcript.add_plan(
                str(plan.get("content") or ""), approved=False, agent=entry.agent
            )
    # A plan whose turn has no spoken answer still belongs on screen.
    for item in plans_by_turn.values():
        agent = known.get(str(item.get("agent_id") or "")) or {}
        transcript.add_plan(
            str(item.get("content") or ""), approved=False, agent=str(agent.get("name") or "Claude")
        )
    return len(rows)
