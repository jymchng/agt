"""Small shared widgets and helpers that give every page the same chrome.

Textual widgets style themselves from the app's CSS; the TUI's *content* is
Rich renderables laid out at the width the widget is given, so the frames,
rules, badges and rows all come from :mod:`agt.tui.theme` and cannot drift
apart between pages.
"""

from __future__ import annotations

from rich.cells import cell_len
from rich.text import Text
from textual.widgets import DataTable, Static

from agt.plugins import points
from agt.tui.parts import part, report_point, say
from agt.tui.theme import glyphs, style

__all__ = [
    "RuleLine",
    "SectionHeading",
    "badge",
    "fit",
    "kv_rows",
    "rule_text",
    "style_table",
]


def fit(text: str, width: int) -> str:
    """*text* cut to *width* cells, with the theme's ellipsis when it is cut."""
    if width <= 0:
        return ""
    if cell_len(text) <= width:
        return text
    ellipsis = glyphs().ellipsis
    room = max(1, width - cell_len(ellipsis))
    out: list[str] = []
    used = 0
    for character in text:
        size = cell_len(character)
        if used + size > room:
            break
        out.append(character)
        used += size
    return "".join(out).rstrip() + ellipsis


@part("rule", "row")
def rule_text(width: int, *, title: str = "", note: str = "", token: str = "muted") -> Text:
    """``── title ─────────────────────────────────────────── note ──``."""
    title, note = say(title, "rule"), say(note, "rule")
    g = glyphs()
    note_part = f" {note} " if note else ""
    head = f"{g.rule}{g.rule} {title} " if title else ""
    used = cell_len(head) + cell_len(note_part) + cell_len(g.rule)
    fill = max(0, width - used) if width else 0
    line = Text(no_wrap=True, overflow="ellipsis")
    if head:
        line.append(head, style(token))
    line.append(g.rule * fill, style(token))
    if note_part:
        line.append(note_part, style("subtle"))
    line.append(g.rule, style(token))
    return line


@part("badge", "row")
def badge(text: str, token: str = "accent") -> Text:
    """A mode badge (``Safe``) as the composer frame's title shows it."""
    return Text(text, style=style(token, bold=True))


@part("kv", "any")
def kv_rows(pairs: list[tuple[str, str]], width: int) -> Text:
    """Aligned ``label   value`` rows, the value folding under itself when long.

    The label column is as wide as the longest label, at most a third of the
    width; values wrap with a hanging indent so a path never pushes a row out.
    """
    if not pairs:
        return Text("")
    label_width = min(max(len(label) for label, _ in pairs), max(8, width // 3))
    out = Text()
    for index, (label, value) in enumerate(pairs):
        if index:
            out.append("\n")
        out.append(f" {label.ljust(label_width)}  ", style("muted"))
        out.append(value if value else "—", style("text") if value else style("subtle"))
    return out


class RuleLine(Static):
    """A one-row rule, its title and its right-hand note."""

    DEFAULT_CSS = """
    RuleLine { height: 1; padding: 0; }
    """

    def __init__(self, title: str = "", note: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self._title = title
        self._note = note

    def on_resize(self) -> None:
        self.refresh_rule()

    def on_mount(self) -> None:
        self.refresh_rule()

    def set_rule(self, title: str | None = None, note: str | None = None) -> None:
        if title is not None:
            self._title = title
        if note is not None:
            self._note = note
        self.refresh_rule()

    def refresh_rule(self) -> None:
        width = self.size.width or 0
        self.update(rule_text(width, title=self._title, note=self._note))


class SectionHeading(Static):
    """A section's heading: a muted rule with the title set into it."""

    DEFAULT_CSS = """
    SectionHeading { height: 1; color: $text-muted; }
    """

    def __init__(self, title: str, note: str = "", **kwargs) -> None:
        super().__init__(**kwargs)
        self._title = title
        self._note = note

    def on_resize(self) -> None:
        self._redraw()

    def on_mount(self) -> None:
        self._redraw()

    def set_note(self, note: str) -> None:
        self._note = note
        self._redraw()

    def _redraw(self) -> None:
        self.update(rule_text(self.size.width or 0, title=self._title, note=self._note))


TABLE = points.declare("tui.table.styled", "event", "A DataTable was given the TUI's look (context: table).")


def style_table(table: DataTable) -> None:
    """Give a DataTable the TUI's look: an accent header, no heavy grid.

    Textual draws the header in the theme's ``primary``; the row cursor uses
    the accent token. The table keeps its own height management.
    """
    table.show_header = True
    table.zebra_stripes = False
    table.cursor_type = "row"
    table.show_cursor = True
    try:
        points.emit(TABLE, table=table)
    except Exception as exc:
        report_point(TABLE, exc)
