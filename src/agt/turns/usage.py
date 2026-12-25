"""Usage aggregation for ``/usage``, ``/context`` and the footer (WP3, SESS-12/13).

Only daemon-reported values are shown (ARCH-04): token counts come from
``usage_records``, which the turn engine fills from the provider's own usage
report. When no model on a session is priced, the cost is ``unpriced`` — never
``$0``.

:func:`context_report` is the other half: what the *next* request will carry,
split into the categories Claude Code's ``/context`` grid splits into. Its
numbers are estimates from character counts (no endpoint reports a request's
token count), so every row that renders them is marked approximate. The
categories it cannot measure are named in :data:`UNACCOUNTED` with the reason,
which is what keeps an omission visible instead of silently reading as zero.
"""

from __future__ import annotations

import logging
from typing import Any

from agt.plugins import points, registry
from agt.providers.models import MODELS, window_for
from agt.seams import operation as around

__all__ = ["UNACCOUNTED", "context_report", "model_in_use", "session_usage_report"]

logger = logging.getLogger(__name__)

REPORT = points.declare("usage.report", "filter", "What /usage shows of a session (context: runtime, session_id).")
CATEGORIES = points.declare(
    "context.categories", "filter", "Tokens per /context category, before they are summed (context: runtime, session_id)."
)
CONTEXT = points.declare("context.report", "filter", "The whole /context report (context: runtime, session_id).")


def _fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


async def session_usage_report(runtime, session_id: str) -> dict[str, Any]:
    """Aggregate ``usage_records`` for a session and its child sessions."""
    session_ids = await _session_tree(runtime, session_id)
    placeholders = ",".join("?" for _ in session_ids)
    rows = await runtime.db.fetch_all(
        f"SELECT * FROM usage_records WHERE session_id IN ({placeholders})", tuple(session_ids)
    )
    by_model: dict[str, dict[str, Any]] = {}
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_micro_usd": 0,
        "priced_requests": 0,
        "unpriced_requests": 0,
    }
    for row in rows:
        model = row["model"] or "unknown"
        bucket = by_model.setdefault(
            model,
            {
                "model": model,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "cost_micro_usd": 0,
                "priced": bool(row["priced"]),
                "requests": 0,
            },
        )
        for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            bucket[key] += int(row[key] or 0)
            totals[key] += int(row[key] or 0)
        if row["priced"]:
            bucket["cost_micro_usd"] += int(row["cost_micro_usd"] or 0)
            totals["cost_micro_usd"] += int(row["cost_micro_usd"] or 0)
            totals["priced_requests"] += 1
        else:
            totals["unpriced_requests"] += 1
        bucket["requests"] += 1

    any_priced = totals["priced_requests"] > 0
    unpriced_models = [m for m, b in by_model.items() if not b["priced"]]
    if not rows:
        cost_display = None
        cost_state = "no_usage"
    elif not any_priced:
        cost_display = "unpriced"
        cost_state = "unpriced"
    else:
        dollars = totals["cost_micro_usd"] / 1_000_000
        cost_display = f"${dollars:.2f}" if dollars >= 0.5 else f"${dollars:.4f}"
        cost_state = "priced"

    report = {
        "session_id": session_id,
        "sessions": session_ids,
        "totals": totals,
        "by_model": list(by_model.values()),
        "cost": cost_display,
        "cost_state": cost_state,
        "unpriced_models": unpriced_models,
        "requests": len(rows),
    }
    return await points.apply_async(REPORT, report, runtime=runtime, session_id=session_id)


async def _session_tree(runtime, session_id: str) -> list[str]:
    seen = [session_id]
    frontier = [session_id]
    while frontier:
        placeholders = ",".join("?" for _ in frontier)
        children = await runtime.db.fetch_all(
            f"SELECT id FROM sessions WHERE parent_session_id IN ({placeholders})", tuple(frontier)
        )
        frontier = [row["id"] for row in children if row["id"] not in seen]
        seen.extend(frontier)
    return seen


#: What ``/context`` cannot count, and the honest reason for each. The list is
#: part of the report — not a comment in the TUI — because it is a statement
#: about *this daemon*: the client renders it dimmed so a missing row reads as
#: "not measured, and here is why" rather than as a category worth zero.
UNACCOUNTED = registry(
    "context.unaccounted",
    {
        "mcp tools": "agt has no MCP client, so no server injects tools into the request",
        "mcp instructions": "agt has no MCP client, so no server instructions are in the prompt",
        "custom agents": (
            "agt lists no agent definitions to the model; only the definition of the "
            "agent actually running is part of its prompt"
        ),
        "deferred tools": "every tool agt offers is sent up front, so nothing is deferred",
    },
    "What /context cannot count: category -> reason.",
)


async def context_report(runtime, session_id: str) -> dict[str, Any]:
    """Per-category token accounting for ``/context`` (SESS-12).

    Four categories are measured, and each is measured by *reading the text that
    is actually sent*, never by assuming a fixed size:

    ``system prompt``
        the remainder of the assembled system string: the base prompt, plus an
        agent definition's body when the running agent has one, plus the skills
        index when there is one. It is a remainder on purpose — the two blocks
        below are subtracted from the whole string, so ``used`` can never
        double-count a character or leak one.
    ``system tools``
        every tool spec's description and JSON schema, which is what the model
        is billed for.
    ``memory``
        the instruction files (``InstructionLoader.loaded``: the ``CLAUDE.md`` /
        ``AGENTS.md`` chain and rule directories) and the memory files
        (``InstructionLoader.memory``) that the loader really injected.
    ``messages``
        the visible conversation items, which the next request resends.

    The split exists because Claude Code's grid splits the same way, and a
    single "system prompt" number hides the one category a user can actually
    shrink by editing a file.

    The report is always complete (``memory_files`` included): expanding the
    detail sections is a display decision, so the daemon does not have to be
    asked twice for data it already has.

    ``buffer`` is the band ``[model] autocompact_threshold`` reserves, and
    ``autocompact.enabled`` is ``False`` with a reason: nothing in agt compacts
    automatically (SESS-10), so the band is reported for what it is (a
    configured threshold) and is *not* subtracted from ``free`` — reserving
    space nothing will use would make the free figure a fiction.
    """
    items = await runtime.items.list(session_id, include_hidden=False)

    # The system string is assembled once; the two blocks are then read back
    # from the loader, which records exactly what it injected. The skill index
    # is passed exactly as the turn engine passes it, so the `system prompt`
    # remainder below describes the request a turn would really send.
    workspace = await runtime._resolve_session_workspace(session_id)
    index = _skills_index(runtime, workspace)
    system = await runtime.instructions.system_prompt(
        session_id=session_id, runtime=runtime, skills=index
    )
    memory_files = _memory_files(runtime)
    memory_tokens = min(_estimate(system), sum(row["tokens"] for row in memory_files))
    # Skills are measured separately from the prompt remainder because they are
    # the one category a user can shrink by deleting a directory, and the index
    # line is all a request pays for until a skill is actually loaded.
    skills_tokens = min(
        max(0, _estimate(system) - memory_tokens),
        sum(_estimate(f"- {row['name']}: {row['description']}") for row in index),
    )
    counts: dict[str, int] = {
        "system prompt": max(0, _estimate(system) - memory_tokens - skills_tokens),
        "system tools": sum(
            _estimate(spec.description + str(spec.input_schema)) for spec in runtime.tool_specs()
        ),
        "memory": memory_tokens,
        "messages": sum(_estimate(item.get("content") or "") for item in items),
    }
    # A category with nothing in it is omitted rather than shown as zero: a row
    # reading "Skills: 0" claims there are none, when the truth is that this
    # session never looked.
    if skills_tokens:
        counts["skills"] = skills_tokens

    counts = await points.apply_async(CATEGORIES, counts, runtime=runtime, session_id=session_id)
    used = sum(counts.values())
    model = await model_in_use(runtime, session_id)
    window = window_for(model, runtime.config.model)
    own_window = (MODELS.get(model) or {}).get("context_window")
    free = max(0, window - used)
    # The buffer has to agree with ``/autocompact``: a session that set its own
    # threshold would otherwise read one buffer here and another there, and the
    # user could not tell which number the eventual trigger will use. The
    # setting rides along so a renderer can name the window it read.
    setting = await _autocompact_setting(runtime, session_id, window=window)
    buffer = max(0, window - int(setting["tokens"]))
    report = {
        "model": model,
        "window": window,
        "window_source": {"kind": "models", "key": model}
        if own_window
        else {"kind": "config", "key": "[model] context_window"},
        "used": used,
        "pct": round(100 * used / window, 1) if window else 0.0,
        "free": free,
        "buffer": buffer,
        # Two facets, and both are needed: ``autocompact`` says whether a
        # trigger exists at all, and ``autocompact_setting`` says which window is
        # configured and where that number came from (a session may set its own,
        # CMD-12). Folding them together would make "no trigger yet" and "the
        # threshold is 150k" the same field.
        "autocompact": {
            "enabled": False,
            "reason": "agt has no automatic trigger yet; /compact [keep] is manual",
        },
        "autocompact_setting": setting,
        "categories": counts,
        "memory_files": memory_files,
        "unaccounted": [{"name": name, "reason": reason} for name, reason in UNACCOUNTED.items()],
    }
    return await points.apply_async(CONTEXT, report, runtime=runtime, session_id=session_id)


def _memory_files(runtime) -> list[dict[str, Any]]:
    """The instruction and memory files the loader injected, with their tokens.

    Read from ``InstructionLoader.loaded``/``.memory`` *after* a
    ``system_prompt`` call set them, so the list is what went into the request
    rather than what a second discovery run would find. A definition with
    ``omitClaudeMd`` empties ``loaded``, and this list follows it.
    """
    loader = runtime.instructions
    rows: list[dict[str, Any]] = []
    for item in getattr(loader, "loaded", []) or []:
        rows.append(
            {
                "path": item.path,
                "kind": "instruction",
                "tokens": max(1, _estimate(f"## {item.path}\n{item.content}\n")),
            }
        )
    for item in getattr(loader, "memory", []) or []:
        rows.append(
            {
                "path": item.path,
                "kind": f"memory:{item.kind}",
                "tokens": max(1, _estimate(f"## {item.path}\n{item.content}\n")),
            }
        )
    return rows


async def model_in_use(runtime, session_id: str) -> str:
    """The model the next request will name (session choice, else configured).

    ``/context`` labels its grid with the model whose window it is describing,
    and a ``/model`` switch mid-session changes that model without changing
    ``[model]`` — so the label comes from the same service the
    turn engine asks, not from the config file.
    """
    models = getattr(runtime, "models", None)
    if models is not None:
        try:
            return str((await models.resolve(session_id)).get("model") or "")
        except Exception:  # a report must never fail on its label
            pass
    return str(runtime.config.model.name or "")


async def _autocompact_setting(runtime, session_id: str, *, window: int) -> dict[str, Any]:
    """The session's auto-compact threshold, or the config's when unavailable.

    A context report is a reading, and it must not fail because the session row
    is gone or the service is not wired (a partial daemon, a diagnostic call):
    the config's own fraction is the answer in that case, and it is labelled as
    coming from the model so the caller can see which source it read.
    """
    service = getattr(runtime, "autocompact", None)
    if service is not None:
        try:
            return await service.get(session_id)
        except Exception:  # a missing session must not break /context
            logger.debug("autocompact setting unavailable for %s", session_id, exc_info=True)
    threshold = float(getattr(runtime.config.model, "autocompact_threshold", 0.9) or 0.9)
    tokens = int(window * threshold)
    return {
        "value": "auto",
        "tokens": tokens,
        "floor": 1,
        "ceiling": window,
        "source": "model",
    }


@around("usage.estimate", "(text) -> int: how many tokens a text is, for /context.")
def _estimate(text: str) -> int:
    return (len(text) + 3) // 4


def _skills_index(runtime, workspace: str | None) -> list[dict]:
    """The skills the model is told about, as the turn engine would pass them.

    ``/context`` has to read the same index the next request would carry, or its
    ``skills`` row describes a prompt nobody sends. A registry that is not wired
    (a partial daemon, a diagnostic call) contributes nothing rather than failing
    the report.
    """
    registry = getattr(runtime, "skills", None)
    if registry is None:
        return []
    try:
        return registry.index(workspace)
    except Exception:  # a report must never fail on one broken manifest
        logger.debug("skill index unavailable", exc_info=True)
        return []
