"""The session's auto-compaction threshold (CMD-12).

Claude Code's ``/autocompact [auto|<tokens>]`` sets how large a conversation may
grow before automatic compaction runs. agt keeps that threshold as **session**
state, not a machine-wide setting, because it describes one conversation's use
of one window: the session a user typed the command in is the session they
meant, and two sessions on the same model can reasonably want different windows.

Two kinds of value, and the difference is the whole point:

* ``auto`` — derive it from the model's window and ``[model]
  autocompact_threshold`` (90% by default). This is exactly what the config key
  has always meant, so ``/autocompact auto`` is the honest way back to "what agt
  did before I touched it", and a later ``/reload`` that changes the fraction is
  followed rather than frozen at whatever it was when the command ran.
* a number — that many tokens, explicitly. It is refused, never clamped, when it
  cannot mean anything (not positive, or larger than the window): a clamped
  threshold is a threshold the user did not ask for, and a setting that silently
  became another number is worse than an error that says why.

The record lives in ``settings_values`` under the ``session:<id>`` scope — the
same daemon-owned preference table the user's default model uses — and ``auto``
is stored as *no row at all*, so absence is the absence of a choice rather than
a frozen copy of today's config.

What this module deliberately does **not** do is compact anything. The automatic
trigger is SESS-10, a separate row: nothing consults this threshold before a
turn yet, so setting it changes what ``/autocompact`` and ``/context`` *report*,
never when compaction happens. ``/compact`` remains the only way to compact, and
it still needs an explicit count.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from agt.exceptions import NotFoundError, ProtocolError
from agt.plugins import points
from agt.providers.models import MODELS, window_for
from agt.seams import operation as around
from agt.utils import iso_now

__all__ = ["AUTO", "MIN_TOKENS", "AutocompactService"]

SETTING = points.declare(
    "autocompact.setting", "filter", "The threshold every surface reads (context: service, value)."
)

Emitter = Callable[..., Awaitable[None]]

#: The value that means "derive from the model's window and the config fraction".
AUTO = "auto"

#: The smallest accepted explicit threshold. This is the daemon's *rule* (a
#: threshold must be positive to mean anything), published in the reply as
#: ``floor`` so a slider or a dialog can draw the same bound the route enforces
#: instead of inventing one.
MIN_TOKENS = 1

#: ``settings_values`` scope per session; the user default's table, one scope
#: per session, so a session's threshold disappears with the session row.
_SCOPE_PREFIX = "session:"
_KEY = "autocompact"


def _bad_value(value: Any) -> ProtocolError:
    return ProtocolError(
        f"{value!r} is not an autocompact threshold: use 'auto' or a token count",
        details={"code": "bad_autocompact_value"},
    )


@around("autocompact.parse", "(value) -> 'auto' or a token count: read what a client sent.")
def parse_setting(value: Any) -> str | int:
    """``"auto"`` or a positive token count → the value to store; else raise.

    Strict on purpose: the *client* owns the casual spellings a person types
    (``150k``, ``1M``) and sends a number, so there is exactly one place where
    a suffix is interpreted. A second, slightly different parser in the daemon
    would be two answers to "what did the user ask for".
    """
    if isinstance(value, str) and value.strip().lower() == AUTO:
        return AUTO
    if isinstance(value, bool):  # ``True`` is an ``int`` in Python, not a count
        raise _bad_value(value)
    if isinstance(value, int):
        return value
    raise _bad_value(value)


class AutocompactService:
    """The daemon's durable per-session auto-compaction threshold."""

    def __init__(
        self,
        db,
        config_model,
        emitter: Emitter | None = None,
        model_in_use: Callable[[str], Awaitable[str]] | None = None,
    ) -> None:
        self.db = db
        #: A callable returning the live ``[model]`` section: ``/reload``
        #: replaces the config object in place, so a snapshot here would go
        #: stale and ``auto`` would keep reporting yesterday's window.
        self._config_model = config_model
        self.emitter = emitter
        #: ``(session_id)`` -> the model it uses, whose window may differ.
        self._model_in_use = model_in_use

    # ── the model's window ──────────────────────────────────────────────────
    def section(self) -> Any:
        section = self._config_model()
        if section is None:  # pragma: no cover - always wired in the runtime
            raise ProtocolError("no [model] configuration is available")
        return section

    def window(self, model: str = "") -> int:
        """The context window of *model*, or of the configured one."""
        section = self.section()
        return window_for(model or getattr(section, "name", ""), section)

    async def _model(self, session_id: str) -> str:
        return await self._model_in_use(session_id) if MODELS and self._model_in_use is not None else ""

    def fraction(self) -> float:
        return float(getattr(self.section(), "autocompact_threshold", 0.9) or 0.9)

    @around("autocompact.threshold", "(service, model) -> int: the token count 'auto' means.")
    def derived(self, model: str = "") -> int:
        """The token count ``auto`` resolves to right now."""
        return int(self.window(model) * self.fraction())

    # ── storage ─────────────────────────────────────────────────────────────
    @staticmethod
    def _scope(session_id: str) -> str:
        return f"{_SCOPE_PREFIX}{session_id}"

    async def _assert_session(self, session_id: str) -> None:
        row = await self.db.fetch_one("SELECT id FROM sessions WHERE id = ?", (session_id,))
        if row is None:
            raise NotFoundError(f"session {session_id!r} not found")

    async def stored(self, session_id: str) -> str | int | None:
        """What this session recorded: ``None``/``"auto"`` or its own count."""
        row = await self.db.fetch_one(
            "SELECT value FROM settings_values WHERE scope = ? AND key = ?",
            (self._scope(session_id), _KEY),
        )
        if row is None or row["value"] is None:
            return None
        text = str(row["value"]).strip()
        if not text or text == AUTO:
            return AUTO
        try:
            return int(text)
        except ValueError:  # pragma: no cover - only this service writes the row
            return AUTO

    async def _store(self, session_id: str, value: str | int | None) -> None:
        if value is None or value == AUTO:
            # ``auto`` is the absence of a choice: no row, so the config keeps
            # being followed rather than being copied into the session.
            await self.db.execute(
                "DELETE FROM settings_values WHERE scope = ? AND key = ?",
                (self._scope(session_id), _KEY),
            )
            return
        await self.db.execute(
            "INSERT INTO settings_values (scope, key, value, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(scope, key) DO UPDATE SET value = excluded.value,"
            " updated_at = excluded.updated_at",
            (self._scope(session_id), _KEY, str(value), iso_now()),
        )

    # ── what every surface reads ────────────────────────────────────────────
    def describe_value(self, value: str | int | None, model: str = "") -> dict:
        """Turn a stored value into the setting the reply reports.

        ``value`` is what is *recorded* (``"auto"`` or a token count) and
        ``tokens`` is what it *resolves to* — the number a window meter, a
        slider and ``/context``'s buffer need, which for ``auto`` is the config
        fraction of the window. ``ceiling`` is that window: the largest
        threshold that can ever be reached, and therefore the bound a set is
        validated against.
        """
        if value is None or value == AUTO:
            setting = {
                "value": AUTO,
                "tokens": self.derived(model),
                "floor": MIN_TOKENS,
                "ceiling": self.window(model),
                "source": "model",
            }
        else:
            setting = {
                "value": int(value),
                "tokens": int(value),
                "floor": MIN_TOKENS,
                "ceiling": self.window(model),
                "source": "session",
            }
        return points.apply(SETTING, setting, service=self, value=value)

    async def get(self, session_id: str) -> dict:
        """The session's effective setting: ``auto`` or its own token count."""
        await self._assert_session(session_id)
        return self.describe_value(await self.stored(session_id), await self._model(session_id))

    async def set(self, session_id: str, value: Any, *, by: str = "user") -> dict:
        """Validate and record *value*; returns the new setting and the old one.

        The previous value rides along because the notice a client shows has to
        say what *changed* ("150k tokens, was auto"), and a client that had to
        remember it itself would be a second source of truth for session state
        (ARCH-01).
        """
        await self._assert_session(session_id)
        wanted = parse_setting(value)
        model = await self._model(session_id)
        if isinstance(wanted, int):
            window = self.window(model)
            if wanted < MIN_TOKENS:
                raise ProtocolError(
                    f"autocompact must be at least {MIN_TOKENS} token, not {wanted}",
                    details={"code": "autocompact_out_of_range", "floor": MIN_TOKENS},
                )
            if window and wanted > window:
                raise ProtocolError(
                    f"autocompact cannot be {wanted} tokens: the context window is"
                    f" {window}, so that threshold could never be reached",
                    details={
                        "code": "autocompact_above_window",
                        "ceiling": window,
                        "requested": wanted,
                    },
                )
        previous = self.describe_value(await self.stored(session_id), model)
        await self._store(session_id, wanted)
        setting = self.describe_value(wanted, model)
        if self.emitter is not None:
            await self.emitter(
                "session.autocompact_changed",
                session_id=session_id,
                value=setting["value"],
                tokens=setting["tokens"],
                source=setting["source"],
                by=by,
            )
        return {"setting": setting, "previous": previous}
