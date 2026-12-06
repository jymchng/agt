"""Usage aggregation for ``/usage`` and the footer (WP3, SESS-13).

Only daemon-reported values are shown (ARCH-04): token counts come from
``usage_records``, which the turn engine fills from the provider's own usage
report. When no model on a session is priced, the cost is ``unpriced`` — never
``$0``.
"""

from __future__ import annotations

import logging
from typing import Any

__all__ = ["context_report", "session_usage_report"]

logger = logging.getLogger(__name__)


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

    return {
        "session_id": session_id,
        "sessions": session_ids,
        "totals": totals,
        "by_model": list(by_model.values()),
        "cost": cost_display,
        "cost_state": cost_state,
        "unpriced_models": unpriced_models,
        "requests": len(rows),
    }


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


async def context_report(runtime, session_id: str, *, include_all: bool = False) -> dict[str, Any]:
    """Per-category token accounting for ``/context`` (SESS-12)."""
    cfg = runtime.config.model
    items = await runtime.items.list(session_id, include_hidden=False)
    counts: dict[str, int] = {
        "system prompt": 0,
        "system tools": 0,
        "messages": 0,
    }
    system = await runtime.instructions.system_prompt(session_id=session_id, runtime=runtime)
    counts["system prompt"] = _estimate(system)
    for spec in runtime.tool_specs():
        counts["system tools"] += _estimate(spec.description + str(spec.input_schema))
    for item in items:
        counts["messages"] += _estimate(item.get("content") or "")
    used = sum(counts.values())
    window = cfg.context_window
    free = max(0, window - used)
    # ``buffer`` is the room the threshold reserves *below* the window, and it
    # has to agree with ``/autocompact``: a session that set its own threshold
    # would otherwise read one buffer here and another there, and the user could
    # not tell which number the (eventual) trigger will use. The setting itself
    # rides along, so a renderer can name the window rather than only the gap.
    setting = await _autocompact_setting(runtime, session_id, window=window)
    buffer = max(0, window - int(setting["tokens"]))
    return {
        "window": window,
        "used": used,
        "pct": round(100 * used / window, 1) if window else 0.0,
        "free": free,
        "buffer": buffer,
        "autocompact": True,
        "autocompact_setting": setting,
        "categories": counts,
        "detail": include_all,
    }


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


def _estimate(text: str) -> int:
    return (len(text) + 3) // 4
