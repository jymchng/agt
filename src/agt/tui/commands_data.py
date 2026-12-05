"""Data providers and actions behind the pickers (sessions, models, themes).

A picker — Claude Code's ``/resume``, ``/model`` and ``/theme`` — is a title, a
search line, one or more group headings, the cursor row marked with ``▪``, and a
footer of key hints. That widget is chrome; this module is everything it binds
to, so the rendering side never talks to the runtime or the theme registry
directly and can be tested without a terminal.

Every provider returns plain ``dict`` and ``list`` values (no widgets, no Rich)
and every action returns ``{"ok": bool, "message": str, ...}``, which is exactly
what a footer notice needs::

    from agt.tui.commands_data import list_sessions, rename_session

    rows = await list_sessions(client)          # {"groups": [...], "current": "ses_..."}
    result = await rename_session(client, "ses_...", "new title")

A model or effort change (``/model``, ``/effort``) is a real daemon request:
the daemon stores it and the turn engine reads it before every model request, so
the switch lands on the next request. Anything agt's runtime genuinely cannot do
says so in its result instead of pretending, because a picker that closes on a
no-op is worse than one that explains itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

__all__ = [
    "delete_session",
    "list_models",
    "list_sessions",
    "list_themes",
    "load_model_state",
    "mark_current",
    "model_entries",
    "rename_session",
    "resume_session",
    "session_groups",
    "switch_effort",
    "switch_model",
    "switch_session",
    "switch_theme",
]


# ── sessions ──────────────────────────────────────────────────────────────────


def _bucket(created: str, now: datetime) -> str:
    """The heading a session falls under: ``Today``, ``Yesterday`` or a date.

    The picker groups by recency (``Today`` above one row) so a long list stays
    scannable; the date is ISO order, which sorts the same way the
    repository returns its rows (newest first).
    """
    try:
        moment = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "Earlier"
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    day = moment.astimezone(UTC).date()
    today = now.astimezone(UTC).date()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return day.isoformat()


def session_groups(sessions: list[dict], *, now: datetime | None = None) -> list[dict]:
    """``[{"title": "Today", "sessions": [{"id", "title", "group", "status"}]}]``.

    *sessions* is ``session.list``'s rows, which arrive newest first; the order
    is preserved inside a group and the groups follow the order they first
    appear, so the picker reads top-down as "most recent first".
    """
    moment = now or datetime.now(UTC)
    groups: dict[str, list[dict]] = {}
    for row in sessions:
        group = _bucket(str(row.get("created_at") or ""), moment)
        groups.setdefault(group, []).append(
            {
                "id": str(row.get("id") or ""),
                "title": str(row.get("name") or row.get("id") or "session"),
                "group": group,
                "status": str(row.get("status") or ""),
            }
        )
    return [{"title": title, "sessions": rows} for title, rows in groups.items()]


async def list_sessions(client, *, current: str = "") -> dict:
    """The session picker's data: grouped rows plus the session it should mark.

    *client* is anything with ``request(type, payload)`` (the TUI's
    :class:`~agt.tui.runtime_client.TuiRuntimeClient` or a raw
    :class:`~agt.ipc.client.RuntimeClient`).
    """
    result = await client.request("session.list", {})
    rows = result.get("sessions") or []
    return {"groups": session_groups(rows), "current": current}


async def rename_session(client, session_id: str, name: str) -> dict:
    """Rename a session (``session.rename``); the runtime is the source of truth."""
    title = name.strip()
    if not title:
        return {"ok": False, "message": "a session needs a name"}
    result = await client.request("session.rename", {"session_id": session_id, "name": title})
    return {
        "ok": True,
        "message": f"renamed to {result['session']['name']}",
        "session": result["session"],
    }


async def delete_session(client, session_id: str) -> dict:
    """Delete a session; ``confirm`` is sent because the row is gone for good."""
    await client.request("session.delete", {"session_id": session_id, "confirm": True})
    return {"ok": True, "message": "session deleted", "session_id": session_id}


async def resume_session(client, session_id: str) -> dict:
    """Make a suspended or archived session active again (``session.resume``)."""
    result = await client.request("session.resume", {"session_id": session_id})
    return {
        "ok": True,
        "message": f"resumed {result['session']['name']}",
        "session": result["session"],
    }


async def switch_session(client, session_id: str) -> dict:
    """Resume *session_id* and report it; the caller navigates to the page.

    Switching in the picker means "make this the live session and show it", and
    a session that is already active has to survive the call, so a failed
    ``session.resume`` is reported but does not block the navigation.
    """
    try:
        result = await resume_session(client, session_id)
    except Exception as exc:  # a terminated session cannot be resumed
        return {"ok": False, "message": str(exc), "session_id": session_id}
    return {"ok": True, "message": result["message"], "session_id": result["session"]["id"]}


# ── models ────────────────────────────────────────────────────────────────────


def _provider(base_url: str) -> str:
    """``http://localhost:4000`` → ``localhost:4000``, for the picker's subtitle."""
    return base_url.split("://", 1)[-1].rstrip("/") if base_url else ""


def model_entries(
    config: dict,
    live_models: Iterable[str] = (),
) -> list[dict]:
    """The models the daemon can report, the configured one first and marked.

    agt talks to one endpoint, so the *configured* model (``[model] name``) is
    the default; ``[model] available`` names the other models that endpoint
    serves, and the agents' own ``model`` columns are the ones actually in use.
    Provider, context window and prices are attached to the configured model
    only — that is the one ``[model]`` describes — and every other row omits
    them rather than inventing figures (ARCH-04).

    Kept as a pure helper over ``config.get`` so a caller without the daemon's
    ``model.get`` route (an older daemon) still renders a truthful list;
    :func:`list_models` prefers the daemon's own catalogue.
    """
    model_section = config.get("model") or {}
    configured = str(model_section.get("name") or "")
    provider = _provider(str(model_section.get("base_url") or ""))
    entries: list[dict] = []
    if configured:
        entry: dict = {
            "name": configured,
            "provider": provider,
            "source": "config",
            # The configured model is the current one *as far as this helper can
            # tell*; a session's own choice overrides it, which is why
            # :func:`mark_current` re-marks the list from ``model.get``.
            "current": True,
        }
        if model_section.get("context_window"):
            entry["context_window"] = int(model_section["context_window"])
        for key in ("input_price", "output_price", "cache_read_price", "cache_write_price"):
            if model_section.get(key) is not None:
                entry[key] = float(model_section[key])
        entries.append(entry)
    default_model = str((config.get("agents") or {}).get("default_model") or "")
    for name in (*model_section.get("available", []), default_model, *live_models):
        text = str(name or "").strip()
        if not text or any(entry["name"] == text for entry in entries):
            continue
        entries.append(
            {"name": text, "provider": provider, "source": "available", "current": False}
        )
    return entries


def mark_current(entries: list[dict], current: str) -> list[dict]:
    """Mark exactly the entry whose name is *current* as ``current: True``.

    The picker's ``✓`` follows the model the next request would use, which may
    be a session's own choice rather than ``[model] name``; marking the
    configured one unconditionally would point at the wrong row.
    """
    return [{**entry, "current": entry["name"] == current} for entry in entries]


async def load_model_state(client, session_id: str = "") -> dict:
    """``model.get`` — catalogue, current choice, saved default, conversation size."""
    payload = {"session_id": session_id} if session_id else {}
    return await client.request("model.get", payload)


async def list_models(client, session_id: str = "") -> list[dict]:
    """The model picker's rows, from the daemon's own catalogue (``model.list``).

    Falls back to deriving them from ``config.get`` when the daemon predates the
    route, so a stale daemon still shows a truthful (if shorter) list instead of
    an error.
    """
    try:
        state = await load_model_state(client, session_id)
    except Exception:
        config = (await client.request("config.get", {}))["config"]
        agents = (await client.request("agent.list", {})).get("agents") or []
        entries = model_entries(config, (str(row.get("model") or "") for row in agents))
        current = str((config.get("model") or {}).get("name") or "")
        return mark_current(entries, current)
    entries = list(state.get("models") or [])
    current = str((state.get("current") or {}).get("model") or "")
    return mark_current(entries, current)


async def switch_model(
    client, name: str, effort: str = "", *, session_id: str = "", scope: str = "session"
) -> dict:
    """Make *name* (and optionally *effort*) current — a real switch (CMD-06).

    The daemon stores the choice (``model.set``) and the turn engine reads it
    before every model request, so the change lands on the next request even
    when a turn is running. ``scope`` is ``session`` (this session only) or
    ``user`` (the default for new sessions); the daemon owns both stores and
    validates the name, so an unknown model is a structured refusal naming the
    ones it knows instead of a silent no-op.
    """
    wanted = (name or "").strip()
    if not wanted:
        return {"ok": False, "message": "name a model to switch to"}
    if not session_id and scope == "session":
        # Nothing session-scoped exists, so the only store that means anything
        # is the default new sessions start with.
        scope = "user"
    payload: dict = {"model": wanted, "scope": scope}
    if session_id:
        payload["session_id"] = session_id
    if effort:
        payload["effort"] = effort.strip()
    try:
        answer = await client.request("model.set", payload)
    except Exception as exc:
        return {"ok": False, "message": str(exc), "current": ""}
    current = answer.get("current") or {}
    answer_before = answer.get("before") or {}
    level = str(current.get("effort") or "")
    detail = f" at {level} effort" if effort else ""
    scope_note = " (this session only)" if scope == "session" else " (saved for new sessions)"
    if current.get("model") == wanted and answer_before == current:
        return {
            "ok": True,
            "message": f"{wanted} is already the model{detail}",
            "current": current.get("model"),
            "answer": answer,
        }
    return {
        "ok": True,
        "message": f"model: {current.get('model') or wanted}{detail}{scope_note}",
        "current": current.get("model"),
        "answer": answer,
    }


async def switch_effort(client, level: str, *, session_id: str = "", scope: str = "session") -> dict:
    """``/effort <level>`` — a real, daemon-stored change (CMD-07's data half)."""
    from agt.sessions.model_service import EFFORT_AUTO, EFFORT_DESCRIPTIONS, EFFORT_LEVELS, effort_display

    if not session_id and scope == "session":
        scope = "user"
    wanted = (level or "").strip().lower() or EFFORT_AUTO
    if wanted not in (*EFFORT_LEVELS, EFFORT_AUTO):
        usage = f"Usage: /effort [{', '.join(EFFORT_LEVELS)}, {EFFORT_AUTO}]"
        listing = "\n".join(
            f"  {name} — {EFFORT_DESCRIPTIONS[name]}" for name in (*EFFORT_LEVELS, EFFORT_AUTO)
        )
        return {"ok": False, "message": f"{usage}\nEffort levels:\n{listing}"}
    payload: dict = {"effort": wanted, "scope": scope}
    if session_id:
        payload["session_id"] = session_id
    try:
        answer = await client.request("effort.set", payload)
    except Exception as exc:
        return {"ok": False, "message": f"Couldn't set effort level: {exc}"}
    current = str((answer.get("current") or {}).get("effort") or wanted)
    suffix = "saved as your default for new sessions" if scope == "user" else "this session only"
    if current == EFFORT_AUTO:
        return {"ok": True, "message": "Effort level set to auto", "level": current, "answer": answer}
    return {
        "ok": True,
        "message": f"Set effort level to {effort_display(current)} ({suffix})",
        "level": current,
        "answer": answer,
    }


# ── themes ────────────────────────────────────────────────────────────────────


def list_themes() -> list[dict]:
    """The theme picker's rows: every built-in theme, the active one marked.

    Read from the theme registry rather than a copy so a theme added in
    :mod:`agt.tui.theme` shows up here without a second edit.
    """
    from agt.tui.theme import available_themes, current_theme

    active = current_theme().name
    return [{"name": name, "active": name == active} for name in available_themes()]


def switch_theme(name: str) -> dict:
    """Make *name* the active theme (real: the palette is process-wide).

    A theme switch needs no restart, so this is a complete action rather than a
    configuration edit; every listener in :mod:`agt.tui.theme` is notified and
    the app re-derives its Textual theme from the new palette.
    """
    from agt.tui.theme import ThemeError, load_theme, use_theme

    wanted = name.strip()
    if not wanted:
        return {"ok": False, "message": "name a theme to switch to"}
    try:
        theme = load_theme(wanted)
    except ThemeError as exc:
        return {"ok": False, "message": str(exc)}
    use_theme(theme)
    return {"ok": True, "message": f"theme: {theme.name}"}
