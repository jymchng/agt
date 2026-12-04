"""The composer: an OpenCode-shaped prompt delimited by heavy bars.

There is no box and no right border. A heavy ``┃`` gutter runs down the left of
every composer row, the prompt sits between two blank gutter rows, the mode and
the model are named on the row under it, and the frame closes with ``╹`` and a
run of ``▀`` that spans the full width::

    ┃
    ┃  Ask anything… "Fix broken tests"
    ┃
    ┃  Safe · gpt-6-luna · high
    ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀

The rows are drawn as text in the composer's own statics rather than as a
Textual border: the bottom edge has to be one continuous run of ``▀`` starting
in the gutter column and reaching the right edge, which a border's corner cell
cannot express. Drawing them ourselves also keeps every character inside the
theme's glyph set, so ``glyphs = "ascii"`` swaps them too.

The slash menu opens above the prompt as a floating ``┃ … ┃`` box, one row per
command, with the name padded to a fixed column::

    ┃ /btw          One-shot answer without adding to the conversation  ┃
    ┃ /clear        Clear session                                       ┃
    ┃
    ┃  /

Every colour is a theme token and every character a theme glyph.

Keystrokes: Enter (or the newline key, Ctrl+J) submits, Ctrl+Enter and Ctrl+S
submit too, and Ctrl+↑/Ctrl+↓ walk the history. ``ctrl+p`` walks history like Claude Code's
command palette, not to the prompt. Submissions are allowed while agents run;
the runtime defines the queuing semantics.
"""

from __future__ import annotations

from typing import ClassVar

from rich.cells import cell_len
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Static, TextArea

from agt.tui.commands import suggestions
from agt.tui.mentions import (
    Mention,
    agents_mention,
    definitions_mention,
    files_mention,
    mention_token,
)
from agt.tui.theme import glyphs, style

__all__ = ["Composer", "ComposerBar"]

#: The placeholder, as the reference draws it.
PLACEHOLDER = 'Ask anything… "Fix broken tests"'
#: The gap between a command name and its description. Claude Code does not
#: align the descriptions into a column — the longest names
#: (``/fewer-permission-prompts``, 24 cells) would push every short row far
#: right — it puts one space after the name
#: (``captures/claude-code/07-slash-menu-builtin.txt``). Rows therefore start
#: their description at a ragged column, exactly as the reference does.
MENU_NAME_GAP = 1


def _cut(text: str, width: int) -> str:
    """*text* cut to *width* cells, without an ellipsis (a description being cropped)."""
    if width <= 0:
        return ""
    out: list[str] = []
    used = 0
    for character in text:
        size = cell_len(character)
        if used + size > width:
            break
        out.append(character)
        used += size
    return "".join(out).rstrip()


class _PromptArea(TextArea):
    """The one-row prompt buffer.

    ``TextArea`` consumes ``enter`` in its own ``_on_key`` and inserts a newline
    before the event can bubble, so the composer never saw the key and pressing
    Enter could not submit. This subclass takes the key first and asks the
    composer to submit; ``ctrl+enter`` (bound on the composer, and reaching it
    because ``TextArea`` does not consume modified enter) inserts the newline.

    The cursor does not blink: a stop-start caret in the middle of a terminal
    reading flow pulls the eye away from the transcript, so it sits still.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.cursor_blink = False

    async def _on_key(self, event) -> None:
        key = getattr(event, "key", None)
        composer = self._composer()
        if composer is not None and composer.menu_open:
            # The menu only owns the keys it advertises; everything else edits
            # the prompt and refreshes the list.
            if key in ("up", "down"):
                event.stop()
                event.prevent_default()
                composer.move_menu(1 if key == "down" else -1)
                return
            if key == "tab":
                event.stop()
                event.prevent_default()
                composer.complete_from_menu()
                return
            if key == "escape":
                event.stop()
                event.prevent_default()
                composer.close_menu()
                return
        if key in ("enter", "ctrl+j") and composer is not None and composer.menu_open:
            # Enter accepts the highlighted row rather than sending the prompt
            # (``captures/codex/28-at-mention-popup``: ``enter/tab insert``). A
            # half-typed ``@rev`` must never reach the agent as prose.
            event.stop()
            event.prevent_default()
            composer.complete_from_menu()
            return
        if key in ("enter", "ctrl+j"):
            # ``ctrl+j`` *is* a newline byte (``\n``), and a terminal or
            # multiplexer that sends ``\n`` for Enter would otherwise leave the
            # prompt looking submitted but unchanged. Both keys submit; the
            # newline key the composer advertises is ``ctrl+enter``.
            event.stop()
            event.prevent_default()
            if composer is not None:
                composer.submit()
            return
        if key == "question_mark" and not self.text:
            # The footer advertises "? for shortcuts", but a focused TextArea
            # consumes printable keys before app bindings are consulted, so the
            # app-level binding never fires here. Only an *empty* prompt opens
            # the help modal: mid-sentence, "?" is punctuation the user meant.
            event.stop()
            event.prevent_default()
            show_help = getattr(self.app, "show_help", None)
            if show_help is not None:
                show_help()
            return
        if key in ("escape", "ctrl+c"):
            # Claude Code: Esc interrupts the running turn; Ctrl+C clears the
            # draft first and only exits on a second press. Both reach the app,
            # which owns the arm-then-quit state.
            event.stop()
            event.prevent_default()
            handler = getattr(self.app, "composer_interrupt", None)
            if handler is not None:
                handler("escape" if key == "escape" else "ctrl+c")
                return
        if key == "shift+tab":
            # Claude Code: Shift+Tab cycles permission modes from the composer.
            event.stop()
            event.prevent_default()
            handler = getattr(self.app, "cycle_permission_mode", None)
            if handler is not None:
                handler()
                return
        if key in ("ctrl+o", "ctrl+t", "ctrl+r", "ctrl+g", "alt+p"):
            # Claude Code's global keys must work while the prompt has focus,
            # so the composer forwards them to the app rather than swallowing
            # them. The app ignores any it has no action for.
            event.stop()
            event.prevent_default()
            forward = getattr(self.app, "handle_global_key", None)
            if forward is not None:
                forward(key)
                return
        await super()._on_key(event)
        if composer is not None:
            composer.refresh_menu()

    def _composer(self) -> Composer | None:
        """The enclosing composer, when this widget is mounted inside one."""
        node = self.parent
        while node is not None:
            if isinstance(node, Composer):
                return node
            node = node.parent
        return None


class Composer(Widget):
    """Multiline input with history, explicit @agent addressing and slash commands."""

    DEFAULT_CSS = """
    Composer {
        height: auto;
        max-height: 60%;
        background: ansi_default;
        padding: 0;
    }
    Composer #composer-menu {
        height: auto;
        max-height: 8;
        background: ansi_default;
        display: none;
    }
    Composer #composer-menu.visible { display: block; }
    Composer #composer-rule-top, Composer #composer-rule-bottom {
        height: 1;
        background: ansi_default;
    }
    Composer #composer-line {
        height: auto;
        background: ansi_default;
    }
    Composer #composer-lead {
        width: 2;
        height: 1;
        background: ansi_default;
    }
    Composer #composer-input {
        width: 1fr;
        height: 1;
        max-height: 8;
        border: none;
        background: ansi_default;
        padding: 0;
    }
    Composer #composer-input .text-area--cursor { background: ansi_default; }
    """

    BINDINGS: ClassVar[list] = [
        ("ctrl+enter", "submit", "Send"),
        ("ctrl+s", "submit", "Send"),
        ("ctrl+p", "history_up", "Older prompt"),
        ("ctrl+n", "history_down", "Newer prompt"),
    ]

    class Submitted(Message):
        """Posted when the user submits input."""

        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    def __init__(
        self,
        target_label: str = "session",
        *,
        mode: str = "Safe",
        model: str = "",
        effort: str = "",
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.target_label = target_label
        self.mode = mode
        self.model = model
        self.effort = effort
        self.history: list[str] = []
        self.history_index: int | None = None
        #: The rows the popup is currently showing (empty = hidden).
        self._menu_rows: list = []
        self._menu_index = 0
        #: What an ``@`` can name: the session's agents and the workspace root.
        #: Set by the page, which is the only thing that knows them.
        self._agents: list[dict] = []
        self._workspace: str = ""
        #: Agent *definitions* the session could spawn from (``.agt/agents``).
        self._definitions: list[dict] = []
        #: The project's own slash commands, which join the ``/`` menu last.
        self._custom_commands: list[dict] = []
        #: Where the popup's token starts, and which popup it is.
        self._menu_start = 0
        self._menu_kind = "command"

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Static(Text(""), id="composer-menu", markup=False)
        yield Static(self._rule(), id="composer-rule-top")
        with Horizontal(id="composer-line"):
            yield Static(self._prompt_glyph(), id="composer-lead")
            yield _PromptArea(
                id="composer-input",
                placeholder=PLACEHOLDER,
                show_line_numbers=False,
                compact=True,
            )
        yield Static(self._rule(), id="composer-rule-bottom")

    def on_mount(self) -> None:
        self._redraw_frame()

    def on_resize(self) -> None:
        self._redraw_frame()

    # ── the frame ────────────────────────────────────────────────────────────

    @property
    def _cols(self) -> int:
        return max(8, self.size.width or self.app.size.width)

    def _rule(self) -> Text:
        """A full-width rule: one ``─`` per column, gutter to gutter.

        The composer is fenced by two of these, not by the one-sided heavy bar
        of an older design: Claude Code draws a rule above the prompt and a rule
        below it, each spanning the whole frame
        (``captures/tui/06-first-exchange.txt``).
        """
        rule = Text(no_wrap=True, overflow="crop")
        rule.append(glyphs().rule * self._cols, style=style("frame"))
        return rule

    def _prompt_glyph(self) -> Text:
        """``❯``: the prompt caret in the accent.

        It always fits: ``_cols`` floors at 8, and the caret is one cell.
        """
        return Text(glyphs().prompt, style=style("accent"), no_wrap=True, overflow="crop")

    def _redraw_frame(self) -> None:
        """Repaint the rows that depend on the frame's width."""
        try:
            self.query_one("#composer-rule-top", Static).update(self._rule())
            self.query_one("#composer-rule-bottom", Static).update(self._rule())
            self.query_one("#composer-lead", Static).update(self._prompt_glyph())
        except Exception:  # not mounted yet, or tearing down
            return
        if self._menu_rows:
            self._paint_menu()

    def set_mode(self, mode: str) -> None:
        """Record the session's mode.

        The composer no longer *draws* it: Claude Code's composer is a rule, a
        ``❯`` prompt and a rule, with the permission state in the footer pill
        (``captures/tui/03-welcome-120x40.txt``). The value is kept because
        callers and tests ask for it, and an unused attribute is cheaper than a
        second row that is not in the reference.
        """
        self.mode = mode

    def set_model(self, model: str, effort: str = "") -> None:
        """Record the model and its effort; the footer, not the composer, shows them."""
        self.model = model
        self.effort = effort

    def set_target(self, label: str) -> None:
        """Keep the addressing label for the submit path."""
        self.target_label = label

    # ── the slash menu ───────────────────────────────────────────────────────

    @property
    def menu_open(self) -> bool:
        """Whether the slash menu is showing rows."""
        return bool(self._menu_rows)

    def _cursor(self) -> int:
        """The caret's index into :attr:`text` (0 when it cannot be read)."""
        try:
            row, column = self._area.cursor_location
            lines = self.text.split("\n")
            if row >= len(lines):
                return len(self.text)
            return sum(len(line) + 1 for line in lines[:row]) + column
        except Exception:
            return len(self.text)

    def _location_of(self, index: int) -> tuple[int, int]:
        """*index* into :attr:`text` as a TextArea ``(row, column)`` location."""
        index = max(0, index)
        row = 0
        remaining = index
        for line in self.text.split("\n"):
            if remaining <= len(line):
                return (row, remaining)
            remaining -= len(line) + 1
            row += 1
        return (row, remaining)

    def set_mention_sources(
        self,
        agents: list[dict],
        workspace: str = "",
        definitions: list[dict] | None = None,
    ) -> None:
        """Say what an ``@`` may name: live agents, definitions, workspace files."""
        self._agents = agents or []
        self._workspace = workspace or ""
        self._definitions = definitions or []


    def set_custom_commands(self, commands: list[dict] | None) -> None:
        """Say which project commands ``/`` may offer (``.agt/commands/*.md``)."""
        self._custom_commands = commands or []

    def refresh_menu(self) -> None:
        """Show the popup matching what is typed, or hide it.

        Two prefixes open it, with the same keys:

        * ``/`` at the start of the prompt lists slash commands.
        * ``@`` anywhere in the line lists agent names and workspace files —
          Claude Code's mention popup (``captures/codex/28-at-mention-popup``:
          ``enter/tab insert · esc close · ↑/↓ select``). A mention therefore
          has to be remembered per-row, because accepting one replaces only the
          typed token, not the whole prompt.
        """
        token = mention_token(self.text, self._cursor())
        if token is not None:
            query, start = token
            rows = [
                *agents_mention(self._agents, query),
                *definitions_mention(self._definitions, query),
                *files_mention(self._workspace or None, query),
            ]
            self._menu_start = start
            self._menu_kind = "mention"
            if not rows:
                self.close_menu()
                return
        else:
            text = self.text
            head = text.split("\n", 1)[0]
            if not head.startswith("/") or " " in head:
                self.close_menu()
                return
            rows = suggestions(head, self._custom_commands)
            self._menu_start = 0
            self._menu_kind = "command"
            if not rows:
                self.close_menu()
                return
        self._menu_rows = rows
        self._menu_index = min(self._menu_index, len(rows) - 1)
        self._paint_menu()

    def close_menu(self) -> None:
        """Hide the popup and forget its rows."""
        self._menu_rows = []
        self._menu_index = 0
        self._menu_start = 0
        try:
            menu = self.query_one("#composer-menu", Static)
            menu.update(Text(""))
            menu.remove_class("visible")
        except Exception:
            return

    def move_menu(self, delta: int) -> None:
        """Move the menu's highlight by *delta*, wrapping at both ends."""
        if not self._menu_rows:
            return
        self._menu_index = (self._menu_index + delta) % len(self._menu_rows)
        self._paint_menu()

    def complete_from_menu(self) -> None:
        """Accept the highlighted row: a whole command, or just the ``@`` token.

        A slash command *is* the prompt, so it replaces it. A mention is one
        token inside a sentence, so only the token from the ``@`` to the caret
        is replaced and the rest of the line survives — completing a mention
        must not throw away the message around it.
        """
        if not self._menu_rows:
            return
        chosen = self._menu_rows[self._menu_index]
        if self._menu_kind == "command":
            self._area.text = f"{chosen.syntax} "
            self._area.move_cursor(self._area.document.end)
            self.close_menu()
            return
        text = self.text
        cursor = self._cursor()
        head, _, tail = text[: self._menu_start], text[self._menu_start : cursor], text[cursor:]
        self._area.text = f"{head}{chosen.insert} {tail}"
        self._area.move_cursor(self._location_of(len(head) + len(chosen.insert) + 1))
        self.close_menu()

    def menu_row(
        self,
        syntax: str | Mention,
        description: str = "",
        *,
        selected: bool = False,
    ) -> Text:
        """One popup row, padded to the frame width.

        A ``/`` command row is ``/name description``; a mention row is
        ``@name   kind`` with the kind right-aligned, which is how a file and an
        agent in the same list stay tellable apart at a glance.

        There is no box and no column alignment — Claude Code puts one space
        between the name and its description and lets the column go ragged
        (``captures/claude-code/07-slash-menu-builtin.txt``). The description is
        cropped rather than wrapped, because a wrapped row would break the
        one-line-per-command list.
        """
        cols = self._cols
        mention = syntax if isinstance(syntax, Mention) else None
        if mention is not None:
            return self._mention_row(mention, selected=selected)
        # Claude Code's menu has no box: each row is the name, one space, the
        # description, padded to the frame width
        # (``captures/claude-code/07-slash-menu-builtin.txt``). A name longer
        # than the budget (``/fewer-permission-prompts`` in a narrow frame) and
        # a description that runs past it are both cropped, so a row is exactly
        # ``cols`` cells wide at every terminal size.
        budget = max(1, cols)
        name = _cut(syntax, budget)
        room = budget - cell_len(name) - MENU_NAME_GAP
        line = Text(no_wrap=True, overflow="crop")
        line.append(name, style=style("accent", bold=True) if selected else style("text"))
        if room > 0:
            line.append(" " * MENU_NAME_GAP, style=style("muted"))
            line.append(_cut(description, room), style=style("muted"))
        pad = budget - cell_len(name) - (MENU_NAME_GAP if room > 0 else 0) - (
            cell_len(_cut(description, room)) if room > 0 else 0
        )
        line.append(" " * max(0, pad))
        return line

    def _mention_row(self, mention: Mention, *, selected: bool = False) -> Text:
        """``@name`` then the kind, right-aligned, cropped to the frame."""
        cols = max(1, self._cols)
        line = Text(no_wrap=True, overflow="crop")
        tail = f" {mention.detail}" if mention.detail else ""
        kind = mention.kind
        label = mention.insert
        # ``kind`` sits at the right edge; the label gets whatever is left.
        room = cols - cell_len(kind) - 1 - cell_len(tail)
        label = _cut(label, max(1, room))
        line.append(label, style=style("accent", bold=True) if selected else style("text"))
        if tail and cell_len(label) + cell_len(tail) < cols:
            line.append(tail, style=style("muted"))
        filled = cell_len(line.plain)
        if kind and filled + cell_len(kind) < cols:
            line.append(" " * (cols - filled - cell_len(kind)), style=style("muted"))
            line.append(kind, style=style("subtle"))
        pad = cols - cell_len(line.plain)
        if pad > 0:
            line.append(" " * pad)
        return line

    def _paint_menu(self) -> None:
        """Draw the rows above the prompt, the highlighted one in the accent."""
        try:
            menu = self.query_one("#composer-menu", Static)
        except Exception:
            return
        body = Text()
        for index, row in enumerate(self._menu_rows):
            if index:
                body.append("\n")
            if isinstance(row, Mention):
                body.append_text(self._mention_row(row, selected=index == self._menu_index))
            else:
                body.append_text(
                    self.menu_row(row.syntax, row.description, selected=index == self._menu_index)
                )
        menu.update(body)
        menu.add_class("visible")

    # ── the buffer ───────────────────────────────────────────────────────────

    def focus_input(self) -> None:
        """Put the keyboard cursor in the prompt, ready to type."""
        self._area.focus()

    @property
    def _area(self) -> TextArea:
        return self.query_one("#composer-input", TextArea)

    @property
    def text(self) -> str:
        return self._area.text

    def set_text(self, value: str) -> None:
        """Replace the prompt text and put the cursor at the end."""
        self._area.text = value
        try:
            self._area.move_cursor((0, len(value.split("\n")[-1])))
        except Exception:  # pragma: no cover - cursor position is best effort
            pass

    def open_history_search(self) -> None:
        """Ctrl+R: search this session's prompt history.

        Claude Code's history search is a reverse incremental search over the
        prompts already used. The composer keeps that history locally, so the
        search opens as a small overlay listing matching prompts; picking one
        replaces the draft.
        """
        if not self.history:
            return
        search = getattr(self, "_history_search", None)
        if search is None:
            from agt.tui.components.history_search import HistorySearch

            self._history_search = HistorySearch(self, list(self.history))
            self.app.push_screen(self._history_search)
            return
        self.app.push_screen(search)

    def submit(self) -> None:
        """Post the current text and clear the buffer (empty input is a no-op)."""
        text = self.text.strip()
        if not text:
            return
        self.history.append(text)
        self.history_index = None
        self.close_menu()
        self._area.text = ""
        self.post_message(self.Submitted(text))

    def action_submit(self) -> None:
        self.submit()

    # ── history ──────────────────────────────────────────────────────────────

    def history_up(self) -> None:
        if not self.history:
            return
        if self.history_index is None:
            self.history_index = len(self.history) - 1
        else:
            self.history_index = max(0, self.history_index - 1)
        self._area.text = self.history[self.history_index]

    def history_down(self) -> None:
        if self.history_index is None:
            return
        self.history_index += 1
        if self.history_index >= len(self.history):
            self.history_index = None
            self._area.text = ""
        else:
            self._area.text = self.history[self.history_index]

    def action_history_up(self) -> None:
        self.history_up()

    def action_history_down(self) -> None:
        self.history_down()

    # ── keys ─────────────────────────────────────────────────────────────────

    def on_key(self, event) -> None:
        """Enter submits: the composer is one prompt, not a file."""
        if event.key == "enter":
            event.stop()
            self.submit()
        elif event.key == "ctrl+up":
            event.stop()
            self.history_up()
        elif event.key == "ctrl+down":
            event.stop()
            self.history_down()

    def key_ctrl_enter(self) -> None:
        self.submit()

    def key_ctrl_s(self) -> None:
        self.submit()

    def key_ctrl_up(self) -> None:
        self.history_up()

    def key_ctrl_down(self) -> None:
        self.history_down()


class ComposerBar(Horizontal):
    """Convenience wrapper composing target label + composer in one row."""

    DEFAULT_CSS = """
    ComposerBar { height: auto; background: ansi_default; }
    """
