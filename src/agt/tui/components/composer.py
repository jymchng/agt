"""The composer: the prompt in its framed panel (TUX-02, PRD section 15).

The composer is drawn as a rounded box whose **top border carries the session
title and the mode badge**, the shape the whole TUI's chrome follows::

    ╭─ fix flaky scheduler test ─────────────────────────────── Safe ─╮
    │ ❯ ask, or type / for commands, @ for files                      │
    ╰─────────────────────────────────────────────────────────────────╯
     ● Idle · opus-4.8 · ctx 12% ▰▱▱▱▱                                 /help

Below 50 columns the box gives way to two rules (the top one right-aligned with
``title · Badge``), which need less width for the same information::

    ────────────────────────────────────────── fix the tests · Safe ─
     ❯ ask, or type / for commands, @ for files
    ─────────────────────────────────────────────────────────────────

Every colour is a :mod:`agt.tui.theme` token (the frame is the brand yellow) and
every non-ASCII character a theme glyph, so a theme switch restyles the frame.

Keystrokes: Enter submits, Shift+Enter inserts a newline, Ctrl+Enter and Ctrl+S
submit too, Ctrl+P/Ctrl+N (and Ctrl+↑/Ctrl+↓) walk the history. Submissions are
allowed while agents run; the runtime defines the queuing semantics.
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

from agt.tui.theme import glyphs, style

__all__ = ["Composer", "ComposerBar"]

#: Below this many columns the box becomes two rules.
RULES_BELOW = 50
#: The placeholder forms, longest first: the widest one that fits is shown.
PLACEHOLDER = (
    "ask, or type / for commands, @ for files",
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
    """

    async def _on_key(self, event) -> None:
        if getattr(event, "key", None) == "enter":
            event.stop()
            event.prevent_default()
            composer = self._composer()
            if composer is not None:
                composer.submit()
            return
        await super()._on_key(event)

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
    Composer #composer-prompt, Composer #composer-edge {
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
    Composer #composer-top, Composer #composer-bottom {
        height: 1;
        background: ansi_default;
    }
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
                yield Static(self._edge_text(), id="composer-edge")
        yield Static("", id="composer-bottom")
        yield Static(Text(HINT, style=style("subtle")), id="composer-hint")

    def on_mount(self) -> None:
        self._redraw_frame()

    def on_resize(self) -> None:
        self._redraw_frame()

    def _form(self) -> str:
        """``box`` or ``rules``: the frame this width gets."""
        return "rules" if (self.size.width or 0) < RULES_BELOW else "box"

    def _badge(self) -> tuple[Text, int]:
        """The mode badge (``Safe``) in its mode token, bold."""
        token = _MODE_TOKENS.get(self.mode.casefold(), "muted")
        text = Text(self.mode, style=style(token, bold=True))
        return text, text.cell_len

    def _title_room(self, cols: int, badge_width: int, form: str) -> int:
        if form == "rules":
            # fill (3) + " " + title + " · " + badge + " " + rule (1)
            return cols - 3 - 1 - 3 - badge_width - 1 - 1
        # "╭─ " + title + " " + fill + " " + badge + " ─╮"
        return cols - 1 - 3 - 1 - badge_width - 2 - 2 - 1

    def _fitted_title(self, cols: int, badge_width: int, form: str) -> str:
        room = self._title_room(cols, badge_width, form)
        ellipsis = glyphs().ellipsis
        if room < cell_len(ellipsis) + 1:
            return ""
        if cell_len(self.title) > room:
            return _cut(self.title, room - cell_len(ellipsis)) + ellipsis
        return self.title

    def top_border(self, cols: int) -> Text:
        """The top border: ``╭─ title ──── Safe ─╮``, or the rules form."""
        cols = max(1, cols)
        g = glyphs()
        badge, badge_width = self._badge()
        form = self._form()
        title = self._fitted_title(cols, badge_width, form)

        if form == "rules":
            label_width = (cell_len(title) + 3 + badge_width) if title else badge_width
            fill = max(0, cols - label_width - 3)
            line = Text()
            line.append(g.rule * fill, style("frame"))
            if title:
                line.append(" ")
                line.append(title, style("muted"))
                line.append(f" {g.sep} ", style("muted"))
            else:
                line.append(" ")
            line.append_text(badge)
            line.append(" ")
            line.append(g.rule, style("frame"))
            return line

        tl, tr, _bl, _br, h, _v = g.box
        head = f"{tl}{h} "
        # "╭─ " + title + " " + fill + " " + badge + " ─╮"
        used = cell_len(head) + (cell_len(title) + 1 if title else 0) + badge_width + 2 + 2
        fill = max(0, cols - used)
        line = Text()
        line.append(head, style("frame"))
        if title:
            line.append(title, style("muted"))
            line.append(" ", style("frame"))
        line.append(h * fill, style("frame"))
        line.append(" ")
        line.append_text(badge)
        line.append(" ")
        line.append(f"{h}{tr}", style("frame"))
        return line

    def bottom_border(self, cols: int) -> Text:
        """The bottom border: ``╰────╯``, or a bare rule in the rules form."""
        cols = max(1, cols)
        g = glyphs()
        if self._form() == "rules":
            return Text(g.rule * cols, style=style("frame"))
        _tl, _tr, bl, br, h, _v = g.box
        return Text(bl + h * max(0, cols - 2) + br, style=style("frame"))

    def _prompt_text(self) -> Text:
        g = glyphs()
        return Text(f"{g.prompt} ", style=style("frame", bold=True))

    def _edge_text(self) -> Text:
        """The right-hand border of the body row (``│``), in the frame's colour."""
        if self._form() == "rules":
            return Text("")
        return Text(f" {glyphs().box[5]}", style=style("frame"))

    def on_text_area_changed(self, _event: TextArea.Changed) -> None:
        """Grow the input with its content, up to ``max-height``; redraw the edge."""
        area = self._area
        lines = max(1, area.document.line_count)
        area.styles.height = min(8, lines)
        try:
            self.query_one("#composer-edge", Static).update(self._edge_text())
        except Exception:
            pass

    # ── redraw ───────────────────────────────────────────────────────────────

    def _redraw_frame(self) -> None:
        cols = self.size.width or self.app.size.width
        try:
            self.query_one("#composer-top", Static).update(self.top_border(cols))
            self.query_one("#composer-bottom", Static).update(self.bottom_border(cols))
            self.query_one("#composer-edge", Static).update(self._edge_text())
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
