"""Per-session model and effort choice (CMD-06).

``[model] name`` used to be read once, at startup, and handed to every agent as
``AGT_MODEL``; there was no RPC to change it, so a mid-session switch was
impossible. This service is the missing piece: the daemon owns the choice, keeps
it durable, and the turn engine reads it *before every model request*, so a
change lands on the next request even when a turn is already running.

Two scopes, both stored by the daemon (the client never edits a settings file):

* ``session`` — this session only. It lives on the session row, so it survives a
  daemon restart and a reattach.
* ``user`` — the default for new sessions. It lives in ``settings_values`` and is
  what :meth:`resolve` falls back to when a session has no choice of its own.

Precedence for one model request (highest first): the turn's own model (an
explicit ``--model``/``turn.submit`` model), the session's choice, the user
default, the agent row's model, and finally ``[model] name``.

Effort is realised as the request's extended-thinking budget: agt talks to
Anthropic-compatible and OpenAI-compatible endpoints, and neither accepts an
``effort`` parameter, while both accept a thinking budget. ``auto`` means "the
configured ``[model] thinking_budget`` (which defaults to off)", and a named
level overrides it. Every surface therefore reports the level the daemon will
apply, not a label the wire ignores.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agt.exceptions import NotFoundError, ProtocolError
from agt.plugins import points, registry
from agt.providers.models import MODELS, PUBLIC_FACTS
from agt.utils import iso_now

__all__ = [
    "EFFORTS",
    "EFFORT_AUTO",
    "EFFORT_DESCRIPTIONS",
    "EFFORT_LEVELS",
    "EFFORT_THINKING_BUDGETS",
    "Effort",
    "ModelService",
    "effort_display",
    "effort_levels",
    "effort_thinking_budget",
    "normalize_effort",
]

Emitter = Callable[..., Awaitable[None]]

#: "Use the default effort level for your model".
EFFORT_AUTO = "auto"


@dataclass(frozen=True)
class Effort:
    """One effort level a person can pick."""

    #: Extended-thinking tokens the level sends (``0`` = thinking off). This is
    #: the one knob both wire protocols have for "think harder".
    budget: int
    #: What it means, in Claude Code's own words (``/effort`` lists these).
    description: str = ""
    #: How the model picker writes it; the name, capitalised, when empty.
    label: str = ""
    #: Other spellings of the name.
    aliases: tuple[str, ...] = ()


#: The levels Claude Code offers (``EF §2``).
EFFORTS = registry(
    "model.efforts",
    {
        "low": Effort(0, "Quick answers, less thinking"),
        "medium": Effort(2_048, "Balanced thinking for everyday tasks", aliases=("med",)),
        "high": Effort(8_192, "Deeper thinking for harder problems"),
        "xhigh": Effort(16_384, "Long, thorough reasoning", label="xHigh", aliases=("x-high", "extra-high")),
        "max": Effort(32_768, "The most thinking the model offers"),
    },
    "Effort level -> Effort(budget, description, label, aliases); offered in ascending budget.",
)

AUTO_DESCRIPTION = "Use the default effort level for your model"

CATALOGUE = points.declare(
    "models.catalogue", "filter", "The models the daemon knows, as the picker and /model see them (a list of dicts)."
)
RESOLVE = points.declare(
    "models.resolve",
    "filter",
    "The model and effort the next request uses, and their sources (context: session_id). Asked before every request.",
)
SET = points.declare(
    "models.set", "around", "Change the model or effort: (session_id, model=, effort=, scope=, by=) -> what changed."
)

if TYPE_CHECKING:
    EFFORT_LEVELS: tuple[str, ...]
    EFFORT_DESCRIPTIONS: dict[str, str]
    EFFORT_THINKING_BUDGETS: dict[str, int]


def effort_levels() -> tuple[str, ...]:
    """The level names, least thinking first."""
    return tuple(sorted(EFFORTS, key=lambda name: EFFORTS[name].budget))


def __getattr__(name: str) -> Any:
    """The tables :data:`EFFORTS` replaced, derived from it whenever they are read."""
    if name == "EFFORT_LEVELS":
        return effort_levels()
    if name == "EFFORT_DESCRIPTIONS":
        return {**{key: EFFORTS[key].description for key in effort_levels()}, EFFORT_AUTO: AUTO_DESCRIPTION}
    if name == "EFFORT_THINKING_BUDGETS":
        return {key: EFFORTS[key].budget for key in effort_levels()}
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_SCOPE_SESSION = "session"
_SCOPE_USER = "user"


def normalize_effort(value: str | None) -> str:
    """Canonical level for a user spelling; ``ProtocolError`` when unknown."""
    key = (value or "").strip().lower()
    if key in ("", "default", EFFORT_AUTO):
        return EFFORT_AUTO
    if key in EFFORTS:
        return key
    for name, effort in EFFORTS.items():
        if key in effort.aliases:
            return name
    levels = effort_levels()
    raise ProtocolError(
        f"unknown effort level {value!r}; expected one of {', '.join(levels)}, {EFFORT_AUTO}",
        details={"code": "unknown_effort", "levels": [*levels, EFFORT_AUTO]},
    )


def effort_display(level: str) -> str:
    """``xhigh`` → ``xHigh``: the capitalisation the model picker draws."""
    if level == EFFORT_AUTO:
        return "Auto"
    effort = EFFORTS.get(level)
    return effort.label if effort is not None and effort.label else level.capitalize()


def effort_thinking_budget(level: str, *, configured: int | None = None) -> int | None:
    """The thinking budget *level* asks for (``None`` disables thinking)."""
    canonical = normalize_effort(level)
    if canonical == EFFORT_AUTO:
        return configured or None
    return EFFORTS[canonical].budget or None


class ModelService:
    """The daemon's durable model and effort choice, per session and per user."""

    def __init__(self, db, emitter: Emitter | None = None, *, config_model=None) -> None:
        self.db = db
        self.emitter = emitter
        #: A callable returning the live ``[model]`` section (``runtime.config``
        #: is replaced in place on ``/reload``, so a snapshot would go stale).
        self._config_model = config_model or (lambda: None)

    # ── configured defaults ─────────────────────────────────────────────────

    def section(self) -> Any:
        section = self._config_model()
        if section is None:  # pragma: no cover - always wired in the runtime
            raise ProtocolError("no [model] configuration is available")
        return section

    def configured_name(self) -> str:
        return str(getattr(self.section(), "name", "") or "")

    def configured_effort(self) -> str:
        return normalize_effort(getattr(self.section(), "effort", "") or "")

    def provider_label(self) -> str:
        """``http://localhost:4000`` → ``localhost:4000``, for the picker."""
        base_url = str(getattr(self.section(), "base_url", "") or "")
        return base_url.split("://", 1)[-1].rstrip("/") if base_url else ""

    # ── stored choices ──────────────────────────────────────────────────────

    async def _setting(self, scope: str, key: str) -> str | None:
        row = await self.db.fetch_one(
            "SELECT value FROM settings_values WHERE scope = ? AND key = ?", (scope, key)
        )
        return str(row["value"]) if row is not None and row["value"] is not None else None

    async def _store_setting(self, scope: str, key: str, value: str) -> None:
        await self.db.execute(
            "INSERT INTO settings_values (scope, key, value, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(scope, key) DO UPDATE SET value = excluded.value,"
            " updated_at = excluded.updated_at",
            (scope, key, value, iso_now()),
        )

    async def user_default(self) -> dict:
        """The saved default for new sessions (``{"model", "effort"}``, may be empty)."""
        return {
            "model": await self._setting(_SCOPE_USER, "model"),
            "effort": await self._setting(_SCOPE_USER, "effort"),
        }

    async def session_choice(self, session_id: str) -> dict:
        """The session's own choice (``None`` where the session has none)."""
        row = await self.db.fetch_one("SELECT model, effort FROM sessions WHERE id = ?", (session_id,))
        if row is None:
            raise NotFoundError(f"session {session_id!r} not found")
        return {"model": row["model"], "effort": row["effort"]}

    # ── resolution ──────────────────────────────────────────────────────────

    async def resolve(self, session_id: str | None = None) -> dict:
        """What the next model request will use, and where each value came from."""
        own = {"model": None, "effort": None}
        if session_id:
            own = await self.session_choice(session_id)
        default = await self.user_default()
        model, model_source = self._pick(
            (own["model"], "session"), (default["model"], "user"), (self.configured_name(), "config")
        )
        effort, effort_source = self._pick(
            (own["effort"], "session"),
            (default["effort"], "user"),
            (self.configured_effort(), "config"),
        )
        return await points.apply_async(
            RESOLVE,
            {
                "session_id": session_id,
                "model": model or "",
                "effort": normalize_effort(effort),
                "source": {"model": model_source, "effort": effort_source},
            },
            session_id=session_id,
        )

    @staticmethod
    def _pick(*candidates: tuple[str | None, str]) -> tuple[str, str]:
        for value, source in candidates:
            if value:
                return str(value), source
        return "", "config"

    # ── the catalogue the picker draws ──────────────────────────────────────

    async def catalogue(self) -> list[dict]:
        """Every model the daemon knows, with what it knows about each.

        An Anthropic- or OpenAI-compatible endpoint has no discovery API, so the
        catalogue is what the daemon actually holds: ``[model] name``, the names
        in ``[model] available``, those in the ``models`` table (plugins), and
        any model an agent row is using. Provider,
        context window and prices are known for the *configured* model only —
        the ``[model]`` block describes one model — so the other rows omit them
        rather than inventing figures (ARCH-04).
        """
        section = self.section()
        configured = self.configured_name()
        provider = self.provider_label()
        known: list[str] = [configured] if configured else []
        for name in getattr(section, "available", []) or []:
            text = str(name).strip()
            if text and text not in known:
                known.append(text)
        known.extend(name for name in MODELS if name not in known)
        rows = await self.db.fetch_all("SELECT DISTINCT model FROM agents WHERE model IS NOT NULL")
        in_use: dict[str, int] = {}
        agent_rows = await self.db.fetch_all(
            "SELECT model, COUNT(*) AS n FROM agents WHERE model IS NOT NULL GROUP BY model"
        )
        for row in agent_rows:
            in_use[str(row["model"])] = int(row["n"])
        for name in in_use:
            if name not in known:
                known.append(name)
        _ = rows

        entries: list[dict] = []
        for name in known:
            entry: dict[str, Any] = {"name": name, "provider": provider, "source": "config"}
            if name != configured:
                entry["source"] = "available" if name in {
                    str(x).strip() for x in (getattr(section, "available", []) or [])
                } else "plugin" if name in MODELS else "agent"
            if name == configured:
                if getattr(section, "context_window", None):
                    entry["context_window"] = int(section.context_window)
                prices = {
                    "input_price": section.input_price,
                    "output_price": section.output_price,
                    "cache_read_price": section.cache_read_price,
                    "cache_write_price": section.cache_write_price,
                }
                entry.update({key: float(value) for key, value in prices.items() if value is not None})
            facts = MODELS.get(name) or {}
            entry.update({key: facts[key] for key in PUBLIC_FACTS if facts.get(key) is not None})
            if in_use.get(name):
                entry["agents"] = in_use[name]
            entries.append(entry)
        return await points.apply_async(CATALOGUE, entries)

    async def conversation(self, session_id: str) -> dict:
        """What a model change costs: how much history would be re-read.

        Read from the daemon's own rows — the visible items and the last usage
        record — so the warning is about this conversation, never a guess.
        """
        items = await self.db.fetch_one(
            "SELECT COUNT(*) AS n FROM conversation_items WHERE session_id = ? AND compacted_at IS NULL",
            (session_id,),
        )
        last = await self.db.fetch_one(
            "SELECT * FROM usage_records WHERE session_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (session_id,),
        )
        input_tokens = int(last["input_tokens"] or 0) if last is not None else 0
        cached = int(last["cache_read_tokens"] or 0) if last is not None else 0
        return {
            "items": int(items["n"]) if items is not None else 0,
            "input_tokens": input_tokens,
            "cached_tokens": cached,
            "model": str(last["model"]) if last is not None else "",
        }

    async def describe(self, session_id: str | None = None) -> dict:
        current = await self.resolve(session_id)
        conversation = await self.conversation(session_id) if session_id else {
            "items": 0,
            "input_tokens": 0,
            "cached_tokens": 0,
            "model": "",
        }
        default = await self.user_default()
        return {
            "models": await self.catalogue(),
            "current": current,
            "default": default,
            "levels": list(effort_levels()),
            "auto": EFFORT_AUTO,
            "conversation": conversation,
        }

    # ── changing it ─────────────────────────────────────────────────────────

    async def set(
        self,
        session_id: str | None = None,
        *,
        model: str | None = None,
        effort: str | None = None,
        scope: str = _SCOPE_SESSION,
        by: str = "user",
    ) -> dict:
        """Set the model and/or effort at *scope* (``session`` or ``user``).

        ``scope="session"`` needs a session and touches only that session.
        ``scope="user"`` saves the default for new sessions **and** applies it to
        the named session, because "Enter to save" in the picker is one action to
        the person pressing it: reporting a save while the session kept an older
        ``s`` choice would read as a no-op.
        """
        return await points.call(SET, self._set, session_id, model=model, effort=effort, scope=scope, by=by)

    async def _set(
        self,
        session_id: str | None = None,
        *,
        model: str | None = None,
        effort: str | None = None,
        scope: str = _SCOPE_SESSION,
        by: str = "user",
    ) -> dict:
        if scope not in {_SCOPE_SESSION, _SCOPE_USER}:
            raise ProtocolError(f"unknown model scope {scope!r}; expected session or user")
        if model is None and effort is None:
            raise ProtocolError("name a model or an effort level to set")
        wanted_model = model.strip() if isinstance(model, str) else None
        if not wanted_model:
            wanted_model = None
        wanted_effort = normalize_effort(effort) if effort is not None else None
        if wanted_model is not None:
            await self._assert_known_model(wanted_model)

        before = await self.resolve(session_id)
        applied: dict[str, Any] = {}
        if scope == _SCOPE_SESSION:
            if not session_id:
                raise ProtocolError("a session-scoped model change needs a session_id")
            await self._write_session(session_id, wanted_model, wanted_effort)
            applied = await self.resolve(session_id)
        else:
            if wanted_model is not None:
                await self._store_setting(_SCOPE_USER, "model", wanted_model)
            if wanted_effort is not None:
                await self._store_setting(_SCOPE_USER, "effort", wanted_effort)
            if session_id:
                # Saving the default also *uses* it here: a session that had
                # pinned something with `s` would otherwise keep the old model
                # while the picker reported the save, which reads as a no-op.
                await self._write_session(session_id, wanted_model, wanted_effort)
                applied = await self.resolve(session_id)
            else:
                applied = await self.resolve(None)

        if self.emitter is not None and session_id:
            await self.emitter(
                "session.model_changed",
                session_id=session_id,
                model=applied["model"],
                effort=applied["effort"],
                scope=scope,
                by=by,
            )
        return {
            "current": applied,
            "before": before,
            "scope": scope,
            "changed": {
                "model": before["model"] != applied["model"],
                "effort": before["effort"] != applied["effort"],
            },
            "conversation": await self.conversation(session_id) if session_id else {},
        }

    async def _write_session(
        self, session_id: str, model: str | None, effort: str | None
    ) -> None:
        row = await self.db.fetch_one("SELECT id FROM sessions WHERE id = ?", (session_id,))
        if row is None:
            raise NotFoundError(f"session {session_id!r} not found")
        assignments: list[str] = []
        params: list[Any] = []
        if model is not None:
            assignments.append("model = ?")
            params.append(model)
        if effort is not None:
            assignments.append("effort = ?")
            params.append(effort)
        assignments.append("updated_at = ?")
        params.extend([iso_now(), session_id])
        await self.db.execute(
            f"UPDATE sessions SET {', '.join(assignments)} WHERE id = ?", tuple(params)
        )

    async def _assert_known_model(self, name: str) -> None:
        known = [entry["name"] for entry in await self.catalogue()]
        if name in known:
            return
        raise ProtocolError(
            f"unknown model {name!r}; the daemon knows {', '.join(known) or '(none)'}"
            " — add it to [model] available in ~/.config/agt/config.toml",
            details={"code": "unknown_model", "known": known},
        )
