"""``/scroll-speed``: the wheel multiplier and acceleration dialog (CMD-42).

Two rows, drawn in Claude Code's shape, because that is all the setting is:
how far one notch goes, and whether a fast flick goes further.

    Scroll speed                                                    esc to close

    ❯ 1 line per notch
      2 lines per notch
      …
    Accelerate on fast scrolling                                        on

                                    ok enter

The dialog writes nothing itself. It hands the chosen
:class:`~agt.tui.scroll_speed.ScrollSpeed` back through *on_done*, and the
caller persists it — the same split the model picker uses, so the dialog stays a
presentation of a value rather than its owner. The value's range and the
acceleration arithmetic live in :mod:`agt.tui.scroll_speed`, where they are pure
functions with tests and no terminal.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.scroll_speed import MAX_SPEED, MIN_SPEED, ScrollSpeed, clamp_speed
from agt.tui.theme import glyphs, style

__all__ = ["ScrollSpeedDialog"]

#: The dialog's title row, and the way out on its right.
TITLE = "Scroll speed"
FOOT_LABEL = "ok enter"


class ScrollSpeedDialog(DialogKeys, ModalScreen):
    """Choose the wheel multiplier and whether a flick accelerates."""

    component_name = "tui.scroll_speed_dialog"

    BINDINGS: ClassVar[list] = [
        Binding("up", "move(-1)", "Previous", show=False),
        Binding("down", "move(1)", "Next", show=False),
        Binding("k", "move(-1)", "Previous", show=False),
        Binding("j", "move(1)", "Next", show=False),
        # Home and End, because the reference's slider takes them (2.1.326):
        # one key to either end beats eight presses for the two values a user
        # most often wants.
        Binding("home", "first", "Slowest", show=False),
        Binding("end", "last", "Fastest", show=False),
        Binding("a", "toggle_acceleration", "Accelerate"),
        Binding("space", "toggle_acceleration", "Accelerate", show=False),
        Binding("enter", "save", "Save"),
        Binding("escape", "cancel", "Cancel"),
    ]

    DEFAULT_CSS = """
    ScrollSpeedDialog { align: center middle; background: ansi_default 40%; }
    ScrollSpeedDialog #speed-box {
        width: 64;
        height: auto;
        max-height: 100%;
        background: ansi_default;
        border: none;
        padding: 0 1;
    }
    ScrollSpeedDialog .speed-row { height: 1; background: ansi_default; }
    /* The value list is the one row that holds more than a line: every
       multiplier is drawn, so its height follows the text. A fixed height here
       drew row 1 and silently cropped rows 2-10 — a bug only a real terminal
       showed, because the widget was present and "rendered" fine. */
    ScrollSpeedDialog #speed-rows { height: auto; }
    """

    def __init__(self, current: ScrollSpeed | None = None, on_done=None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.current = (current or ScrollSpeed()).clamped()
        #: ``MIN_SPEED..MAX_SPEED`` as a list, so the cursor *is* the value: no
        #: separate lookup from a row index to a multiplier.
        self.choices: list[int] = list(range(MIN_SPEED, MAX_SPEED + 1))
        self.index = max(0, self.choices.index(self.current.speed))
        self.acceleration = self.current.acceleration
        self._on_done = on_done

    def compose(self) -> ComposeResult:
        with Vertical(id="speed-box"):
            yield Static("", id="speed-title", classes="speed-row")
            yield Static("", id="speed-rows", classes="speed-row")
            yield Static("", id="speed-accel", classes="speed-row")
            yield Static("", id="speed-hint", classes="speed-row")
            yield Static("", id="speed-foot", classes="speed-row")

    def on_mount(self) -> None:
        # Paint from mount, never from compose: querying a widget built in
        # ``compose`` raises ``NoMatches`` and the overlay dies on the very key
        # that opened it.
        self._paint()

    def value(self) -> ScrollSpeed:
        """What the dialog would save right now."""
        return ScrollSpeed(speed=clamp_speed(self.choices[self.index]), acceleration=self.acceleration)

    # ── painting ────────────────────────────────────────────────────────────

    def _width(self) -> int:
        return 64

    def _paint(self) -> None:
        width = self._width()
        self._set("#speed-title", self._title(width))
        self._set("#speed-rows", self._rows())
        self._set("#speed-accel", self._accel_row(width))
        self._set("#speed-hint", Text("a toggles acceleration · enter saves · esc cancels", style=style("subtle")))
        self._set("#speed-foot", self._foot(width))

    def _title(self, width: int) -> Text:
        label = "esc to close"
        title = Text()
        title.append(TITLE, style=style("accent", bold=True))
        title.append(" " * max(1, width - len(TITLE) - len(label) - 4))
        title.append(label, style=style("subtle"))
        return title

    def _rows(self) -> Text:
        """One row per multiplier, the cursor drawn as the glyph, not a bar.

        The mark and the blank that replaces it are both followed by one space,
        and the picker mark is a single cell wide, so every value starts in the
        same column whether or not its row is selected.
        """
        mark = glyphs().picker_mark
        pad = " " * len(mark)
        body = Text()
        for position, speed in enumerate(self.choices):
            if position:
                body.append("\n")
            chosen = position == self.index
            body.append(f"{mark} " if chosen else f"{pad} ", style=style("accent", bold=True))
            noun = "line" if speed == 1 else "lines"
            body.append(
                f"{speed} {noun} per notch",
                style=style("text") if chosen else style("muted"),
            )
        return body

    def _accel_row(self, width: int) -> Text:
        word = "on" if self.acceleration else "off"
        label = "Accelerate on fast scrolling"
        row = Text()
        row.append(label, style=style("text"))
        row.append(" " * max(1, width - len(label) - len(word) - 1))
        row.append(word, style=style("success") if self.acceleration else style("muted"))
        return row

    def _foot(self, width: int) -> Text:
        left = max(0, (width - len(FOOT_LABEL)) // 2)
        foot = Text()
        foot.append(" " * left)
        foot.append("ok ", style=style("muted"))
        foot.append("enter", style=style("accent", bold=True))
        return foot

    def _set(self, widget_id: str, body: Text) -> None:
        try:
            self.query_one(widget_id, Static).update(body)
        except Exception:
            pass

    # ── actions ─────────────────────────────────────────────────────────────

    def action_move(self, delta: int) -> None:
        self.index = max(0, min(len(self.choices) - 1, self.index + delta))
        self._paint()

    def action_first(self) -> None:
        self.index = 0
        self._paint()

    def action_last(self) -> None:
        self.index = len(self.choices) - 1
        self._paint()

    def action_toggle_acceleration(self) -> None:
        self.acceleration = not self.acceleration
        self._paint()

    def action_save(self) -> None:
        chosen = self.value()
        if self._on_done is not None:
            self._on_done(chosen)
        self.dismiss()

    def action_cancel(self) -> None:
        self.dismiss()


def describe(value: ScrollSpeed) -> str:
    """One line saying what the setting means (``3 lines per notch · accelerated``).

    The command prints this, so a user pressing ``/scroll-speed`` twice sees the
    value rather than only the dialog.
    """
    speed = value.clamped().speed
    noun = "line" if speed == 1 else "lines"
    curve = "accelerated" if value.acceleration else "no acceleration"
    return f"{speed} {noun} per notch · {curve}"
