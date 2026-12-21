"""The ``Ready to code?`` plan-approval dialog (PLAN-04), as a Textual screen.

The words and the layout are :mod:`agt.tui.plan_prompt`'s, which produces the
rows; this module only puts them on a screen, moves the focus marker and turns
an answer into a :class:`~agt.tui.plan_prompt.PlanDecision`. That split is the
point: the anatomy is testable at any width without a terminal, and the widget
has almost nothing left to get wrong.

Keys, as Claude Code's dialog:

============  ===========================================================
``↑``/``↓``   move the focus marker (``❯``) between the numbered options
``1``-``4``   pick that option directly
``enter``     take the focused option
``esc``       reject: the plan stays in plan mode so the model revises it
``ctrl+g``    hand the plan to ``$EDITOR`` (through the caller's callback)
============  ===========================================================

The dialog does not speak to the daemon itself. It is constructed with a
``decide`` callback — the session page passes one that calls
``session.plan.decide`` — because the approval is a daemon *request* that any
client may decide (PLAN-04), and the screen must not hold a second opinion
about what the answer means.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from inspect import isawaitable
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

from agt.tui.plan_prompt import (
    PlanDecision,
    assistant_name,
    decision_for,
    editor_name,
    options_for,
    plan_dialog_rows,
    reject_decision,
    rejected_plan_rows,
)

__all__ = ["PlanDialog", "RejectedPlanBox"]

#: What a decided dialog calls: ``(decision) -> awaitable | None``.
DecideCallback = Callable[[PlanDecision], Awaitable[None] | None]


class PlanDialog(Screen):
    """``Ready to code?`` — the plan between dashed rules and four options."""

    BINDINGS: ClassVar[list] = [
        Binding("up", "move(-1)", "Previous", show=False),
        Binding("down", "move(1)", "Next", show=False),
        Binding("escape", "reject", "Reject"),
        Binding("enter", "choose", "Choose"),
        Binding("ctrl+g", "edit_plan", "Edit plan", show=False),
        *[Binding(str(number), f"pick({number - 1})", show=False) for number in range(1, 5)],
    ]

    DEFAULT_CSS = """
    PlanDialog { align: center middle; background: ansi_default; }
    PlanDialog #plan-dialog-body {
        height: auto;
        max-height: 100%;
        background: ansi_default;
        border: none;
        padding: 0;
    }
    """

    def __init__(
        self,
        request_or_plan,
        *,
        decide: DecideCallback | None = None,
        assistant: str = "Claude",
        editor: str = "vi",
        plan_path: str = "",
        clear_context: bool = False,
        on_edit: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._request_or_plan = request_or_plan
        self._decide = decide
        self._assistant = assistant_name(assistant)
        self._editor = editor_name(editor)
        self._plan_path = plan_path
        self._clear_context = clear_context
        self._on_edit = on_edit
        # The focused option index. Not named ``focused``: ``Screen`` already
        # has that property and Textual sets it to the focused widget.
        self.index = 0
        self.decision: PlanDecision | None = None

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="plan-dialog-body"):
            yield Static(Text(""), id="plan-dialog-text")

    def on_mount(self) -> None:
        self._paint()

    def on_resize(self) -> None:
        self._paint()

    def width_for_rows(self) -> int:
        """The width the rows are laid out at: the screen's, less nothing.

        Claude Code's dialog runs the full width of the terminal (its rules
        reach both edges), so the body is not inset.
        """
        try:
            return max(20, self.app.size.width)
        except Exception:
            return 80

    def rows(self) -> list[Text]:
        return plan_dialog_rows(
            self._request_or_plan,
            self.width_for_rows(),
            focused=self.index,
            assistant=self._assistant,
            editor=self._editor,
            plan_path=self._plan_path,
            clear_context=self._clear_context,
        )

    def _paint(self) -> None:
        body = Text()
        for index, row in enumerate(self.rows()):
            if index:
                body.append("\n")
            body.append_text(row)
        try:
            self.query_one("#plan-dialog-text", Static).update(body)
        except Exception:
            pass

    # ── keys ─────────────────────────────────────────────────────────────────

    @property
    def option_count(self) -> int:
        return len(options_for(self._assistant, clear_context=self._clear_context))

    def action_move(self, delta: int) -> None:
        self.index = (self.index + delta) % max(1, self.option_count)
        self._paint()

    def action_pick(self, index: int) -> None:
        """A digit key: choose that option when the dialog offers it."""
        if 0 <= index < self.option_count:
            self.index = index
            self._paint()
            self.action_choose()

    def current_decision(self, *, feedback: str = "") -> PlanDecision:
        return decision_for(
            self.index,
            feedback=feedback,
            clear_context=self._clear_context,
            assistant=self._assistant,
        )

    def action_choose(self, *, feedback: str = "") -> None:
        self._answer(self.current_decision(feedback=feedback))

    def action_reject(self) -> None:
        """Esc rejects: plan mode stays on, so the model revises the plan."""
        self._answer(reject_decision())

    def action_edit_plan(self) -> None:
        if self._on_edit is not None:
            self._on_edit()

    def _answer(self, decision: PlanDecision) -> None:
        self.decision = decision
        if self._decide is not None:
            try:
                result = self._decide(decision)
            except Exception:
                result = None
            if isawaitable(result):
                self.run_worker(result, exclusive=False)
        self.dismiss(decision)


class RejectedPlanBox(Static):
    """A rejected plan, kept in the transcript in a rounded box (PLAN-04).

    Claude Code leaves the plan on screen after a rejection so the revision can
    be read against what was turned down. The rows are
    :func:`agt.tui.plan_prompt.rejected_plan_rows`; this widget only owns the
    height and the repaint, so the session page can mount one without knowing
    the box's geometry.
    """

    DEFAULT_CSS = """
    RejectedPlanBox { height: auto; background: ansi_default; padding: 0; }
    """

    def __init__(self, plan: str, *, note: str = "Plan rejected", assistant: str = "Claude", **kwargs):
        super().__init__(**kwargs)
        self._plan = plan
        self._note = note
        self._assistant = assistant

    def rows(self, width: int) -> list[Text]:
        return rejected_plan_rows(self._plan, width, note=self._note, assistant=self._assistant)

    def _body(self, width: int) -> Text:
        """The rows as one renderable; ``Static`` takes text, not a list of it."""
        body = Text()
        for index, row in enumerate(self.rows(width)):
            if index:
                body.append("\n")
            body.append_text(row)
        return body

    def on_mount(self) -> None:
        self.update(self._body(self.size.width or 80))

    def on_resize(self) -> None:
        self.update(self._body(self.size.width or 80))
