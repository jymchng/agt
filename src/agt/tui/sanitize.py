"""The one sanitiser for text the daemon sends (TERM-25).

Model answers, tool output, process logs, hook results, MCP text, messages and
memory notes all arrive as strings the TUI cannot trust. A terminal executes
whatever control bytes reach it, so an answer that contains ``ESC ] 0 ; … BEL``
can rename the tab, one containing ``ESC ] 52 ; …`` can write the clipboard, and
one containing a carriage return can erase what the user already read. Before
this module existed agt relied on Rich not to emit those bytes; Rich passes
``\\x1b`` through as a literal and lets the *driver* interpret it, so the
reliance was unfounded.

What comes out
--------------
:func:`sanitize` returns text that is safe to place in a row:

* **ESC sequences are removed** - CSI, OSC, DCS, APC, PM and SOS alike
  (:func:`_strip_escapes`). Nothing in a transcript needs one: the TUI adds its own
  styling as :class:`rich.text.Text` styles and its own links from parsed
  markdown, which is exactly what the row requires ("hyperlinks are emitted only
  by the TUI from parsed markdown").
* **8-bit C1 controls are removed** (``U+0080``-``U+009F``), including the
  single-byte ``U+009B`` CSI that a UTF-8 decoder hands over as a character.
* **Other C0 control characters become caret notation** (``^G``, ``^?``), so a
  bell or a backspace is *visible* rather than silent - the row's rule, and the
  honest one: the user can see that the model produced it.
* **Carriage returns are simulated, not printed**: text after the last ``\\r``
  on a line survives ("progress bars collapse to their final state"), and a
  ``\\r`` that precedes a ``\\n`` is just a line ending.
* **Tabs are expanded** to the next tab stop (8 columns for tool output, 4 for
  prose), because a tab in a pre-wrapped row is a width the layout did not
  count.
* **Bidi overrides, zero-width joiners-adjacent characters and the BOM are
  removed** - the same classes :func:`agt.tui.composer_text.sanitize_pasted`
  strips on input, so text cannot read one way on screen and another in the
  model's context. ``U+200D`` (ZWJ) is kept: it is what makes an emoji sequence
  render as one glyph, and removing it changes a row's width.
* **A very long logical line is cut** at :data:`MAX_LINE_CELLS` with
  ``… +N chars``, so one pathological line cannot make the transcript
  unrenderable.

Sanitising is idempotent: caret notation, expanded tabs and stripped controls
contain nothing the second pass changes. That matters because the entry is
sanitised when it is added *and* when it is rendered, so a hand-built
:class:`~agt.tui.transcript.TranscriptEntry` is safe too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from rich.cells import cell_len

from agt.plugins import points, registry
from agt.tui.parts import declare_limit, guarded, limit, report_point

__all__ = [
    "MAX_LINE_CELLS",
    "SanitizeReport",
    "expand_tabs",
    "has_hidden_characters",
    "sanitize",
    "sanitize_tree",
    "strip_carriage_returns",
]

#: A logical line longer than this many cells is cut. The design's number: one
#: line of 10,000 cells is already far beyond a readable transcript, and beyond
#: that an embedded blob costs more to lay out than it can possibly tell a user.
MAX_LINE_CELLS = declare_limit("sanitize.max_line_cells", 10_000)

#: Introducers whose payload runs to a string terminator: OSC, DCS, SOS, PM and
#: APC. These are the dangerous ones - ``OSC 52`` writes the clipboard and
#: ``OSC 0``/``OSC 2`` the title - and their payload may contain anything,
#: including a newline, so they cannot be matched with a per-character rule.
_STRING = frozenset({"\x9d", "]", "\x90", "P", "\x98", "X", "\x9e", "^", "\x9f", "_"})
#: Every C1 introducer the scanner has to look for.
_C1_INTRODUCERS = frozenset({"\x9b", "\x9d", "\x90", "\x98", "\x9e", "\x9f"})
_ESCAPE = re.compile("[\x1b" + "".join(sorted(_C1_INTRODUCERS)) + "]")
#: The 8-bit C1 range: a UTF-8 decoder hands these over as characters, and
#: anything left of them after the scanner is a control byte with no meaning.
_C1 = re.compile(r"[\x80-\x9f]")

#: C0 controls that are neither a tab nor a newline, plus DEL. ``\r`` is handled
#: by :func:`strip_carriage_returns` before this pattern runs.
_C0 = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

#: Invisible formatting that changes meaning without changing appearance: bidi
#: embeddings/overrides/isolates and the marks/mnemonics around them, the word
#: joiner family, the BOM and the soft hyphen. ZWJ (``U+200D``) is deliberately
#: absent - it joins an emoji sequence and carries width.
_INVISIBLE = re.compile(
    "["
    "\u200b\u200c\u200e\u200f"  # ZWSP, ZWNJ, LRM, RLM
    "\u2060-\u2064"  # word joiner, invisible times/separator/plus
    "\u202a-\u202e"  # bidi embedding and override
    "\u2066-\u2069"  # bidi isolates
    "\u061c"  # arabic letter mark
    "\ufeff"  # zero-width no-break space / BOM
    "\u00ad"  # soft hyphen
    "]"
)

#: The characters whose presence is worth a warning in a permission pane.
_HIDDEN_REPORTED = ("\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069")

_CARET = {"\x7f": "^?"}


@dataclass
class SanitizeReport:
    """What a sanitising pass had to remove, for the surfaces that must say so."""

    #: How many control or escape sequences were removed or escaped.
    controls: int = 0
    #: How many invisible (bidi / zero-width) characters were removed.
    invisible: int = 0
    #: How many lines were cut at :data:`MAX_LINE_CELLS`.
    truncated_lines: int = 0

    def __bool__(self) -> bool:
        return bool(self.controls or self.invisible or self.truncated_lines)


def _caret(character: str) -> str:
    """``\\x07`` → ``^G``, ``\\x7f`` → ``^?``: a control the user can see."""
    if character in _CARET:
        return _CARET[character]
    return "^" + chr(ord(character) + 0x40)


def strip_carriage_returns(text: str) -> str:
    """Apply ``\\r`` the way a terminal does: the last write to a line wins.

    ``\\r\\n`` is a line ending and stays one newline. A bare ``\\r`` inside a
    line means "return to column 0 and keep writing", so everything before the
    last one on that line is overwritten - which is how a progress bar collapses
    to its final state instead of dumping a hundred frames into the transcript.
    """
    if "\r" not in text:
        return text
    out: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if "\r" in line:
            line = line.rsplit("\r", 1)[1]
        out.append(line)
    return "\n".join(out)


def expand_tabs(text: str, tabstop: int = 8) -> str:
    """Expand tabs to the next multiple of *tabstop*, counting cells per line."""
    if "\t" not in text:
        return text
    tabstop = max(1, int(tabstop))
    out: list[str] = []
    column = 0
    for character in text:
        if character == "\n":
            out.append(character)
            column = 0
            continue
        if character == "\t":
            width = tabstop - (column % tabstop)
            out.append(" " * width)
            column += width
            continue
        out.append(character)
        column += max(1, cell_len(character))
    return "".join(out)


def _cut_long_lines(text: str) -> tuple[str, int]:
    """Cut logical lines over :data:`MAX_LINE_CELLS`; ``(text, lines cut)``."""
    most = max(1, limit("sanitize.max_line_cells", MAX_LINE_CELLS))
    # No character is wider than two cells, so most text need not be measured.
    if len(text) * 2 <= most or all(cell_len(line) <= most for line in text.split("\n")):
        return text, 0
    out: list[str] = []
    cut = 0
    for line in text.split("\n"):
        width = cell_len(line)
        if width <= most:
            out.append(line)
            continue
        kept: list[str] = []
        used = 0
        for character in line:
            size = max(1, cell_len(character))
            if used + size > most:
                break
            kept.append(character)
            used += size
        out.append("".join(kept) + f"… +{width - used} chars")
        cut += 1
    return "\n".join(out), cut


def _strip_escapes(text: str) -> tuple[str, int]:
    """Remove every escape sequence from *text*; ``(clean, sequences removed)``.

    A scanner rather than a regular expression, because the shapes differ: CSI
    ends at a final byte, an ``ESC``-with-intermediates form (``ESC ( B``) ends
    after its final byte, and a string sequence ends at ``BEL``/``ST`` with a
    payload that may contain a newline or the introducer of another sequence. A
    one-pattern substitution either eats too little (leaving the payload, which
    is the dangerous half) or too much (deleting the prose after it).
    """
    if not _ESCAPE.search(text):
        return text, 0

    def intermediate(character: str) -> bool:
        return 0x20 <= ord(character) <= 0x2F

    def parameter(character: str) -> bool:
        return 0x20 <= ord(character) <= 0x3F

    def final(character: str) -> bool:
        return 0x40 <= ord(character) <= 0x7E

    out: list[str] = []
    removed = 0
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if character == "\x1b":
            index += 1
            spaced = False
            while index < length and intermediate(text[index]):
                spaced = True
                index += 1
            if index >= length:
                # A trailing ``ESC`` has no sequence to belong to; show it.
                out.append("^[")
                removed += 1
                break
            introducer = text[index]
            index += 1
        elif character in _C1_INTRODUCERS:
            spaced = False
            introducer = character
            index += 1
        else:
            out.append(character)
            index += 1
            continue
        removed += 1
        if introducer in _STRING:
            # OSC/DCS/SOS/PM/APC: skip the payload up to its terminator. An
            # unterminated one swallows the rest, which is what a terminal
            # would do with it as well.
            while index < length:
                if text.startswith("\x07", index) or text.startswith("\x9c", index):
                    index += 1
                    break
                if text.startswith("\x1b\\", index):
                    index += 2
                    break
                index += 1
            continue
        if spaced:
            # ``ESC ( B``: the byte after the intermediates *is* the final byte,
            # so the sequence is already complete and the text after it is text.
            continue
        # CSI: parameter and intermediate bytes, then one final byte. ``index``
        # already points just past the introducer.
        while index < length and parameter(text[index]):
            index += 1
        if index < length and final(text[index]):
            index += 1
        continue
    return "".join(out), removed


def _drop_escapes(text: str, _tabstop: int, report: SanitizeReport) -> str:
    text, removed = _strip_escapes(text)
    report.controls += removed
    return text


def _drop_c1(text: str, _tabstop: int, _report: SanitizeReport) -> str:
    return _C1.sub("", text) if _C1.search(text) else text


def _show_c0(text: str, _tabstop: int, report: SanitizeReport) -> str:
    if not _C0.search(text):
        return text
    text, shown = _C0.subn(lambda match: _caret(match.group(0)), text)
    report.controls += shown
    return text


def _drop_invisible(text: str, _tabstop: int, report: SanitizeReport) -> str:
    if not _INVISIBLE.search(text):
        return text
    text, removed = _INVISIBLE.subn("", text)
    report.invisible += removed
    return text


def _cut_lines(text: str, _tabstop: int, report: SanitizeReport) -> str:
    text, cut = _cut_long_lines(text)
    report.truncated_lines += cut
    return text


#: What the sanitiser does, in order. ``carriage_returns`` must come first (the
#: escape scanner sees whole lines) and ``long_lines`` last (it counts cells).
_OWN_RULES = {
    "carriage_returns": lambda text, _tabstop, _report: strip_carriage_returns(text),
    "escapes": _drop_escapes,
    "c1": _drop_c1,
    "c0": _show_c0,
    "invisible": _drop_invisible,
    "tabs": lambda text, tabstop, _report: expand_tabs(text, tabstop),
    "long_lines": _cut_lines,
}
RULES = registry(
    "tui.sanitize.rules",
    _OWN_RULES,
    "Sanitising step → fn(text, tabstop, report) -> text, in order; a new one runs last.",
)
TEXT = points.declare(
    "tui.sanitize.text",
    "filter",
    "Untrusted text after sanitising, before it is drawn. Runs on every repaint and must be idempotent.",
)


def _unruled(text: str, _tabstop: int, _report: SanitizeReport) -> str:
    """What a plugin's own rule falls back to when it fails: no change."""
    return text


def sanitize(text: str, *, tabstop: int = 8, report: SanitizeReport | None = None) -> str:
    """Return *text* safe to draw: no escape sequences, no invisible characters.

    Idempotent, and cheap on the common case: a string with no ESC, no C1/C0
    control, no invisible character and no tab is returned unchanged after a
    handful of ``search`` calls.
    """
    if not text:
        return ""
    text = str(text)
    found = report if report is not None else SanitizeReport()
    if not RULES._layers:
        for rule in _OWN_RULES.values():
            text = rule(text, tabstop, found)
    else:
        for name in (*_OWN_RULES, *(key for key in list(RULES._layers) if key not in _OWN_RULES)):
            if name in RULES._layers and _removed(name):
                continue
            text = guarded(RULES, name, _OWN_RULES.get(name, _unruled), "text", text, tabstop, found)
    if points.has("filter", TEXT):
        text = _filtered(text)
    return text


def _removed(name: str) -> bool:
    """Whether a plugin took the rule away (a broken one is ``guarded``'s to report)."""
    try:
        RULES.resolve(name)
    except KeyError:
        return True
    except Exception:
        return False
    return False


def _filtered(text: str) -> str:
    try:
        changed = points.apply(TEXT, text)
        if not isinstance(changed, str):
            raise TypeError(f"expected a string, got {type(changed).__name__}")
        return changed
    except Exception as exc:
        report_point(TEXT, exc)
        return text


def sanitize_tree(value: Any) -> Any:
    """*value* with every string in it sanitised, for JSON a plugin will draw."""
    if isinstance(value, str):
        return sanitize(value)
    if isinstance(value, dict):
        return {sanitize_tree(key): sanitize_tree(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [sanitize_tree(item) for item in value]
    return value


def has_hidden_characters(text: str) -> str | None:
    """The first hidden character in *text* as ``U+202E``, or ``None``.

    Used where the user must be *told* rather than silently protected: a
    command or path they are about to approve (the Trojan Source case). The
    sanitiser removes the character from the row; this names it in the warning.
    """
    for character in text or "":
        if character in _HIDDEN_REPORTED:
            return f"U+{ord(character):04X}"
    return None
