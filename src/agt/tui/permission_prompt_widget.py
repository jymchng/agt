"""The approval prompt in the composer's place (PERM-01..09).

Claude Code does not open a dialog for a permission request: the composer
*becomes* the prompt. The ``❯`` input disappears and, in the rows it occupied,
the request is drawn as its decision prompt::

    Bash command · from the Explore agent
    Find function declarations in requested files
    ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
     │ grep -nE 'def [A-Za-z_]+' -r src
    ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
    This command requires approval

    Do you want to proceed?
    ❯ 1. Yes
      2. Yes, and don't ask again for: grep -nE 'def [A-Za-z_]+' -r src *
      3. No

    Esc to cancel · Tab to amend

The rows are built by :func:`agt.tui.permission_prompt.prompt_rows` and the
options by :func:`agt.tui.permission_actions.prompt_actions`, so this widget
draws and decides exactly what those two pure modules say — it owns no
wording of its own. The page mounts one ``PermissionPrompt`` beside the
composer and toggles which of the two is displayed.

The keys are the prompt's, not the app's: ``1``–``9`` decide outright,
``↑``/``↓`` move the focus, ``Enter`` decides the focused option, ``Tab``
amends the rejection with a comment, and ``Esc`` cancels. Because Esc is also
the global interrupt, the page hides the prompt before it lets any other
global key act: while a request is pending, Esc means *deny this call*, which
is what the user sees the prompt promise.
"""

from __future__ import annotations

from collections.abc import Mapping
from inspect import isawaitable
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Static

from agt.plugins import PluginVeto
from agt.tui.parts import part, report_point
from agt.tui.permission_actions import (
    ACTIONS,
    Decision,
    PromptAction,
    amend_target,
    answer_of,
    decision_for,
    mode_option,
    move_focus,
    prompt_actions,
    refusal,
)
from agt.tui.permission_prompt import prompt_rows
from agt.tui.theme import glyphs, style

__all__ = ["PermissionPrompt"]

#: Rows the prompt may occupy before it scrolls. A diff prompt is the tallest
#: thing Claude Code puts in the composer's place (capture 13 is 21 rows at
#: 120 columns), so the limit is generous and the body scrolls inside it.
MAX_HEIGHT = 24


@part("permission.keys", "row")
def prompt_keys(amending: bool) -> Text:
    """What the keys do, under the prompt."""
    g = glyphs()
    line = Text(" ")
    if amending:
        line.append("amend", style=style("accent", bold=True))
        line.append(" as you type", style=style("muted"))
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append("enter", style=style("accent", bold=True))
        line.append(" send", style=style("muted"))
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append("esc", style=style("accent", bold=True))
        line.append(" cancel", style=style("muted"))
    else:
        line.append("1-9", style=style("accent", bold=True))
        line.append(" choose", style=style("muted"))
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append("enter", style=style("accent", bold=True))
        line.append(" decide", style=style("muted"))
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append("tab", style=style("accent", bold=True))
        line.append(" amend", style=style("muted"))
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append("esc", style=style("accent", bold=True))
        line.append(" cancel", style=style("muted"))
    return line


class PermissionPrompt(Widget):
    """A pending request drawn as its decision prompt, in the composer's place."""

    DEFAULT_CSS = """
    PermissionPrompt {
        height: auto;
        max-height: 24;
        background: ansi_default;
        display: none;
    }
    PermissionPrompt.visible { display: block; }
    PermissionPrompt #prompt-body {
        height: auto;
        max-height: 24;
        background: ansi_default;
        scrollbar-size-vertical: 0;
    }
    PermissionPrompt #prompt-buttons { height: auto; background: ansi_default; }
    """

    #: The prompt takes the keyboard, so it must be able to hold focus.
    can_focus = True

    BINDINGS: ClassVar[list] = []

    class Decided(Message):
        """Posted when the user has resolved the request."""

        def __init__(self, decision: Decision) -> None:
            super().__init__()
            self.decision = decision

    class Cancelled(Message):
        """Posted when the user dismissed the prompt without deciding."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.request: dict = {}
        #: The agents, so ``· from the <name> agent`` names a real agent.
        self.agents: Mapping | None = None
        self.focused = 0
        #: ``None`` while the options are being chosen; a string — possibly
        #: empty — while the rejection comment is being typed.
        self.amending: str | None = None
        self._actions: list[PromptAction] = []
        #: The request a plugin's option is being carried out for.
        self._working: dict | None = None

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="prompt-body"):
            yield Static(Text(""), id="prompt-text", markup=False)
        yield Static(Text(""), id="prompt-buttons", markup=False)

    def on_mount(self) -> None:
        self._draw_buttons()
        self._redraw()

    def on_resize(self) -> None:
        self._redraw()

    # ── state ────────────────────────────────────────────────────────────────

    def show(self, request: Mapping, agents: Mapping | None = None) -> None:
        """Draw *request* as the prompt and take the composer's place."""
        self.request = dict(request)
        self.agents = agents
        self.focused = 0
        self.amending = None
        self._actions = prompt_actions(self.request)
        self.add_class("visible")
        self._redraw()

    def hide(self) -> None:
        """Give the composer its place back."""
        self.remove_class("visible")
        self.request = {}
        self.amending = None
        self._actions = []

    @property
    def visible(self) -> bool:
        """Whether the prompt is showing (the ``visible`` class, not CSS visibility)."""
        return self.has_class("visible")

    @visible.setter
    def visible(self, value: bool | str) -> None:
        """Keep the DOM property writable; the ``visible`` class stays the source of truth."""
        if isinstance(value, str):
            value = value != "hidden"
        self.set_class(bool(value), "visible")

    @property
    def actions(self) -> list[PromptAction]:
        return list(self._actions)

    # ── drawing ──────────────────────────────────────────────────────────────

    def _width(self) -> int:
        try:
            return max(20, self.size.width or self.app.size.width or 80)
        except Exception:
            return 80

    def rows(self) -> list[Text]:
        """The prompt's rows at the current width (what the screen shows)."""
        if not self.request:
            return []
        return prompt_rows(
            self.request,
            self._width(),
            agents=self.agents,
            focused=self.focused,
            amend=self.amending,
            # Exactly the actions a key carries out, as they were when the
            # prompt opened: a plugin changing its mind cannot move a row
            # under the user's finger.
            options=[action.label for action in self._actions],
        )

    def _redraw(self) -> None:
        try:
            body = self.query_one("#prompt-text", Static)
        except Exception:
            return
        rows = self.rows()
        text = Text()
        for index, row in enumerate(rows):
            if index:
                text.append("\n")
            text.append_text(row)
        body.update(text)

    def _draw_buttons(self) -> None:
        """The footer under the prompt: what the keys do, or the amend hint."""
        try:
            buttons = self.query_one("#prompt-buttons", Static)
        except Exception:
            return
        buttons.update(prompt_keys(self.amending is not None))

    # ── keys ─────────────────────────────────────────────────────────────────

    def on_key(self, event) -> None:
        """Handle the prompt's own keys; stop every key it consumes.

        Stopping matters: while the prompt is up the app's global bindings
        (Esc interrupt, Shift+Tab mode, Ctrl+O transcript) must not act, or a
        keystroke would do two things at once and the prompt would have
        promised something it did not do.
        """
        if not self.visible:
            return
        key = getattr(event, "key", "") or ""
        if self.amending is not None and self._amend_key(key, event):
            event.stop()
            return
        if key in {"escape"}:
            self._cancel()
            event.stop()
            return
        if key in {"tab"}:
            self._begin_amend()
            event.stop()
            return
        if key in {"shift+tab", "backtab"}:
            # Shift+Tab does not cycle the mode behind the prompt: it *picks*
            # the "approve and switch" option (PERM-09, ``confirm:cycleMode``).
            index = mode_option(self._actions)
            if index is not None:
                self.focused = index
                self._redraw()
            event.stop()
            return
        if key in {"enter"}:
            self._decide(self.focused)
            event.stop()
            return
        if key in {"up", "ctrl+p"}:
            self.focused = move_focus(self.focused, -1, len(self._actions))
            self._redraw()
            event.stop()
            return
        if key in {"down", "ctrl+n"}:
            self.focused = move_focus(self.focused, 1, len(self._actions))
            self._redraw()
            event.stop()
            return
        character = getattr(event, "character", "") or ""
        if character.isdigit() and character != "0":
            index = int(character) - 1
            if 0 <= index < len(self._actions):
                self._decide(index)
                event.stop()
                return
        # Everything else is swallowed: a printable character typed at a
        # prompt is not a prompt submission.
        event.stop()

    def _amend_key(self, key: str, event) -> bool:
        """Edit the rejection comment; ``True`` when the key was consumed."""
        current = self.amending or ""
        if key in {"enter"}:
            self._decide(self.focused)
            return True
        if key in {"escape"}:
            # Esc leaves the field first, so a mistyped comment is not a denial.
            self.amending = None
            self._redraw()
            self._draw_buttons()
            return True
        if key in {"backspace"}:
            self.amending = current[:-1]
            self._redraw()
            return True
        if key in {"ctrl+w", "ctrl+u"}:
            words = current.rstrip().split(" ")
            self.amending = " ".join(words[:-1]) if len(words) > 1 else ""
            if key == "ctrl+u":
                self.amending = ""
            self._redraw()
            return True
        character = getattr(event, "character", "") or ""
        if character and character.isprintable():
            self.amending = current + character
            self._redraw()
            return True
        return False

    def _begin_amend(self) -> None:
        target = amend_target(self._actions, self.focused)
        if target is None:
            return
        self.focused = target
        self.amending = ""
        self._redraw()
        self._draw_buttons()

    def _decide(self, index: int) -> None:
        if not self.request:
            return
        if 0 <= index < len(self._actions) and self._actions[index].handler is not None:
            if self._working is not self.request:
                self._working = self.request
                self.run_worker(
                    self._carry_out(self._actions[index], self.request), exclusive=False, exit_on_error=False
                )
            return
        self._answer(decision_for(self.request, self._actions, index, note=self.amending or ""))

    def _answer(self, decision: Decision) -> None:
        self.hide()
        self.post_message(self.Decided(decision))

    async def _carry_out(self, action: PromptAction, request: dict) -> None:
        """Run a plugin's option. Whatever goes wrong, the prompt is still there.

        The other options and Esc keep working meanwhile; when one of them has
        answered the request, what the plugin says afterwards is dropped.
        """
        decision = None
        try:
            assert action.handler is not None
            answer = action.handler(dict(request))
            if isawaitable(answer):
                answer = await answer
            decision = answer_of(request, answer)
        except PluginVeto as veto:
            decision = refusal(request, str(veto))
        except Exception as exc:
            report_point(ACTIONS, exc)
            self.notify(f"{action.label}: {exc}", severity="error", markup=False)
        finally:
            if self._working is request:
                self._working = None
        if decision is not None and self.request is request:
            self._answer(decision)

    def _cancel(self) -> None:
        """Esc: reject this call outright, which is what the hint promises."""
        if self.request and self._actions:
            self._answer(refusal(self.request))
            return
        self.hide()
        self.post_message(self.Cancelled())
