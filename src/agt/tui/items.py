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

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from agt.plugins import points, registry
from agt.tui.goal_prompt import goal_summary
from agt.tui.parts import declare_limit, limit, part, report, report_point
from agt.tui.transcript import Transcript

__all__ = [
    "PLAN_KINDS",
    "SPOKEN_KINDS",
    "fill_transcript",
    "goal_items",
    "plan_items",
    "spoken_items",
    "summaries_by_turn",
    "thinking_items",
]

#: Item kinds that are *spoken*: what a reader sees as a prompt or an answer.
#: Tool calls, thinking, notices and the turn's closing summary are not speech;
#: each has its own row type. A ``plan`` item is not speech either, but it is
#: drawn — by :func:`fill_plans`.
SPOKEN_KINDS = ("user", "assistant", "agent")

#: Item kinds drawn as a plan block rather than as speech (PLAN-04).
PLAN_KINDS = ("plan",)

#: Every kind this module draws in its place; any other is drawn only by a plugin.
_OWN_KINDS = frozenset({*SPOKEN_KINDS, *PLAN_KINDS, "tool_use", "thinking", "goal"})


#: How many lines of a result an item's row keeps; the rest is in the log.
RESULT_LINES = declare_limit("tool.result_lines", 4)

ITEMS = points.declare(
    "tui.items", "filter", "A session's items before they become transcript entries (context: transcript)."
)
KINDS = registry(
    "tui.item.kinds",
    {},
    "Item kind → fn(draw, transcript, item) that adds its entries; draw() adds agt's own, if agt has any.",
)


def _draw_item(transcript: Transcript, item: dict, own: Callable[[], Any]) -> None:
    """Add one item's entries: a plugin's way when it has one for the kind."""
    kind = str(item.get("kind") or "")
    if not KINDS.layered(kind):
        own()
        return
    before = len(transcript.entries)
    try:
        try:
            builder = KINDS.resolve(kind)
        except KeyError:
            return  # removed: the kind is not drawn
        builder(own, transcript, item)
    except Exception as exc:
        report(KINDS, kind, exc)
        del transcript.entries[before:]
        own()


def _custom_items(items: list[dict]) -> list[dict]:
    """The items only a plugin knows how to draw."""
    if not KINDS.layered():
        return []
    return [item for item in items if KINDS.layered(str(item.get("kind") or "")) and item.get("kind") not in _OWN_KINDS]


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

    Every plan stays in the list, including a decided one, because the screen
    shows the plan *with* its decision (``⎿ Plan approved · accept edits on``,
    the capture's own shape). What the payload decides is the closing row, not
    whether the plan is drawn: a plan the user approved is the plan that became
    the work, and hiding it would hide what was agreed to.
    """
    return [
        item
        for item in items
        if item.get("kind") in PLAN_KINDS and str(item.get("content") or "").strip()
    ]


def goal_items(items: list[dict]) -> list[dict]:
    """The goal rows in the item log: the daemon's closing word on a goal.

    Written when a goal is achieved or blocked (and never mid-loop), so they
    are closing rows of the turns that ended it and are drawn after the
    speech they close.
    """
    return [
        item
        for item in items
        if item.get("kind") == "goal" and str(item.get("content") or "").strip()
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


def stamp(created_at) -> float:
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
    live: set[str] | None = None,
) -> int:
    """Draw *items* into *transcript*; return how many spoken items there were.

    The transcript is cleared first: the item log is the source of truth, so a
    rebuild from it is cheaper to reason about than appending a diff — and it
    is what keeps a rewind, a compaction or an edited history honest.

    *live* names the calls a client has been *told* are running (the daemon's
    ``tool.execution.started``). A missing ``tool_result`` alone does not mean
    a call is in flight: an interrupted turn, or a page opened after one, leaves
    a ``tool_use`` with no result for good, and a spinner over it would never
    stop (REND-18). Only the live path may claim a call is running.
    """
    if points.has("filter", ITEMS):
        try:
            changed = list(points.apply(ITEMS, items, transcript=transcript) or [])
            if not all(isinstance(item, dict) for item in changed):
                raise TypeError("expected a list of items")
            items = changed
        except Exception as exc:
            report_point(ITEMS, exc)
    rows = spoken_items(items)
    custom = _custom_items(items)
    plans = plan_items(items)
    thinking = thinking_items(items)
    goals = goal_items(items)
    if not rows and not plans and not thinking and not goals and not custom:
        return 0
    summaries = summaries_by_turn(items)
    known = agents or {}
    transcript.clear()
    plans_by_turn = {str(item.get("turn_id")): item for item in plans}
    results = tool_results_by_id(items)
    # Reasoning is drawn where it happened rather than beside the answer it led
    # to: the ordered pass below interleaves it with the speech (REND-11).
    reasoning_by_seq = {
        _order_key(item): item for item in thinking
    }
    last_seq: object = None
    for item in rows[hidden:]:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")
        payload = item.get("payload") or {}
        if item.get("kind") == "user" or role == "user":
            # Only a prompt the user typed is a user prompt (COMP-28). The
            # queue also delivers steered text and notices the daemon
            # enqueued for itself; those are marked on the item, and drawing
            # one as ``❯ <text>`` would put words in the user's mouth and add
            # them to the prompt history. They stay out of the transcript.
            source = str(payload.get("source") or "user") if isinstance(payload, dict) else "user"
            if not isinstance(payload, dict) or payload.get("queued_command") or source != "user":
                continue
            custom = _draw_custom_before(transcript, custom, item.get("seq"))
            _draw_item(transcript, item, partial(transcript.add_user, content))
            continue
        # The tool calls this answer made, in the order the log recorded them.
        # They are drawn from the item log rather than left over from the live
        # event stream, because a rebuild clears the transcript: without this
        # every refetch after a turn silently deleted the tool rows (and with
        # them ``+ ran 1 command``).
        for call in calls_between(items, last_seq, item.get("seq")):
            _add_tool_call(transcript, call, results, known, live=live)
        for key in sorted(k for k in reasoning_by_seq if _between(k, last_seq, item.get("seq"))):
            _add_reasoning(transcript, reasoning_by_seq.pop(key))
        custom = _draw_custom_before(transcript, custom, item.get("seq"))
        last_seq = item.get("seq")
        agent_id = str(item.get("agent_id") or "")
        agent = known.get(agent_id) or {}
        payload = item.get("payload") or {}
        summary_item = summaries.get(str(item.get("turn_id"))) or {}
        summary = summary_item.get("payload") or {}
        usage = payload.get("usage") or {}
        name = str(agent.get("name") or ("assistant" if role == "assistant" else role))
        before = len(transcript.entries)
        _draw_item(transcript, item, partial(
            transcript.add_agent,
            content,
            agent=name,
            model=str(payload.get("model") or agent.get("model") or ""),
            mode=mode,
            seconds=_seconds_of(summary.get("duration_ms")),
            tokens_out=int(usage.get("output_tokens") or 0),
            # The daemon counts what the turn left running (BG-01); the closing
            # line says so because Claude Code's does ("1 shell still running").
            shells_running=int(summary.get("shells_still_running") or 0),
            monitors_running=int(summary.get("monitors_still_running") or 0),
        ))
        # The closing line names when the turn *finished*, which is when its
        # summary item was written (Claude Code: ``done 12:58 PM``).
        closed_at = stamp(summary_item.get("created_at"))
        for entry in transcript.entries[before:]:
            entry.timestamp = closed_at or entry.timestamp
        plan = plans_by_turn.pop(str(item.get("turn_id")), None)
        if plan is not None:
            _add_plan(transcript, plan, name)
    # Tool calls after the last answer — an interrupted turn, or one that ended
    # on a failed call — still belong on screen: they are what happened.
    for call in calls_between(items, last_seq, None):
        _add_tool_call(transcript, call, results, known, live=live)
    # Reasoning after the last spoken row — a turn interrupted mid-thought, or
    # one whose answer never landed — is still what happened (REND-11).
    for key in sorted(reasoning_by_seq):
        _add_reasoning(transcript, reasoning_by_seq[key])
    _draw_custom_before(transcript, custom, None)
    # A plan whose turn has no spoken answer still belongs on screen.
    for item in plans_by_turn.values():
        agent = known.get(str(item.get("agent_id") or "")) or {}
        _add_plan(transcript, item, str(agent.get("name") or "Claude"))
    # The goal's closing rows. They are written at the end of the turn that
    # ended the goal, so drawing them after the speech keeps the log's order.
    for item in goals:
        _add_goal(transcript, item)
    return len(rows)


def _draw_custom_before(transcript: Transcript, custom: list[dict], upto: object) -> list[dict]:
    """Draw the plugin-only items up to *upto* in the log; return the ones left."""
    end = _seq_key(upto)
    left = []
    for item in custom:
        seq = _seq_key(item.get("seq"))
        if end is not None and seq is not None and seq > end:
            left.append(item)
        else:
            _draw_item(transcript, item, lambda: None)
    return left


def _add_goal(transcript: Transcript, item: dict) -> None:
    _draw_item(transcript, item, partial(_own_goal, transcript, item))


def _own_goal(transcript: Transcript, item: dict) -> None:
    """Draw one goal item: achieved or blocked, with the daemon's summary."""
    payload = item.get("payload") or {}
    summary = goal_summary(payload)
    suffix = f" ({summary})" if summary else ""
    condition = str(payload.get("condition") or "")
    if payload.get("blocked"):
        transcript.add_notice("warning", f"Goal blocked{suffix}", condition)
    elif (payload.get("verdict") or {}).get("met"):
        transcript.add_notice("success", f"Goal achieved{suffix}", condition)
    else:
        transcript.add_notice("info", str(item.get("content") or "Goal updated"))


def _add_plan(transcript: Transcript, item: dict, agent: str) -> None:
    _draw_item(transcript, item, partial(_own_plan, transcript, item, agent))


def _own_plan(transcript: Transcript, item: dict, agent: str) -> None:
    """Draw one plan item, keeping the decision the daemon recorded on it."""
    payload = item.get("payload") or {}
    awaiting = bool(payload.get("awaiting_approval", "approved" not in payload))
    transcript.add_plan(
        str(item.get("content") or ""),
        approved=bool(payload.get("approved", False)),
        agent=agent,
        decision=str(payload.get("decision") or ""),
        awaiting=awaiting,
    )


def tool_results_by_id(items: list[dict]) -> dict[str, dict]:
    """``tool_use_id → tool_result item``, so a call can show what it returned."""
    found: dict[str, dict] = {}
    for item in items:
        if item.get("kind") != "tool_result":
            continue
        payload = item.get("payload") or {}
        use_id = str(payload.get("tool_use_id") or "")
        if use_id:
            found[use_id] = item
    return found


def calls_between(items: list[dict], after: object, upto: object) -> list[dict]:
    """The ``tool_use`` items with ``after < seq <= upto``, in log order.

    The item log has no single ordering field that is safe to assume: ``seq``
    repeats across turns and some items carry none. Comparing as strings when
    the numbers are not both integers keeps a mixed log drawable instead of
    dropping rows, and an unknown bound simply widens the window — a tool row
    in the wrong place is better than a tool row that vanished.
    """
    start = _seq_key(after)
    end = _seq_key(upto)
    found = []
    for item in items:
        if item.get("kind") != "tool_use":
            continue
        seq = _seq_key(item.get("seq"))
        if start is not None and seq is not None and seq <= start:
            continue
        if end is not None and seq is not None and seq > end:
            continue
        found.append(item)
    found.sort(key=lambda item: _seq_key(item.get("seq")) or 0)
    return found


def _seq_key(value: object) -> int | float | None:
    """An item's ``seq`` as a number to sort and compare by; ``None`` when absent."""
    if value is None or value == "":
        return None
    if not isinstance(value, (int, float, str)):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _seconds_or_none(value: object) -> float | None:
    """A tool argument in seconds, or ``None`` when it is absent or unreadable."""
    if not isinstance(value, (int, float, str)):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


@part("tool.target", "text")
def _summary_of(payload: dict) -> str:
    """The one word a tool row shows beside the tool's name.

    Claude Code prints the path for a file tool and the command for a shell
    call; picking the first recognisable argument keeps the row honest for
    every tool, including one the daemon does not know.
    """
    args = payload.get("input") or payload.get("args") or {}
    if isinstance(args, dict):
        for key in ("command", "path", "pattern", "file_path", "url", "query"):
            if args.get(key):
                return str(args[key])
        for value in args.values():
            if isinstance(value, str) and value:
                return value
        return ""
    return str(args or "")


def thinking_items(items: list[dict]) -> list[dict]:
    """The model's reasoning items, in order (REND-11).

    The daemon writes a ``thinking`` item per round with the text the model
    actually reasoned and, since this row, the span it took (REND-12). Only
    items with text are returned: an empty reasoning item is a round that
    thought nothing, and drawing ``∴`` over nothing would claim otherwise.
    """
    return [
        item
        for item in items
        if item.get("kind") == "thinking" and str(item.get("content") or "").strip()
    ]


def _order_key(item: dict) -> str:
    """A sortable key for an item's place in the log (``seq``, then row id)."""
    seq = item.get("seq")
    return f"{int(seq):012d}" if isinstance(seq, int) else str(item.get("id") or "")


def _between(key: str, after: object, upto: object) -> bool:
    """Whether *key* sits in ``(after, upto]``, tolerating a missing bound.

    A bound that is not an integer simply widens the window, the same rule
    :func:`calls_between` follows: a reasoning row in the wrong place is much
    better than one that vanished.
    """
    start = _order_key({"seq": after}) if isinstance(after, int) else ""
    end = _order_key({"seq": upto}) if isinstance(upto, int) else ""
    if start and key <= start:
        return False
    return not (end and key > end)


def _add_reasoning(transcript: Transcript, item: dict) -> None:
    _draw_item(transcript, item, partial(_own_reasoning, transcript, item))


def _own_reasoning(transcript: Transcript, item: dict) -> None:
    """Draw one reasoning item; its payload carries how long it took."""
    payload = item.get("payload") or {}
    transcript.add_reasoning(
        str(item.get("content") or ""),
        seconds=_seconds_of(payload.get("duration_ms")),
    )


def _add_tool_call(
    transcript: Transcript,
    item: dict,
    results: dict[str, dict],
    known: dict[str, dict],
    *,
    live: set[str] | None = None,
) -> None:
    _draw_item(transcript, item, partial(_own_tool_call, transcript, item, results, known, live=live))


def _own_tool_call(
    transcript: Transcript,
    item: dict,
    results: dict[str, dict],
    known: dict[str, dict],
    *,
    live: set[str] | None = None,
) -> None:
    """Draw one ``tool_use`` item, with its result's success and first lines."""
    payload = item.get("payload") or {}
    use_id = str(payload.get("tool_use_id") or "")
    result = results.get(use_id) or {}
    result_payload = result.get("payload") or {}
    ok = not bool(result_payload.get("is_error"))
    output = str(result.get("content") or "")
    agent_id = str(item.get("agent_id") or "")
    agent = known.get(agent_id) or {}
    tool = str(payload.get("tool") or item.get("content") or "tool")
    args = payload.get("input") or payload.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    data = result_payload.get("data") or {}
    if not isinstance(data, dict):
        data = {}
    transcript.add_tool(
        tool,
        _summary_of(payload),
        ok=ok,
        duration_ms=result_payload.get("duration_ms"),
        output="\n".join(output.splitlines()[: max(1, limit("tool.result_lines", RESULT_LINES))]),
        agent=str(agent.get("name") or ""),
        execution_id=use_id,
        # Running is what the *daemon* said, not what the log is missing
        # (REND-18): a ``tool_use`` with no result is just as likely to be an
        # interrupted call, and a spinner over one would never stop.
        running=use_id in (live or ()),
        # The record's own text, split into the lead sentence the ``⎿`` row
        # shows and the payload below it. A file tool's before/after is what
        # draws the numbered diff (REND-06).
        result="" if use_id in (live or ()) else str(data.get("summary") or ""),
        before=str(data.get("before") or ""),
        after=str(data.get("after") or data.get("content") or ""),
        path=str(data.get("path") or args.get("file_path") or args.get("path") or ""),
        timeout=_seconds_or_none(args.get("timeout")),
        task_id=str(result_payload.get("data", {}).get("id") or "") if isinstance(result_payload.get("data"), dict) else "",
        background=bool(args.get("run_in_background")),
        rejected=bool(result_payload.get("rejected")),
        rejection_reason=str(result_payload.get("rejection_reason") or ""),
        details={"input": args, "output": output, "data": data},
    )
