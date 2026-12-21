"""Markdown → terminal rows, in Claude Code's terminal grammar.

The model answers in Markdown and agt used to print it raw, so `**bold**` and
`## Heading` arrived as literal asterisks and hashes (REND-03). This module is
the renderer: a deliberately small Markdown subset turned into Rich
:class:`~rich.text.Text` rows at a given width, because the transcript is a list
of pre-wrapped rows rather than a Rich renderable tree.

Supported, because these are what answers actually contain:

* ATX headings, styled by level (Claude Code draws ``# Title`` bold, deeper
  levels dimmer);
* paragraphs, with the blank line between them preserved but not doubled;
* bullet and ordered lists, with continuation lines indented under the text;
* fenced code blocks — dim, indented, never re-flowed or inline-styled, since
  spaces matter inside code;
* inline ``**bold**``, ``*italic*``, `` `code` ``, ``~~strike~~`` and links
  ``[text](url)`` rendered as their text;
* blockquotes.

Deliberately *not* here: tables (they need a column solver and would silently
misalign), images, and HTML. Those fall through as their source text, which is
honest, and :func:`is_plain` lets a caller skip the whole path for the common
case of an answer with no Markdown in it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rich.cells import cell_len
from rich.style import Style
from rich.text import Text

from agt.tui.theme import style

__all__ = ["MarkdownRenderer", "is_plain", "markdown_rows", "set_hyperlinks"]

#: Whether links carry an OSC 8 target. Textual understands it and turns the
#: span into a clickable link in terminals that support it; every other terminal
#: ignores the escapes and the ``text (url)`` form still reads correctly.
_HYPERLINKS = True


def set_hyperlinks(enabled: bool) -> bool:
    """Turn OSC 8 link targets on or off; return the previous setting."""
    global _HYPERLINKS
    previous = _HYPERLINKS
    _HYPERLINKS = bool(enabled)
    return previous


#: Whether a fenced code block is coloured by :mod:`agt.tui.syntax` (REND-04).
#: On by default; ``ui.syntax_highlighting = false`` turns it off, and a caller
#: that wants plain code (a screen reader, a dumb terminal) can set it directly.
_SYNTAX = True


def set_syntax_highlighting(enabled: bool) -> bool:
    """Turn code-block colouring on or off; return the previous setting."""
    global _SYNTAX
    previous = _SYNTAX
    _SYNTAX = bool(enabled)
    return previous


def syntax_highlighting() -> bool:
    """Whether a fenced block is currently coloured."""
    return _SYNTAX


_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^(\s*)(\d{1,9})[.)]\s+(.*)$")
_QUOTE = re.compile(r"^>\s?(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)\s*([\w+-]*)\s*$")

#: Inline spans, in the order they are tried. Group 1/2 are the delimiters, so a
#: single pattern can pair them: ``**`` before ``*`` or ``*a**b*`` mis-splits.
_INLINE = re.compile(
    r"(\*\*|__)(.+?)\1"          # bold
    r"|(\*|_)(.+?)\3"             # italic
    r"|(`+)(.+?)\5"               # code
    r"|~~(.+?)~~"                 # strike
    r"|\[([^\]]+)\]\(([^)]+)\)",  # link
    re.S,
)

_MARKERS = ("**", "__", "`", "~~", "*", "_", "#", ">", "](", "\n- ", "\n* ")

#: A line that *starts* with a list marker is markup even without inline syntax.
_LINE_MARKUP = re.compile(r"^\s*(#|>|[-*+]\s|\d{1,9}[.)]\s|```|~~~)", re.M)


def is_plain(text: str) -> bool:
    """True when *text* has nothing Markdown would change.

    Cheaper than rendering and lets the plain path stay untouched for the vast
    majority of short answers.
    """
    if any(marker in text for marker in _MARKERS):
        return False
    return _LINE_MARKUP.search(text) is None


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    text: str
    style: str | Style


def _spans(line: str) -> list[_Span]:
    """The styled spans of one line, in order, non-overlapping.

    Nested emphasis (``**a *b* c**``) is flattened: the outer span wins and the
    inner markers stay as literal text, because a terminal has no way to show
    bold-italic *nesting* that reads better than one weight.
    """
    out: list[_Span] = []
    consumed = 0
    for match in _INLINE.finditer(line):
        if match.start() < consumed:
            continue
        bold, italic, code, strike, link = (
            match.group(1),
            match.group(3),
            match.group(5),
            match.group(7),
            match.group(9),
        )
        if bold:
            out.append(_Span(match.start(), match.end(), match.group(2), style("text", bold=True)))
        elif italic:
            out.append(_Span(match.start(), match.end(), match.group(4), style("text", italic=True)))
        elif code:
            out.append(_Span(match.start(), match.end(), match.group(6), style("accent")))
        elif strike:
            out.append(_Span(match.start(), match.end(), match.group(7), style("muted", strike=True)))
        elif link:
            # "text (url)": the row asks for a readable fallback, and a bare URL
            # in place of a label loses the sentence's meaning. The same span
            # carries the OSC 8 target when links are enabled, so a supporting
            # terminal makes it clickable without changing the row's width.
            label = match.group(8)
            url = match.group(9)
            link_style = style("accent")
            if _HYPERLINKS:
                link_style = link_style + Style(link=url)
            out.append(_Span(match.start(), match.end(), f"{label} ({url})", link_style))
        consumed = match.end()
    return out


def _inline(line: str) -> Text:
    """One line with its inline Markdown replaced by styled text."""
    spans = _spans(line)
    if not spans:
        return Text(line, style=style("text"))
    out = Text(style=style("text"))
    cursor = 0
    for span in spans:
        if span.start > cursor:
            out.append(line[cursor : span.start], style=style("text"))
        out.append(span.text, style=span.style)
        cursor = span.end
    if cursor < len(line):
        out.append(line[cursor:], style=style("text"))
    return out


def _runs(text: Text) -> list[tuple[str, str | Style | None]]:
    """``(chunk, style)`` for the whole of *text*, unstyled gaps filled in."""
    out: list[tuple[str, str | Style | None]] = []
    cursor = 0
    for span in sorted(text.spans, key=lambda sp: sp.start):
        if span.start > cursor:
            out.append((text.plain[cursor : span.start], None))
        out.append((text.plain[span.start : span.end], span.style))
        cursor = span.end
    if cursor < len(text.plain):
        out.append((text.plain[cursor:], None))
    return out


def _wrap(text: Text, width: int, indent: str = "", first: str = "") -> list[Text]:
    """Greedy word-wrap a styled line to *width*, keeping per-character styles.

    Words are built from character runs rather than by re-splitting the plain
    string, so a word that straddles two styles (``**bo**ld``) keeps both halves
    styled after a break. A word longer than the whole line is broken, which is
    the only case where a row ends mid-word.
    """
    lead = cell_len(indent)
    # The first row carries ``first`` (a list marker); every later row is
    # indented past the *indent plus the marker*, so text lines up under text.
    cont_indent = indent + " " * cell_len(first)
    head = cell_len(cont_indent)
    if lead + cell_len(first) + cell_len(text.plain) <= width:
        row = Text(indent, style=style("text"))
        row.append(first, style=style("text"))
        row.append_text(text)
        return [row]

    words: list[list[tuple[str, str | Style | None]]] = []
    word: list[tuple[str, str | Style | None]] = []
    for chunk, chunk_style in _runs(text):
        for ch in chunk:
            if ch.isspace():
                if word:
                    words.append(word)
                    word = []
                continue
            word.append((ch, chunk_style))
    if word:
        words.append(word)

    rows: list[Text] = []
    row = Text(indent, style=style("text"))
    row.append(first, style=style("text"))
    used = lead + cell_len(first)
    empty = True
    for word in words:
        length = len(word)
        needed = length if empty else length + 1
        if not empty and used + needed > width:
            rows.append(row)
            row = Text(cont_indent, style=style("text"))
            used = head
            empty = True
            needed = length
        if not empty:
            row.append(" ")
            used += 1
        if used + length > width and not empty:
            # Cannot fit even alone: break it across rows.
            rows.append(row)
            row = Text(cont_indent, style=style("text"))
            used = head
            empty = True
        for ch, ch_style in word:
            if used + 1 > width:
                rows.append(row)
                row = Text(cont_indent, style=style("text"))
                used = head
            row.append(ch, style=ch_style)
            used += 1
        empty = False
    rows.append(row)
    return rows


def _list_rows(
    body: Text, width: int, *, indent: str, marker: str
) -> list[Text]:
    """A list item: *marker* on the first row, aligned spaces on the rest."""
    cont = " " * cell_len(marker)
    rows = _wrap(body, width, indent, first=marker)
    if len(rows) > 1:
        # ``_wrap`` gives continuations ``len(first)`` spaces, which already
        # aligns under the text — nothing further to do.
        return rows
    _ = cont
    return rows


def _language_of(tag: str) -> str:
    """The lexer for a fence tag, or ``""`` when the tag names none."""
    from agt.tui.syntax import language_of

    return language_of(tag)


def _code_row(row: str, code: str, language: str) -> Text:
    """One line of a fenced block: coloured when *language* has a lexer.

    The gutter is drawn as part of the first run so the row still reads exactly
    as the source does; only the styling differs, which is what lets a test
    compare ``.plain`` against the code it came from.
    """
    text = Text(row, style=style("muted"))
    if not language or not code:
        return text
    from agt.tui.syntax import TOKEN_STYLES, highlight

    indent_width = len(row) - len(code)
    text = Text(row[:indent_width], style=style("muted"))
    for piece, token in highlight(code, language):
        token_name, bold = TOKEN_STYLES.get(token, ("muted", False))
        text.append(piece, style=style(token_name, bold=bold))
    return text


def markdown_rows(text: str, width: int, *, indent: str = "") -> list[Text]:
    """Render *text* as Markdown rows of at most *width* cells.

    The rows are unpadded: the caller owns the gutter and the background.
    """
    if is_plain(text):
        # Fast path for an answer with no markup at all: wrap words, but still
        # apply the blank-line rule, or repeated newlines would produce rows.
        out: list[Text] = []
        for line in _hard_wrap(text, width - cell_len(indent)):
            if not line.strip():
                if out and out[-1].plain.strip():
                    out.append(Text(""))
                continue
            out.append(Text(indent + line, style=style("text")))
        while out and not out[-1].plain.strip():
            out.pop()
        return out

    rows: list[Text] = []
    in_fence = False
    fence_indent = ""
    language = ""
    for line in text.split("\n"):
        fence = _FENCE.match(line)
        if fence:
            in_fence = not in_fence
            if in_fence:
                # The tag selects the lexer; a language with no keyword list
                # falls back to the plain muted row, never to borrowed colours.
                language = _language_of(fence.group(2)) if _SYNTAX else ""
                fence_indent = indent + "  "
            continue
        if in_fence:
            rows.append(_code_row(fence_indent + line, line, language))
            continue
        if not line.strip():
            if rows and rows[-1].plain.strip():
                rows.append(Text(""))
            continue

        heading = _HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            body = _inline(heading.group(2).strip())
            body.stylize(style("text", bold=True))
            if level >= 3:
                body.stylize(style("subtle"))
            rows.extend(_wrap(body, width, indent))
            continue

        quote = _QUOTE.match(line)
        if quote:
            body = _inline(quote.group(1))
            body.stylize(style("muted"))
            rows.extend(_wrap(body, width, indent + "│ "))
            continue

        bullet = _BULLET.match(line)
        if bullet:
            pad = " " * cell_len(bullet.group(1))
            rows.extend(
                _list_rows(_inline(bullet.group(2)), width, indent=indent + pad, marker="• ")
            )
            continue

        ordered = _ORDERED.match(line)
        if ordered:
            pad = " " * cell_len(ordered.group(1))
            rows.extend(
                _list_rows(
                    _inline(ordered.group(3)),
                    width,
                    indent=indent + pad,
                    marker=f"{ordered.group(2)}. ",
                )
            )
            continue

        rows.extend(_wrap(_inline(line), width, indent))

    while rows and not rows[-1].plain.strip():
        rows.pop()
    return rows


def _hard_wrap(text: str, width: int) -> list[str]:
    """Wrap plain text on spaces, breaking a word only when it cannot fit."""
    if width <= 0:
        return text.split("\n")
    out: list[str] = []
    for line in text.split("\n"):
        if cell_len(line) <= width:
            out.append(line)
            continue
        words = line.split(" ")
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip() if current else word
            if cell_len(candidate) <= width:
                current = candidate
                continue
            if current:
                out.append(current)
            while cell_len(word) > width:
                out.append(word[:width])
                word = word[width:]
            current = word
        out.append(current)
    return out


class MarkdownRenderer:
    """Cached renderer, so re-rendering on every frame does not re-parse."""

    def __init__(self, capacity: int = 256) -> None:
        self._cache: dict[tuple[str, int, str], list[Text]] = {}
        self._capacity = capacity

    def render(self, text: str, width: int, *, indent: str = "") -> list[Text]:
        key = (text, width, indent)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        rows = markdown_rows(text, width, indent=indent)
        if len(self._cache) >= self._capacity:
            self._cache.clear()
        self._cache[key] = rows
        return rows
