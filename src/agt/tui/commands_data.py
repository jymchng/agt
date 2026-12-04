"""Data providers and actions behind the pickers (sessions, models, themes).

OpenCode's ``/sessions``, ``/models`` and ``/themes`` all open the *same* picker
widget: a title, a search line, one or more group headings, the cursor row
marked with ``▪``, and a footer of key hints. That widget is chrome; this module
is everything it binds to, so the rendering side never talks to the runtime or
the theme registry directly and can be tested without a terminal.

Every provider returns plain ``dict`` and ``list`` values (no widgets, no Rich)
and every action returns ``{"ok": bool, "message": str, ...}``, which is exactly
what a footer notice needs::

    from agt.tui.commands_data import list_sessions, rename_session

    rows = await list_sessions(client)          # {"groups": [...], "current": "ses_..."}
    result = await rename_session(client, "ses_...", "new title")

Anything agt's runtime genuinely cannot do (changing the model of a live
runtime, choosing a model variant) says so in its result instead of pretending,
because a picker that closes on a no-op is worse than one that explains itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

__all__ = [
    "delete_session",
    "effort_entries",
    "list_models",
    "list_sessions",
    "list_themes",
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

    OpenCode groups by recency (it showed ``Today`` above one row) so a long
    list stays scannable; the date is ISO order, which sorts the same way the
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
    """The models the runtime can report, the configured one first and marked.

    agt talks to a single OpenAI-compatible endpoint, so the *configured* model
    (``[model] name``) is the current one; the agents' own ``model`` columns and
    ``[agents] default_model`` are the others that actually appear in the
    runtime, listed so the picker reflects reality rather than a guess at a
    vendor catalogue agt has no way to enumerate.
    """
    model_section = config.get("model") or {}
    configured = str(model_section.get("name") or "")
    provider = _provider(str(model_section.get("base_url") or ""))
    entries: list[dict] = []
    if configured:
        entries.append(
            {"name": configured, "provider": provider, "current": True, "source": "configured"}
        )
    default_model = str((config.get("agents") or {}).get("default_model") or "")
    for name in (default_model, *live_models):
        if not name or any(entry["name"] == name for entry in entries):
            continue
        entries.append(
            {"name": name, "provider": provider, "current": False, "source": "agent"}
        )
    return entries


async def list_models(client) -> list[dict]:
    """The model picker's rows: configured model plus any an agent is using."""
    config = (await client.request("config.get", {}))["config"]
    agents = (await client.request("agent.list", {})).get("agents") or []
    return model_entries(config, (str(row.get("model") or "") for row in agents))


async def switch_model(client, name: str) -> dict:
    """Report whether *name* can be made current.

    The runtime reads ``[model] name`` from ``config.toml`` once, at startup,
    and hands it to every agent as ``AGT_MODEL``; there is no RPC to change it,
    so the honest answer is the file and the key that would change it — never a
    silent no-op that leaves the picker claiming a switch it did not make.
    """
    wanted = name.strip()
    if not wanted:
        return {"ok": False, "message": "name a model to switch to"}
    entries = await list_models(client)
    current = next((entry["name"] for entry in entries if entry["current"]), "")
    if wanted == current:
        return {"ok": True, "message": f"{wanted} is already the model", "current": current}
    if any(entry["name"] == wanted for entry in entries):
        return {
            "ok": False,
            "message": f"{wanted} is in use by an agent; new sessions read [model] name",
            "current": current,
        }
    return {
        "ok": False,
        "message": f"set [model] name = \"{wanted}\" in ~/.config/agt/config.toml, then restart the runtime",
        "current": current,
    }


def effort_entries() -> list[dict]:
    """The variants (``/effort``, ``/thinking``, ``/variants``) agt exposes: none.

    Reasoning effort is a property of the endpoint agt is pointed at, not of the
    runtime, so there is nothing real to list. An empty list is the truth and
    lets the caller say so once, in its own words.
    """
    return []


def switch_effort(value: str = "") -> dict:
    """Report that agt has no model variants; *value* is named so the answer is specific."""
    requested = value.strip()
    detail = f" ({requested})" if requested else ""
    return {
        "ok": False,
        "message": f"agt has no model variants: effort is set by the endpoint{detail}",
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
