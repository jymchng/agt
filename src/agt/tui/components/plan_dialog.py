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
from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

from agt.plugins import PluginVeto
from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.parts import report_point
from agt.tui.plan_prompt import (
    OPTIONS,
    PlanDecision,
    assistant_name,
    decision_for,
    editor_name,
    options_for,
    plan_dialog_rows,
    plan_text,
    reject_decision,
    rejected_plan_rows,
)

__all__ = ["PlanDialog", "RejectedPlanBox"]

#: What a decided dialog calls: ``(decision) -> awaitable | None``.
DecideCallback = Callable[[PlanDecision], Awaitable[None] | None]


class PlanDialog(DialogKeys, Screen):
    """``Ready to code?`` — the plan between dashed rules and four options."""

    component_name = "tui.plan_dialog"

    BINDINGS: ClassVar[list] = [
        Binding("up", "move(-1)", "Previous", show=False),
        Binding("down", "move(1)", "Next", show=False),
        Binding("escape", "reject", "Reject"),
        Binding("enter", "choose", "Choose"),
        Binding("ctrl+g", "edit_plan", "Edit plan", show=False),
        *[Binding(str(number), f"pick({number - 1})", show=False) for number in range(1, 10)],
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
        #: ``True`` while a plugin's option is being carried out.
        self._working = False
        #: The options as they were when the dialog opened: what is drawn is what
        #: a key carries out, whatever a plugin says later.
        self.options = options_for(self._assistant, clear_context=clear_context)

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
            options=self.options,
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
        return len(self.options)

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
            options=self.options,
        )

    def action_choose(self, *, feedback: str = "") -> None:
        decide = self.options[self.index].decide
        if callable(decide):
            if self._working:
                return
            self._working = True
            self.run_worker(self._carry_out(decide), exclusive=False, exit_on_error=False)
            return
        self._answer(self.current_decision(feedback=feedback))

    async def _carry_out(self, decide: Callable[[str], Any]) -> None:
        """Run a plugin's option; the dialog stays when it decides nothing or fails."""
        try:
            decision = decide(plan_text(self._request_or_plan))
            if isawaitable(decision):
                decision = await decision
            if decision is None:
                return
            if not isinstance(decision, PlanDecision) or not isinstance(decision.approve, bool):
                raise TypeError(f"expected a PlanDecision, got {type(decision).__name__}")
        except PluginVeto:
            decision = reject_decision()
        except Exception as exc:
            report_point(OPTIONS, exc)
            self.notify(str(exc), severity="error", markup=False)
            return
        finally:
            self._working = False
        if self.decision is None and self.is_attached:
            self._answer(decision)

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
