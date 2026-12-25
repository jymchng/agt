"""The ``/model`` picker screen (CMD-06), drawn from :mod:`agt.tui.model_picker`.

The screen is chrome: :mod:`agt.tui.model_picker` decides what every row says,
this module moves the cursor, arms the effort level and turns a key into a
daemon request. Keys, as Claude Code's own picker
(``captures/tui/24-model-picker.txt``):

=============  ==========================================================
``↑``/``↓``    move the cursor between the models
``←``/``→``    lower / raise the effort level on the bar
``enter``      take the model **and** the level as the default for new sessions
``s``          apply them to this session only
``esc``        change nothing, and say what was kept
=============  ==========================================================

A choice is never applied locally: both keys ask the daemon (``model.set`` with
``scope`` ``user`` or ``session``), which validates the model and the level and
replies with the resolution it applied. That is why the screen can promise
``Enter to save`` and mean it — the daemon holds the setting, and the client
edits no file.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from inspect import isawaitable
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from agt.plugins import points
from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.model_picker import (
    apply_choice,
    effort_index,
    load_state,
    model_picker_rows,
)
from agt.tui.parts import filtered, list_of

__all__ = ["ModelPicker"]

#: What the screen reports when it closes: ``{"changed", "scope", "model",
#: "effort", "message"}``. ``None`` from ``dismiss`` means Esc.
ResultCallback = Callable[[dict | None], Awaitable[None] | None]


def _mapping(value: object) -> dict:
    """*value* when it is a mapping, else an empty one, so lookups never raise."""
    return value if isinstance(value, dict) else {}


def _model_rows(value: object) -> list[dict]:
    """The model entries of a ``model.get`` payload, skipping malformed rows."""
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


ENTRIES = points.declare(
    "tui.model.entries",
    "filter",
    "The models the picker lists, as dicts (context: state). Return them sorted, hidden or added to.",
)


class ModelPicker(DialogKeys, ModalScreen):
    """The model list with its effort bar, in Claude Code's shape."""

    component_name = "tui.model_picker"

    BINDINGS: ClassVar[list] = [
        Binding("up", "move(-1)", "Previous", show=False),
        Binding("down", "move(1)", "Next", show=False),
        Binding("left", "effort(-1)", "Lower effort", show=False),
        Binding("right", "effort(1)", "Raise effort", show=False),
        Binding("enter", "save", "Save"),
        Binding("s", "session_only", "This session only"),
        Binding("escape", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    ModelPicker { align: center middle; background: ansi_default; }
    ModelPicker #model-picker-body {
        height: auto;
        max-height: 100%;
        width: 100%;
        background: ansi_default;
        border: none;
        padding: 0;
    }
    """

    def __init__(
        self,
        client,
        *,
        session_id: str | None = None,
        state: dict | None = None,
        on_done: ResultCallback | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.client = client
        self.session_id = session_id or None
        self.state: dict = state or {}
        self._on_done = on_done
        #: The model row the cursor is on, and the effort level armed on the bar.
        self.index = 0
        self.effort: int | None = None
        self.result: dict | None = None

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="model-picker-body"):
            yield Static(Text(""), id="model-picker-text")

    def on_mount(self) -> None:
        if not self.state:
            self.run_worker(self._load(), exclusive=False)
        else:
            self._arm()
            self._paint()

    async def _load(self) -> None:
        try:
            self.state = await load_state(self.client, self.session_id)
        except Exception as exc:  # a stale daemon names its missing route
            self.state = {"models": [], "current": {}, "error": str(exc)}
        self._arm()
        self._paint()

    def _arm(self) -> None:
        """Put the cursor on the current model; leave the bar on the applied level.

        ``self.effort`` stays ``None`` until an arrow key arms a level, so the
        bar reads ``Auto effort`` for a session that follows the endpoint's
        default rather than claiming the first level.
        """
        if points.has("filter", ENTRIES):
            listed = filtered(ENTRIES, self.models, list_of(dict), state=self.state)
            self.state = {**self.state, "models": listed}
        models = self.models
        current = str(_mapping(self.state.get("current")).get("model") or "")
        self.index = next(
            (position for position, entry in enumerate(models) if entry.get("name") == current), 0
        )

    def width_for_rows(self) -> int:
        try:
            return max(20, self.app.size.width)
        except Exception:
            return 80

    def rows(self) -> list[Text]:
        return model_picker_rows(
            self.state,
            cursor=self.index,
            effort=self.effort,
            width=self.width_for_rows(),
        )

    def _paint(self) -> None:
        body = Text()
        for position, row in enumerate(self.rows()):
            if position:
                body.append("\n")
            body.append_text(row)
        try:
            self.query_one("#model-picker-text", Static).update(body)
        except Exception:
            pass

    # ── state the screen exposes to a test ───────────────────────────────────

    @property
    def models(self) -> list[dict]:
        return _model_rows(self.state.get("models"))

    def highlighted(self) -> dict | None:
        """The model row ``enter`` would take."""
        if 0 <= self.index < len(self.models):
            return self.models[self.index]
        return None

    def level(self) -> str:
        """The level a choice would apply: the armed one, else the current one."""
        levels = list(self.state.get("levels") or [])
        if self.effort is not None and 0 <= self.effort < len(levels):
            return str(levels[self.effort])
        return str(_mapping(self.state.get("current")).get("effort") or "auto")

    # ── keys ─────────────────────────────────────────────────────────────────

    def action_move(self, delta: int) -> None:
        if not self.models:
            return
        self.index = (self.index + delta) % len(self.models)
        self._paint()

    def action_effort(self, delta: int) -> None:
        levels = list(self.state.get("levels") or [])
        if not levels:
            return
        if self.effort is None:
            # The first arrow starts from the current level when it is a named
            # one, and from the bottom of the bar when the session is on auto.
            base = effort_index(levels, self.level())
            base = 0 if base is None else base
        else:
            base = self.effort
        self.effort = max(0, min(len(levels) - 1, base + delta))
        self._paint()

    def action_save(self) -> None:
        self._apply("user")

    def action_session_only(self) -> None:
        self._apply("session")

    def action_cancel(self) -> None:
        """Esc: nothing was changed, and the notice says what was kept."""
        current = _mapping(self.state.get("current"))
        kept = str(current.get("model") or "")
        message = f"Kept model as {kept}" if kept else "Kept the model"
        self.result = None
        self._finish({"changed": False, "message": message})

    def _apply(self, scope: str) -> None:
        if not self.models:
            self._finish({"changed": False, "message": "no model to switch to"})
            return
        row = self.highlighted() or {}
        model = str(row.get("name") or "")
        effort = self.level()
        self.run_worker(self._submit(scope, model, effort), exclusive=False)

    async def _submit(self, scope: str, model: str, effort: str) -> None:
        try:
            answer = await apply_choice(
                self.client,
                self.session_id,
                model=model or None,
                effort=effort or None,
                scope=scope,
            )
        except Exception as exc:
            # The daemon's own message: an unknown model names the ones it knows.
            self._finish({"changed": False, "error": str(exc), "message": f"Couldn't switch: {exc}"})
            return
        current = answer.get("current") or {}
        changed = bool((answer.get("changed") or {}).get("model")) or bool(
            (answer.get("changed") or {}).get("effort")
        )
        suffix = (
            "saved as your default for new sessions" if scope == "user" else "this session only"
        )
        name = str(current.get("model") or model)
        if changed:
            message = f"Switched to {name} ({suffix})"
        else:
            message = f"{name} is already the model ({suffix})" if model else f"Kept {name}"
        self._finish(
            {
                "changed": changed,
                "scope": scope,
                "model": name,
                "effort": str(current.get("effort") or effort),
                "message": message,
                "answer": answer,
            }
        )

    def _finish(self, result: dict) -> None:
        self.result = result
        if self._on_done is not None:
            try:
                outcome = self._on_done(result)
            except Exception:
                outcome = None
            if isawaitable(outcome):
                self.run_worker(outcome, exclusive=False)
        self.dismiss(result)
