"""The transcript: the conversation as a narrative, one quiet row at a time (TUX-06).

The transcript is not a log. Each event costs one row, the user's words get a
band of their own, and detail only appears where it earns its place::

    ❯ refactor the scheduler
      and add tests

    ◆ reviewer · sonnet-4.6 · 14:02
    The scheduler now takes a clock, so the tests can drive time.

    ● Read src/agt/broker/queue.py                    12 ms
      └ 84 lines
    ● Bash pytest -q                                  1.2s
      └ 29 passed
    ✗ Bash pytest -q                                  0.8s
      └ E   ImportError: no module named foo

     ✗ No runtime connection.
       Start it with `agt daemon`.
    ✾ Worked for 37s

Visual contract
---------------
* **User message** — a band whose background is the ``user_bg`` token, spanning
  the full width, with a hanging indent under ``❯ ``. A message longer than
  twelve lines is condensed to four lines plus ``[+N more lines]`` in ``muted``.
* **Agent header** — ``◆ name · model · HH:MM``: the diamond in ``agent``, the
  name bold ``agent``, the model (short, see :func:`agt.tui.formatters.short_model`)
  and the time ``muted``. It prints only when the agent or its model changes,
  so a plain conversation has no headers at all.
* **Assistant answer** — plain text at the left margin, no band, wrapped (never
  cut) to the width.
* **Tool call** — one row: ``● Verb target ……… duration``. The marker is ``●``
  in ``muted`` for success and ``✗`` in ``danger`` for a failure; the verb is
  bold ``text``; the target is ``muted`` and, when it has to be shortened, keeps
  its filename (``src/…/queue.py``); the duration is right-aligned in ``muted``.
  A result expands to at most six rows under a ``└ `` elbow in ``muted``, the
  last row of a failure (the error itself) in ``danger``.
* **Notice** — always an :class:`agt.tui.notice.Notice`, so errors, warnings,
  info and success read the same everywhere in the TUI.
* **Timing** — ``✾ Worked for 37s``: the flower in ``accent``, the words in
  ``muted``, once per completed turn.

Every colour is a theme token and every non-ASCII character a
:func:`agt.tui.theme.glyphs` glyph, resolved at render time, so a theme change
restyles history too. There is no Textual dependency here: the module produces
lists of :class:`rich.text.Text` and can be unit-tested or embedded anywhere.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from agt.tui.formatters import compact_duration, middle_truncate, short_model, wrap_display_text
from agt.tui.notice import Notice, Severity, severity_of
from agt.tui.theme import glyphs, style

__all__ = [
    "Transcript",
    "TranscriptEntry",
    "agent_header",
    "timing_row",
    "tool_row",
    "user_band",
]

#: A user message with more lines than this is condensed.
USER_BAND_LINES = 12
#: How many of a condensed message's lines stay.
_USER_KEEP_LINES = 4
#: The most result rows one tool call expands to.
OUTPUT_ROWS = 6

#: Tool names whose verb reads better than a title-cased identifier.
_VERBS: dict[str, str] = {
    "read": "Read",
    "read_file": "Read",
    "view_file": "Read",
    "edit": "Edit",
    "edit_file": "Edit",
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
}


# ── small formatting helpers ──────────────────────────────────────────────────


def _verb(tool: str) -> str:
    """The word that names the action: ``read_file`` → ``Read``, ``my_tool`` → ``My tool``."""
    name = (tool or "").strip()
    if not name:
        return "Tool"
    known = _VERBS.get(name)
    if known:
        return known
    return name.replace("_", " ").replace("-", " ").capitalize()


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


def _clock(timestamp: float) -> str:
    """The local wall-clock time of *timestamp* as ``HH:MM``, or ``""`` when unknown."""
    if not timestamp:
        return ""
    try:
        return time.strftime("%H:%M", time.localtime(float(timestamp)))
    except (TypeError, ValueError, OSError):
        return ""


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
    for character in text:
        size = cell_len(character)
        if used + size > keep:
            break
        out.append(character)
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


# ── user message ──────────────────────────────────────────────────────────────


def user_band(text: str, width: int) -> list[Text]:
    """The user's message as a ``user_bg`` band with a hanging indent.

    The band spans the full *width*: every row carries the ``user_bg``
    background, so the message reads as one block rather than as prose. The
    opening ``❯ `` is bold ``accent``, later rows and wrapped continuations
    indent to the same column. More than :data:`USER_BAND_LINES` lines keep the
    first four and end with ``[+N more lines]`` in ``muted``.
    """
    width = max(1, width)
    g = glyphs()
    base = style("text", background="user_bg")
    body = style("text", background="user_bg")
    prompt = f"{g.prompt} "
    gutter = cell_len(prompt)
    room = max(1, width - gutter)

    lines = (text or "").splitlines() or [""]
    condensed = len(lines) > USER_BAND_LINES
    if condensed:
        hidden = len(lines) - _USER_KEEP_LINES
        lines = [*lines[:_USER_KEEP_LINES], f"[+{hidden} more lines]"]

    rows: list[Text] = []
    for index, line in enumerate(lines):
        marker = condensed and index == len(lines) - 1
        for position, piece in enumerate(wrap_display_text(line, room)):
            row = Text(style=base)
            if index == 0 and position == 0:
                row.append(prompt, style=style("accent", bold=True))
            else:
                row.append(" " * gutter)
            row.append(piece, style=style("muted") if marker else body)
            if row.cell_len < width:
                row.pad_right(width)
            rows.append(row)
    return rows


# ── agent header & answer ────────────────────────────────────────────────────


def agent_header(agent: str, model: str = "", timestamp: float = 0.0) -> Text:
    """``◆ reviewer · sonnet-4.6 · 14:02``, or an empty row when the agent is unnamed.

    The diamond is ``agent``, the name bold ``agent``; the model and the clock
    time are ``muted`` after the theme's ``sep`` glyph.
    """
    g = glyphs()
    name = (agent or "").strip()
    if not name:
        return Text("")
    row = Text()
    row.append(f"{g.diamond} ", style=style("agent"))
    row.append(name, style=style("agent", bold=True))
    for part in (short_model(model) if model else "", _clock(timestamp)):
        if part:
            row.append(f" {g.sep} {part}", style=style("muted"))
    return row


def _answer_rows(text: str, width: int) -> list[Text]:
    """The assistant's answer at the left margin, wrapped to *width*."""
    return [row for line in _wrap_plain(text or "", width) for row in _wrap_rich(line, width)]


# ── tool rows ────────────────────────────────────────────────────────────────


def tool_row(
    tool: str,
    args: str = "",
    *,
    ok: bool = True,
    duration_ms: float | None = None,
    width: int = 80,
    output: str = "",
    frame: int | None = None,
) -> list[Text]:
    """One quiet tool row plus, when there is any, its result under a ``└ `` elbow.

    The row is ``● Verb target ……… duration``: the marker ``●`` in ``muted``
    (``✗`` bold ``danger`` for a failure), the verb bold ``text``, the target
    ``muted`` and shortened only when it cannot fit, the duration right-aligned
    in ``muted``. Result rows are wrapped and prefixed with ``└ `` in ``muted``;
    a failure shows its last :data:`OUTPUT_ROWS` lines and paints its final row
    — the error itself — in ``danger``.
    """
    width = max(8, width)
    g = glyphs()
    duration = _duration_text(duration_ms)
    if frame is not None and ok and not duration:
        # Still running: OpenCode turns a braille spinner where the marker sits
        # and adds no duration, because there is no finished span to report.
        spinner = getattr(g, "tool_spinner", ())
        marker = spinner[frame % len(spinner)] if spinner else g.bullet
        marker_token = "accent"
    else:
        marker = g.bullet if ok else g.fail
        marker_token = "muted" if ok else "danger"

    row = Text()
    row.append(f"{marker} ", style=style(marker_token, bold=not ok))
    row.append(_verb(tool), style=style("text", bold=True))
    room = width - row.cell_len - (len(duration) + 2 if duration else 0) - 1
    target = _target(args, room)
    if target:
        row.append(" ")
        row.append(target, style=style("muted"))
    if duration:
        row.append(" " * max(2, width - row.cell_len - len(duration)))
        row.append(duration, style=style("muted"))
    if row.cell_len > width:
        row.truncate(width, overflow="ellipsis")

    return [row, *_output_rows(output, width=width, ok=ok)]


def _output_rows(output: str, *, width: int, ok: bool) -> list[Text]:
    """The ``└ `` rows under a tool call: at most :data:`OUTPUT_ROWS`, wrapped not cut."""
    if not output or not output.strip():
        return []
    g = glyphs()
    lines = output.strip().splitlines()
    shown = lines[:OUTPUT_ROWS] if ok else lines[-OUTPUT_ROWS:]
    pieces = [row for line in shown for row in _wrap_plain(line, width - 2)]
    if not pieces:
        return []
    rows: list[Text] = []
    for index, piece in enumerate(pieces):
        gutter = f"{g.elbow} " if index == 0 else "  "
        row = Text(gutter, style=style("muted"))
        row.append(piece.plain, style=style("muted"))
        if not ok and index == len(pieces) - 1:
            row.stylize(style("danger"), len(gutter))
        rows.append(row)
    return rows


# ── timing row ───────────────────────────────────────────────────────────────


def timing_row(seconds: float) -> Text:
    """``✾ Worked for 37s``: the flower in ``accent``, the words in ``muted``."""
    g = glyphs()
    try:
        elapsed = max(0.0, float(seconds))
    except (TypeError, ValueError):
        elapsed = 0.0
    row = Text()
    row.append(f"{g.flower} ", style=style("accent"))
    row.append(f"Worked for {compact_duration(elapsed)}", style=style("muted"))
    return row


# ── notices ──────────────────────────────────────────────────────────────────


def _notice_rows(text: str, body: str, severity: Severity, width: int) -> list[Text]:
    """A :class:`Notice`'s rows; its body may wrap onto several."""
    notice = Notice(severity, text, body)
    rendered = notice.render(max(1, width))
    rows = rendered.split("\n", allow_blank=True)
    return rows or [Text("")]


# ── the transcript ───────────────────────────────────────────────────────────


@dataclass
class TranscriptEntry:
    """One narrative event: what was said or done, by whom, and how it went."""

    #: ``user`` | ``agent`` | ``tool`` | ``notice`` | ``header``.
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
    timestamp: float = 0.0
    severity: str = "info"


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

    # ── building ─────────────────────────────────────────────────────────────

    def add_user(self, text: str) -> TranscriptEntry:
        """Append a user message (drawn as a ``user_bg`` band)."""
        return self._add(TranscriptEntry(kind="user", text=text))

    def add_agent(self, text: str, agent: str = "", model: str = "") -> TranscriptEntry:
        """Append an assistant answer; a change of *agent* or *model* prints a header."""
        return self._add(TranscriptEntry(kind="agent", text=text, agent=agent, model=model))

    def add_tool(
        self,
        tool: str,
        args: str = "",
        ok: bool = True,
        duration_ms: float | None = None,
        output: str = "",
        agent: str = "",
    ) -> TranscriptEntry:
        """Append one tool call: a single row plus its result rows."""
        return self._add(
            TranscriptEntry(
                kind="tool",
                tool=tool,
                args=args,
                ok=ok,
                duration_ms=duration_ms,
                output=output,
                agent=agent,
            )
        )

    def add_notice(self, severity: str, title: str, body: str = "") -> TranscriptEntry:
        """Append a notice; *severity* is ``error``, ``warning``, ``info`` or ``success``."""
        return self._add(
            TranscriptEntry(kind="notice", severity=severity_of(severity), text=title, output=body)
        )

    def _add(self, entry: TranscriptEntry) -> TranscriptEntry:
        entry.timestamp = entry.timestamp or time.time()
        self.entries.append(entry)
        return entry

    def clear(self) -> None:
        """Forget every entry (a new session reuses the same model)."""
        self.entries.clear()

    # ── rendering ────────────────────────────────────────────────────────────

    def render(self, width: int) -> list[Text]:
        """Every entry as styled rows at *width*, blank rows between distinct blocks.

        Consecutive tool calls, and a continuing answer, form one block: no
        blank row separates them. An agent header is printed only when the agent
        or its model changes, so replayed history reads as one voice at a time.
        """
        width = max(1, width)
        rows: list[Text] = []
        previous_kind = ""
        announced: tuple[str, str] | None = None
        for entry in self.entries:
            if rows and _needs_gap(previous_kind, entry.kind):
                rows.append(Text(""))
            body = entry
            if entry.kind == "agent":
                name = entry.agent.strip()
                identity = (name, entry.model.strip())
                if name and identity != announced:
                    rows.append(agent_header(name, entry.model, entry.timestamp))
                    announced = identity
                body = replace(entry, agent="")
            rows.extend(self.render_entry(body, width))
            previous_kind = entry.kind
        return rows

    def render_entry(self, entry: TranscriptEntry, width: int) -> list[Text]:
        """One entry's rows at *width*; an agent entry prints its own header first."""
        width = max(1, width)
        kind = entry.kind
        if kind == "user":
            return user_band(entry.text, width)
        if kind == "header":
            header = agent_header(entry.agent or entry.text, entry.model, entry.timestamp)
            return [header] if header.plain else []
        if kind == "tool":
            return tool_row(
                entry.tool,
                entry.args,
                ok=entry.ok,
                duration_ms=entry.duration_ms,
                width=width,
                output=entry.output,
            )
        if kind == "notice":
            return _notice_rows(entry.text, entry.output, severity_of(entry.severity), width)
        rows: list[Text] = []
        if kind == "agent" and entry.agent.strip():
            header = agent_header(entry.agent, entry.model, entry.timestamp)
            if header.plain:
                rows.append(header)
        rows.extend(_answer_rows(entry.text, width))
        return rows


def _needs_gap(previous: str, current: str) -> bool:
    """Whether a blank row separates an entry of *current* from one of *previous*."""
    if not previous or previous == "header":
        return False
    if previous == current:
        # One block: a streamed answer, a run of tool calls, a pile of notices.
        return current in {"user", "header"}
    return True
