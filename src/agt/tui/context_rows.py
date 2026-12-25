"""The ``/context`` block (SESS-12): Claude Code's ``Context usage`` grid.

The shape is the reference's (``cc-parity/captures/tui/28-context-command.txt``)::

    ⎿ Context usage
      ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁
      … ten rows of twenty cells …
      ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛁ ⛀ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶  Context Usage
      gpt-6-luna  22.2k/200k tokens (11.1%)

      Estimated tokens by category
      ⛁ System prompt: 1.6k tokens (0.8%)
      ⛁ System tools: 2.6k tokens (1.3%)
      ⛁ Memory: 400 tokens (0.2%)
      ⛁ Messages: 12.1k tokens (6.1%)
      ⛶ Free space: 183.3k tokens (91.7%)
      ⛝ Autocompact buffer: 20k tokens (10%)
      Auto-compact window: 90% of 200k tokens (source: config [model] autocompact_threshold)
      Auto-compaction is off: agt has no automatic compaction; /compact [keep] is manual

Two rules govern every row, and both are the repo's ground rules (ARCH-04):

* **A number the daemon does not report is omitted, never rendered as zero.** A
  category missing from ``report["categories"]`` produces no row at all — not
  ``Memory: 0 tokens``, which would read as "you have no memory files" when the
  truth is "this daemon does not measure it". The same holds for ``free`` and
  ``autocompact``: absent key, absent row.
* **What the daemon cannot measure is *named*, not hidden.** ``unaccounted`` is
  part of the report, and its rows are drawn dimmed under
  ``Not accounted for`` with the daemon's own reason, so a reader can see the
  shape of the gap instead of mistaking it for an empty category.

The module is Textual-free: :func:`context_rows` returns ``list[Text]``, so the
anatomy is testable at any width without a terminal and the screen in
:mod:`agt.tui.components.context_dialog` has nothing left to get wrong. The row
helpers come from :mod:`agt.tui.status_rows` rather than being copied: the two
surfaces must agree on the two-cell indent, the label column and the wrap width,
and two implementations would drift.
"""

from __future__ import annotations

import re

from rich.text import Text

from agt.plugins import points, registry
from agt.tui.formatters import compact_token_count
from agt.tui.parts import (
    Section,
    as_rows,
    declare_limit,
    limit,
    lookup,
    part,
    report_point,
    sections,
)
from agt.tui.parts import report as report_failure
from agt.tui.sanitize import sanitize

# The row helpers are imported from ``status_rows`` rather than copied: the two
# dialogs must agree on the two-cell indent, the label column and the wrap width,
# and a second implementation would drift from the first. They are private there
# because the *tabs* are its public surface, not because they may not be shared.
from agt.tui.status_rows import INDENT, _field, _heading, _plain
from agt.tui.theme import glyphs, style

__all__ = [
    "CATEGORY_LABELS",
    "CATEGORY_NOTES",
    "CATEGORY_ORDER",
    "COMPACT_SUGGESTION_PCT",
    "GRID_CELLS",
    "GRID_COLUMNS",
    "GRID_ROWS",
    "autocompact_rows",
    "category_rows",
    "context_rows",
    "detail_rows",
    "footer_row",
    "grid_cells",
    "grid_lines",
    "legend_row",
    "model_line",
    "suggestion_row",
    "unaccounted_rows",
]

#: The grid is twenty cells wide and **ten rows deep**, drawn ten rows tall even
#: though the figure was described as 20x10: Claude Code's live `/context` on
#: 2026-12-07 drew 10 rows of 20 cells, with the sidebar text beside rows 1-11.
GRID_COLUMNS = 20
GRID_ROWS = 10
GRID_CELLS = GRID_COLUMNS * GRID_ROWS

#: The gap between the grid's last cell and the sidebar text. Measured from the
#: live 2026-12-07 ``/context`` at 100x32: the cells start at column 5, occupy
#: 40 columns (20 glyphs and the 19 spaces between them), and the sidebar's text
#: starts at column 47 — two spaces past the last cell.
GRID_PAD = "   "

#: What the sidebar beside the grid holds, one entry per row, top to bottom.
SIDEBAR_ROWS = 11


def _sidebar_indent() -> str:
    """The column the sidebar text starts in, for a row past the grid's height.

    Two cells per column (glyph + space) plus the pad, so the tail of a long
    category list stays in the sidebar's column instead of jumping left.
    """
    return _GRID_INDENT + " " * (GRID_COLUMNS * 2 - 1) + GRID_PAD

#: When the block starts suggesting ``/compact``. It sits well below the
#: configured auto-compact threshold (``[model] autocompact_threshold``, 90% by
#: default) so the hint arrives while there is still room to act on it, and it is
#: a *display* threshold only: nothing in this daemon compacts on it (SESS-10), so
#: showing the hint can never change what the session does.
COMPACT_SUGGESTION_PCT = declare_limit("context.suggest_pct", 60.0)

#: The categories the row names, in Claude Code's order, mapped to the words the
#: dialog prints. A category the daemon reports under a name that is not here is
#: still drawn (see :func:`category_rows`), so a future daemon category cannot be
#: swallowed by a stale table.
CATEGORY_LABELS = registry("tui.context.labels", {
    "system prompt": "System prompt",
    "system tools": "System tools",
    "mcp tools": "MCP tools",
    "mcp instructions": "MCP server instructions",
    "custom agents": "Custom agents",
    "memory": "Memory",
    "skills": "Skills",
    "messages": "Messages",
}, "Context category → its label; a new one is listed after agt's own.")

#: The order categories are listed in. It is the reference's order; agt's own
#: measurable additions (``memory``) sit where the reference puts its file lists.
CATEGORY_ORDER: tuple[str, ...] = (
    "system prompt",
    "system tools",
    "mcp tools",
    "mcp instructions",
    "custom agents",
    "memory",
    "skills",
    "messages",
)

#: One line per category for the detail section — what the number *is*, in the
#: terms a user can act on. The notes describe where the text comes from, so
#: "System prompt: 1.6k tokens" is not mistaken for a fixed cost.
CATEGORY_NOTES = registry("tui.context.notes", {
    "system prompt": "the base prompt, plus an agent definition's body and the skills index when present",
    "system tools": "every tool's description and JSON schema, sent with the request",
    "mcp tools": "tools an MCP server injects (agt has no MCP client)",
    "mcp instructions": "instructions an MCP server injects (agt has no MCP client)",
    "custom agents": "agent definitions listed to the model (agt lists none)",
    "memory": "the instruction files (CLAUDE.md/AGENTS.md chain) and memory files in the prompt",
    "skills": "the skills index in the prompt: one line per model-invocable skill",
    "messages": "the visible conversation items, which the next request resends",
}, "Context category → the note beside it in the details.")

#: A token count with a whole number of thousands: ``200.0k`` → ``200k``. Applied
#: in the count formatter below, because the reference writes ``200k``.
_WHOLE_TENTH = re.compile(r"\.0(?=[kMBT])")

#: A grid cell state to the :class:`~agt.tui.theme.Glyphs` field that draws it.
#: There is no ``buffer`` state: the reserved band is inside ``free`` (nothing
#: compacts automatically, so it is not taken out of the free figure), and it is
#: drawn as one row — ``⛝ Autocompact buffer`` — rather than as cells that would
#: double-count the space the free figure already contains.
_CELL_GLYPHS = {
    "full": "context_full",
    "part": "context_part",
    "free": "context_free",
}

#: A grid cell state to its palette token: used cells carry the accent and free
#: space recedes, so the filled share is what the eye lands on first.
_CELL_TOKENS = {"full": "accent", "part": "accent", "free": "subtle"}


def _label(name: str, default: str) -> str:
    return lookup(CATEGORY_LABELS, name, default, str)


# ── the grid ────────────────────────────────────────────────────────────────


def _cells(fraction: float, count: int) -> list[str]:
    """*count* cell states for a used *fraction* (``0.0``–``1.0``).

    The filled share is made of whole cells plus at most one *part* cell, which
    is what ``⛀`` means: the boundary cell of the used band. The epsilon is
    there because ``0.1 * 200`` is ``20.000000000000004`` in binary floating
    point, and without it a tenth-full grid would draw a part cell it does not
    have.
    """
    fraction = min(1.0, max(0.0, float(fraction)))
    filled = fraction * count
    whole = int(filled)
    cells = ["full"] * whole
    if whole < count and filled - whole > 1e-6:
        cells.append("part")
    cells.extend(["free"] * (count - len(cells)))
    return cells


def grid_cells(fraction: float) -> list[str]:
    """The 200 cell states of the grid for a used *fraction* of the window.

    ``0.0`` is an empty grid, ``1.0`` a full one, and anything between fills
    exactly that share of the cells — the fraction the legend and the percentages
    beside it report, so the picture and the numbers cannot disagree.
    """
    return _cells(fraction, GRID_CELLS)


def _row_of(cells: list[str]) -> Text:
    """One grid row: the cells, each in its own style, separated by a space."""
    g = glyphs()
    row = Text(no_wrap=True, overflow="crop")
    for position, cell in enumerate(cells):
        if position:
            row.append(" ")
        row.append(getattr(g, _CELL_GLYPHS[cell]), style=style(_CELL_TOKENS[cell]))
    return row


#: The grid sits one column deeper than a text row of the block: Claude Code
#: draws ``  ⎿  Context usage`` and then ``     ⛀ ⛁ …``, with the first cell at
#: column 5. Three spaces under the text rows' two, because the cells are the
#: block's picture and the text hangs off its elbow.
_GRID_INDENT = INDENT + "   "


@part("context.grid")
def grid_lines(fraction: float) -> list[Text]:
    """The ten grid rows, indented under the block's elbow."""
    cells = grid_cells(fraction)
    rows: list[Text] = []
    for index in range(GRID_ROWS):
        span = cells[index * GRID_COLUMNS : (index + 1) * GRID_COLUMNS]
        row = Text(_GRID_INDENT)
        row.append_text(_row_of(span))
        rows.append(row)
    return rows


@part("context.sidebar")
def sidebar_rows(report: dict) -> list[Text]:
    """The text beside the grid, one row per :data:`SIDEBAR_ROWS`.

    Claude Code's live ``/context`` (2026-12-07) puts everything a reader needs
    *beside* the grid rather than under it::

        ⛀ ⛁ ⛀ ⛀ ⛁ ⛁ ⛶ … ⛶   gpt-6-luna
        ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ … ⛶   20.6k/1m tokens (2%)
        ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ … ⛶
        ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ … ⛶   Estimated tokens by category
        ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ ⛶ … ⛶   ⛁ System prompt: 1.8k (0.2%)
        …
        ⛶ ⛶ ⛶ ⛶ ⛶ ⛝ ⛝ … ⛝   ⛶ Free space: 946.4k (95%)
                                  ⛝ Autocompact buffer: 33k (3%)

    agt stacked the same information below the grid, which made the block twice
    as tall and put the number far from the picture it describes. The count
    line and the free-space row are transparent (drawn with no fill glyph) —
    which is why the free-space row has no ``⛁``/``⛀`` beside it in the capture.

    A row that has nothing to say is empty rather than filled with a
    placeholder, so a report without categories leaves row 4 blank.
    """
    rows: list[Text] = []
    window = int(report.get("window") or 0)
    used = int(report.get("used") or 0)
    model = sanitize(str(report.get("model") or "").strip())

    # 1: the model name.
    head = Text()
    if model:
        head.append(model, style=style("text", bold=True))
    rows.append(head)

    # 2: ``20.6k/1m tokens (2%)``.
    count = Text()
    if window:
        count.append(f"{_tokens(used)}/{_tokens(window)} tokens", style=style("text"))
        pct = report.get("pct")
        if pct is None and window:
            pct = used / window * 100.0
        if pct is not None:
            count.append(f" ({_number(pct)}%)", style=style("text"))
    rows.append(count)

    # 3: blank.
    rows.append(Text(""))

    # 4: the heading, then one row per non-empty category, then free space and
    # the autocompact buffer. Claude Code's labels and glyphs: ``⛶ Free
    # space`` is a *free* cell (not a partly used one) and the buffer is the
    # reserved-band glyph (``⛝``). Both are capitalised — they open the row.
    rows.append(Text("Estimated tokens by category", style=style("text")))
    for _name, value, label, glyph in _sidebar_categories(report):
        line = Text()
        line.append(f"{glyph} ", style=style("muted"))
        line.append(f"{label}: {_tokens(value)}", style=style("text"))
        share = _share(value, window)
        if share:
            line.append(f" ({share})", style=style("subtle"))
        rows.append(line)

    while len(rows) < SIDEBAR_ROWS:
        rows.append(Text(""))
    return rows


def _category_items(report: dict) -> list[tuple[str, int]]:
    """The categories to draw, in :data:`CATEGORY_ORDER` then any extras."""
    categories = report.get("categories") or {}
    seen: list[tuple[str, int]] = []
    for name in CATEGORY_ORDER:
        if name in categories:
            seen.append((name, int(categories[name] or 0)))
    for name, value in categories.items():
        if name not in CATEGORY_ORDER:
            seen.append((name, int(value or 0)))
    return seen


def _sidebar_categories(report: dict) -> list[tuple[str, int, str, str]]:
    """``(key, tokens, label, glyph)`` for every non-empty row of the sidebar.

    The measured categories keep their own order and their own labels; the two
    threshold rows come last, because they are about space the request does not
    use rather than about content in it.
    """
    g = glyphs()
    window = int(report.get("window") or 0)
    out: list[tuple[str, int, str, str]] = []
    for name, value in _category_items(report):
        if not value:
            continue
        out.append((name, value, _label(name, name), _fill_glyph(value, window)))
    free = report.get("free")
    if free is not None and int(free) > 0:
        out.append(("free", int(free), "Free space", g.context_free))
    buffer = report.get("buffer")
    if buffer is not None and int(buffer) > 0:
        out.append(("buffer", int(buffer), "Autocompact buffer", g.context_buffer))
    return out


def _fill_glyph(value: int, window: int) -> str:
    """``⛁`` full, ``⛀`` part full — the same encoding as the grid."""
    if not window:
        return glyphs().context_free
    share = value / window
    if share >= 0.7:
        return glyphs().context_full
    if share > 0:
        return glyphs().context_part
    return glyphs().context_free


def legend_row(fraction: float) -> Text:
    """``⛁ … ⛶  Context Usage`` — one grid row of cells, then the block's title.

    The legend is the same encoding as the grid above it, not a key to it: a
    reader who has one look at the twenty cells knows the fill percentage before
    reading the number on the next line.
    """
    row = Text(INDENT)
    row.append_text(_row_of(_cells(fraction, GRID_COLUMNS)))
    row.append("  ")
    row.append("Context Usage", style=style("text", bold=True))
    return row


def model_line(report: dict) -> Text | None:
    """``gpt-6-luna  22.2k/200k tokens (11.1%)`` — what the grid is filling.

    ``None`` when the daemon reported no window: a fraction over an unknown
    denominator is not a percentage, and inventing one would put a wrong number
    on the most-read row of the block.
    """
    window = int(report.get("window") or 0)
    if not window:
        return None
    used = int(report.get("used") or 0)
    row = Text(INDENT)
    # A model name is daemon text like any other: sanitised before it reaches a
    # row (TERM-25), because a gateway can name a model anything.
    model = sanitize(str(report.get("model") or "").strip())
    if model:
        row.append(model, style=style("text", bold=True))
        row.append("  ")
    row.append(f"{_tokens(used)}/{_tokens(window)} tokens")
    pct = report.get("pct")
    if pct is not None:
        row.append(f" ({_number(pct)}%)")
    return row


# ── the rows ────────────────────────────────────────────────────────────────


def _number(value: object) -> str:
    """``11.1`` → ``11.1``, ``94.0`` → ``94``: never ``94.0%`` in a row."""
    return f"{float(value):g}" if isinstance(value, (int, float)) else str(value)


def _tokens(count: int) -> str:
    """A token count as the reference writes it: ``1.6k``, ``200k``, ``1M``.

    :func:`agt.tui.formatters.compact_token_count` keeps a trailing ``.0`` on
    values below a megabyte (``200.0k``); the grid's own line reads ``200k`` in
    every capture, and a whole number printed with a dropped tenth is not a
    different value, so the ``.0`` goes here rather than in the shared formatter
    (whose other callers print ``200.0k`` today and would change with it).
    """
    return _WHOLE_TENTH.sub("", compact_token_count(count))


@part("context.share", "text")
def _share(tokens: int, window: int) -> str:
    """One category's share of the window, the way the reference writes it.

    The smallest non-zero share is ``<0.1%`` — never ``0%``, which would say the
    category is free when it merely rounds away.
    """
    if not window:
        return ""
    pct = 100.0 * tokens / window
    if pct <= 0:
        return "0%"
    if pct < 0.05:
        return "<0.1%"
    return f"{round(pct, 1):g}%"


def _ordered(categories: dict) -> list[str]:
    """The reported category names in the reference's order, unknown ones last.

    A name the table does not know still gets a row: it is a number the daemon
    measured, and dropping it would make the rows stop adding up to ``used``.
    """
    known = [name for name in CATEGORY_ORDER if name in categories]
    extra = sorted(name for name in categories if name not in CATEGORY_ORDER)
    return known + extra


def category_rows(report: dict) -> list[Text]:
    """``⛁ <name>: <tokens> tokens (<pct>%)`` for every category, then free/buffer.

    A category whose count is zero is *omitted*: the daemon measures it and found
    nothing, so a row saying ``0 tokens`` would be noise on every session that has
    no such content — and worse, it would look identical to the unmeasured case
    the ``unaccounted`` block exists to distinguish.
    """
    categories = report.get("categories") or {}
    window = int(report.get("window") or 0)
    g = glyphs()
    rows: list[Text] = []
    for name in _ordered(categories):
        tokens = int(categories.get(name) or 0)
        if tokens <= 0:
            continue
        label = _label(name, name.replace("_", " ").capitalize())
        share = _share(tokens, window)
        row = Text(INDENT)
        row.append(g.context_full, style=style("accent"))
        row.append(f" {label}: ")
        row.append(f"{_tokens(tokens)} tokens", style=style("text"))
        if share:
            row.append(f" ({share})")
        rows.append(row)

    free = report.get("free")
    if free is not None:
        row = Text(INDENT)
        row.append(g.context_free, style=style("subtle"))
        row.append(" Free space: ")
        row.append(f"{_tokens(int(free))} tokens", style=style("text"))
        share = _share(int(free), window)
        if share:
            row.append(f" ({share})")
        rows.append(row)

    buffer = report.get("buffer")
    # The buffer row is dim, as the reference draws it: it is space the
    # threshold *reserves*, not tokens in the request.
    if buffer is not None and int(buffer) > 0:
        row = Text(INDENT)
        row.append(g.context_buffer, style=style("info"))
        row.append(" Autocompact buffer: ", style=style("muted"))
        row.append(f"{_tokens(int(buffer))} tokens", style=style("muted"))
        share = _share(int(buffer), window)
        if share:
            row.append(f" ({share})", style=style("muted"))
        rows.append(row)
    return rows


def autocompact_rows(report: dict, width: int = 80) -> list[Text]:
    """``Auto-compact window: … (source: …)`` and, when off, why.

    Both lines exist only when the daemon answered with an ``autocompact``
    report: a daemon that does not describe its compaction cannot be described
    by this client, and a guessed threshold would be advice about a policy nobody
    is running.
    """
    autocompact = report.get("autocompact")
    if not isinstance(autocompact, dict):
        return []
    window = int(report.get("window") or 0)
    rows: list[Text] = []
    setting_report = report.get("autocompact_setting")
    setting_report = setting_report if isinstance(setting_report, dict) else {}
    tokens = setting_report.get("tokens")
    if tokens and window:
        # A token count, not a percentage: a session may set its own window
        # (CMD-12), and ``150k of 200k`` says what was recorded where ``75%``
        # would hide which number the trigger will use.
        setting = f"{_tokens(int(tokens))} of {_tokens(window)} tokens"
        source = str(setting_report.get("source") or "model")
        origin = "session" if source == "session" else "config [model] autocompact_threshold"
        rows.append(_field("Auto-compact window", f"{setting} (source: {origin})", width))
    if autocompact.get("enabled") is False:
        reason = str(autocompact.get("reason") or "no automatic compaction")
        rows.append(_plain(f"Auto-compaction is off: {reason}", width, token="subtle"))
    return rows


def suggestion_row(report: dict, width: int = 80) -> Text | None:
    """The ``/compact`` hint, once the window is :data:`COMPACT_SUGGESTION_PCT` full.

    ``/compact`` here *truncates*: older turns are dropped, not summarised (SESS-11),
    so the hint says what it costs instead of promising a summary the daemon
    cannot produce.
    """
    pct = report.get("pct")
    if pct is None:
        return None
    try:
        pct_value = float(pct)
    except (TypeError, ValueError):
        return None
    if pct_value <= limit("context.suggest_pct", COMPACT_SUGGESTION_PCT):
        return None
    return _plain(
        f"Context is {_number(pct_value)}% full · /compact drops older turns to free "
        "space; it does not summarise them",
        width,
        token="warning",
    )


def detail_rows(report: dict, width: int, *, expanded: bool = False) -> list[Text]:
    """The detail section: each measured category, its tokens and a one-line note.

    ``memory`` additionally lists the files it includes, one row each — those are
    the only rows a user can act on by editing something — and collapses to a
    count line with ``/context all to expand`` when *expanded* is false, which is
    the reference's own split between the summary and the full report.
    """
    categories = report.get("categories") or {}
    if not categories:
        return []
    rows: list[Text] = [_heading("Details", width)]
    for name in _ordered(categories):
        tokens = int(categories.get(name) or 0)
        if tokens <= 0:
            continue
        label = _label(name, name.replace("_", " ").capitalize())
        note = lookup(CATEGORY_NOTES, name, "measured by this daemon", str)
        rows.append(_field(label, f"{_tokens(tokens)} tokens · {note}", width))
        if name == "memory":
            rows.extend(_memory_file_rows(report, width, expanded=expanded))
    return rows


def _memory_file_rows(report: dict, width: int, *, expanded: bool) -> list[Text]:
    """The memory/instruction files behind the ``memory`` number."""
    files = report.get("memory_files")
    if not files:
        return []
    if not expanded:
        return [
            _plain(
                f"{len(files)} instruction/memory file(s) · /context all to list them",
                width,
                token="subtle",
            )
        ]
    rows: list[Text] = []
    for entry in files:
        path = str(entry.get("path") or "")
        tokens = int(entry.get("tokens") or 0)
        rows.append(_field(path, f"{_tokens(tokens)} tokens", width, token="muted"))
    return rows


def unaccounted_rows(report: dict, width: int) -> list[Text]:
    """``Not accounted for`` — the daemon's own list of what it cannot measure.

    This block is the reason the category rows may be trusted: what is missing
    from the grid is named here with its reason, so an absent ``MCP tools`` row
    reads as "agt has no MCP client" rather than as "you have no MCP tools".
    """
    entries = report.get("unaccounted")
    if not entries:
        return []
    rows: list[Text] = [_heading("Not accounted for", width)]
    for entry in entries:
        name = str(entry.get("name") or "")
        reason = str(entry.get("reason") or "")
        if not name:
            continue
        rows.append(_plain(f"{name}: {reason}" if reason else name, width, token="subtle"))
    return rows


# ── the whole block ─────────────────────────────────────────────────────────


REPORT = points.declare(
    "tui.context.report", "filter", "The daemon's context report before /context draws it."
)


def context_rows(report: dict | None, width: int, *, expanded: bool = False) -> list[Text]:
    """The whole ``/context`` block, in reading order.

    ``report`` is ``none``/empty when the daemon did not answer, and the block
    then says so in one muted line instead of drawing an empty grid — an empty
    grid is a *claim* about the session, and a missing answer is not one.
    """
    if points.has("filter", REPORT):
        try:
            changed = points.apply(REPORT, report)
            if changed is not None and not isinstance(changed, dict):
                raise TypeError("expected a report")
            report = changed
        except Exception as exc:
            report_point(REPORT, exc)
    if not report or not report.get("window"):
        return [
            _plain(
                "The daemon did not report context usage, so there is no grid to draw.",
                width,
                token="muted",
            )
        ]

    rows: list[Text] = []
    for name, section in sections(SECTIONS):
        try:
            drawn = as_rows(section.render(report, width, expanded=expanded) or [], width)
        except Exception as exc:
            own = _OWN_SECTIONS.get(name)
            if section is own:
                raise
            report_failure(SECTIONS, name, exc)
            drawn = own.render(report, width, expanded=expanded) if own else []
        # A blank row before each block but the first, except where the block
        # belongs to the one above it.
        if drawn and rows and name != "autocompact":
            rows.append(Text(""))
        rows.extend(drawn)
    return rows


def _usage_rows(report: dict, width: int, *, expanded: bool) -> list[Text]:
    """The heading, then the grid with its sidebar."""
    window = int(report.get("window") or 0)
    used = int(report.get("used") or 0)
    fraction = min(1.0, used / window) if window else 0.0

    rows: list[Text] = []
    header = Text(INDENT)
    header.append(glyphs().elbow, style=style("muted"))
    # Claude Code writes ``⎿`` then a *non-breaking* space here (the live
    # capture's ``'  ⎿\\xa0Context usage'``), which is why its heading sits one
    # column further right than every other ``⎿`` row of the block.
    header.append("\u00a0Context usage", style=style("text", bold=True))
    rows.append(header)
    # The grid and its sidebar are one block: the text sits *beside* the cells,
    # not under them, which is how Claude Code draws it and what keeps the
    # number next to the picture it describes (see sidebar_rows).
    grid = grid_lines(fraction)
    aside = sidebar_rows(report)
    for index, line in enumerate(grid):
        row = Text()
        row.append_text(line)
        if index < len(aside):
            row.append(GRID_PAD)
            row.append_text(aside[index])
        rows.append(row)
    # The sidebar's tail (a report with more categories than grid rows) still
    # belongs in the block, aligned under the text rather than floating left.
    for rest in aside[len(grid) :]:
        if rest.plain.strip():
            rows.append(Text(_sidebar_indent()) + rest)
    return rows


def _suggestion_rows(report: dict, width: int, *, expanded: bool) -> list[Text]:
    hint = suggestion_row(report, width)
    return [hint] if hint is not None else []


_OWN_SECTIONS: dict[str, Section] = {
    "usage": Section(0, _usage_rows),
    "suggestion": Section(10, _suggestion_rows),
    # The autocompact line sits *under* the block, not in its sidebar: Claude
    # Code draws ``Auto-compact window:  1m tokens (default for an unrecognized
    # model)`` as its own paragraph after the grid's last row.
    "autocompact": Section(20, lambda report, width, *, expanded: autocompact_rows(report, width)),
    "details": Section(30, detail_rows),
    "unaccounted": Section(40, lambda report, width, *, expanded: unaccounted_rows(report, width)),
    "footer": Section(50, lambda report, width, *, expanded: [footer_row(expanded)]),
}
SECTIONS = registry(
    "tui.context.sections",
    _OWN_SECTIONS,
    "Blocks of /context → Section(order, fn(report, width, *, expanded) -> rows).",
)


@part("context.footer", "row")
def footer_row(expanded: bool) -> Text:
    """``a to collapse/expand · r to refresh · Esc to close``.

    The same shape as the settings dialog's footer (keys in the accent style,
    their meanings muted), because the two surfaces are opened the same way and a
    user should not have to learn a second key convention. ``a`` names what the
    *next* press does, so the row never lies about the current state.
    """
    g = glyphs()
    row = Text(INDENT)
    verb = "to collapse" if expanded else "to expand the details"
    row.append("a", style=style("accent", bold=True))
    row.append(f" {verb} ", style=style("muted"))
    row.append(g.sep, style=style("subtle"))
    row.append(" r", style=style("accent", bold=True))
    row.append(" to refresh ", style=style("muted"))
    row.append(g.sep, style=style("subtle"))
    row.append(" Esc", style=style("accent", bold=True))
    row.append(" to close", style=style("muted"))
    return row
