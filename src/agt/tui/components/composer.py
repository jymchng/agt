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
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Static, TextArea

from agt.tui.commands import suggestions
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
#: The columns between a bar and the text it fences.
BAR_GAP = 2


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
    Composer #composer-top, Composer #composer-gap, Composer #composer-meta,
    Composer #composer-foot {
        height: 1;
        background: ansi_default;
    }
    Composer #composer-row {
        height: auto;
        background: ansi_default;
    }
    Composer #composer-line {
        height: auto;
        background: ansi_default;
    }
    Composer #composer-lead {
        width: 1;
        height: 1;
        background: ansi_default;
    }
    Composer #composer-input {
        width: 1fr;
        height: 1;
        max-height: 8;
        border: none;
        background: ansi_default;
        padding: 0 0 0 2;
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
        #: The command rows the menu is currently showing (empty = hidden).
        self._menu_rows: list = []
        self._menu_index = 0

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Static(Text(""), id="composer-menu", markup=False)
        yield Static(self._top_row(), id="composer-top")
        with Vertical(id="composer-row"):
            with Horizontal(id="composer-line"):
                yield Static(self._bar(), id="composer-lead")
                yield _PromptArea(
                    id="composer-input",
                    placeholder=PLACEHOLDER,
                    show_line_numbers=False,
                    compact=True,
                )
        yield Static(self._blank_row(), id="composer-gap")
        yield Static(self._meta_row(), id="composer-meta")
        yield Static(self._foot_row(), id="composer-foot")

    def on_mount(self) -> None:
        self._redraw_frame()

    def on_resize(self) -> None:
        self._redraw_frame()

    # ── the frame ────────────────────────────────────────────────────────────

    @property
    def _cols(self) -> int:
        return max(8, self.size.width or self.app.size.width)

    def _bar(self) -> Text:
        """One heavy bar, in the frame token."""
        return Text(glyphs().bar_heavy, style=style("frame"))

    def _blank_row(self) -> Text:
        """A gutter row with nothing beside the bar (the reference's spacer)."""
        return Text(glyphs().bar_heavy, style=style("frame"), no_wrap=True, overflow="crop")

    def _top_row(self) -> Text:
        """The blank bar row above the prompt (where a hint would sit)."""
        return self._blank_row()

    def meta_text(self) -> Text:
        """``Safe · gpt-6-luna · high``: the mode, the model and its effort.

        Each part is dropped when the runtime does not know it, so the row
        never shows a placeholder the user would read as a real value.
        """
        g = glyphs()
        parts = [part for part in (self.mode, self.model, self.effort) if part]
        line = Text()
        for index, part in enumerate(parts):
            if index:
                line.append(f" {g.sep} ", style=style("subtle"))
            line.append(part, style=style("muted"))
        return line

    def _meta_row(self) -> Text:
        """``┃  Safe · model · high``: the gutter, then the facts, then the edge."""
        line = Text(no_wrap=True, overflow="crop")
        line.append(glyphs().bar_heavy, style=style("frame"))
        line.append(" " * BAR_GAP)
        line.append_text(self.meta_text())
        return line

    def _foot_row(self) -> Text:
        """``╹▀▀▀▀…``: the bottom edge, one run of blocks from the gutter to the edge."""
        g = glyphs()
        cols = self._cols
        line = Text(no_wrap=True, overflow="crop")
        line.append(g.foot_left, style=style("frame"))
        line.append(g.foot_fill * max(0, cols - 1), style=style("frame"))
        return line

    def _redraw_frame(self) -> None:
        """Repaint every row that depends on the width or on the metadata."""
        try:
            self.query_one("#composer-top", Static).update(self._top_row())
            self.query_one("#composer-gap", Static).update(self._blank_row())
            self.query_one("#composer-meta", Static).update(self._meta_row())
            self.query_one("#composer-foot", Static).update(self._foot_row())
            self.query_one("#composer-lead", Static).update(self._bar())
        except Exception:  # not mounted yet, or tearing down
            return
        if self._menu_rows:
            self._paint_menu()

    def set_mode(self, mode: str) -> None:
        """Set the mode the metadata row names (``Safe``, ``Plan``, ``Yolo``)."""
        self.mode = mode
        self._redraw_frame()

    def set_model(self, model: str, effort: str = "") -> None:
        """Set the model and its effort level, as the metadata row shows them."""
        self.model = model
        self.effort = effort
        self._redraw_frame()

    def set_target(self, label: str) -> None:
        """Keep the addressing label; the metadata row is what the user sees."""
        self.target_label = label

    # ── the slash menu ───────────────────────────────────────────────────────

    @property
    def menu_open(self) -> bool:
        """Whether the slash menu is showing rows."""
        return bool(self._menu_rows)

    def refresh_menu(self) -> None:
        """Show the commands matching what is typed, or hide the menu.

        The menu appears only while the prompt is a single unterminated token
        that starts with ``/`` — the moment the user types a space the text is
        an argument or prose, and guessing further would be in the way.
        """
        text = self.text
        head = text.split("\n", 1)[0]
        if not head.startswith("/") or " " in head:
            self.close_menu()
            return
        rows = suggestions(head)
        if not rows:
            self.close_menu()
            return
        self._menu_rows = rows
        self._menu_index = min(self._menu_index, len(rows) - 1)
        self._paint_menu()

    def close_menu(self) -> None:
        """Hide the menu and forget its rows."""
        self._menu_rows = []
        self._menu_index = 0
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
        """Replace the typed token with the highlighted command."""
        if not self._menu_rows:
            return
        chosen = self._menu_rows[self._menu_index]
        self._area.text = f"{chosen.syntax} "
        self._area.move_cursor(self._area.document.end)
        self.close_menu()

    def menu_row(self, syntax: str, description: str, *, selected: bool = False) -> Text:
        """One menu row: ``┃ /name        description                     ┃``.

        The menu is the one place the frame closes on the right: it floats over
        the transcript as a box of its own. The description follows the name
        after one space and is cropped rather than wrapped, because a wrapped
        row would break the one-line-per-command list.
        """
        g = glyphs()
        cols = self._cols
        # Between the two bars sit one leading space and the text; the row is
        # exactly ``cols`` cells wide at every terminal size. A name longer than
        # that budget (``/fewer-permission-prompts`` in a 24-column frame) is
        # cropped like the description, because a row that overflows the frame
        # breaks the box it floats in.
        # Two bars and one space before the text leave ``cols - 3`` cells.
        budget = max(1, cols - 3)
        name = _cut(syntax, budget)
        room = budget - cell_len(name) - MENU_NAME_GAP
        line = Text(no_wrap=True, overflow="crop")
        line.append(g.bar_heavy, style=style("frame"))
        line.append(" ")
        line.append(name, style=style("accent", bold=True) if selected else style("text"))
        if room > 0:
            line.append(" " * MENU_NAME_GAP, style=style("muted"))
            line.append(_cut(description, room), style=style("muted"))
        pad = budget - cell_len(name) - (MENU_NAME_GAP if room > 0 else 0) - (
            cell_len(_cut(description, room)) if room > 0 else 0
        )
        line.append(" " * max(0, pad))
        line.append(g.bar_heavy, style=style("frame"))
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
