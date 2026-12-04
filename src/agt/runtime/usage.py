"""Usage accounting for the status line and the ``/usage`` and ``/stats`` commands.

agt's agents are external processes: they never report token counts back, so
the runtime cannot know what a model actually billed. What it *does* know is
the conversation it stores, so this module derives an **estimate** from the
stored text (roughly four characters per token) and says so: ``usage_status``
is ``partial`` whenever a number is estimated, and the TUI prefixes it with the
approximate sign. Reporting an honest estimate beats showing nothing, and
reporting it as exact would be a lie.

``context_window`` comes from the configuration (``[model] context_window``), so
the meter's percentage has a real denominator.
"""

from __future__ import annotations

import math

from agt import __version__

__all__ = ["CHARS_PER_TOKEN", "estimate_tokens", "runtime_usage", "session_usage", "stats_report", "usage_report"]

#: A deliberately rough ratio: English prose and source code both land near it.
CHARS_PER_TOKEN = 4

#: Which conversation roles count as *input* to the model; the rest is output.
_INPUT_ROLES = ("user", "agent")


def estimate_tokens(characters: int) -> int:
    """Tokens a model would roughly charge for *characters* of text."""
    return math.ceil(max(0, characters) / CHARS_PER_TOKEN)


async def session_usage(runtime, session_id: str) -> dict:
    """The token estimate for one session, plus the window it fills.

    ``context_tokens`` is every message in the session (what the next call has
    to resend); ``tokens_in``/``tokens_out`` split it by who wrote each row.
    """
    rows = await runtime.db.fetch_all(
        "SELECT role, LENGTH(content) AS size FROM conversations WHERE session_id = ?",
        (session_id,),
    )
    characters_in = sum(int(row["size"] or 0) for row in rows if row["role"] in _INPUT_ROLES)
    characters_out = sum(int(row["size"] or 0) for row in rows if row["role"] not in _INPUT_ROLES)
    context_tokens = estimate_tokens(characters_in + characters_out)
    return {
        "session_id": session_id,
        "messages": len(rows),
        "characters_in": characters_in,
        "characters_out": characters_out,
        "tokens_in": estimate_tokens(characters_in),
        "tokens_out": estimate_tokens(characters_out),
        "context_tokens": context_tokens,
        "context_window": int(runtime.config.model.context_window),
        # No provider reports authoritative usage to agt, so every number here
        # is estimated; the TUI renders that as "≈" rather than pretending.
        "usage_status": "partial" if rows else "unavailable",
        "cost_status": "unavailable",
        "cost_usd": 0.0,
    }


async def runtime_usage(runtime) -> dict:
    """The token estimate for the whole runtime, in one query.

    The status line polls this through ``runtime.status``, so it must stay a
    single aggregate instead of a per-session loop.
    """
    rows = await runtime.db.fetch_all("SELECT role, LENGTH(content) AS size FROM conversations")
    characters_in = sum(int(row["size"] or 0) for row in rows if row["role"] in _INPUT_ROLES)
    characters_out = sum(int(row["size"] or 0) for row in rows if row["role"] not in _INPUT_ROLES)
    return {
        "tokens_in": estimate_tokens(characters_in),
        "tokens_out": estimate_tokens(characters_out),
        "context_tokens": estimate_tokens(characters_in + characters_out),
        "context_window": int(runtime.config.model.context_window),
        "usage_status": "partial" if rows else "unavailable",
        "cost_status": "unavailable",
        "cost_usd": 0.0,
        "model": runtime.config.model.name,
    }


async def usage_report(runtime, session_id: str | None = None) -> dict:
    """Estimate usage for one session, or for every session when none is given.

    An estimate needs something to estimate: with no conversation text at all the
    status is ``unavailable``, so ``/usage`` says "no usage recorded yet" instead
    of printing a perfectly precise ``0 in · 0 out``.
    """
    sessions = await runtime.sessions.list()
    if session_id:
        per_session = [await session_usage(runtime, session_id)]
    else:
        per_session = [await session_usage(runtime, row["id"]) for row in sessions]
    totals = {
        key: sum(int(entry[key]) for entry in per_session)
        for key in ("messages", "tokens_in", "tokens_out", "context_tokens")
    }
    window = int(runtime.config.model.context_window)
    return {
        "sessions": len(per_session),
        "context_window": window,
        "usage_status": "partial" if totals["messages"] else "unavailable",
        "cost_status": "unavailable",
        "cost_usd": 0.0,
        "model": runtime.config.model.name,
        "per_session": per_session,
        **totals,
    }


async def stats_report(runtime) -> dict:
    """The runtime's own counts: what ``/stats`` shows when no usage is reported."""
    async def scalar(sql: str, params: tuple = ()) -> int:
        row = await runtime.db.fetch_one(sql, params)
        return int(next(iter(row.values()))) if row else 0

    sessions = await scalar("SELECT COUNT(*) FROM sessions")
    active_sessions = await scalar("SELECT COUNT(*) FROM sessions WHERE status = 'active'")
    agents = await scalar("SELECT COUNT(*) FROM agents")
    running_agents = await scalar(
        "SELECT COUNT(*) FROM agents WHERE status IN ('created','starting','idle','running','waiting','blocked')"
    )
    tasks = await scalar("SELECT COUNT(*) FROM tasks")
    completed_tasks = await scalar("SELECT COUNT(*) FROM tasks WHERE status = 'completed'")
    messages = await scalar("SELECT COUNT(*) FROM conversations")
    events = await scalar("SELECT COUNT(*) FROM events")
    usage = await usage_report(runtime)
    return {
        "sessions": sessions,
        "active_sessions": active_sessions,
        "agents": agents,
        "running_agents": running_agents,
        "tasks": tasks,
        "completed_tasks": completed_tasks,
        "messages": messages,
        "events": events,
        "tokens_in": usage["tokens_in"],
        "tokens_out": usage["tokens_out"],
        "context_window": usage["context_window"],
        "usage_status": usage["usage_status"],
        "model": usage["model"],
        "version": __version__,
        "database_path": str(runtime.config.runtime.database_path),
        "socket_path": str(runtime.config.runtime.socket_path),
    }
