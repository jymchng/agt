"""Unified diffs as numbered, banded terminal rows (REND-08).

``workspace.diff`` hands the TUI the raw output of ``git diff`` and the
workspace page used to print it verbatim: a wall of ``+``/``-`` lines with no
line numbers, no backgrounds and no way to see *which word* changed. This
module is the renderer the row asks for, and the single renderer for every
surface that shows a diff — the workspace page today, edit prompts and edit
results next::

     15 16   return a / b
        17 + def mod(a, b):
        18 +     if b == 0:
        19 +         raise ZeroDivisionError("mod by zero")

The grammar, taken from the design reference (``tui-design.md`` §2.4.10,
§3.3, §6.3, and the token table):

* **Two dim number columns** — old and new — right-aligned to the digits of the
  largest line number in the file's hunks, then a space, the marker
  (``+``, ``-`` or a space) and a space, then the content. A removed line has
  only an old number, an added line only a new one, a context line both.
* **Added rows** carry the ``diff_add_bg`` background and a ``diff_add``
  ``+``; **removed rows** the ``diff_del_bg`` background and a ``diff_del``
  ``-``. The band is filled to the right edge so it reads as a band rather than
  as a ragged run.
* **Word-level emphasis** — when a removed line and the following added line
  are similar (a ``difflib`` ratio of at least :data:`WORD_RATIO`), only the
  spans that actually changed get the brighter ``diff_*_word_bg`` background.
  Under a theme that has no diff backgrounds (the ANSI palette, ``NO_COLOR``)
  the emphasis becomes an underline and the ``+``/``-`` marker carries the
  meaning, which is the design's own rule for colourless output (§6.3).
* **Hunk headers** stay as the dim ``@@ -1,4 +1,6 @@`` row they are.
* **File headers collapse**: ``diff --git a/x b/x``, ``--- a/x`` and
  ``+++ b/x`` become one muted bold row naming the path, because three lines of
  raw header are noise in a terminal. A file the daemon reports as *untracked*
  gets the word ``untracked`` after its path — the reference's
  ``notes.txt untracked`` row (STANCE-08) — drawn only from
  ``workspace.diff``'s per-file flag, never guessed from a ``new file mode``
  header (a staged new file has one too).
* **Wrapping, never truncating** — a diff's content is the point, so a long
  line wraps; continuation rows carry no number and are indented to the content
  column.
* **Syntax colour, bounded and honest** — the daemon reports no file type, so
  the only thing coloured is what is unambiguous in nearly every language and
  what makes a diff skimmable: comments and string literals, chosen from the
  file extension in the header. There is no keyword/identifier tokeniser and no
  multi-line construct tracking, so a block comment that spans lines is simply
  left uncoloured rather than mis-coloured. An unknown extension gets no
  syntax colour at all.

Every colour is a theme token and every non-ASCII character a
:func:`agt.tui.theme.glyphs` glyph, resolved at render time, so a theme change
restyles a diff too. There is no Textual dependency here: the module returns
lists of :class:`rich.text.Text` at a given width and can be unit-tested.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from rich.cells import cell_len
from rich.style import Style
from rich.text import Text

from agt.plugins import registry
from agt.tui.parts import declare_limit, limit, lookup, part
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, palette, style

__all__ = ["UNTRACKED_BADGE", "WORD_RATIO", "is_unified_diff", "render_diff"]

#: The badge an untracked file's header carries, worded as the reference's
#: ``notes.txt untracked`` row words it (capture cc/16).
UNTRACKED_BADGE = "untracked"

#: How much of the row a file header must keep for its path before the badge is
#: dropped: a badge that eats the path has cost more than it told the reader.
_MIN_PATH_CELLS = 8

#: How alike two lines must be before their changed *words* are emphasised
#: instead of the two whole lines being treated as unrelated. A cheap ratio is
#: deliberate: a real word diff of every pair in a large changeset is work the
#: eye cannot tell apart from this.
WORD_RATIO = declare_limit("diff.word_ratio", 0.5)

#: A hard ceiling on the rows one diff may draw, so a pathological changeset
#: cannot make a page unrenderable. What is dropped is *said*, never silent.
MAX_ROWS = declare_limit("diff.max_rows", 2000)

_DIFF_GIT = re.compile(r"^diff --git (?P<a>\S+) (?P<b>\S+)")
_MINUS_FILE = re.compile(r"^--- (?P<path>[^\t]+)")
_PLUS_FILE = re.compile(r"^\+\+\+ (?P<path>[^\t]+)")
_HUNK = re.compile(r"^@@ -(?P<old>\d+)(?:,(?P<old_count>\d+))? \+(?P<new>\d+)(?:,(?P<new_count>\d+))? @@")
#: Header lines that carry no meaning for a reader of the change itself.
_NOISE = re.compile(r"^(index |similarity index |dissimilarity index )")
#: Header lines that *are* the whole change when a file has no hunks (a mode
#: change, a rename): dropping them would render such a diff as nothing at all.
_METADATA = re.compile(
    r"^(old mode |new mode |new file mode |deleted file mode |rename from "
    r"|rename to |copy from |copy to )"
)

# ── bounded syntax colour: comments and strings only ─────────────────────────

#: Extensions whose comment marker is ``#``.
_HASH_COMMENT = frozenset(
    (
        "py", "pyi", "pyx", "rb", "rake", "sh", "bash", "zsh", "fish", "ksh",
        "yaml", "yml", "toml", "ini", "cfg", "conf", "r", "pl", "pm", "tf",
        "tfvars", "hcl", "mk", "make", "dockerfile", "nix", "ex", "exs", "ps1",
        "tcl", "nim", "bzl", "bazel", "cmake",
    )
)
#: Extensions whose comment marker is ``//`` (and ``/* … */`` on one line).
_SLASH_COMMENT = frozenset(
    (
        "js", "jsx", "ts", "tsx", "mjs", "cjs", "go", "c", "h", "cc", "cpp",
        "cxx", "hpp", "hh", "java", "kt", "kts", "cs", "rs", "swift", "scala",
        "php", "dart", "proto", "groovy", "gradle", "jsonc", "scss", "less",
        "styl",
    )
)
#: Extensions whose comment marker is ``--`` (SQL, Lua, Haskell, Elm).
_DASH_COMMENT = frozenset(("sql", "lua", "hs", "elm", "ada", "vhd"))
#: Extensions that use backtick strings as well as the two quote characters.
_BACKTICK = frozenset(("js", "jsx", "ts", "tsx", "mjs", "cjs", "go", "sh", "bash", "zsh", "md"))
#: A language with string literals but no comment marker worth guessing.
_STRINGS_ONLY = frozenset(("json", "jsonl", "csv", "tsv", "xml", "html", "svg", "txt"))

_QUOTES = "\"'"

SYNTAX = registry(
    "tui.diff.syntax",
    {
        **dict.fromkeys(sorted(_STRINGS_ONLY), ((), _QUOTES)),
        **dict.fromkeys(sorted(_DASH_COMMENT), (("--",), _QUOTES)),
        **{ext: (("//", "/*"), _QUOTES + ("`" if ext in _BACKTICK else "")) for ext in sorted(_SLASH_COMMENT)},
        **{ext: (("#",), _QUOTES + ("`" if ext in _BACKTICK else "")) for ext in sorted(_HASH_COMMENT)},
    },
    "File extension (or whole lower-case name) → (comment markers, quote characters) coloured in a diff.",
)


def _extension(path: str) -> str:
    """``src/agt/tui/diff.py`` → ``py``; ``Makefile`` → ``makefile``; else ``""``."""
    name = path.rsplit("/", 1)[-1].strip().strip('"')
    if "." in name:
        return name.rsplit(".", 1)[-1].lower()
    return name.lower() if name else ""


def _syntax_spans(text: str, ext: str) -> list[tuple[int, int, str]]:
    """``(start, end, "comment" | "string")`` spans of one line, single-line only.

    A deliberately small scanner: a comment marker outside a string runs to the
    end of the line, a quote runs to its match or to the end of the line, and a
    backslash escapes the next character inside a Python/JS-style quote. It does
    not track block comments or triple-quoted strings across lines — those lines
    come out uncoloured, which is the honest failure (no false colour).
    """
    known = lookup(SYNTAX, ext, None, tuple)
    if known is None:
        return []
    markers, quotes = known
    spans: list[tuple[int, int, str]] = []
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if markers and any(text.startswith(m, index) for m in markers):
            spans.append((index, length, "comment"))
            break
        if character in quotes:
            end = index + 1
            while end < length:
                if text[end] == "\\" and ext not in ("txt",):
                    end += 2
                    continue
                if text[end] == character:
                    end += 1
                    break
                end += 1
            spans.append((index, min(end, length), "string"))
            index = end
            continue
        index += 1
    return spans


# ── the parsed model ─────────────────────────────────────────────────────────


@dataclass
class _Line:
    """One parsed row. ``kind`` is ``add``, ``del``, ``ctx``, ``hunk`` or ``note``."""

    kind: str
    text: str = ""
    old: int | None = None
    new: int | None = None
    #: ``(start, end)`` character ranges of ``text`` that changed at word level.
    emphasis: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class _File:
    path: str = ""
    lines: list[_Line] = field(default_factory=list)
    #: Whether a ``diff --git`` line opened this block. It decides how the
    #: ``---``/``+++`` header pair is read: inside a ``diff --git`` block the pair
    #: is that file's own header (``--- /dev/null`` for a new file), while a bare
    #: ``--- a/x`` with no ``diff --git`` starts a new file by definition.
    git_header: bool = False

    @property
    def extension(self) -> str:
        return _extension(self.path)


def _clean_path(raw: str) -> str:
    """``b/src/x.py`` → ``src/x.py``; ``/dev/null`` → ``""``."""
    path = raw.strip().strip('"')
    if path == "/dev/null":
        return ""
    for prefix in ("a/", "b/", "./"):
        if path.startswith(prefix):
            return path[len(prefix) :]
    return path


@part("diff.parse", "any")
def _parse(text: str) -> list[_File]:
    """Parse unified diff *text* into files of numbered lines."""
    files: list[_File] = []
    current: _File | None = None
    old_path = ""
    old_no = new_no = 0
    lines = [raw.rstrip("\r") for raw in text.splitlines()]
    for index, line in enumerate(lines):
        git = _DIFF_GIT.match(line)
        if git:
            if current is not None and current.lines:
                files.append(current)
            current = _File(path=_clean_path(git.group("b")), git_header=True)
            old_no = new_no = 0
            continue
        minus = _MINUS_FILE.match(line)
        if minus and line.startswith("--- ") and _next_is_plus(lines, index):
            # ``--- a/x`` immediately followed by ``+++ b/x`` is the file header
            # pair; a removed line whose content starts with ``--`` is not.
            old_path = _clean_path(minus.group("path"))
            if current is None or not current.git_header:
                # A bare header pair (no ``diff --git`` above it) opens a new
                # file; one *inside* a ``diff --git`` block belongs to that block
                # and must not split it — ``--- /dev/null`` is exactly what a
                # synthesised new file's header looks like (STANCE-08).
                if current is not None:
                    files.append(current)
                current = _File(git_header=False)
            continue
        plus = _PLUS_FILE.match(line)
        if plus:
            path = _clean_path(plus.group("path"))
            if current is None:
                current = _File(path=path or old_path)
            elif not current.path:
                current.path = path or old_path
            old_no = new_no = 0
            continue
        hunk = _HUNK.match(line)
        if hunk:
            if current is None:
                current = _File()
            current.lines.append(_Line("hunk", text=line))
            old_no = int(hunk.group("old"))
            new_no = int(hunk.group("new"))
            continue
        if line.startswith("\\"):
            if current is not None:
                current.lines.append(_Line("note", text=line.strip()))
            continue
        if line.startswith("+"):
            if current is None:
                current = _File()
            current.lines.append(_Line("add", text=line[1:], new=new_no))
            new_no += 1
            continue
        if line.startswith("-"):
            if current is None:
                current = _File()
            current.lines.append(_Line("del", text=line[1:], old=old_no))
            old_no += 1
            continue
        if line.startswith(" "):
            if current is None:
                current = _File()
            current.lines.append(_Line("ctx", text=line[1:], old=old_no, new=new_no))
            old_no += 1
            new_no += 1
            continue
        if _NOISE.match(line):
            continue
        if line.strip() and current is not None:
            # A mode change, a rename, ``Binary files … differ``: with no hunks
            # these *are* the change, so they get a dim row of their own.
            current.lines.append(_Line("note", text=line.strip()))
    if current is not None and current.lines:
        files.append(current)
    return files


def _next_is_plus(lines: list[str], index: int) -> bool:
    """Whether the line after *index* is a ``+++`` file header."""
    return index + 1 < len(lines) and lines[index + 1].startswith("+++ ")


def _word_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Grow ``[start, end)`` to whole words, so emphasis reads as a word change.

    A character diff of ``beta`` → ``gamma`` marks just ``bet``/``gamm``, which
    makes the eye hunt for the rest of the word; growing the span to the
    neighbouring word characters highlights ``beta``/``gamma`` instead.
    """
    while start > 0 and _is_word(text[start - 1]):
        start -= 1
    while end < len(text) and _is_word(text[end]):
        end += 1
    return start, end


def _is_word(character: str) -> bool:
    return character.isalnum() or character == "_"


def _emphasise(file: _File) -> None:
    """Mark the changed word spans of each similar ``-``/``+`` pair in *file*."""
    lines = file.lines
    index = 0
    while index < len(lines):
        if lines[index].kind != "del":
            index += 1
            continue
        start = index
        while index < len(lines) and lines[index].kind == "del":
            index += 1
        removed = list(range(start, index))
        added_start = index
        while index < len(lines) and lines[index].kind == "add":
            index += 1
        added = list(range(added_start, index))
        for old_index, new_index in zip(removed, added, strict=False):
            old_line = lines[old_index]
            new_line = lines[new_index]
            matcher = SequenceMatcher(None, old_line.text, new_line.text, autojunk=False)
            if matcher.ratio() < limit("diff.word_ratio", WORD_RATIO):
                continue
            for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
                if tag in ("replace", "delete") and old_end > old_start:
                    old_line.emphasis.append(_word_span(old_line.text, old_start, old_end))
                if tag in ("replace", "insert") and new_end > new_start:
                    new_line.emphasis.append(_word_span(new_line.text, new_start, new_end))
            old_line.emphasis = _merge(old_line.emphasis)
            new_line.emphasis = _merge(new_line.emphasis)


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sort and coalesce overlapping or touching spans."""
    if not spans:
        return []
    ordered = sorted(spans)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


# ── width helpers ────────────────────────────────────────────────────────────


def _chunks(text: str, limit: int) -> list[tuple[int, int]]:
    """Character ``(start, end)`` ranges of *text* wrapped to *limit* cells.

    Breaking happens on a space where one exists in the row, otherwise between
    characters: a diff line is code, and a 120-character JSON blob must still be
    readable rather than cut. No character is ever dropped.
    """
    limit = max(1, limit)
    if not text:
        return [(0, 0)]
    spans: list[tuple[int, int]] = []
    start = 0
    length = len(text)
    while start < length:
        index = start
        used = 0
        space = -1
        while index < length:
            character = text[index]
            size = max(0, cell_len(character))
            if used + size > limit:
                break
            used += size
            if character == " ":
                space = index
            index += 1
        if index >= length:
            spans.append((start, length))
            break
        if index == start:  # one character wider than the whole row
            index = start + 1
        cut = space if space > start else index
        spans.append((start, cut))
        start = cut
        while start < length and text[start] == " ":
            start += 1
    return spans or [(0, 0)]


def _has_colour(token: str) -> bool:
    return palette().get(token) not in ("", "none", "default")


# ── rendering ────────────────────────────────────────────────────────────────


def _number_width(file: _File, width: int) -> int:
    """Digits in the largest line number of *file*, capped to fit *width*."""
    largest = 1
    for line in file.lines:
        for number in (line.old, line.new):
            if number is not None:
                largest = max(largest, number)
    digits = len(str(largest))
    # 2·digits + 4 columns of gutter, and at least one column of content.
    room = max(1, (width - 5) // 2)
    return max(1, min(digits, room))


def _content_style(token: str | None, kind: str, emphasis: bool) -> Style:
    """The style of one run of a diff line's content."""
    # The design's ``diffContext`` is SGR-2 dim: a context line is there for
    # orientation, and the change is what the eye should find.
    foreground = {"comment": "subtle", "string": "info"}.get(
        token or "", "muted" if kind == "ctx" else "text"
    )
    background = {"add": "diff_add_bg", "del": "diff_del_bg"}.get(kind)
    if emphasis:
        word = "diff_add_word_bg" if kind == "add" else "diff_del_word_bg"
        if _has_colour(word):
            background = word
        else:
            # No diff backgrounds in this theme (ANSI, NO_COLOR): emphasis is
            # carried by underline, the design's own colourless rule (§6.3).
            return style(foreground, background=background) + Style(underline=True)
    return style(foreground, background=background)


def _content_runs(
    line: _Line, tokens: list[str | None], start: int, end: int
) -> list[tuple[str, Style]]:
    """The styled runs of ``line.text[start:end]``."""
    runs: list[tuple[str, Style]] = []
    index = start
    while index < end:
        token = tokens[index] if index < len(tokens) else None
        emphasis = any(a <= index < b for a, b in line.emphasis)
        cursor = index + 1
        while cursor < end:
            same_token = (tokens[cursor] if cursor < len(tokens) else None) == token
            same_emphasis = any(a <= cursor < b for a, b in line.emphasis) == emphasis
            if not (same_token and same_emphasis):
                break
            cursor += 1
        runs.append(
            (line.text[index:cursor], _content_style(token, line.kind, emphasis))
        )
        index = cursor
    return runs


def _gutter(line: _Line, digits: int) -> str:
    """`` 15 16  `` — the two number columns plus the separator, never a marker."""
    old = "" if line.old is None else str(line.old)
    new = "" if line.new is None else str(line.new)
    return f"{old:>{digits}} {new:>{digits}} "


@part("diff.line")
def _marked_row(line: _Line, digits: int, width: int, extension: str = "") -> list[Text]:
    """One added, removed or context line, wrapped, with its numbers and band."""
    marker = {"add": "+", "del": "-"}.get(line.kind, " ")
    background = {"add": "diff_add_bg", "del": "diff_del_bg"}.get(line.kind)
    marker_style = {
        "add": style("diff_add", background=background),
        "del": style("diff_del", background=background),
    }.get(line.kind, style("muted"))
    band = style("text", background=background) if background else None
    gutter = _gutter(line, digits)
    column = len(gutter) + 2
    content_width = max(1, width - column)
    tokens = _syntax_tokens(line.text, extension)
    rows: list[Text] = []
    for position, (start, end) in enumerate(_chunks(line.text, content_width)):
        row = Text()
        if position == 0:
            row.append(gutter, style=style("muted"))
            row.append(f"{marker} ", style=marker_style)
        else:
            row.append(" " * column)
        for chunk, chunk_style in _content_runs(line, tokens, start, end):
            row.append(chunk, style=chunk_style)
        if band is not None and row.cell_len < width:
            # Fill the band to the right edge so a hunk reads as a solid block.
            row.append(" " * (width - row.cell_len), style=band)
        if row.cell_len > width:  # only when the gutter cannot fit at all
            row.truncate(width, overflow="crop")
        rows.append(row)
    return rows


def _syntax_tokens(text: str, extension: str) -> list[str | None]:
    tokens: list[str | None] = [None] * len(text)
    if not text or not extension:
        return tokens
    for start, end, token in _syntax_spans(text, extension):
        for index in range(start, min(end, len(text))):
            tokens[index] = token
    return tokens


@part("diff.note")
def _plain_rows(text: str, digits: int, width: int, token: str) -> list[Text]:
    """A hunk header or a note: no numbers, dim, wrapped at the content column."""
    column = 2 * digits + 4
    content_width = max(1, width - column)
    rows: list[Text] = []
    for start, end in _chunks(text, content_width):
        row = Text(" " * column)
        row.append(text[start:end], style=style(token))
        if row.cell_len > width:
            row.truncate(width, overflow="crop")
        rows.append(row)
    return rows


@part("diff.header")
def _header_row(path: str, width: int, *, untracked: bool = False) -> list[Text]:
    """``◆ src/agt/tui/diff.py`` — the three raw header lines collapsed into one.

    An *untracked* file carries the word ``untracked`` after its path, as the
    reference's ``notes.txt untracked`` row does (STANCE-08). The badge is drawn
    from data the daemon sent (``DiffResult.files``), never guessed from
    ``new file mode`` — a *staged* new file also has that header, and calling it
    untracked would be a lie about the index.
    """
    glyph = f"{glyphs().diamond} "
    mark = cell_len(glyph)
    badge = f" {UNTRACKED_BADGE}" if untracked else ""
    # A badge is not worth losing the path to: on a very narrow row the path is
    # the only thing that identifies the file, so the badge is dropped instead.
    if badge and mark + cell_len(badge) + _MIN_PATH_CELLS > width:
        badge = ""
    badge_width = cell_len(badge)
    # The glyph sits on the first row only; continuations are indented past it,
    # so the path keeps its own measure and no row overruns the width.
    body_width = max(1, width - mark - badge_width)
    chunks = _chunks(path, body_width)
    rows: list[Text] = []
    for position, (start, end) in enumerate(chunks):
        row = Text()
        row.append(glyph if position == 0 else " " * mark, style=style("muted", bold=True))
        row.append(path[start:end], style=style("muted", bold=True))
        if badge and position == len(chunks) - 1:
            row.append(badge, style=style("subtle"))
        if row.cell_len > width:
            row.truncate(width, overflow="crop")
        rows.append(row)
    return rows


@part("diff.file")
def _file_rows(file: _File, width: int, *, untracked: bool = False) -> list[Text]:
    """One file's header, hunks and numbered lines, in order."""
    digits = _number_width(file, width)
    rows: list[Text] = []
    if file.path:
        rows.extend(_header_row(file.path, width, untracked=untracked))
    extension = file.extension
    for line in file.lines:
        if line.kind in ("add", "del", "ctx"):
            # Syntax colour is chosen by the *file's* extension, so the row
            # builder can do it inline; most lines have no token and pay only
            # the scanner's single pass.
            rows.extend(_marked_row(line, digits, width, extension))
        elif line.kind == "hunk":
            rows.extend(_plain_rows(line.text, digits, width, "muted"))
        else:
            rows.extend(_plain_rows(line.text, digits, width, "subtle"))
    return rows


@part("diff.rows")
def render_diff(text: str, width: int, *, untracked: Iterable[str] = ()) -> list[Text]:
    """Render unified diff *text* as styled rows of at most *width* cells.

    *untracked* is the set of paths the daemon reported as untracked
    (``workspace.diff``'s ``files[].untracked``); each such file's header row
    gains the ``untracked`` badge. It is a keyword with an empty default because
    most callers draw a diff they have no metadata for (a tool result), and a
    renderer must not invent a badge it was not told about.

    Returns ``[]`` for an empty diff: the caller owns its empty state (the
    workspace page prints ``" select a worktree to see its diff"``), and a
    renderer that invented a sentence would put it in the wrong voice.
    """
    width = max(1, int(width))
    if not text or not text.strip():
        return []
    flagged = set(untracked or ())
    # The diff came from the daemon, so it is untrusted like any other daemon
    # string (TERM-25): ESC sequences go, `\r` is simulated, tabs are expanded
    # and a pathological line is cut before it reaches a row.
    rows: list[Text] = []
    files = _parse(sanitize(text))
    for position, file in enumerate(files):
        _emphasise(file)
        if position:
            rows.append(Text(""))
        rows.extend(_file_rows(file, width, untracked=file.path in flagged))
    most = max(1, limit("diff.max_rows", MAX_ROWS))
    if len(rows) > most:
        hidden = len(rows) - most
        rows = rows[:most]
        note = Text(f" {glyphs().ellipsis} {hidden} more lines", style=style("muted"))
        if note.cell_len > width:
            note.truncate(width, overflow="crop")
        rows.append(note)
    return rows


def is_unified_diff(text: str) -> bool:
    """Whether *text* looks like the output of ``git diff``.

    True for a ``diff --git`` line, an ``@@ … @@`` hunk header, or a ``---``
    line immediately followed by ``+++`` — the three shapes that no ordinary
    file listing or log produces. Callers use this to decide whether to render
    a runtime reply as a diff instead of as plain lines.
    """
    if not text:
        return False
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if _DIFF_GIT.match(line) or _HUNK.match(line):
            return True
        if (
            line.startswith("--- ")
            and index + 1 < len(lines)
            and lines[index + 1].startswith("+++ ")
        ):
            return True
    return False
