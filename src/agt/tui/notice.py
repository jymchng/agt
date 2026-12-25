"""One notice component for every error, warning, info and success line (TUX-08).

```text
 ✗ No runtime connection.
   Start it with `agt daemon`, or re-run `agt`.

 ! 2 approvals are waiting.
 · Session terminated.
 ✓ Task completed in 4s.
```

A :class:`Notice` is a Rich renderable. Its marker is the severity's glyph in
the severity's theme token: ``error`` → ``danger`` ✗, ``warning`` → ``warning``
!, ``info`` → ``muted`` ·, ``success`` → ``success`` ✓. The title wraps under
itself, never under the marker, and the body sits below it in ``muted``. With
``words=True`` (screen-reader mode) the marker is a word, so the severity never
depends on a glyph or a colour.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from agt.plugins import points, registry
from agt.tui.parts import lookup, report_point, say
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, style

__all__ = ["SEVERITIES", "Notice", "Severity", "severity_of"]

Severity = Literal["error", "warning", "info", "success"]

#: Every severity, most urgent first.
SEVERITIES: tuple[Severity, ...] = ("error", "warning", "info", "success")


@dataclass(frozen=True)
class NoticeKind:
    """How one severity looks: its colour, its word, and its glyph.

    *glyph* is the name of a :class:`~agt.tui.theme.Glyphs` field, or the mark
    itself.
    """

    token: str
    word: str
    glyph: str
    title_token: str = "text"


KINDS = registry(
    "tui.notice.kinds",
    {
        "error": NoticeKind("danger", "Error:", "fail"),
        "warning": NoticeKind("warning", "Warning:", "warn"),
        "info": NoticeKind("muted", "Note:", "info", "muted"),
        "success": NoticeKind("success", "Done:", "ok"),
    },
    "Severity → NoticeKind. A new name is a severity of its own.",
)
_PLAIN = NoticeKind("muted", "Note:", "info", "muted")

SHOWN = points.declare(
    "tui.notice", "filter", "A Notice about to be drawn; return another, or NONE to draw nothing."
)


def severity_of(value: object, default: Severity = "info") -> Severity:
    """*value* as a severity when it names one, else *default*."""
    for severity in SEVERITIES:
        if value == severity:
            return severity
    if isinstance(value, str) and value in KINDS._layers and lookup(KINDS, value, None, NoticeKind):
        return cast("Severity", value)
    return default


@dataclass(frozen=True)
class Notice:
    """A severity, a title, an optional body and the commands it suggests."""

    severity: Severity
    title: str
    body: str = ""
    #: Commands shown after the title (``/settings``); each is literal text.
    actions: tuple[str, ...] = ()
    #: Spell the severity as a word instead of a glyph (screen readers).
    words: bool = False
    #: A marker of its own, and the word that stands for it with ``words=True``.
    glyph: str = ""
    word: str = ""

    def _kind(self) -> NoticeKind:
        return lookup(KINDS, self.severity, _PLAIN, NoticeKind)

    def marker(self) -> str:
        """The severity's glyph, or its word with ``words=True``."""
        kind = self._kind()
        if self.words:
            return self.word or say(kind.word, "notice")
        return self.glyph or getattr(glyphs(), kind.glyph, kind.glyph)

    def plain(self) -> str:
        """One line of plain text (the status line, logs and tests)."""
        actions = f"   {'  '.join(self.actions)}" if self.actions else ""
        return f"{self.marker()} {self.title}{actions}"

    def render(self, width: int = 0) -> Text:
        """The notice as one styled :class:`Text`, wrapped under its own title.

        The marker is bold and owns the first cell group (`` ✗ ``); every later
        row of a wrapped title starts at the same column, so a long notice reads
        as one block instead of a flush-left paragraph glued to the marker::

             ✗ No runtime connection. Start it with `agt daemon`,
               or re-run `agt` from the project directory.
              · Session terminated.
        """
        if points.has("filter", SHOWN):
            try:
                shown = points.apply(SHOWN, self)
                if shown is None:
                    return Text("")
                if not isinstance(shown, Notice):
                    raise TypeError(f"expected a Notice, got {type(shown).__name__}")
                return shown._render(width)
            except Exception as exc:
                report_point(SHOWN, exc)
        return self._render(width)

    def _render(self, width: int) -> Text:
        kind = self._kind()
        marker = self.marker()
        indent = 1 + cell_len(marker) + 1
        # A notice's title and body are daemon or exception text, so they go
        # through the sanitiser like every other untrusted string (TERM-25).
        title = sanitize(say(self.title, "notice"))
        body = sanitize(say(self.body, "notice"))

        line = Text()
        line.append(" ", style("muted"))
        line.append(marker, style=style(kind.token, bold=True))
        line.append(" ", style("muted"))
        line.append(title, style(kind.title_token))
        if self.actions:
            line.append("   ")
            line.append("  ".join(self.actions), style("accent"))
        if body:
            line.append("\n")
            line.append(" " * indent, style("muted"))
            line.append(body, style("muted"))
        if not width:
            return line
        return _hang(line, width, indent)

    def height(self, width: int) -> int:
        """How many rows :meth:`render` needs at *width*."""
        return max(1, len(self.render(width).wrap(_measure(width), width)))

    def __rich_console__(self, console, options):
        yield self.render(options.max_width)


def _measure(room: int) -> Console:
    """A console for :meth:`Text.wrap`, whose width is *room* cells.

    ``Text.wrap`` asks for a :class:`~rich.console.Console` but only consults it
    when the text carries a non-default justification; these lines never do, so
    the console is a measuring stub rather than a real terminal.
    """
    return Console(width=max(1, room), color_system=None, force_terminal=False)


def _hang(line: Text, width: int, indent: int) -> Text:
    """Wrap *line* at *width*, indenting every row after the first to *indent*.

    The marker row keeps its natural length; continuation rows are padded so
    the text sits under the title rather than at column zero.
    """
    room = max(4, width - indent)
    rows = line.wrap(_measure(room), room)
    if len(rows) <= 1:
        return line
    out = Text(no_wrap=True, overflow="crop")
    out.append_text(rows[0])
    for row in rows[1:]:
        row.rstrip()
        out.append("\n")
        out.append(" " * indent, style("muted"))
        out.append_text(row)
    return out
