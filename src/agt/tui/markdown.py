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
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rich.cells import cell_len
from rich.style import Style
from rich.text import Text

from agt.plugins import registry
from agt.tui.parts import PARTS, as_rows, entries, guarded, layered, lookup, part, report
from agt.tui.syntax import (
    ALIASES,
    COMMENTS,
    HIGHLIGHTERS,
    KEYWORDS,
    TOKEN_STYLES,
    highlight,
    language_of,
)
from agt.tui.theme import style

__all__ = ["Block", "Inline", "MarkdownRenderer", "is_plain", "markdown_rows", "set_hyperlinks"]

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
    if _LINE_MARKUP.search(text) is not None:
        return False
    # A plugin's syntax is markup too, wherever it matches.
    return not (
        (INLINE._layers and _plugin_spans(text)) or (BLOCKS._layers and _plugin_block_in(text.split("\n")))
    )


@dataclass(frozen=True)
class _Span:
    start: int
    end: int
    text: str
    style: str | Style


def _bold(text: str, _url: str = "") -> tuple[str, str | Style]:
    return text, style("text", bold=True)


def _italic(text: str, _url: str = "") -> tuple[str, str | Style]:
    return text, style("text", italic=True)


def _code(text: str, _url: str = "") -> tuple[str, str | Style]:
    return text, style("accent")


def _strike(text: str, _url: str = "") -> tuple[str, str | Style]:
    return text, style("muted", strike=True)


def _link(text: str, url: str = "") -> tuple[str, str | Style]:
    # "text (url)": the row asks for a readable fallback, and a bare URL
    # in place of a label loses the sentence's meaning. The same span
    # carries the OSC 8 target when links are enabled, so a supporting
    # terminal makes it clickable without changing the row's width.
    link_style = style("accent")
    if _HYPERLINKS:
        link_style = link_style + Style(link=url)
    return f"{text} ({url})", link_style


@dataclass(frozen=True)
class Inline:
    """A plugin's own inline syntax: *render* gets the match, returns ``(text, style)``."""

    pattern: re.Pattern[str]
    render: Callable[[re.Match[str]], tuple[str, str | Style]]


_OWN_INLINE: dict[str, Callable[..., tuple[str, str | Style]]] = {
    "bold": _bold,
    "italic": _italic,
    "code": _code,
    "strike": _strike,
    "link": _link,
}
INLINE = registry(
    "tui.markdown.inline",
    _OWN_INLINE,
    "Inline element → fn(text, url) -> (text, style); a new name takes an Inline(pattern, render).",
)


def _inline_span(name: str, text: str, url: str = "") -> tuple[str, str | Style] | None:
    """How a built-in inline element is drawn; ``None`` leaves its source text."""
    own = _OWN_INLINE[name]
    if not layered(INLINE, name):
        return own(text, url)
    drawn = guarded(INLINE, name, own, "any", text, url)
    if drawn is None:
        return None
    if isinstance(drawn, tuple) and len(drawn) == 2 and isinstance(drawn[0], str):
        return drawn
    report(INLINE, name, TypeError("expected (text, style)"))
    return own(text, url)


def _plugin_spans(line: str) -> list[_Span]:
    """The spans of a line that a plugin's own inline syntax claims."""
    out: list[_Span] = []
    for name, rule in entries(INLINE, object):
        if name in _OWN_INLINE:
            continue
        try:
            for match in rule.pattern.finditer(line):
                if match.end() > match.start() and not any(
                    match.start() < span.end and match.end() > span.start for span in out
                ):
                    text, span_style = rule.render(match)
                    out.append(_Span(match.start(), match.end(), str(text), span_style))
        except Exception as exc:
            report(INLINE, name, exc)
    return out


def _spans(line: str) -> list[_Span]:
    """The styled spans of one line, in order, non-overlapping.

    Nested emphasis (``**a *b* c**``) is flattened: the outer span wins and the
    inner markers stay as literal text, because a terminal has no way to show
    bold-italic *nesting* that reads better than one weight.
    """
    out: list[_Span] = []
    claimed = _plugin_spans(line) if INLINE._layers else []
    consumed = 0
    for match in _INLINE.finditer(line):
        if match.start() < consumed or any(
            match.start() < span.end and match.end() > span.start for span in claimed
        ):
            continue
        drawn = None
        bold, italic, code, strike, link = (
            match.group(1),
            match.group(3),
            match.group(5),
            match.group(7),
            match.group(9),
        )
        if bold:
            drawn = _inline_span("bold", match.group(2))
        elif italic:
            drawn = _inline_span("italic", match.group(4))
        elif code:
            drawn = _inline_span("code", match.group(6))
        elif strike:
            drawn = _inline_span("strike", match.group(7))
        elif link:
            drawn = _inline_span("link", match.group(8), match.group(9))
        if drawn is not None:
            out.append(_Span(match.start(), match.end(), *drawn))
        consumed = match.end()
    return sorted([*out, *claimed], key=lambda span: span.start) if claimed else out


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
    indent_width = len(row) - len(code)
    text = Text(row[:indent_width], style=style("muted"))
    for piece, token in highlight(code, language):
        token_name, bold = lookup(TOKEN_STYLES, token, ("muted", False), tuple)
        text.append(piece, style=style(token_name, bold=bold))
    return text


# ── blocks ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Block:
    """One kind of block: which lines it takes, and how they are drawn.

    *match* gets every line and the index it is asked about, and returns how many
    lines it consumes plus whatever *render* needs, or ``None``. *render* gets
    that data, the width and the indent. A plugin's block is asked before agt's
    own, so it may claim lines agt would read differently (a table, a callout).
    """

    match: Callable[[list[str], int], tuple[int, Any] | None]
    render: Callable[[Any, int, str], Any]


def _matcher(pattern: re.Pattern[str]) -> Callable[[list[str], int], tuple[int, Any] | None]:
    def match(lines: list[str], index: int) -> tuple[int, Any] | None:
        found = pattern.match(lines[index])
        return (1, found) if found else None

    return match


def _match_fence(lines: list[str], index: int) -> tuple[int, Any] | None:
    """A fence and everything up to the next one; a fence still being streamed
    in has no end yet and is drawn as far as it goes."""
    fence = _FENCE.match(lines[index])
    if fence is None:
        return None
    end = index + 1
    while end < len(lines) and not _FENCE.match(lines[end]):
        end += 1
    return min(end + 1, len(lines)) - index, (fence.group(2), lines[index + 1 : end])


def _fence_rows(data: tuple[str, list[str]], width: int, indent: str) -> list[Text]:
    tag, code = data
    if not code:
        return []
    source = "\n".join(code)
    if FENCES._layers:
        for key in (tag.lower(), "*"):
            if layered(FENCES, key):
                return guarded(FENCES, key, _plain_fence, "rows", source, tag, width=width, indent=indent)
    return _plain_fence(source, tag, width=width, indent=indent)


def _plain_fence(source: str, tag: str, *, width: int, indent: str) -> list[Text]:
    """The code itself, coloured when its tag names a language."""
    del width  # code is never re-flowed: spaces matter inside it
    # The tag selects the lexer; a language with no keyword list
    # falls back to the plain muted row, never to borrowed colours.
    language = _language_of(tag) if _SYNTAX else ""
    return [_code_row(indent + "  " + line, line, language) for line in source.split("\n")]


def _heading_rows(match: re.Match[str], width: int, indent: str) -> list[Text]:
    body = _inline(match.group(2).strip())
    body.stylize(style("text", bold=True))
    if len(match.group(1)) >= 3:
        body.stylize(style("subtle"))
    return _wrap(body, width, indent)


def _quote_rows(match: re.Match[str], width: int, indent: str) -> list[Text]:
    body = _inline(match.group(1))
    body.stylize(style("muted"))
    return _wrap(body, width, indent + "│ ")


def _bullet_rows(match: re.Match[str], width: int, indent: str) -> list[Text]:
    pad = " " * cell_len(match.group(1))
    return _list_rows(_inline(match.group(2)), width, indent=indent + pad, marker="• ")


def _ordered_rows(match: re.Match[str], width: int, indent: str) -> list[Text]:
    pad = " " * cell_len(match.group(1))
    return _list_rows(_inline(match.group(3)), width, indent=indent + pad, marker=f"{match.group(2)}. ")


def _paragraph_rows(line: str, width: int, indent: str) -> list[Text]:
    return _wrap(_inline(line), width, indent)


#: agt's own blocks in the order they are tried. ``paragraph`` takes any line.
_OWN_BLOCKS: dict[str, Block] = {
    "fence": Block(_match_fence, _fence_rows),
    "heading": Block(_matcher(_HEADING), _heading_rows),
    "quote": Block(_matcher(_QUOTE), _quote_rows),
    "bullet": Block(_matcher(_BULLET), _bullet_rows),
    "ordered": Block(_matcher(_ORDERED), _ordered_rows),
    "paragraph": Block(lambda lines, index: (1, lines[index]), _paragraph_rows),
}
BLOCKS = registry(
    "tui.markdown.blocks", _OWN_BLOCKS, "Markdown block → Block(match, render); a plugin's are tried first."
)
FENCES = registry(
    "tui.markdown.fences",
    {},
    "Fence tag (lower case) or * → fn(code, tag, width=, indent=) -> rows, in place of the code.",
)


def _plugin_block(lines: list[str], index: int) -> tuple[str, Block, int, Any] | None:
    """The block a plugin's own kind reads at *index*, if any."""
    for name, block in entries(BLOCKS, Block):
        if name in _OWN_BLOCKS:
            continue
        try:
            found = block.match(lines, index)
            if found is not None and int(found[0]) > 0:
                return name, block, int(found[0]), found[1]
        except Exception as exc:
            report(BLOCKS, name, exc)
    return None


def _plugin_block_in(lines: list[str]) -> bool:
    return any(_plugin_block(lines, index) is not None for index in range(len(lines)))


def _block_rows(lines: list[str], index: int, width: int, indent: str) -> tuple[int, list[Text]]:
    """How many lines the block at *index* takes, and its rows."""
    if BLOCKS._layers:
        custom = _plugin_block(lines, index)
        if custom is not None:
            name, block, count, data = custom
            try:
                return count, as_rows(block.render(data, width, indent), width)
            except Exception as exc:
                report(BLOCKS, name, exc)
    for name, own in _OWN_BLOCKS.items():
        block = own if not layered(BLOCKS, name) else lookup(BLOCKS, name, None, Block)
        if block is None:
            continue  # removed: its lines read as whatever comes next
        try:
            found = block.match(lines, index)
            if found is not None:
                rows = block.render(found[1], width, indent)
                return max(1, int(found[0])), rows if block is own else as_rows(rows, width)
        except Exception as exc:
            if block is own:
                raise
            report(BLOCKS, name, exc)
            found = own.match(lines, index)
            if found is not None:
                return found[0], own.render(found[1], width, indent)
    return 1, [Text(indent + lines[index], style=style("text"))]


@part("markdown.rows")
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
    lines = text.split("\n")
    index = 0
    while index < len(lines):
        if not lines[index].strip():
            if rows and rows[-1].plain.strip():
                rows.append(Text(""))
            index += 1
            continue
        count, drawn = _block_rows(lines, index, width, indent)
        rows.extend(drawn)
        index += count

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


#: How often a table that decides what Markdown looks like has changed.
_changes = 0


def _changed() -> None:
    global _changes
    _changes += 1


for _table in (BLOCKS, FENCES, INLINE, PARTS, KEYWORDS, ALIASES, COMMENTS, HIGHLIGHTERS, TOKEN_STYLES):
    _table.on_change(_changed)


class MarkdownRenderer:
    """Cached renderer, so re-rendering on every frame does not re-parse."""

    def __init__(self, capacity: int = 256) -> None:
        self._cache: dict[tuple[str, int, str], list[Text]] = {}
        self._capacity = capacity
        self._drawn_at = _changes

    def render(self, text: str, width: int, *, indent: str = "") -> list[Text]:
        if self._drawn_at != _changes:
            # A plugin came or went: what these rows were drawn with is gone.
            self._cache.clear()
            self._drawn_at = _changes
        key = (text, width, indent)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        rows = markdown_rows(text, width, indent=indent)
        if len(self._cache) >= self._capacity:
            self._cache.clear()
        self._cache[key] = rows
        return rows
