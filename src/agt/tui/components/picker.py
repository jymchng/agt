"""OpenCode's list dialog: one component for the palette, models and themes.

Every list OpenCode opens looks the same, so it is one widget here rather than
three that drift apart. It has no border. A title sits on the first row with
``esc`` right-aligned, the search line under it, then one heading per group and
a row per entry, and a footer of key hints that ends with ``ok enter``::

    Search commands                                                          esc

    Suggested
      ▪ Go to Settings                                                       f9
        Show help                                                             ?
    System
        Switch theme                                                         f10
        New session

                                                        ↑↓   ok enter

Two things are load-bearing and easy to lose in a rewrite:

* The cursor is the glyph, not a highlight bar. The marked row carries
  :attr:`agt.tui.theme.Glyphs.picker_mark` in the accent, its label in
  ``text`` and its key in ``muted``; every other row is ``muted``. A filled
  background would fight the terminal's own colours, and agt has none to
  spare — every container is ``ansi_default``.
* Group headings are rows, not separators with rules. They are disabled, so
  the cursor steps over them (``OptionList`` skips disabled options), which is
  why a heading can never be chosen with ``enter``.

The widget is a :class:`~textual.screen.Screen`, so a page opens it with
``push_screen`` and it closes with ``esc``. Subclasses fill in the rows and
override :meth:`activate` — :class:`agt.tui.components.command_palette.CommandPalette`
is the palette; a sessions, models or themes dialog is the same screen with a
different list.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from inspect import isawaitable
from typing import Any, ClassVar

from rich.cells import cell_len
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from agt.plugins import points
from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.parts import filtered, list_of, report_point
from agt.tui.theme import glyphs, key_arrows, style

__all__ = ["Picker", "PickerGroup", "PickerRow"]


@dataclass
class PickerRow:
    """One selectable row: what it says, what it means, and the key that does it too."""

    #: What the dialog hands back when the row is chosen (a command, an id, a name).
    value: str
    #: The text the user reads.
    label: str
    #: The binding that does the same thing without the dialog, when there is one.
    key: str = ""
    #: What choosing the row does, ``run(picker)``, when it is a plugin's own row.
    run: Callable[[Any], Any] | None = None


@dataclass
class PickerGroup:
    """A heading and the rows under it."""

    title: str
    rows: list[PickerRow]


GROUPS = points.declare(
    "tui.picker.groups",
    "filter",
    "The PickerGroups a list dialog shows for a query (context: picker, query). picker.component_name says which.",
)


class Picker(DialogKeys, Screen):
    """A titled, searchable, grouped list with a ``▪`` cursor and an ``ok enter`` footer."""

    component_name = "tui.picker"

    BINDINGS: ClassVar[list] = [("escape", "close", "Close")]

    DEFAULT_CSS = """
    Picker { align: center middle; background: ansi_default 40%; }
    Picker #picker-box {
        width: 64;
        height: auto;
        max-height: 18;
        background: ansi_default;
        border: none;
        padding: 0 1;
    }
    Picker .picker-title, Picker .picker-foot {
        height: 1;
        background: ansi_default;
    }
    Picker .picker-input {
        height: 1;
        border: none;
        background: ansi_default;
        padding: 0;
        background-tint: ansi_default;
    }
    Picker .picker-input:focus {
        border: none;
        background: ansi_default;
        background-tint: ansi_default;
    }
    Picker .picker-list {
        height: auto;
        max-height: 12;
        /* OptionList defaults to border: tall and padding: 0 1, which drew the
           box edge OpenCode does not have and ate two columns the key column
           needed — the row then wrapped its key onto a second line. */
        border: none;
        padding: 0;
        background: ansi_default;
        scrollbar-size-vertical: 0;
    }
    Picker .picker-list > .option-list--option { padding: 0; }
    Picker .picker-list:focus {
        border: none;
        background: ansi_default;
        background-tint: ansi_default;
    }
    Picker .picker-list > .option-list--option-highlighted {
        background: ansi_default;
        background-tint: ansi_default;
        text-style: none;
    }
    Picker .picker-list > .option-list--option-disabled {
        background: ansi_default;
        text-style: none;
    }
    """

    def __init__(
        self,
        app_ref=None,
        *,
        title: str = "",
        placeholder: str = "",
        groups: list[PickerGroup] | None = None,
        input_id: str = "picker-input",
        list_id: str = "picker-list",
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.agt_app = app_ref
        self.title_text = title
        self.placeholder = placeholder
        self.groups = groups or []
        self.input_id = input_id
        self.list_id = list_id
        #: One ``PickerRow`` or one group-title ``str`` per ``OptionList`` row.
        self._layout: list[PickerRow | str] = []

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with Vertical(id="picker-box"):
            # The ids differ per subclass, so the stylesheet below selects the
            # *class*: styling by id silently stopped applying to the palette.
            yield Static("", id="picker-title", classes="picker-title")
            yield Input(placeholder=self.placeholder, id=self.input_id, classes="picker-input")
            yield OptionList(id=self.list_id, classes="picker-list")
            yield Static("", id="picker-foot", classes="picker-foot")

    def on_mount(self) -> None:
        self.query_one(f"#{self.input_id}", Input).focus()
        self._paint_rows()
        self._paint_chrome()

    def on_resize(self) -> None:
        self._paint_rows()
        self._paint_chrome()

    # ── rows ─────────────────────────────────────────────────────────────────

    def _matches(self, row: PickerRow, query: str) -> bool:
        """Whether *row* survives *query*: either its label or its value may match."""
        if not query:
            return True
        return query in row.label.casefold() or query in row.value.casefold()

    def filtered(self, query: str = "") -> list[PickerGroup]:
        """The groups that have a row matching *query*, empty headings dropped."""
        wanted = query.strip().casefold()
        result: list[PickerGroup] = []
        for group in self.groups:
            rows = [row for row in group.rows if self._matches(row, wanted)]
            if rows:
                result.append(PickerGroup(group.title, rows))
        return filtered(GROUPS, result, list_of(PickerGroup), picker=self, query=wanted)

    def _paint_rows(self, query: str = "") -> None:
        """Rebuild the option list from the groups, then mark the cursor row."""
        try:
            options = self.query_one(f"#{self.list_id}", OptionList)
        except Exception:
            return
        layout: list[PickerRow | str] = []
        for group in self.filtered(query):
            layout.append(group.title)
            layout.extend(group.rows)
        self._layout = layout
        options.clear_options()
        for index, item in enumerate(layout):
            if isinstance(item, str):
                options.add_option(Option(Text(item, style=style("subtle")), disabled=True))
            else:
                options.add_option(Option(self._row_text(index)))
        first = next(
            (index for index, item in enumerate(layout) if isinstance(item, PickerRow)), None
        )
        if first is not None:
            options.highlighted = first

    def _row_text(self, index: int) -> Text:
        """One row: the cursor mark, the label, then the key in the last column."""
        g = glyphs()
        item = self._layout[index] if 0 <= index < len(self._layout) else ""
        if isinstance(item, str) or not isinstance(item, PickerRow):
            return Text(item if isinstance(item, str) else "", style=style("subtle"))
        try:
            highlighted = self.query_one(f"#{self.list_id}", OptionList).highlighted
        except Exception:
            highlighted = None
        chosen = index == highlighted
        line = Text(no_wrap=True, overflow="crop")
        line.append(f"{g.picker_mark} " if chosen else "  ", style=style("accent"))
        line.append(item.label, style=style("text") if chosen else style("muted"))
        if item.key:
            width = self._list_width()
            pad = max(2, width - cell_len(line.plain) - cell_len(item.key) - 1)
            line.append(" " * pad)
            line.append(item.key, style=style("muted"))
        return line

    def _list_width(self) -> int:
        try:
            return max(24, self.query_one(f"#{self.list_id}", OptionList).size.width or 60)
        except Exception:
            return 60

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        """Repaint the whole list: the mark has to leave the row it was on."""
        try:
            options = self.query_one(f"#{self.list_id}", OptionList)
        except Exception:
            return
        for index in range(options.option_count):
            options.replace_option_prompt_at_index(index, self._row_text(index))
        self._paint_chrome()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self._activate_index(event.option_index)

    # ── chrome ───────────────────────────────────────────────────────────────

    def _paint_chrome(self) -> None:
        """The title row and the footer: both are width-dependent, so both repaint."""
        width = self._list_width()
        title = Text(no_wrap=True, overflow="crop")
        title.append(self.title_text, style=style("text", bold=True))
        title.append(" " * max(1, width - cell_len(self.title_text) - len("esc") - 1))
        title.append("esc", style=style("subtle"))
        self._set("#picker-title", title)
        self._set("#picker-foot", self._foot(width))

    def _foot(self, width: int) -> Text:
        """``↑↓   ok enter``, right-aligned, the way every OpenCode dialog ends."""
        g = glyphs()
        hints = key_arrows(f"{g.up}{g.down}")
        label = "ok enter"
        pad = max(0, width - cell_len(hints) - 3 - len(label) - 1)
        foot = Text(no_wrap=True, overflow="crop")
        foot.append(" " * pad)
        foot.append(hints, style=style("muted"))
        foot.append("   ")
        foot.append("ok ", style=style("muted"))
        foot.append("enter", style=style("accent", bold=True))
        return foot

    def _set(self, widget_id: str, body: Text) -> None:
        try:
            self.query_one(widget_id, Static).update(body)
        except Exception:
            return

    # ── input ────────────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        self._paint_rows(event.value)
        self._paint_chrome()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._activate_highlighted()

    # ── choice ───────────────────────────────────────────────────────────────

    def highlighted_row(self) -> PickerRow | None:
        """The row ``enter`` would choose, or ``None`` when the list is empty."""
        try:
            index = self.query_one(f"#{self.list_id}", OptionList).highlighted
        except Exception:
            return None
        if index is None or not (0 <= index < len(self._layout)):
            return None
        item = self._layout[index]
        return item if isinstance(item, PickerRow) else None

    def _activate_highlighted(self) -> None:
        row = self.highlighted_row()
        if row is not None:
            self._choose(row)

    def _activate_index(self, index: int) -> None:
        if 0 <= index < len(self._layout):
            item = self._layout[index]
            if isinstance(item, PickerRow):
                self._choose(item)

    def _choose(self, row: PickerRow) -> None:
        if row.run is None:
            self._activate(row)
            return
        self.app.run_worker(self._run_row(row.run), exclusive=False, exit_on_error=False)
        self.close()

    async def _run_row(self, run: Callable[[Any], Any]) -> None:
        try:
            result = run(self)
            if isawaitable(result):
                await result
        except Exception as exc:
            report_point(GROUPS, exc)
            self.app.notify(str(exc), severity="error", markup=False)

    def _activate(self, row: PickerRow) -> None:
        """Run the chosen row; the default is to close the dialog."""
        self.close()

    def close(self) -> None:
        """Dismiss the dialog, leaving the page underneath as it was."""
        self.dismiss()

    def action_close(self) -> None:
        self.close()
