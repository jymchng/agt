"""The composer: the prompt under a titled rule (TUX-02, PRD section 15).

The composer is a rule whose right end carries the session title and the mode
badge, with the prompt below it::

    ── fix flaky scheduler test ────────────────────────────── Safe ─
     ❯ ask, or type / for commands, @ for agents
     enter send · ctrl+enter newline · ctrl+p commands

There is no box. Rounded corners and side walls cost two columns of every
prompt row and add nothing the rule does not already say, so the frame is a
single rule above the prompt and nothing below it.

Below 50 columns the title is dropped before the badge is, so the mode is
always visible::

    ──────────────────────────────────────────────────────────── Safe ─
     ❯ ask anything

Every colour is a :mod:`agt.tui.theme` token (the frame is the brand yellow) and
every non-ASCII character a theme glyph, so a theme switch restyles the frame.

Keystrokes: Enter submits, Ctrl+Enter inserts a newline and Ctrl+S submits,
Ctrl+P/Ctrl+N (and Ctrl+↑/Ctrl+↓) walk the history. Submissions are allowed
while agents run; the runtime defines the queuing semantics.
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

#: The placeholder forms, longest first: the widest one that fits is shown.
PLACEHOLDER = (
    "ask, or type / for commands, @ for agents",
    "ask, or type / for commands",
    "ask anything",
)
#: The keys the composer row advertises (muted, under the frame).
HINT = "enter send · ctrl+enter newline · ctrl+p commands"
_MODE_TOKENS = {"safe": "success", "plan": "info", "yolo": "danger"}


def _cut(text: str, width: int) -> str:
    """*text* cut to *width* cells, without an ellipsis (a title being shortened)."""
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
        if key == "enter":
            event.stop()
            event.prevent_default()
            if composer is not None:
                composer.submit()
            return
        if key == "question_mark" and not self.text:
            # The status line advertises "? shortcuts", but a focused TextArea
            # consumes printable keys before app bindings are consulted, so the
            # app-level binding never fires here. Only an *empty* prompt opens
            # the reference: mid-sentence, "?" is punctuation the user meant.
            event.stop()
            event.prevent_default()
            navigator = getattr(self.app, "navigator", None)
            if navigator is not None:
                self.app.run_worker(navigator.navigate("help"), exclusive=False)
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
    Composer #composer-body {
        height: auto;
        background: ansi_default;
    }
    Composer #composer-row {
        height: auto;
        min-height: 1;
        background: ansi_default;
    }
    Composer #composer-prompt {
        width: 2;
        height: auto;
        background: ansi_default;
    }
    Composer #composer-input {
        height: 1;
        max-height: 8;
        border: none;
        background: ansi_default;
        padding: 0;
    }
    Composer #composer-top {
        height: 1;
        background: ansi_default;
    }
    Composer #composer-menu {
        height: auto;
        max-height: 8;
        background: ansi_default;
        display: none;
    }
    Composer #composer-menu.visible { display: block; }
    Composer #composer-hint {
        height: 1;
        background: ansi_default;
    }
    """

    BINDINGS: ClassVar[list] = [
        ("ctrl+enter", "submit", "Send"),
        ("ctrl+s", "submit", "Send"),
        ("ctrl+up", "history_up", "Older prompt"),
        ("ctrl+down", "history_down", "Newer prompt"),
    ]

    class Submitted(Message):
        """Posted when the user submits input."""

        def __init__(self, text: str) -> None:
            self.text = text
            super().__init__()

    def __init__(
        self,
        target_label: str = "session",
        *,
        title: str = "agt",
        mode: str = "Safe",
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.target_label = target_label
        self.title = title
        self.mode = mode
        self.history: list[str] = []
        self.history_index: int | None = None
        #: The command rows the menu is currently showing (empty = hidden).
        self._menu_rows: list = []
        self._menu_index = 0

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Static("", id="composer-top")
        with Vertical(id="composer-body"):
            with Horizontal(id="composer-row"):
                yield Static(self._prompt_text(), id="composer-prompt")
                yield _PromptArea(
                    id="composer-input",
                    placeholder=PLACEHOLDER[0],
                    show_line_numbers=False,
                    compact=True,
                )
        yield Static(Text(""), id="composer-menu", markup=False)
        yield Static(Text(HINT, style=style("subtle")), id="composer-hint")

    def on_mount(self) -> None:
        self._redraw_frame()

    def on_resize(self) -> None:
        self._redraw_frame()

    def _badge(self) -> tuple[Text, int]:
        """The mode badge (``Safe``) in its mode token, bold."""
        token = _MODE_TOKENS.get(self.mode.casefold(), "muted")
        text = Text(self.mode, style=style(token, bold=True))
        return text, text.cell_len

    def _title_room(self, cols: int, badge_width: int) -> int:
        # fill (3) + " " + title + " · " + badge + " " + rule (1)
        return cols - 3 - 1 - 3 - badge_width - 1 - 1

    def _fitted_title(self, cols: int, badge_width: int) -> str:
        room = self._title_room(cols, badge_width)
        ellipsis = glyphs().ellipsis
        if room < cell_len(ellipsis) + 1:
            return ""
        if cell_len(self.title) > room:
            return _cut(self.title, room - cell_len(ellipsis)) + ellipsis
        return self.title

    def top_border(self, cols: int) -> Text:
        """The header rule above the prompt: ``── session-1 ──────── Safe ─``.

        A rule rather than a box: the frame's corners and side walls were
        decoration that cost two columns of every prompt row, and the rule
        carries exactly the same title and mode badge.
        """
        cols = max(1, cols)
        g = glyphs()
        badge, badge_width = self._badge()
        title = self._fitted_title(cols, badge_width)

        label_width = (cell_len(title) + 3 + badge_width) if title else badge_width
        fill = max(0, cols - label_width - 3)
        line = Text(no_wrap=True, overflow="crop")
        line.append(g.rule * fill, style=style("frame"))
        if title:
            line.append(" ")
            line.append(title, style=style("muted"))
            line.append(f" {g.sep} ", style=style("muted"))
        else:
            line.append(" ")
        line.append_text(badge)
        line.append(" ")
        line.append(g.rule, style=style("frame"))
        return line

    def _prompt_text(self) -> Text:
        g = glyphs()
        return Text(f"{g.prompt} ", style=style("frame", bold=True))

    def on_text_area_changed(self, _event: TextArea.Changed) -> None:
        """Grow the input with its content, up to ``max-height``."""
        area = self._area
        lines = max(1, area.document.line_count)
        area.styles.height = min(8, lines)

    # ── redraw ───────────────────────────────────────────────────────────────

    def _redraw_frame(self) -> None:
        cols = self.size.width or self.app.size.width
        try:
            self.query_one("#composer-top", Static).update(self.top_border(cols))
        except Exception:  # not mounted yet, or tearing down
            return

    def set_mode(self, mode: str) -> None:
        """Set the mode badge (``Safe``, ``Plan``, ``Yolo``)."""
        self.mode = mode
        self._redraw_frame()

    def set_title(self, title: str) -> None:
        """Set the title the top border carries (the session's title)."""
        self.title = title
        self._redraw_frame()

    def set_target(self, label: str) -> None:
        """Keep the addressing label; the frame's title is what the user sees."""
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
            pass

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

    def _paint_menu(self) -> None:
        """Draw the rows: syntax in the accent token, description muted."""
        try:
            menu = self.query_one("#composer-menu", Static)
        except Exception:
            return
        width = max(20, (self.size.width or 60) - 4)
        room = max(12, width - 2 - max(cell_len(r.syntax) for r in self._menu_rows) - 3)
        body = Text()
        for index, row in enumerate(self._menu_rows):
            selected = index == self._menu_index
            if index:
                body.append("\n")
            marker = glyphs().right if selected else " "
            body.append(f" {marker} ", style=style("accent" if selected else "subtle"))
            body.append(
                row.syntax,
                style=style("accent", bold=True) if selected else style("text"),
            )
            body.append("  ")
            body.append(
                _cut(row.description, room),
                style=style("muted"),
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
        """Enter submits (Shift+Enter opens a new line): the composer is one prompt, not a file."""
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
