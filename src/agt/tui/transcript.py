"""The transcript: the conversation, drawn the way OpenCode draws it.

A turn is four things, and nothing else::

    ┃
    ┃  explain what this repo does in one line
    ┃

     + 6 commands, 7 thoughts

     /tmp/craft-rewrite (the craft workspace) is a multi-client, session-oriented AI coding-agent platform —
     a persistent daemon-hosted agent runtime controlled by TUI, web, CLI, IDE, and API clients, with
     resumable sessions and local/remote execution.

     main · gpt-6-luna · 22.8s · 123.8 tok/s

Visual contract
---------------
* **User message** — echoed inside the composer's heavy ``┃`` bars, with a blank
  bar row above and below. No tint, no box: the reference repeats the prompt in
  exactly the shape it was typed in. A message longer than
  :data:`USER_BAND_LINES` keeps the first four lines and ends with
  ``[+N more lines]`` in ``muted``.
* **Collapsed tool run** — a run of tool calls is *not* expanded into one row
  per call. It becomes a single summary line, ``+ 6 commands, 7 thoughts``, in
  ``muted`` at the answer's indent; the count is what a reader wants and the
  individual rows are noise. ``thoughts`` is omitted when the runtime reports
  none, and the whole line is omitted when there were no tool calls at all.
* **Assistant answer** — plain wrapped text at :data:`INDENT` columns, never
  cut, with no header above it.
* **Assistant metadata footer** — one dim row under an answer:
  ``Build · model · 22.8s · 123.8 tok/s``. The first field names who answered
  (the mode, then the agent name), then the model, the elapsed time and the
  generation rate. Any field the runtime does not know is left out rather than
  shown as a placeholder.
* **Notice** — always an :class:`agt.tui.notice.Notice`, so errors, warnings,
  info and success read the same everywhere in the TUI.

Every colour is a theme token and every non-ASCII character a
:func:`agt.tui.theme.glyphs` glyph, resolved at render time, so a theme change
restyles history too. There is no Textual dependency here: the module produces
lists of :class:`rich.text.Text` and can be unit-tested or embedded anywhere.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from rich.cells import cell_len, split_graphemes
from rich.console import Console
from rich.text import Text

from agt.plugins import points, registry
from agt.tui.animation import flash_token, spinner_frame, tool_marker
from agt.tui.formatters import compact_duration, middle_truncate, short_model, wrap_display_text
from agt.tui.markdown import markdown_rows
from agt.tui.notice import Notice, Severity, severity_of
from agt.tui.parts import (
    as_rows,
    declare_limit,
    entries,
    filter_rows,
    guarded,
    layered,
    limit,
    lookup,
    part,
    report,
    report_point,
)
from agt.tui.sanitize import sanitize, sanitize_tree
from agt.tui.theme import glyphs, style

__all__ = [
    "INDENT",
    "RUNNING_VERBS",
    "TURN_VERBS",
    "Transcript",
    "TranscriptEntry",
    "assistant_metadata",
    "queued_rows",
    "running_verb",
    "sticky_prompt_row",
    "summary_row",
    "tool_row",
    "turn_summary",
    "turn_verb",
    "user_band",
]

#: A user message with more lines than this is condensed.
USER_BAND_LINES = declare_limit("user.max_lines", 12)
#: How many of a condensed message's lines stay.
_USER_KEEP_LINES = declare_limit("user.keep_lines", 4)
#: The most result rows one tool call expands to.
OUTPUT_ROWS = declare_limit("tool.output_rows", 6)

#: How many lines of a file's own content a finished change draws before the
#: ``     … +N lines`` row. Ten, from the live 2026-12-07 ``Write`` of a 15-line
#: file, which showed lines 1-10 and then ``     … +5 lines``; the stored
#: captures agree on the wording (``     … +6 lines`` in
#: ``tui/20-bash-long-running.txt``). The other payload rows keep
#: :data:`OUTPUT_ROWS`.
DIFF_ROWS = declare_limit("tool.diff_rows", 10)

#: The left margin of a diff row: Claude Code draws its lines at five columns
#: (``'      1 def hello():'``), which is one past the ``⎿`` row's four.
DIFF_GUTTER = declare_limit("tool.diff_gutter", 5)
#: The columns between a heavy bar and the text it fences.
BAR_GAP = 2
#: How far an answer's *content* sits from the pane's left edge, and how far
#: its continuation rows sit when it wraps.
#:
#: Claude Code marks an answer with ``●`` in column 0 and puts the prose at
#: column 2 (``captures/tui/06-first-exchange.txt``: ``● Four lines received.``,
#: and the tool rows under it at ``  `` as well). That marker is what makes a
#: transcript readable while scrolling: the eye finds the answer, and the
#: closing ``✻ Worked for 10s`` sits in the same column as the answer's own
#: rows so the turn reads as one block. Drawing the prose at column 3 with no
#: mark — which is what agt did — produced a flush-left wall of text where the
#: user could not tell their own prompt from the reply or the reply from the
#: closing line.
INDENT = declare_limit("answer.indent", 2)

#: Claude Code's rotating verbs for a finished turn, taken from the reference
#: captures rather than invented: every word here appears as
#: ``✻ <Verb> for <duration>`` at least once in
#: ``claude-code-parity/docs/cc-parity/captures/`` (``Lassoed`` and ``Churned``
#: are the most common, ``Cooked`` and ``Cogitated`` the most quoted). ``Noodled``
#: is the owner's own addition from the first-exchange contract.
#:
#: The choice is stable per turn rather than random per frame, so a redraw does
#: not make the same turn claim it did something different.
TURN_VERBS: tuple[str, ...] = (
    "Worked",
    "Cooked",
    "Cogitated",
    "Crunched",
    "Brewed",
    "Baked",
    "Noodled",
    "Lassoed",
    "Churned",
    "Tidepooled",
    "Rustled",
    "Grepped",
    "Combed",
    "Sautéed",
    "Pruned",
    "Bushwhacked",
    "Stitched",
    "Fiddled",
    "Scribbled",
    "Beachcombed",
    "Sleuthed",
    "Soldered",
    "Dowsed",
    "Chiselled",
    "Charted",
    "Calibrated",
)

#: The same verbs as a *running* line shows them: the present participle, so the
#: row reads as work in progress (``Brewing…``) while the closing summary uses
#: the past (``Brewed for 2s``). Both come from one list so the two can never
#: name different work. ``Worked`` has no useful participle (``Working…`` is
#: already the plain one), which is why it is spelled out here. The present-tense
#: forms are the reference's own: ``Burrowing``, ``Zesting``, ``Mulling``,
#: ``Blanching`` and the rest appear in the captures, and where agt's closing
#: verb has no attested participle (``Sautéed`` → ``Sautéing``) the regular form
#: is used rather than a guess at whimsy.
RUNNING_VERBS = registry(
    "tui.verbs",
    {
        "Worked": "Working",
        "Cooked": "Cooking",
        "Cogitated": "Cogitating",
        "Crunched": "Crunching",
        "Brewed": "Brewing",
        "Baked": "Baking",
        "Noodled": "Noodling",
        "Lassoed": "Lassoing",
        "Churned": "Churning",
        "Tidepooled": "Tidepooling",
        "Rustled": "Rustling",
        "Grepped": "Grepping",
        "Combed": "Combing",
        "Sautéed": "Sautéing",
        "Pruned": "Pruning",
        "Bushwhacked": "Bushwhacking",
        "Stitched": "Stitching",
        "Fiddled": "Fiddling",
        "Scribbled": "Scribbling",
        "Beachcombed": "Beachcombing",
        "Sleuthed": "Sleuthing",
        "Soldered": "Soldering",
        "Dowsed": "Dowsing",
        "Chiselled": "Chiselling",
        "Charted": "Charting",
        "Calibrated": "Calibrating",
    },
    "Verb of a finished turn → its participle on the running line.",
)


@part("turn.running_verb", "text")
def running_verb(summary_verb: str) -> str:
    """``Brewed`` → ``Brewing``: the participle the live line shows.

    A verb this table does not know is returned unchanged rather than guessed
    at: a wrong participle (``Cogitateding``) is worse than a plain one, and the
    caller has no better answer available.
    """
    return lookup(RUNNING_VERBS, summary_verb, summary_verb, str)


#: Answers stop growing at this many columns even on a wide terminal, because a
#: 200-column measure is unreadable prose (REND-22). Claude Code caps the same
#: way; terminal width wins when there is less room than this.
MAX_ANSWER_WIDTH = declare_limit("answer.max_width", 100)

#: Tool names whose verb reads better than a title-cased identifier.
_VERBS = registry("tui.tool.verbs", {
    "read": "Read",
    "read_file": "Read",
    "view_file": "Read",
    # Claude Code has no ``Edit`` row: an in-place change is ``● Update(<file>)``
    # (capture 16), which is also the only word that distinguishes it from the
    # whole-file ``● Write(<file>)`` beside it.
    "edit": "Update",
    "edit_file": "Update",
    "write_file": "Write",
    "apply_patch": "Patch",
    "exec": "Bash",
    "bash": "Bash",
    "shell": "Bash",
    "run_command": "Bash",
    "command": "Bash",
    "grep": "Search",
    "search": "Search",
    "search_files": "Search",
    "glob": "Find",
    "find_files": "Find",
    "list_files": "List",
    "ls": "List",
    "web_fetch": "Fetch",
    "web_search": "Search",
    "todo_write": "Plan",
    # The tools that are Claude Code's own rather than a file or a shell. Their
    # rows are the tool's name, bracketed around its argument (REND-16).
    "monitor": "Monitor",
    "skill": "Skill",
    "croncreate": "CronCreate",
    "cron_create": "CronCreate",
    "cronlist": "CronList",
    "cron_delete": "CronDelete",
    "task": "Task",
    "askuserquestion": "AskUserQuestion",
}, "Tool name (as called, or lower case) → the verb its row shows.")


@dataclass(frozen=True)
class ToolTraits:
    """How the rows of one verb are drawn, and what a collapsed run calls them."""

    #: ``Bash(make test)`` rather than ``Read calc.py``.
    bracket: bool = False
    #: A numbered diff under the call, for a file change.
    diff: bool = False
    #: Which clause of the collapsed summary counts it (``tui.tool.groups``).
    group: str = "commands"
    #: ``False`` keeps the call's own row on screen in the collapsed view.
    collapse: bool = True


#: Which tools hang their argument in brackets, Claude Code style —
#: ``● Bash(make test)``, ``● Update(calc.py)``, ``● Write(scratch.txt)`` — and
#: which keep the plain ``● Read calc.py`` form. Claude Code brackets a *command*
#: or a *path it will change*, because those are what the reader needs to judge;
#: a read's path is already in the sentence.
_BRACKET_VERBS = frozenset(
    {"Bash", "Update", "Write", "Monitor", "Skill", "CronCreate", "CronDelete", "Task"}
)

#: Tools whose file changes are worth a numbered diff under the call. Claude Code
#: shows one for ``Update``/``Write`` (capture 16) and nothing for a read.
_DIFF_VERBS = frozenset({"Update", "Write"})
#: Claude Code's diff context either side of a change.
DIFF_CONTEXT = 3

#: Which tool verbs count as reading and writing a file, so the collapsed run's
#: summary can say ``read 3 files and wrote 1 file`` instead of only counting
#: calls (Claude Code describes what a turn did, not how often it called out).
_READ_VERBS = frozenset({"Read", "Search", "Find", "Fetch"})
#: A listing is its own clause in Claude Code: ``  Listed 1 directory`` is what
#: a run of ``ls``/``find``-a-directory calls collapses to, measured live
#: 2026-12-07. agt counted it as a read, so the row said ``read 1 file`` about a
#: call that read nothing.
_LIST_VERBS = frozenset({"List"})
#: What the focus view keeps: the user's prompts, the agent's answers and the
#: divider headers that say which agent spoke (TERM-10).
FOCUS_KINDS = registry(
    "tui.focus.kinds", {"user": True, "agent": True, "header": True}, "Row kinds the focus view keeps."
)
_WRITE_VERBS = frozenset({"Edit", "Update", "Write", "Patch"})
#: A delegated call is its own clause: ``Task`` runs no shell command, so the
#: collapsed row must not say it "ran 1 shell command" (measured in the TUI).
_AGENT_VERBS = frozenset({"Task"})

_GROUP_OF = {
    **dict.fromkeys(_READ_VERBS, "reads"),
    **dict.fromkeys(_LIST_VERBS, "listings"),
    **dict.fromkeys(_WRITE_VERBS, "writes"),
    **dict.fromkeys(_AGENT_VERBS, "agents"),
}

TOOL_TRAITS = registry(
    "tui.tool.traits",
    {
        verb: ToolTraits(verb in _BRACKET_VERBS, verb in _DIFF_VERBS, _GROUP_OF.get(verb, "commands"))
        for verb in sorted(_BRACKET_VERBS | _DIFF_VERBS | set(_GROUP_OF))
    },
    "Verb → ToolTraits. A verb that is not listed counts as a command and wears no brackets.",
)
_PLAIN_TOOL = ToolTraits()

#: The clauses of a collapsed run, in the order they are read out: a word before
#: the count, then the noun for one and for several.
TOOL_GROUPS = registry(
    "tui.tool.groups",
    {
        "reads": ("read", "file", "files"),
        # ``  Listed 1 directory`` -- the reference's own clause, in its own
        # order (after reads). A directory listing is not a read: saying
        # ``read 1 file`` about an ``ls`` was wrong about what happened.
        "listings": ("listed", "directory", "directories"),
        "writes": ("wrote", "file", "files"),
        "thoughts": ("", "thought", "thoughts"),
        "commands": ("ran", "shell command", "shell commands"),
        # A delegated run has its own clause: a ``Task`` call runs no shell
        # command, and the collapsed row said ``Ran 1 shell command`` about a
        # subagent — misreporting the one thing the line is read for.
        "agents": ("ran", "agent", "agents"),
    },
    "Collapsed-run clause → (word before the count, noun for one, noun for several).",
)

#: Whole calls, by tool name, by verb, or ``*`` for every tool. A renderer is
#: ``fn(draw, tool, args, **fields) -> rows``; ``draw`` is agt's own row, taking
#: the same arguments. ``fields`` are :func:`tool_row`'s, plus ``details``.
TOOL_ROWS = registry("tui.tool.rows", {}, "Tool name, verb or * → fn(draw, tool, args, **fields) -> rows.")


# ── small formatting helpers ──────────────────────────────────────────────────


def _traits(tool: str) -> ToolTraits:
    """How *tool*'s rows are drawn: under its verb, or under its own name."""
    key = tool if layered(TOOL_TRAITS, tool) else _verb(tool)
    return lookup(TOOL_TRAITS, key, _PLAIN_TOOL, ToolTraits)


@part("tool.verb", "text")
def _verb(tool: str) -> str:
    """The word that names the action: ``read_file`` → ``Read``, ``my_tool`` → ``My tool``."""
    name = (tool or "").strip()
    if not name:
        return "Tool"
    # Both vocabularies reach this table: the daemon's snake_case names
    # (``edit_file``) and Claude Code's capitalised ones (``Edit``), which is what
    # the tool loop actually calls them. One lookup, so ``Edit`` and ``edit_file``
    # cannot end up as two different verbs in two rows of the same run.
    known = lookup(_VERBS, name, "", str) or lookup(_VERBS, name.lower(), "", str)
    if known:
        return known
    return name.replace("_", " ").replace("-", " ").capitalize()


@part("tool.duration", "text")
def _duration_text(duration_ms: float | None) -> str:
    """``12 ms`` under a second, ``1.2s`` beside it, ``1m 4s`` beyond a minute."""
    if duration_ms is None:
        return ""
    try:
        milliseconds = max(0.0, float(duration_ms))
    except (TypeError, ValueError):
        return ""
    if milliseconds < 1_000:
        return f"{milliseconds:.0f} ms"
    seconds = milliseconds / 1_000
    return f"{seconds:.1f}s" if seconds < 60 else compact_duration(seconds)


def _cut(text: str, room: int) -> str:
    """*text* in at most *room* cells, ended with the glyph set's ellipsis."""
    if room <= 0:
        return ""
    if cell_len(text) <= room:
        return text
    ellipsis = glyphs().ellipsis
    keep = max(0, room - cell_len(ellipsis))
    out: list[str] = []
    used = 0
    spans, _count = split_graphemes(text)
    for start, end, size in spans:
        if used + size > keep:
            break
        out.append(text[start:end])
        used += size
    return "".join(out).rstrip() + ellipsis


def _wrap_rich(text: Text, width: int) -> list[Text]:
    """*text* wrapped to *width* cells, keeping every character and every style."""
    width = max(1, width)
    console = Console(width=width, color_system=None, force_terminal=False)
    rows: list[Text] = []
    for piece in text.wrap(console, width=width, overflow="fold"):
        if piece.plain.strip():
            piece.rstrip()  # in place: Text.rstrip() returns None
            rows.append(piece)
        else:
            rows.append(Text(""))
    return rows or [Text("")]


def _wrap_plain(text: str, width: int) -> list[Text]:
    """Plain *text*, one :class:`Text` per wrapped row, styles added by the caller."""
    return [Text(line) for line in wrap_display_text(text, max(1, width))]


def _target(args: str, room: int) -> str:
    """*args* in *room* cells: a path keeps its filename, a command its start."""
    if not args or room <= 0:
        return ""
    if "/" in args and " " not in args:
        return middle_truncate(args, room)
    return _cut(args, room)


def _indent(width: int) -> int:
    """The gutter an answer starts at, never wider than the row itself."""
    return min(limit("answer.indent", INDENT), max(0, width - 8))


# ── user message ──────────────────────────────────────────────────────────────


@part("user.band")
def user_band(text: str, width: int) -> list[Text]:
    """The user's message echoed under a ``❯`` caret, as Claude Code draws it.

    There is no box and no tint: the prompt glyph marks the first line and the
    remaining lines sit at the same two-column inset, exactly as the composer
    showed them while they were typed
    (``captures/tui/06-first-exchange.txt``)::

        ❯ explain what this repo does in one line
          and keep it short

    A message longer than :data:`USER_BAND_LINES` keeps the first four lines and
    ends with ``[+N more lines]`` in ``muted``.
    """
    width = max(4, width)
    g = glyphs()
    gutter = BAR_GAP
    room = max(1, width - gutter)

    lines = (text or "").splitlines() or [""]
    condensed = len(lines) > limit("user.max_lines", USER_BAND_LINES)
    if condensed:
        keep = max(0, min(len(lines), limit("user.keep_lines", _USER_KEEP_LINES)))
        hidden = len(lines) - keep
        lines = [*lines[:keep], f"[+{hidden} more lines]"]

    # The user's own words sit on a dark grey band so they are findable by
    # shape when scrolling a long transcript; the band runs the full width of
    # every row, and the unpainted cells to its right are filled to match so it
    # reads as one block rather than a ragged run.
    band = style("text", background="user_bg")
    caret = style("accent", background="user_bg")
    faded = style("muted", background="user_bg")
    rows: list[Text] = []
    first = True
    for index, line in enumerate(lines):
        marker = condensed and index == len(lines) - 1
        for piece in wrap_display_text(line, room):
            row = Text(no_wrap=True, overflow="crop")
            row.append(f"{g.prompt} " if first else " " * gutter, style=caret)
            # The ``[+N more lines]`` marker is the whole last line, so it is
            # looked up by position, not by "is this the final row" (wrapping
            # can put the marker on a row that is not the last one).
            row.append(piece, style=faded if marker else band)
            pad = width - cell_len(row.plain)
            if pad > 0:
                row.append(" " * pad, style=band)
            rows.append(row)
            first = False
    return rows


# ── the collapsed tool run & the metadata footer ─────────────────────────────


@part("tool.summary", "row")
def summary_row(
    commands: int = 0,
    thoughts: int = 0,
    *,
    reads: int = 0,
    listings: int = 0,
    writes: int = 0,
    agents: int = 0,
    seconds: float | None = None,
    width: int = 0,
    expandable: bool = True,
    others: Mapping[str, int] | None = None,
) -> Text:
    """``  Ran 1 shell command``: collapsed activity, in Claude Code's words.

    The clauses follow the reference's own order and vocabulary
    (``research/tool-groups.md`` §5: reasoning, then edits, searches, reads,
    listings, MCP, agents, other, and shell last, joined with ``", "`` and the
    first part capitalised)::

        Thought for 7s, ran 1 shell command
        Ran 6 shell commands

    A shell-only run therefore reads ``Ran 1 shell command`` rather than agt's
    old ``Ran 1 command.`` — ``shell`` is the truth about what a ``Bash`` call
    is. No closing period: every reference capture of this row ends without one.
    Zero counts are omitted, so nothing is invented; *width* is ignored because
    the row is flush-left.

    **No glyph.** A *running* group carries the tool bullet (``●``, blinking);
    a finished one drops it for a two-column blank — ``e(g,{minWidth:2})``,
    tool-groups.md §5, "Done: no glyph, a 2-column blank". Live capture
    agrees: ``  Read 1 file`` and ``  Ran 1 shell command`` are flush with two
    leading spaces, which is what makes the settled row read as a *summary of
    work already done* rather than as one more call. agt drew ``● `` here,
    which put a finished row in the same visual class as a live tool call.
    """
    clauses: list[str] = []
    if seconds is not None:
        # A measured span, even a sub-second one, is still a measurement:
        # showing "1 thought" instead would hide the duration the daemon
        # recorded. Zero rounds up to 1s rather than printing "0s".
        clauses.append(f"Thought for {max(1, round(seconds))}s")
    counts = {
        **(others or {}),
        "reads": reads,
        "listings": listings,
        "writes": writes,
        "thoughts": thoughts if seconds is None else 0,
        "commands": commands,
        "agents": agents,
    }
    for group, words in entries(TOOL_GROUPS, tuple):
        word, one, several = (*words, "", "", "")[:3]
        count = counts.get(group, 0)
        if count:
            clauses.append(f"{word} {count} {one if count == 1 else several}".strip())
    row = Text()
    # The activity summary is a flush-left transcript block, unlike the indented
    # assistant prose: ``  Ran 3 shell commands, read 1 file, wrote 2 files``.
    del width  # retained for call-site symmetry; this row starts in column zero
    body = ", ".join(clauses)
    if body:
        body = body[0].upper() + body[1:]
    if body and expandable:
        # Claude Code ends every collapsed run with this hint
        # (``Thought for 25s, read 2 files (ctrl+o to expand)``): the row is a
        # summary, and the key that shows the calls it stands for is what makes
        # it safe to hide them. Not drawn in the detailed view (no summary is),
        # so the hint never advertises a key that would do nothing.
        body += " (ctrl+o to expand)"
    # The glyph is a two-column *blank*, not nothing: the row has to line up
    # under the tool rows above it, which start with ``● ``.
    row.append("  ", style=style("muted"))
    row.append(body, style=style("muted"))
    return row


@part("answer.metadata", "row")
def assistant_metadata(
    *,
    mode: str = "",
    agent: str = "",
    model: str = "",
    seconds: float | None = None,
    tokens_out: int = 0,
    width: int = 0,
) -> Text:
    """``Build · DeepSeek V4.1 Flash Free · 22.8s · 123.8 tok/s``, in ``subtle``.

    The first field names who answered — the mode, or the agent's name when the
    mode is unknown, as the reference's ``Build`` does — and every field the
    caller does not know is left out, so the row never claims a number the
    runtime did not report. The generation rate is only shown when both a
    duration and a token count exist: it is derived, not guessed.

    *width*, when given, indents the row to the answer's column so the footer
    lines up under the prose it closes.
    """
    g = glyphs()
    fields: list[str] = []
    if mode:
        fields.append(mode)
    elif agent:
        fields.append(agent)
    if model:
        fields.append(short_model(model, ""))
    if seconds is not None and seconds > 0:
        elapsed = compact_duration(seconds) if seconds >= 60 else f"{seconds:.1f}s"
        fields.append(elapsed)
        if tokens_out > 0:
            fields.append(f"{tokens_out / seconds:.1f} tok/s")
    row = Text()
    if width:
        row.append(" " * _indent(width))
    for index, shown in enumerate(fields):
        if index:
            row.append(f" {g.sep} ", style=style("subtle"))
        row.append(shown, style=style("subtle"))
    return row


#: What follows the user's queued prompts, in Claude Code's words (COMP-28).
QUEUE_HINT = "Queued · ctrl+x ctrl+s to send now"


@part("queue.rows")
def queued_rows(queued: list[dict], width: int) -> list[Text]:
    """The user's queued prompts, grey, under the running activity (COMP-28).

    Claude Code echoes the queue above the spinner and below the tool output::

        ❯ when finished, print the branch name
          second queued item
          ⎿ Queued · ctrl+x ctrl+s to send now

    The first line takes the ``❯`` pointer, continuation lines and later
    messages two columns, and one hint row follows the block. Only rows whose
    ``source`` is the user's are drawn: the daemon's own queued input is never
    listed, and the caller never sees it because ``turn.queue`` filters it.
    """
    g = glyphs()
    rows: list[Text] = []
    first = True
    for entry in queued:
        text = str(entry.get("prompt") or "")
        for line in text.splitlines() or [""]:
            for piece in _wrap_plain(line, max(1, width - 2)):
                row = Text(no_wrap=True, overflow="crop")
                row.append(f"{g.prompt} " if first else "  ", style=style("accent"))
                row.append(piece.plain, style=style("muted"))
                rows.append(row)
                first = False
    if rows:
        hint = Text("  ")
        hint.append(_cut(f"{g.elbow} {QUEUE_HINT}", max(1, width - 2)), style=style("muted"))
        rows.append(hint)
    return rows


@part("answer.rows")
def _answer_rows(text: str, width: int, *, marker: bool = True) -> list[Text]:
    """The assistant's answer, marked ``●`` and indented to :data:`INDENT`.

    Claude Code marks the first row of an answer with a ``●`` in column 0 and
    puts every row of the prose (the first and its continuations) at
    :data:`INDENT` columns::

        ● Four lines received.

        ● README.md describes agt, a Python 3.12+ coding-agent runtime with a
          Textual terminal UI.

    The marker is what separates *the answer* from the user's echoed prompt and
    from the closing ``✻`` line; without it a long conversation is one column of
    undifferentiated prose.

    The model answers in Markdown; printing it raw left literal ``**`` and ``#``
    in front of the user (REND-03). The renderer indents by the answer gutter
    itself, so the rows come back ready to place.
    """
    # Claude Code's answer column is 2: ``●`` in column 0, then a space, then
    # the prose (``● Four lines received.``). The marker therefore *replaces*
    # the first gutter cell rather than sitting in front of a full-width
    # gutter, and every continuation row carries the same 2-column inset.
    inset = " " * _indent(width)
    rows = markdown_rows(text or "", max(1, width), indent=inset)
    if rows and marker:
        g = glyphs()
        first = rows[0].plain
        rest = first[len(inset):] if first.startswith(inset) else first.lstrip()
        head = Text()
        head.append(f"{g.bullet} ", style=style("text"))
        head.append(rest, style=style("text"))
        rows[0] = head
    return rows


# ── tool rows ────────────────────────────────────────────────────────────────


@part("reasoning.rows")
def reasoning_rows(
    text: str,
    *,
    width: int = 80,
) -> list[Text]:
    """The model's own reasoning: one ``∴ <summary>`` row, dimmed (REND-11).

    This is the *detailed* transcript's form (Ctrl+O). The reference prints a
    reasoning *summary* there rather than the raw thinking — ``∴ Reading project
    files`` — because the summary is what a reader can act on; the full trace is
    the item log's business and stays there (``items.thinking_items``). The text
    arrives as a stream of deltas full of newlines, so it is collapsed to one
    line and cut to the measure with ``…``: a wrapped paragraph of raw
    chain-of-thought is noise beside the answer it led to, not information.

    The duration is deliberately *not* drawn here. In the collapsed view Claude
    Code folds the thinking span into the run's grouped line — ``Thought for 8s,
    read 1 file`` (REND-12) — and its detailed view shows the ``∴`` rows with no
    duration beside them; printing both would say the same fact twice on one
    screen. ``Transcript.render`` does the folding.
    """
    width = max(8, width)
    summary = " ".join((text or "").split())
    if not summary:
        return []
    room = max(8, width - _indent(width) - 2)
    row = Text(" " * _indent(width))
    row.append(f"{glyphs().reason} ", style=style("subtle"))
    row.append(middle_truncate(summary, room), style=style("subtle"))
    return [row]


@part("sticky.prompt", "row")
def sticky_prompt_row(text: str, *, width: int = 80) -> Text:
    """The sticky header's row: ``❯ <prompt…>``, one dim line (TERM-09).

    Claude Code pins the most recent prompt to the top of the viewport once it
    has scrolled out of view, so a reader deep in a long answer still knows what
    was asked. It is *dim* and *one* row: the prompt it repeats already exists a
    few rows above, and a header that shouted would compete with the answer the
    user is actually reading. The line is cut with the glyph set's ellipsis
    rather than wrapped, because the header has a fixed height of one row.
    """
    width = max(4, width)
    g = glyphs()
    prompt = " ".join((text or "").split())
    room = max(1, width - BAR_GAP)
    row = Text(no_wrap=True, overflow="crop")
    row.append(f"{g.prompt} ", style=style("accent"))
    row.append(_cut(prompt, room), style=style("subtle"))
    return row


def tool_row(
    tool: str,
    args: str = "",
    *,
    ok: bool = True,
    duration_ms: float | None = None,
    width: int = 80,
    output: str = "",
    frame: int | None = None,
    awaiting: bool = False,
    replaying: bool = False,
    flash_since: int | None = None,
    running: bool | None = None,
    result: str = "",
    timeout: float | None = None,
    background: bool = False,
    rejected: bool = False,
    rejection_reason: str = "",
    before: str = "",
    after: str = "",
    path: str = "",
    task_id: str = "",
    details: Mapping[str, Any] | None = None,
) -> list[Text]:
    """One tool call's rows, through its renderer in ``tui.tool.rows`` if it has one.

    *details* is the call as the daemon recorded it (``input``, ``output``,
    ``data``). agt's own row does not read it; a renderer of a plugin's own tool
    needs more than the one-line summary, and gets it sanitised like the rest.
    """
    fields: dict[str, Any] = {
        "ok": ok,
        "duration_ms": duration_ms,
        "width": width,
        "output": output,
        "frame": frame,
        "awaiting": awaiting,
        "replaying": replaying,
        "flash_since": flash_since,
        "running": running,
        "result": result,
        "timeout": timeout,
        "background": background,
        "rejected": rejected,
        "rejection_reason": rejection_reason,
        "before": before,
        "after": after,
        "path": path,
        "task_id": task_id,
    }
    if TOOL_ROWS._layers:
        # The most specific name wins: this tool, then its verb, then every tool.
        for key in (tool, _verb(tool), "*"):
            if layered(TOOL_ROWS, key):
                return _custom_tool_rows(key, tool, args, fields, details)
    return _tool_rows(tool, args, **fields)


def _custom_tool_rows(
    key: str, tool: str, args: str, fields: dict[str, Any], details: Mapping[str, Any] | None
) -> list[Text]:
    """A plugin's rows for one call; agt's own when it fails."""

    def draw(tool: str, args: str = "", *, details: Any = None, **fields: Any) -> list[Text]:
        del details  # agt's row is drawn from the fields alone
        return _tool_rows(tool, args, **fields)

    try:
        try:
            renderer = TOOL_ROWS.resolve(key)
        except KeyError:
            return []  # removed: the tool draws nothing
        drawn = renderer(draw, tool, args, details=sanitize_tree(dict(details or {})), **fields)
        return as_rows(drawn, fields["width"])
    except Exception as exc:
        report(TOOL_ROWS, key, exc)
        return _tool_rows(tool, args, **fields)


def _tool_rows(
    tool: str,
    args: str = "",
    *,
    ok: bool = True,
    duration_ms: float | None = None,
    width: int = 80,
    output: str = "",
    frame: int | None = None,
    awaiting: bool = False,
    replaying: bool = False,
    flash_since: int | None = None,
    running: bool | None = None,
    result: str = "",
    timeout: float | None = None,
    background: bool = False,
    rejected: bool = False,
    rejection_reason: str = "",
    before: str = "",
    after: str = "",
    path: str = "",
    task_id: str = "",
) -> list[Text]:
    """One expanded tool row plus, when there is any, its result under ``└ ``.

    The transcript collapses a run of these into :func:`summary_row`; the agent
    page expands them, so this stays the detailed form: ``● Verb target ………
    duration`` with the marker ``●`` in ``muted`` (``✗`` bold ``danger`` for a
    failure), the verb bold ``text``, the target ``muted`` and shortened only
    when it cannot fit, and the duration right-aligned in ``muted``.

    *frame*, while the tool is still running, turns the marker into OpenCode's
    braille spinner and leaves the duration off: there is no finished span to
    report yet, and a still ``●`` would claim there is.

    *awaiting* says the call is blocked on the user (an approval or a question),
    and the marker then stops blinking and draws steady (REND-18): a blink is a
    claim that work is progressing, and that claim is false while the tool waits.

    *replaying* marks a row from a replayed transcript: history does not animate,
    so the marker is the still one whatever the clock says.

    *flash_since* is the frame a finished row landed on, and tints it briefly as
    it settles — the completion flash. ``None`` for a row that was already there.

    *running* says the call is in flight, which is what earns the spinner —
    never "no duration", because the item log records no duration for a tool
    that finished, and a marker spinning over history would never stop. Left as
    ``None`` it falls back to "no duration and a frame", which is what a live
    streamed call looks like on its first paint.
    """
    width = max(8, width)
    g = glyphs()
    duration = _duration_text(duration_ms)
    flash = flash_token(frame or 0, since=flash_since) if flash_since is not None else None
    in_flight = running if running is not None else (frame is not None and not duration)
    if in_flight and frame is not None and ok:
        # Still running: OpenCode turns a braille spinner where the marker sits
        # and adds no duration, because there is no finished span to report.
        # Under reduced motion the spinner is one still cell (A11Y-01): a mark
        # that loops forever is exactly what that setting asks to stop, and the
        # row still says it is running by *not* showing a duration. A waiting
        # tool is the same still mark, for the opposite reason (REND-18).
        spinner = getattr(g, "tool_spinner", ())
        live = spinner_frame(frame, spinner) or g.bullet
        marker = tool_marker(
            live,
            frame=frame,
            awaiting=awaiting,
            rest=spinner[0] if spinner else g.bullet,
            replaying=replaying,
        )
        marker_token = "accent"
    else:
        marker = g.bullet if ok else g.fail
        marker_token = "muted" if ok else "danger"

    row = Text()
    row.append(f"{marker} ", style=style(marker_token, bold=not ok))
    # A row that has just finished is tinted for a few frames and then settles
    # to its normal weight (REND-18): the flash is how a completion is noticed
    # without a bell or a line of its own.
    verb_token = "text"
    if flash is not None:
        verb_token = flash
        row.stylize(style(flash))
    verb = _verb(tool)
    row.append(verb, style=style(verb_token, bold=True))
    room = width - row.cell_len - (len(duration) + 2 if duration else 0) - 1
    target = _target(args, room)
    if target and _traits(tool).bracket:
        row.append(f"({_cut(target, max(1, room - 2))})", style=style("muted"))
    elif target:
        row.append(" ")
        row.append(target, style=style("muted"))
    if duration:
        row.append(" " * max(2, width - row.cell_len - len(duration)))
        row.append(duration, style=style("muted"))
    if row.cell_len > width:
        row.truncate(width, overflow="ellipsis")

    return [
        row,
        *_result_rows(
            tool,
            width=width,
            ok=ok,
            result=result,
            output=output,
            running=bool(in_flight),
            awaiting=awaiting,
            background=background,
            rejected=rejected,
            rejection_reason=rejection_reason,
            before=before,
            after=after,
            path=path,
            task_id=task_id,
            timeout=timeout,
            seconds=(duration_ms / 1000.0) if duration_ms else None,
        ),
    ]


@part("tool.result")
def _result_rows(
    tool: str,
    *,
    width: int,
    ok: bool,
    result: str = "",
    output: str = "",
    running: bool = False,
    awaiting: bool = False,
    background: bool = False,
    rejected: bool = False,
    rejection_reason: str = "",
    before: str = "",
    after: str = "",
    path: str = "",
    task_id: str = "",
    timeout: float | None = None,
    seconds: float | None = None,
) -> list[Text]:
    """The ``⎿`` block under a tool call, in Claude Code's vocabulary (REND-06).

    One lead row states the call's outcome in words, then the payload: a numbered
    diff for a file change, the command's own output for a shell call, nothing for
    a call that has none (``● Read`` wears no ``⎿`` row in the reference). The
    six states are distinct rows rather than one sentence with the state inferred:
    a call waiting on an approval says ``Waiting…``, not ``Running…``, because the
    two look identical on screen and mean opposite things.

    A *rejected* call says ``Not run · rejected`` and nothing else; drawing the
    output of a call that never ran would be the transcript inventing work.
    """
    from agt.tui.tool_result import (
        RESULTS,
        background_line,
        rejected_line,
        running_line,
        waiting_line,
    )

    if rejected:
        return [_lead(rejected_line(rejection_reason), width=width, ok=False)]
    if awaiting:
        return [_lead(waiting_line(), width=width)]
    if background:
        return [_lead(background_line(), width=width)]
    if running:
        return [_lead(running_line(seconds=seconds, timeout=timeout), width=width)]
    # The daemon's own sentence wins, except over a plugin that words this tool.
    lead = ("" if layered(RESULTS, tool) else result) or _composed(
        tool, ok=ok, output=output, before=before, after=after, path=path, task_id=task_id, timeout=timeout
    )
    # A call with nothing to report wears no ``⎿`` row at all: the reference's
    # ``● Read`` is a line on its own, and a ``⎿ Done`` under it would be a row
    # that says only "something happened". A monitor is the exception: its id
    # *is* the report, and it exists in the payload rather than in the text.
    if not output.strip() and not (after or before) and not result and not task_id:
        return []
    rows: list[Text] = []
    if lead:
        rows.append(_lead(lead, width=width, ok=ok))
    if verb_is_diff(tool) and after:
        rows.extend(_diff_rows(before, after, width=width))
    elif not verb_is_diff(tool):
        rows.extend(_output_rows(output, width=width, ok=ok, skip_first=lead == first_of(output)))
    return rows


def _composed(
    tool: str,
    *,
    ok: bool,
    output: str,
    before: str,
    after: str,
    path: str,
    task_id: str = "",
    timeout: float | None = None,
) -> str:
    """Ask :mod:`agt.tui.tool_result` for the words; it owns the vocabulary."""
    from agt.tui.tool_result import RESULTS, result_summary

    return result_summary(
        tool if layered(RESULTS, tool) else _verb(tool),
        ok=ok,
        output=output,
        before=before,
        after=after,
        path=path,
        task_id=task_id,
        timeout=timeout,
    )


def verb_is_diff(tool: str) -> bool:
    """Whether *tool*'s change is drawn as a numbered diff (``Update``/``Write``)."""
    return _traits(tool).diff


def first_of(text: str) -> str:
    """The first non-empty line of *text*, squeezed — what a lead row repeats."""
    for line in str(text or "").splitlines():
        squeezed = " ".join(line.split())
        if squeezed:
            return squeezed
    return ""


@part("tool.lead", "row")
def _lead(text: str, *, width: int, ok: bool = True) -> Text:
    """``⎿  Added 4 lines``: the elbow, two spaces, then the words."""
    from agt.tui.tool_result import RESULT_GAP, RESULT_INDENT, first_line_cut

    g = glyphs()
    row = Text(f"{RESULT_INDENT}{g.elbow}{RESULT_GAP}", style=style("muted"))
    body = first_line_cut(text, max(8, width - row.cell_len))
    row.append(body, style=style("text" if ok else "danger"))
    if row.cell_len > width:
        row.truncate(width, overflow="ellipsis")
    return row


@part("tool.diff")
def _diff_rows(before: str, after: str, *, width: int) -> list[Text]:
    """The numbered diff under an ``Update``/``Write`` (capture 16).

    Claude Code's shape exactly: ``16 +def mod(a, b):`` — the line number, a
    space, the marker (``+`` added, ``-`` removed, a space for context), then the
    text — with three lines of context either side and an elision between hunks.
    Rows are capped at :data:`OUTPUT_ROWS` so one edit cannot fill the screen.
    """
    from agt.tui.tool_result import DIFF_CONTEXT

    gutter_width = limit("tool.diff_gutter", DIFF_GUTTER)
    most = max(0, limit("tool.diff_rows", DIFF_ROWS))
    context = max(0, limit("tool.diff_context", DIFF_CONTEXT))
    rows: list[Text] = []
    old = before.splitlines()
    new = after.splitlines()
    # A whole-file write has no "before"; its diff is every line added, which is
    # what Claude Code draws for ``Write`` (``1 Placeholder line one.``).
    #
    # Ten lines, not six: the live 2026-12-07 run of a 15-line ``Write`` showed
    # lines 1-10 and then ``     … +5 lines``. The other payload rows (a shell
    # command's output) keep the tighter cap; a written file's own preview is
    # what a reader asked to see.
    if not old:
        for index, line in enumerate(new[:most], start=1):
            rows.append(_diff_line(gutter_width, index, " ", line, width=width))
        if len(new) > most:
            rows.append(_elision(gutter_width, len(new) - most))
        return rows
    from agt.tui.tool_result import changed_spans

    changes = changed_spans(before, after)
    if not changes:
        return rows
    shown = 0
    last_shown = -1
    for start, end in changes:
        low = max(0, start - context)
        high = min(len(new), end + context)
        if last_shown >= 0 and low > last_shown + 1:
            rows.append(_elision(gutter_width, low - last_shown - 1))
        for index in range(low, high):
            if shown >= most:
                rows.append(_elision(gutter_width, len(new) - index))
                return rows
            marker = "+" if start <= index < end else " "
            rows.append(_diff_line(gutter_width, index + 1, marker, new[index], width=width))
            shown += 1
        last_shown = high - 1
    return rows


@part("tool.diff.line", "row")
def _diff_line(gutter: int, number: int, marker: str, text: str, *, width: int) -> Text:
    """``16 +def mod(a, b):`` with the marker in the change's colour.

    The alignment is Claude Code's, measured on 2026-12-07 from a 15-line
    ``Write``::

        '       1 def numbers():'
        '      10         8,'

    Line 1 puts its digit in column 7 and line 10 puts its second digit in
    column 8 — so the number field is **right-aligned in 8 columns** (a digit of
    each number lands on column 8 in both) and the text starts at column 9,
    with no marker column after the number for an unmarked line. agt drew a
    right-aligned ``:>4`` field plus a marker cell, which put the number three
    columns to the left and pushed the text one column right.
    """
    body = str(text).rstrip()
    field = _diff_number_width(number)
    # The five leading blanks are the row's own indent, then the number field,
    # then a space, then the marker cell on a changed line, then the text:
    # ``      10 +       8,`` is five, ``:>8``, one, the marker, the text.
    prefix = gutter + field + 1 + (1 if marker != " " else 0)
    room = max(1, width - prefix)
    if len(body) > room:
        body = body[: max(1, room - 1)] + "…"
    row = Text(" " * gutter)
    row.append(f"{number:>{field}}", style=style("muted"))
    row.append(" ", style=style("muted"))
    if marker != " ":
        # A marker cell exists only on a line that *changed*. Claude Code's
        # whole-file ``Write`` preview draws bare numbered lines with no ``+``
        # column at all (live 2026-12-07: ``'       1 def numbers():'``), so
        # reserving the cell for every row pushed the text one column right.
        row.append(marker, style=style("success"))
    row.append(body, style=style("text" if marker == "+" else "muted"))
    return row


#: Claude Code's diff gutter is eight columns wide, whatever the file's length:
#: the shortest line and the longest one both end their number at column 8.
DIFF_NUMBER_WIDTH = 3


def _diff_number_width(number: int) -> int:
    """How wide this row's number field is — ``3`` for ``1``, ``3`` for ``10``.

    A fixed field, not a per-row one: a column that shifted as the numbers grew
    would make the text of a 9-line and a 10-line row start in different places.
    """
    return max(DIFF_NUMBER_WIDTH, len(str(abs(number))))


@part("tool.elision", "row")
def _elision(gutter: int, count: int, *, hint: bool = False) -> Text:
    """``     … +12 lines`` between hunks, so a reader knows what is missing.

    Claude Code's exact wording and shape, from the live 2026-12-07 capture of a
    15-line ``Write`` (``'     … +5 lines'``) and ``tui/20-bash-long-running.txt``
    (``'     … +6 lines (ctrl+o to expand)'``). The ``+`` matters: without it a
    reader cannot tell whether the number counts what is left or what was shown.
    agt drew ``⋯ 12 more lines`` in its own words.

    *hint* adds the ``(ctrl+o to expand)`` tail. The reference shows it on a
    truncated shell result, where Ctrl+O really does reveal the rest, and not
    on a file's own content; the caller knows which case it is drawing.
    """
    g = glyphs()
    row = Text(" " * gutter)
    row.append(f"{g.ellipsis} +{count} {'line' if count == 1 else 'lines'}", style=style("subtle"))
    if hint:
        row.append(" (ctrl+o to expand)", style=style("subtle"))
    return row


@part("tool.output")
def _output_rows(output: str, *, width: int, ok: bool, skip_first: bool = False) -> list[Text]:
    """The ``⎿ `` rows under a tool call: at most :data:`OUTPUT_ROWS`, wrapped not cut.

    *skip_first* drops the first line when the lead row already quotes it, which
    is what Claude Code does for a shell call: ``⎿  python3 calc.py`` is the
    command's first output line, and repeating it a line later would read as two
    identical rows.
    """
    if not output or not output.strip():
        return []
    g = glyphs()
    lines = output.strip().splitlines()
    if skip_first:
        lines = lines[1:]
        if not lines:
            return []
    most = max(1, limit("tool.output_rows", OUTPUT_ROWS))
    shown = lines[:most] if ok else lines[-most:]
    hidden = len(lines) - len(shown)
    pieces = [row for line in shown for row in _wrap_plain(line, width - 2)]
    if not pieces:
        return []
    from agt.tui.tool_result import RESULT_BODY, RESULT_GAP, RESULT_INDENT

    rows: list[Text] = []
    for index, piece in enumerate(pieces):
        # The elbow belongs to the block's first row; when the lead row already
        # carried it, every output row is plain body indent.
        gutter = (
            f"{RESULT_INDENT}{g.elbow}{RESULT_GAP}"
            if index == 0 and not skip_first
            else RESULT_BODY
        )
        row = Text(gutter, style=style("muted"))
        row.append(piece.plain, style=style("muted"))
        if not ok and index == len(pieces) - 1:
            row.stylize(style("danger"), len(gutter))
        rows.append(row)
    if hidden > 0:
        # The reference's own tail on a truncated shell result
        # (``… +19 lines (ctrl+o to expand)``): the cap is stated, and the key
        # that lifts it is named, so a short transcript is never mistaken for
        # the whole output.
        rows.append(_elision(len(RESULT_BODY), hidden, hint=True))
    return rows


# ── notices ──────────────────────────────────────────────────────────────────


@part("notice.rows")
def _notice_rows(text: str, body: str, severity: Severity, width: int) -> list[Text]:
    """A :class:`Notice`'s rows; its body may wrap onto several."""
    notice = Notice(severity, text, body)
    rendered = notice.render(max(1, width))
    rows = rendered.split("\n", allow_blank=True)
    return list(rows) or [Text("")]


# ── the transcript ───────────────────────────────────────────────────────────


@dataclass
class TranscriptEntry:
    """One narrative event: what was said or done, by whom, and how it went."""

    #: ``user`` | ``agent`` | ``tool`` | ``reasoning`` | ``notice`` | ``header``.
    kind: str
    text: str = ""
    agent: str = ""
    model: str = ""
    tool: str = ""
    args: str = ""
    ok: bool = True
    duration_ms: float | None = None
    #: A tool's result — or, on a notice, its body.
    output: str = ""
    #: On a tool: the words its ``⎿`` row leads with, already composed by
    #: :func:`agt.tui.tool_result.result_summary` (``Added 4 lines``). Empty
    #: means "unknown", and the row then quotes the output's first line.
    result: str = ""
    #: A shell command's deadline in seconds, so a running row can say
    #: ``Running… (9s · timeout 30s)`` the way Claude Code does.
    timeout: float | None = None
    #: On a tool: the call was moved to the background (``Running in the
    #: background (↓ to manage)``), and ``rejected``: the user declined it, with
    #: the daemon's reason when it gave one.
    background: bool = False
    rejected: bool = False
    rejection_reason: str = ""
    #: On a file tool: the text either side of the change, for the numbered
    #: diff under the call. Empty when the daemon recorded no such detail.
    before: str = ""
    after: str = ""
    #: On a tool: the file the call touched, which is what the diff labels.
    path: str = ""
    #: On a monitor: the task id the daemon returned, for the ``⎿`` row.
    task_id: str = ""
    timestamp: float = 0.0
    severity: str = "info"
    #: On an answer: how long the turn took, and what it generated (0 = unknown).
    seconds: float | None = None
    tokens_out: int = 0
    #: On an answer: the mode that was in force when it was produced.
    mode: str = ""
    #: On a tool: how many thoughts the runtime reported alongside it.
    thoughts: int = 0
    #: On a plan: the decision that was recorded (a mode name, or ``"reject"``),
    #: and whether the daemon is still waiting for an answer. A pending plan is
    #: neither approved nor rejected, so the transcript must not pick one.
    decision: str = ""
    awaiting: bool = False
    #: On a tool: the call is *in flight* right now, so its marker spins
    #: (REND-18). Not the same as a missing duration: the item log does not
    #: record how long a tool took, so a row rebuilt from history has no
    #: duration either — and a spinner over a call that finished an hour ago
    #: would be a lie the screen tells forever.
    running: bool = False
    #: On a tool: the daemon's id for this execution, so the completion event
    #: can settle the row the start event drew instead of adding a second one.
    execution_id: str = ""
    #: On a tool: the frame it finished on, so it is tinted briefly and then
    #: settles (REND-18). ``None`` for a row that was already there.
    flash_since: int | None = None
    #: On an answer: the background work still running when the turn closed,
    #: as the daemon counted it (BG-01). Zero draws nothing.
    shells_running: int = 0
    monitors_running: int = 0
    #: On a tool: the call as the daemon recorded it (``input``, ``output``,
    #: ``data``), for a plugin that draws its own tool. Untrusted until
    #: :func:`tool_row` hands it over, so agt's own rows must not read it.
    details: dict[str, Any] = field(default_factory=dict)

    def sanitized(self) -> TranscriptEntry:
        """A copy with every untrusted string passed through the sanitiser.

        One row (TERM-25) rather than a rule per builder: the answer, the
        prompt echo, a tool's arguments and output, an agent name, a model
        label and a notice's body all reach a terminal, and all of them come
        from the daemon. Tool output is *not* offered SGR colour exception,
        because the rows carry their own theme styles and a colour the daemon
        chose would survive a theme change.
        """
        return TranscriptEntry(
            kind=self.kind,
            text=sanitize(self.text),
            agent=sanitize(self.agent),
            model=sanitize(self.model),
            tool=sanitize(self.tool),
            args=sanitize(self.args),
            ok=self.ok,
            duration_ms=self.duration_ms,
            output=sanitize(self.output),
            timestamp=self.timestamp,
            severity=self.severity,
            seconds=self.seconds,
            tokens_out=self.tokens_out,
            mode=sanitize(self.mode),
            thoughts=self.thoughts,
            decision=sanitize(self.decision),
            awaiting=self.awaiting,
            running=self.running,
            execution_id=self.execution_id,
            flash_since=self.flash_since,
            shells_running=self.shells_running,
            monitors_running=self.monitors_running,
            # The payload rows below were *all* dropped here, not just left
            # unsanitised: a ``Write`` row lost its content and so drew no
            # numbered preview, a rejected call lost its reason, and a
            # background row lost the flag. They are copied through, sanitised
            # for the two that reach the terminal as text.
            result=sanitize(self.result),
            timeout=self.timeout,
            background=self.background,
            rejected=self.rejected,
            rejection_reason=sanitize(self.rejection_reason),
            before=sanitize(self.before),
            after=sanitize(self.after),
            path=sanitize(self.path),
            task_id=sanitize(self.task_id),
            details=self.details,
        )


class Transcript:
    """An ordered list of :class:`TranscriptEntry`, rendered as styled rows.

    The model owns no widget and no console: :meth:`render` returns the rows at
    the width it is given, so the same history can be printed once, drawn in a
    scroll view, re-rendered after a theme change, or asserted on in a test.
    Entries are never restyled in place; the active theme is applied at render
    time.
    """

    def __init__(self) -> None:
        self.entries: list[TranscriptEntry] = []
        #: The answer being streamed in right now, if any. Its text grows as
        #: ``turn.delta`` events arrive, so the words appear while the model is
        #: still writing them instead of all at once when the turn ends.
        self.streaming: TranscriptEntry | None = None
        #: Cap the measure of an answer, as ``answers.maxWidth`` does. 0 or less
        #: disables the cap entirely.
        self.max_answer_width = MAX_ANSWER_WIDTH
        #: Whether a run of tool calls is summarised into one line (the default)
        #: or expanded into a row each (the agent page, where detail is the point).
        self.collapse_tools = True
        #: Focus view (TERM-10): keep only the prompts and the answers, dropping
        #: tool rows and the collapsed runs between them. A render-time filter, so
        #: turning it off restores every row from the same entries.
        self.focus_view = False
        #: Whether a finished answer wears its closing summary line — Claude
        #: Code's ``showTurnDuration`` (REND-13). On by default; off drops the
        #: whole row, because ``✻ · done 4:18 PM`` would be a fragment.
        self.show_turn_duration = True
        #: The app's single animation frame (REND-18), so a running tool's marker
        #: advances with every other surface rather than on a clock of its own.
        self.frame = 0
        #: Whether these entries are history being replayed. A replayed
        #: transcript draws every marker still: the rows are a record, and a
        #: spinner over a finished call would be motion that means nothing.
        self.replaying = False

    # ── streaming ────────────────────────────────────────────────────────────

    def stream_delta(self, text: str, *, agent: str = "", model: str = "") -> TranscriptEntry:
        """Append streamed *text* to the answer in progress, starting one if needed.

        Claude Code prints the reply as it arrives; a page that only re-read the
        item log showed nothing until the turn ended, which read as a hung TUI on
        a long answer. The entry is kept *outside* :attr:`entries` until
        :meth:`finish_stream` so the durable item that eventually records the
        same text does not draw it twice.
        """
        if self.streaming is None:
            self.streaming = TranscriptEntry(
                kind="agent", text="", agent=agent, model=model, timestamp=time.time()
            )
        self.streaming.text += text
        return self.streaming

    def finish_stream(self) -> TranscriptEntry | None:
        """Move the streamed answer into :attr:`entries`; returns it, if any.

        Called when the turn ends (or when a tool call means the answer so far is
        complete text). Idempotent: a turn with no streamed text finishes to
        ``None`` and nothing is drawn.
        """
        entry = self.streaming
        self.streaming = None
        if entry is None or not entry.text.strip():
            return None
        self.entries.append(entry)
        return entry

    # ── building ─────────────────────────────────────────────────────────────

    def add_user(self, text: str) -> TranscriptEntry:
        """Append a user message (echoed inside the composer's bars)."""
        return self._add(TranscriptEntry(kind="user", text=text))

    def add_agent(
        self,
        text: str,
        agent: str = "",
        model: str = "",
        *,
        mode: str = "",
        seconds: float | None = None,
        tokens_out: int = 0,
        shells_running: int = 0,
        monitors_running: int = 0,
    ) -> TranscriptEntry:
        """Append an assistant answer and the metadata footer that closes it."""
        return self._add(
            TranscriptEntry(
                kind="agent",
                text=text,
                agent=agent,
                model=model,
                mode=mode,
                seconds=seconds,
                tokens_out=tokens_out,
                shells_running=shells_running,
                monitors_running=monitors_running,
            )
        )

    def add_tool(
        self,
        tool: str,
        args: str = "",
        ok: bool = True,
        duration_ms: float | None = None,
        output: str = "",
        agent: str = "",
        thoughts: int = 0,
        execution_id: str = "",
        running: bool = False,
        awaiting: bool = False,
        result: str = "",
        timeout: float | None = None,
        background: bool = False,
        rejected: bool = False,
        rejection_reason: str = "",
        before: str = "",
        after: str = "",
        path: str = "",
        task_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> TranscriptEntry:
        """Append one tool call: a row of its own, or part of a collapsed run.

        *running* draws the spinner and no duration (REND-18); *execution_id*
        lets :meth:`settle_tool` find the row again when the daemon reports how
        the call ended, rather than appending a second row for one call.
        """
        return self._add(
            TranscriptEntry(
                kind="tool",
                tool=tool,
                args=args,
                ok=ok,
                duration_ms=duration_ms,
                output=output,
                agent=agent,
                thoughts=thoughts,
                execution_id=execution_id,
                running=running,
                awaiting=awaiting,
                result=result,
                timeout=timeout,
                background=background,
                rejected=rejected,
                rejection_reason=rejection_reason,
                before=before,
                after=after,
                path=path,
                task_id=task_id,
                details=details or {},
            )
        )

    def set_awaiting(self, awaiting: bool) -> int:
        """Mark every running tool row as waiting on the user, or not.

        A permission request is broadcast *after* ``tool.execution.started``, so
        a row's first paint cannot know it will be parked; this updates it when
        the request lands and again when it is answered (REND-18). It applies to
        *every* running row on purpose: the daemon runs one tool at a time and
        parks the turn while a request is open, so "a request is pending" means
        "the call on screen is the one waiting". Returns how many rows changed,
        so a caller can skip a pointless repaint.
        """
        changed = 0
        for entry in self.entries:
            if entry.kind != "tool" or not entry.running:
                continue
            if entry.awaiting is not awaiting:
                entry.awaiting = awaiting
                changed += 1
        return changed

    def settle_tool(
        self,
        execution_id: str,
        *,
        ok: bool = True,
        duration_ms: float | None = None,
        output: str = "",
        before: str = "",
        after: str = "",
        frame: int = 0,
    ) -> TranscriptEntry | None:
        """Fill in the result of a call :meth:`add_tool` drew while it ran.

        The row is *settled* rather than re-added: the start event already put
        the tool's name on screen, and a second row for the same call would
        show the work twice. Returns ``None`` when no row carries that id (a
        page that mounted mid-turn, so it never saw the start), and the caller
        then appends the finished row instead.

        *before*/*after* are the text either side of a file change. The event
        carries them so a settled row draws the same numbered preview a row
        rebuilt from the item log does; without them the preview only appeared
        after a refetch.
        """
        if not execution_id:
            return None
        for entry in self.entries:
            if entry.kind == "tool" and entry.execution_id == execution_id:
                entry.running = False
                entry.awaiting = False
                entry.ok = ok
                entry.duration_ms = duration_ms
                entry.output = sanitize(output)
                entry.before = sanitize(before) if before else ""
                entry.after = sanitize(after) if after else ""
                entry.details = {**entry.details, "output": output}
                # The flash is the completion being noticed (REND-18).
                entry.flash_since = frame
                return entry
        return None

    def add_reasoning(self, text: str, *, seconds: float | None = None) -> TranscriptEntry:
        """Append the model's reasoning (REND-11): a ``∴ summary`` row, dimmed."""
        return self._add(
            TranscriptEntry(kind="reasoning", text=text, seconds=seconds)
        )

    def add_plan(
        self,
        plan: str,
        *,
        approved: bool = False,
        agent: str = "Claude",
        decision: str = "",
        awaiting: bool = False,
    ) -> TranscriptEntry:
        """Append a plan the model wrote; it is drawn in its box.

        *awaiting* means the daemon is still waiting for the answer, so the
        entry carries the plan and no decision; *decision* is what was recorded
        once it is answered (a mode name for an approval).
        """
        return self._add(
            TranscriptEntry(
                kind="plan",
                text=plan,
                ok=approved,
                agent=agent,
                decision=decision,
                awaiting=awaiting,
            )
        )

    def add_notice(self, severity: str, title: str, body: str = "") -> TranscriptEntry:
        """Append a notice; *severity* is ``error``, ``warning``, ``info`` or ``success``."""
        return self._add(
            TranscriptEntry(kind="notice", severity=severity_of(severity), text=title, output=body)
        )

    def _add(self, entry: TranscriptEntry) -> TranscriptEntry:
        # Sanitised once on the way in so the model never holds an escape
        # sequence (a copy, search or export of the history must not either);
        # ``render_entry`` sanitises again for entries a caller built directly.
        entry = entry.sanitized()
        entry.timestamp = entry.timestamp or time.time()
        self.entries.append(entry)
        return entry

    def clear(self) -> None:
        """Forget every entry (a new session reuses the same model)."""
        self.entries.clear()

    # ── rendering ────────────────────────────────────────────────────────────

    def answer_width(self, width: int) -> int:
        """The measure an answer is rendered to when the view is *width* wide.

        The cap applies to prose only: a tool's output keeps the full width,
        since it is often a log line that should not be rewrapped narrower than
        the terminal.
        """
        width = max(1, width)
        cap = limit("answer.max_width", self.max_answer_width or 0)
        if cap > 0:
            return min(width, cap)
        return width

    def render(self, width: int, *, marks: dict | None = None) -> list[Text]:
        """Every entry as styled rows at *width*, blank rows between distinct blocks.

        A run of tool calls becomes one :func:`summary_row`; an answer is
        followed by its :func:`assistant_metadata` footer. Blank rows separate
        one block from the next, which is what makes a long conversation
        scannable.

        *marks*, when given, is filled with positions the page needs and cannot
        work out itself without rendering a second time — today just
        ``last_prompt``: ``(row_index, text)`` for the last user message, which
        is what the sticky header (TERM-09) shows once it has scrolled away.
        ``None`` when no prompt was drawn.
        """
        width = max(1, width)
        rows: list[Text] = []
        previous_kind = ""
        commands = 0
        agents = 0
        thoughts = 0
        reads = 0
        listings = 0
        writes = 0
        others: dict[str, int] = {}
        thoughts_seconds: float | None = None
        last_prompt: tuple[int, str] | None = None

        def flush_tools() -> None:
            nonlocal commands, thoughts, reads, listings, writes, agents, thoughts_seconds
            if commands or thoughts or reads or listings or writes or agents or others:
                if rows and _needs_gap(previous_kind, "summary"):
                    rows.append(Text(""))
                rows.append(
                    summary_row(
                        commands,
                        thoughts,
                        reads=reads,
                        listings=listings,
                        writes=writes,
                        agents=agents,
                        seconds=thoughts_seconds,
                        width=width,
                        others=dict(others),
                    )
                )
            commands = 0
            agents = 0
            thoughts = 0
            reads = 0
            listings = 0
            writes = 0
            others.clear()
            thoughts_seconds = None

        for entry in self._shown_entries():
            if self.focus_view and entry.kind not in FOCUS_KINDS:
                # Focus view: only what the user said and what the agent
                # answered, so a long autonomous turn reads as a conversation.
                continue
            if entry.kind == "reasoning" and self.collapse_tools:
                # REND-12: the collapsed view folds the thinking span into the
                # run's grouped line (``Thought for 8s, read 1 file``) instead of
                # drawing a row of its own, which is what the reference does —
                # the detailed view is where the ``∴`` summaries belong.
                thoughts += 1
                if entry.seconds is not None:
                    thoughts_seconds = (thoughts_seconds or 0.0) + entry.seconds
                continue
            if entry.kind == "tool" and self.collapse_tools and (traits := _traits(entry.tool)).collapse:
                thoughts += entry.thoughts
                # A call still in flight is not counted: the line is past tense
                # (``Ran 1 shell command``), and the live tail below it already
                # shows the running call. Counting it said the work was over
                # while ``● Bash(sleep 8 && echo ok)`` was still on screen.
                if entry.running:
                    continue
                # The verbs are separate counters: a turn that read two files
                # did not "run 2 commands", and saying so would misreport the
                # one thing a user checks a collapsed run for.
                match traits.group:
                    case "reads":
                        reads += 1
                    case "listings":
                        listings += 1
                    case "writes":
                        writes += 1
                    case "agents":
                        agents += 1
                    case "commands":
                        commands += 1
                    case group:
                        others[group] = others.get(group, 0) + 1
                continue
            flush_tools()
            if rows and _needs_gap(previous_kind, entry.kind):
                rows.append(Text(""))
            measure = width
            if entry.kind in ("agent", "header"):
                measure = self.answer_width(width)
            if entry.kind == "user":
                # Recorded before the rows go down: the sticky header needs
                # the row the prompt starts on to know when it has scrolled
                # away (TERM-09).
                last_prompt = (len(rows), entry.text)
            rows.extend(self.render_entry(entry, measure))
            previous_kind = entry.kind
        # The answer still arriving is drawn last, under everything already
        # recorded, so a long reply grows in place while the model writes it.
        if self.streaming is not None and self.streaming.text:
            if rows and _needs_gap(previous_kind, "agent"):
                rows.append(Text(""))
            rows.extend(self.render_entry(self.streaming, self.answer_width(width)))
        flush_tools()
        if marks is not None:
            marks["last_prompt"] = last_prompt
        return rows

    def _shown_entries(self) -> list[TranscriptEntry]:
        """The recorded entries, after any plugin has hidden, changed or added some."""
        if not points.has("filter", ENTRIES):
            return self.entries
        try:
            shown = list(points.apply(ENTRIES, list(self.entries), transcript=self) or [])
            if not all(isinstance(entry, TranscriptEntry) for entry in shown):
                raise TypeError("expected a list of TranscriptEntry")
            return shown
        except Exception as exc:
            report_point(ENTRIES, exc)
            return self.entries

    def render_entry(self, entry: TranscriptEntry, width: int) -> list[Text]:
        """One entry's rows at *width*, including an answer's metadata footer.

        The kind's renderer comes from ``tui.rows``; a kind nobody draws reads as
        an answer. ``tui.row.lines`` then has the last word on the finished rows.
        """
        width = max(1, width)
        # Every string here came from the daemon, so none of it is trusted: the
        # sanitiser runs on the way in (``_add``) *and* here, because a caller
        # may build a ``TranscriptEntry`` directly (TERM-25). It is idempotent,
        # so the second pass on already-clean text costs one search.
        entry = entry.sanitized()
        own = _OWN_ROWS.get(entry.kind, Transcript._agent_rows)
        rows = guarded(ROWS, entry.kind, own, "rows", self, entry, width)
        return filter_rows(LINES, rows, width, entry=entry, transcript=self)

    def _user_rows(self, entry: TranscriptEntry, width: int) -> list[Text]:
        return user_band(entry.text, width)

    def _header_rows(self, entry: TranscriptEntry, width: int) -> list[Text]:
        return [agent_metadata_or_blank(entry, width)]

    def _tool_rows(self, entry: TranscriptEntry, width: int) -> list[Text]:
        return tool_row(
            entry.tool,
            entry.args,
            ok=entry.ok,
            duration_ms=entry.duration_ms,
            width=width,
            output=entry.output,
            # The ``⎿`` block's own inputs. ``sanitized()`` used to drop
            # them and this call used to omit them, so a ``Write`` row drew
            # its result line but never the numbered preview Claude Code
            # puts under it, and a rejected call lost its reason.
            result=entry.result,
            before=entry.before,
            after=entry.after,
            path=entry.path,
            task_id=entry.task_id,
            timeout=entry.timeout,
            background=entry.background,
            rejected=entry.rejected,
            rejection_reason=entry.rejection_reason,
            # The marker spins only while the call really is in flight
            # (REND-18) — a row rebuilt from the item log has no duration
            # *and* is not running, and a spinner there would never stop.
            frame=self.frame,
            running=entry.running,
            awaiting=entry.awaiting,
            replaying=self.replaying,
            flash_since=entry.flash_since,
            details=entry.details,
        )

    def _reasoning_rows(self, entry: TranscriptEntry, width: int) -> list[Text]:
        return reasoning_rows(entry.text, width=width)

    def _notice_rows(self, entry: TranscriptEntry, width: int) -> list[Text]:
        return _notice_rows(entry.text, entry.output, severity_of(entry.severity), width)

    def _plan_rows(self, entry: TranscriptEntry, width: int) -> list[Text]:
        # The plan the daemon recorded, in its box, under its decision
        # (PLAN-04). An *awaiting* plan carries no closing row: the answer
        # has not arrived, and drawing "Plan rejected" over a question the
        # user was still being asked is the transcript inventing state.
        from agt.tui.plan_prompt import plan_decision_row, rejected_plan_rows

        return rejected_plan_rows(
            entry.text,
            width,
            note=plan_decision_row(
                approved=entry.ok,
                decision=entry.decision or entry.mode,
                awaiting=entry.awaiting,
            ),
            assistant=entry.agent or "Claude",
        )

    def _agent_rows(self, entry: TranscriptEntry, width: int) -> list[Text]:
        rows = _answer_rows(entry.text, width)
        # The turn summary is Claude Code's closing line; the older metadata row
        # stays available but only prints when there is no duration to report,
        # so a turn never wears two footers. ``ui.show_turn_duration = false``
        # drops it entirely (REND-13, Claude Code's own ``showTurnDuration``).
        if not self.show_turn_duration:
            return rows
        footer = turn_summary(
            seconds=entry.seconds,
            seed=f"{entry.text[:64]}{entry.timestamp}",
            done_at=_clock(entry.timestamp),
            tokens_out=entry.tokens_out,
            shells_running=entry.shells_running,
            monitors_running=entry.monitors_running,
            width=width,
        )
        if footer.plain:
            rows.append(Text(""))
            rows.append(footer)
        return rows


#: agt's own renderer per entry kind; ``agent`` also draws every other kind.
_OWN_ROWS: dict[str, Callable[[Transcript, TranscriptEntry, int], list[Text]]] = {
    "user": Transcript._user_rows,
    "agent": Transcript._agent_rows,
    "header": Transcript._header_rows,
    "tool": Transcript._tool_rows,
    "reasoning": Transcript._reasoning_rows,
    "notice": Transcript._notice_rows,
    "plan": Transcript._plan_rows,
}
ROWS = registry("tui.rows", _OWN_ROWS, "Transcript entry kind → fn(transcript, entry, width) -> rows.")

ENTRIES = points.declare(
    "tui.transcript.entries",
    "filter",
    "The transcript's entries before a repaint; return the list to draw (context: transcript).",
)
LINES = points.declare(
    "tui.row.lines", "filter", "One entry's finished rows (context: entry, width, transcript)."
)


@part("format.clock", "text")
def _clock(timestamp: float) -> str:
    """``12:58 PM`` for a unix *timestamp*; empty when the entry has none."""
    if not timestamp:
        return ""
    try:
        moment = datetime.fromtimestamp(timestamp)
    except (OverflowError, OSError, ValueError):
        return ""
    hour = moment.strftime("%I").lstrip("0") or "12"
    return f"{hour}:{moment.strftime('%M %p')}"


@part("format.turn_seconds", "text")
def _short_seconds(seconds: float) -> str:
    """``7s``, ``1m 32s``, ``2m 7s`` — the form a turn summary uses."""
    total = int(max(0.0, seconds))
    if total < 60:
        return f"{total}s"
    minutes, rest = divmod(total, 60)
    return f"{minutes}m {rest}s" if rest else f"{minutes}m"


@part("turn.verb", "text")
def turn_verb(seconds: float, *, seed: str = "") -> str:
    """Which verb a finished turn reports, stable for the same turn."""
    if seconds < 1:
        # A turn that took under a second reports the plainest verb; "Cogitated
        # for 0s" is a claim the turn did not earn.
        return "Worked"
    verbs = TURN_VERBS
    if RUNNING_VERBS._layers:
        verbs = tuple(verb for verb, _participle in entries(RUNNING_VERBS, str)) or TURN_VERBS
    index = (sum(ord(ch) for ch in seed) + int(seconds)) % len(verbs)
    return verbs[index]


@part("turn.summary", "row")
def turn_summary(
    *,
    seconds: float | None = None,
    seed: str = "",
    done_at: str = "",
    shells_running: int = 0,
    monitors_running: int = 0,
    agents_running: int = 0,
    tokens_out: int = 0,
    width: int = 0,
) -> Text:
    """``✻ Worked for 10s · done 12:58 PM``, Claude Code's turn-summary line.

    The ``✻`` sits in **column 0**, not at the answer's inset: in every
    reference capture the closing line starts under the ``●``/``❯`` marker
    column, which is what makes it read as the end of the turn rather than as
    another row of the answer (``captures/tui/06-first-exchange.txt``,
    ``16-edit-write-bash-results.txt``)::

        ● Four lines received.

        ✻ Worked for 10s · done 12:58 PM

    Every part is conditional and nothing is fabricated: a turn with an unknown
    duration says ``✻ Done``, and the background counts appear only when
    something is actually still running. ``width`` is accepted for call-site
    symmetry with the other row builders and no longer shifts the mark.
    """
    del width  # kept so callers do not have to change; the line is flush left
    g = glyphs()
    row = Text()
    if agents_running:
        plural = "agent" if agents_running == 1 else "agents"
        body = f"Waiting for {agents_running} background {plural} to finish"
    elif seconds is not None and seconds >= 0:
        body = f"{turn_verb(seconds, seed=seed)} for {_short_seconds(seconds)}"
    else:
        body = "Done"
    row.append(f"{g.flower} ", style=style("accent"))
    row.append(body, style=style("subtle"))
    if not agents_running:
        if done_at:
            row.append(f" {g.sep} ", style=style("subtle"))
            row.append(f"done {done_at}", style=style("subtle"))
        if shells_running:
            noun = "shell" if shells_running == 1 else "shells"
            row.append(f" {g.sep} ", style=style("subtle"))
            row.append(f"{shells_running} {noun} still running", style=style("subtle"))
        if monitors_running:
            noun = "monitor" if monitors_running == 1 else "monitors"
            row.append(f" {g.sep} ", style=style("subtle"))
            row.append(f"{monitors_running} {noun} still running", style=style("subtle"))
    if tokens_out:
        row.append(f" {g.sep} ", style=style("subtle"))
        row.append(f"{tokens_out:,} tokens", style=style("subtle"))
    return row


def agent_metadata_or_blank(entry: TranscriptEntry, width: int = 0) -> Text:
    """A ``header`` entry is rendered as a bare metadata footer."""
    return assistant_metadata(
        mode=entry.mode,
        agent=entry.agent or entry.text,
        model=entry.model,
        seconds=entry.seconds,
        tokens_out=entry.tokens_out,
        width=width,
    )


@part("row.gap", "flag")
def _needs_gap(previous: str, current: str) -> bool:
    """Whether a blank row separates an entry of *current* from one of *previous*."""
    if not previous or previous == "header":
        return False
    if previous == current:
        # One block: a streamed answer, a pile of notices.
        return current in {"user", "header"}
    return True
