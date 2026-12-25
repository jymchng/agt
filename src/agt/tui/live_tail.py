"""The live tail of a running shell command (REND-10).

While a foreground ``Bash`` call runs, Claude Code streams its output into the
transcript and keeps only a window of it on screen, so the user can see the
command is alive without the row growing without bound
(``research-captures/20-bash-long-running.txt``)::

    ● Bash(make slow)
      ⎿  for i in 1 2 3 4 5 6 7 8; do echo tick $i; sleep 1; done
         tick 1
         tick 2
         … +6 lines (8s · timeout 10m)

and, while it is still running, the elapsed time and the command's timeout
(``research-captures/21-queued-input.txt``)::

      Bash(sleep 20 && echo finished)
      ⎿  Running… (9s · timeout 30s)
         (ctrl+b to run in background)

The live window is:

* the last :data:`TAIL_LINES` output lines the daemon streamed, then
* ``… +N lines (<elapsed> · timeout <t>)`` for the rest, where ``N`` counts the
  lines *not* shown, then
* after :data:`BACKGROUND_HINT_AFTER` seconds, the hint that the call can be
  moved to the background.

With no output yet the first row is ``⎿  Running… (<elapsed> · timeout <t>)``
instead of a tail, which is what a user sees for ``sleep 20``.

The hanging marker is the theme's ``elbow`` glyph — the same one the finished
call's preview uses (its shape is REND-06's row, not this one's) — so the live
window and the preview it collapses into line up column for column.

**On completion the live rows vanish.** ``agt.tui.transcript.Transcript.add_tool``
draws the 3-line ``⎿`` preview for a finished call (REND-07), so keeping the
live window would show every line twice. :meth:`LiveTail.finish` therefore
makes :meth:`LiveTail.render` return nothing, and the caller drops the tail.

Everything here is pure: :func:`live_rows` takes the buffered lines, the
elapsed seconds and the timeout and returns styled :class:`rich.text.Text`
rows, so the whole grammar is unit-testable without a terminal. The session
page owns the widget, the per-call bookkeeping (:class:`LiveTails`) and the
one-second cadence (:class:`LiveTailTicker`).

Sanitising
----------
Tool output is untrusted daemon text: it goes through
:func:`agt.tui.sanitize.sanitize` when a line is buffered *and* again at render
time (it is idempotent), so an escape sequence copied in from a program's
output can neither reach the terminal nor survive in the buffer.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from rich.text import Text

from agt.events.models import TOOL_COMPLETED, TOOL_FAILED, TOOL_OUTPUT, TOOL_STARTED
from agt.tui.parts import declare_limit, limit, part
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, style

__all__ = [
    "BACKGROUND_HINT_AFTER",
    "BACKGROUND_KEY",
    "DEFAULT_TIMEOUT",
    "TAIL_LINES",
    "TICK_SECONDS",
    "LiveTail",
    "LiveTailTicker",
    "LiveTails",
    "background_hint",
    "format_span",
    "live_rows",
    "running_line",
    "summary_line",
]

#: How many output lines the live window shows. Two, because the window is a
#: *horizon*, not a log: the user wants to see that output is arriving and what
#: the last thing said was, and every extra row pushes the composer down while
#: the command runs. The reference leaves exactly this much
#: (``20-bash-long-running.txt``: ``tick 1``, ``tick 2``, then ``… +6 lines``),
#: and two rows keep the running block a fixed height whatever the command
#: prints, so the transcript does not jump as each line lands.
TAIL_LINES = declare_limit("live.tail_lines", 2)

#: After this many seconds a running call gains the "put it in the background"
#: hint (T-BG-02: "after ~15 s", ``round2-trial-notes-scratch.md``). The hint
#: names one stroke, because one stroke is what agt acts on.
BACKGROUND_HINT_AFTER = declare_limit("live.hint_after", 15.0)

#: How often the elapsed time in the live window is recomputed, in seconds.
#: One second is the contract ("with the elapsed time ticking every second")
#: and the only cadence worth a repaint: a faster tick would redraw the same
#: number.
TICK_SECONDS = declare_limit("live.tick_seconds", 1.0)

#: The key that moves a running foreground call to the background, as the
#: keybinding registry names it (``wtf``-style ``ctrl+<letter>``). Claude Code
#: binds ``Ctrl+B`` to this (T-BG-02). It lives here, once, because the hint
#: string must not be spelled out at a call site: outside tmux the hint names
#: this key alone.
BACKGROUND_KEY = "ctrl+b"

#: The Bash tool's timeout when the model does not pass one, in seconds
#: (``agt.turns.tools.Bash``'s ``args.get("timeout", 120.0)``). The live window
#: prints it so the user can see how long the wait is; it is restated rather
#: than imported because the TUI must not import the runtime's tool layer (the
#: dependency runs daemon → client, never the other way).
DEFAULT_TIMEOUT = 120.0

#: The events that end a call's live window. ``tool.execution.completed`` and
#: ``failed`` are what the daemon emits; ``cancelled`` is included because a
#: cancelled turn also stops streaming and must not leave a tail behind.
_CLOSING_EVENTS = frozenset({TOOL_COMPLETED, TOOL_FAILED, "tool.execution.cancelled"})


# ── formatting ───────────────────────────────────────────────────────────────


@part("format.span", "text")
def format_span(seconds: float | None) -> str:
    """``8s``, ``30s``, ``1m5s``, ``10m``, ``1h2m3s`` — no spaces, compact.

    One formatter for both numbers the live window prints (the elapsed time and
    the command's timeout), because the reference prints them in the same
    shape: ``(9s · timeout 30s)`` and ``(8s · timeout 10m)``. Seconds are
    dropped below a minute, a whole minute prints as ``10m`` (not ``10m0s``),
    and hours appear only when the span really has one.

    ``None`` (a timeout the caller does not know) formats as the empty string,
    so a caller can test it to omit the whole segment rather than print
    ``timeout None``.
    """
    if seconds is None:
        return ""
    try:
        total = int(max(0.0, float(seconds)))
    except (TypeError, ValueError):
        return ""
    hours, rest = divmod(total, 3_600)
    minutes, secs = divmod(rest, 60)
    out = ""
    if hours:
        out += f"{hours}h"
    if minutes:
        out += f"{minutes}m"
    if secs or not out:
        out += f"{secs}s"
    return out


def _truthy(value: object) -> bool:
    """Whether a model-supplied flag is set (``true``, ``"true"``, ``1`` …).

    The same reading :func:`agt.turns.tools._truthy` uses, repeated here because
    the TUI must not import the runtime's tool layer (the daemon and the client
    are separate processes with separate dependencies).
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().casefold() in {"true", "1", "yes", "on"}
    if isinstance(value, (int, float)):
        return bool(value)
    return False


def _timeout_of(args: dict[str, Any]) -> float | None:
    """The ``timeout`` a Bash call was given, or ``None`` when it named none.

    The Bash tool's default (120 s) is what the daemon will actually use, and
    the reference prints the effective number rather than hiding it
    (``(9s · timeout 30s)``), so a call that passed no timeout still shows one.
    """
    value = args.get("timeout")
    if value is None:
        return DEFAULT_TIMEOUT
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT


def _budget(elapsed: float, timeout: float | None) -> str:
    """``8s · timeout 10m`` — the parenthetical body of both live lines."""
    parts = [format_span(elapsed)]
    limit = format_span(timeout)
    if limit:
        parts.append(f"timeout {limit}")
    return " · ".join(parts)


@part("live.running", "text")
def running_line(elapsed: float, timeout: float | None = None) -> str:
    """``Running… (9s · timeout 30s)``: the row for a call with no output yet."""
    return f"Running{glyphs().ellipsis} ({_budget(elapsed, timeout)})"


@part("live.hidden", "text")
def summary_line(hidden: int, elapsed: float, timeout: float | None = None) -> str:
    """``… +6 lines (8s · timeout 10m)``: how much of the output is not shown.

    *hidden* counts the lines the window is *not* showing. Only the plural form
    exists in the reference and a one-line remainder reads badly as ``+1 line``,
    so it is pluralised properly anyway: a wrong noun is a small thing, a
    fabricated count is not.
    """
    noun = "line" if hidden == 1 else "lines"
    return f"{glyphs().ellipsis} +{hidden} {noun} ({_budget(elapsed, timeout)})"


@part("live.hint", "text")
def background_hint(*, single_key: str = BACKGROUND_KEY, doubled: bool = False) -> str:
    """``(ctrl+b to run in background)``, the hint after 15 s.

    One stroke, because agt binds one stroke. The reference capture spells it
    ``(ctrl+b ctrl+b (twice) to run in background)``
    (``21-queued-input.txt``), and that doubling is Claude Code telling a tmux
    user that the prefix has to be paid first — the doubled form is not two agt
    bindings, and a reader who pressed Ctrl+B twice in agt was doing extra work
    for nothing. *doubled* stays as a parameter so the reference form can still
    be produced (a future tmux-aware caller may want the payment spelled out),
    but it defaults off: the hint has to describe the key that actually acts.
    """
    key = single_key.strip().lower() or BACKGROUND_KEY
    if not doubled:
        return f"({key} to run in background)"
    return f"({key} {key} (twice) to run in background)"


# ── rows ─────────────────────────────────────────────────────────────────────


def _fit(row: Text, width: int) -> Text:
    """Cut *row* to *width* cells, ending in the glyph set's ellipsis."""
    if width > 0 and row.cell_len > width:
        row.truncate(max(1, width), overflow="ellipsis")
    return row


@part("live.rows")
def live_rows(
    lines: Iterable[str],
    *,
    elapsed: float,
    timeout: float | None = DEFAULT_TIMEOUT,
    width: int = 80,
    hint_after: float | None = None,
    tail_lines: int | None = None,
    indent: int = 0,
    single_key: str = BACKGROUND_KEY,
    doubled_key: bool = True,
) -> list[Text]:
    """The live window for one running call, as styled rows.

    *lines* is everything the daemon has streamed so far, in order. The window
    is :data:`TAIL_LINES` of them plus, when anything is left over, a
    ``… +N lines (<elapsed> · timeout <t>)`` summary; once *elapsed* reaches
    *hint_after* the background hint is appended. With no lines at all the
    first row is ``⎿  Running… (<elapsed> · timeout <t>)``.

    A row is *truncated*, never wrapped: the window's height is the contract
    (the composer must not move as lines arrive), so a long line loses its tail
    to ``…`` instead of taking a second row.
    """
    width = max(8, width)
    if hint_after is None:
        hint_after = limit("live.hint_after", BACKGROUND_HINT_AFTER)
    if tail_lines is None:
        tail_lines = limit("live.tail_lines", TAIL_LINES)
    g = glyphs()
    # ``⎿  <text>`` and its continuations sit under the text, not under the
    # glyph: the reference indents every hanging row by ``[glyph][space][space]``
    # so the output reads as one block attached to the command
    # (``20-bash-long-running.txt``, ``21-queued-input.txt``).
    pad = " " * max(0, int(indent))
    # Capture 16's gutter exactly: two columns in, the elbow, one space. Every
    # hanging row after it is indented six, so the elbow keeps its own margin.
    lead = pad + "  " + g.elbow + " "
    hang = pad + " " * 6
    # Sanitised here as well as in :meth:`LiveTail.feed`: this function is
    # public and may be called with daemon text straight from an event, and the
    # sanitiser is idempotent (TERM-25).
    buffered = [sanitize(str(line)) for line in lines if line is not None]
    shown = buffered[-tail_lines:] if tail_lines > 0 else []
    hidden = len(buffered) - len(shown)

    rows: list[Text] = []
    if shown:
        for index, line in enumerate(shown):
            gutter = lead if index == 0 else hang
            row = Text(gutter, style=style("muted"))
            row.append(line, style=style("muted"))
            rows.append(_fit(row, width))
        if hidden:
            row = Text(hang, style=style("muted"))
            row.append(summary_line(hidden, elapsed, timeout), style=style("muted"))
            rows.append(_fit(row, width))
    else:
        row = Text(lead, style=style("muted"))
        row.append(running_line(elapsed, timeout), style=style("muted"))
        rows.append(_fit(row, width))

    if elapsed >= hint_after:
        row = Text(hang, style=style("subtle"))
        row.append(background_hint(single_key=single_key, doubled=doubled_key), style=style("subtle"))
        rows.append(_fit(row, width))
    return rows


# ── the per-call state machine ───────────────────────────────────────────────


@dataclass
class LiveTail:
    """One running call: what it is, what it has printed, and when it started.

    Pure apart from its buffer: :meth:`render` takes no clock, so a test can
    ask for any elapsed time, and the caller supplies ``now`` to
    :meth:`elapsed` when it wants a fixed clock.
    """

    #: The tool name as the daemon reported it (``Bash``); unused by the rows
    #: today but kept so a caller can label the block.
    tool: str = ""
    #: The command being run, when the daemon's ``started`` event carried it.
    command: str = ""
    #: The timeout the call was given, in seconds (``None`` = do not print it).
    timeout: float | None = DEFAULT_TIMEOUT
    #: The whole streamed output so far, oldest first, sanitised.
    lines: list[str] = field(default_factory=list)
    #: ``monotonic()`` when the call started, so the elapsed time is a clock
    #: span rather than a count of ticks that a dropped frame would lose.
    started: float = field(default_factory=time.monotonic)
    #: Set by :meth:`finish`; a finished tail renders nothing at all.
    finished: bool = False

    # ── inputs ───────────────────────────────────────────────────────────────

    def feed(self, line: str) -> bool:
        """Buffer one streamed line; ``True`` when the window changed.

        The line is sanitised here as well as in :func:`live_rows`, because the
        buffer must not hold an escape sequence: a line can be fed once and
        rendered many times, and the daemon's text is not trusted (TERM-25).
        An empty line is kept — a blank row in a command's output is real — but
        a ``None``/non-string is ignored.
        """
        if line is None:
            return False
        text = sanitize(str(line)).rstrip("\n")
        self.lines.append(text)
        return True

    def finish(self) -> None:
        """Close the call: from now on the live window renders nothing."""
        self.finished = True

    def header(self, width: int = 80) -> list[Text]:
        """``● Bash(make slow)``: the row the tail hangs under.

        Drawn by :func:`agt.tui.transcript.tool_row` — the same builder the
        finished call uses — so the running block and the row it collapses into
        share a grammar, a verb and a column. ``frame`` is left alone: the
        spinner is REND-18's business and a live tail is not the place to
        start a second animation clock.
        """
        from agt.tui.transcript import tool_row

        if not self.tool:
            return []
        return tool_row(self.tool, self.command, width=width)[:1]

    def elapsed(self, now: float | None = None) -> float:
        """Seconds since the call started (0 before it starts, never negative)."""
        moment = time.monotonic() if now is None else now
        return max(0.0, moment - self.started)

    # ── output ───────────────────────────────────────────────────────────────

    def render(
        self,
        *,
        elapsed: float | None = None,
        width: int = 80,
        now: float | None = None,
        tail_lines: int | None = None,
        indent: int = 0,
        single_key: str = BACKGROUND_KEY,
        doubled_key: bool = True,
    ) -> list[Text]:
        """The live rows now, or ``[]`` once the call has finished.

        *elapsed* overrides the clock (the ticker and the tests both use it);
        otherwise it is measured from *now* (or the wall clock). An empty list
        once finished is deliberate: the finished call's 3-line ``⎿`` preview
        is drawn by :meth:`agt.tui.transcript.Transcript.add_tool`, and drawing
        the live window on top of it would show the same output twice.
        """
        if self.finished:
            return []
        span = self.elapsed(now) if elapsed is None else max(0.0, float(elapsed))
        return live_rows(
            self.lines,
            elapsed=span,
            timeout=self.timeout,
            width=width,
            tail_lines=tail_lines,
            indent=indent,
            single_key=single_key,
            doubled_key=doubled_key,
        )


@part("live.command", "text")
def _tail_command(tool: str, args: dict[str, Any]) -> str:
    """What a running call is labelled with; a call with no label gets no live window."""
    del tool
    return str(args.get("command") or args.get("description") or "")


# ── the registry of running calls ────────────────────────────────────────────


class LiveTails:
    """The live tails of a session's running calls, keyed by ``execution_id``.

    The session page feeds this from the daemon's events and asks it for rows
    at render time, so the page keeps no per-call state of its own::

        tails.start(execution_id, tool="Bash", command="make", timeout=600)
        tails.feed(execution_id, "tick 1")
        rows = tails.render(width)        # in the transcript render
        tails.finish(execution_id)        # removes it; add_tool draws the preview

    Ordering is insertion order, so several concurrent calls read in the order
    they started rather than in whatever order a dict happened to hash.
    """

    def __init__(self, *, tail_lines: int | None = None) -> None:
        self._tails: dict[str, LiveTail] = {}
        self.tail_lines = tail_lines
        self._monotonic = time.monotonic

    def __len__(self) -> int:
        return len(self._tails)

    def __contains__(self, execution_id: str) -> bool:
        return execution_id in self._tails

    @property
    def active(self) -> bool:
        """Whether any call is still running (the ticker's on/off switch)."""
        return any(not tail.finished for tail in self._tails.values())

    def get(self, execution_id: str) -> LiveTail | None:
        return self._tails.get(execution_id)

    def start(
        self,
        execution_id: str,
        *,
        tool: str = "",
        command: str = "",
        timeout: float | None = None,
    ) -> LiveTail:
        """Begin tailing *execution_id*; returns the tail it created."""
        tail = LiveTail(
            tool=sanitize(str(tool)),
            command=sanitize(str(command)),
            timeout=timeout,
            started=self._monotonic(),
        )
        self._tails[str(execution_id)] = tail
        return tail

    def feed(self, execution_id: str, line: str) -> bool:
        """Buffer one line for a running call; ``False`` when it is not running.

        An ``output`` event for a call the page never saw start (a reconnect
        can deliver one) is dropped rather than inventing a tail: a live window
        with no start time would print an elapsed time it made up.
        """
        tail = self._tails.get(str(execution_id))
        if tail is None or tail.finished:
            return False
        return tail.feed(line)

    def finish(self, execution_id: str) -> None:
        """Stop tailing *execution_id* (the finished call's preview takes over)."""
        self._tails.pop(str(execution_id), None)

    def clear(self) -> None:
        """Forget every tail (a new session, or a reconnect that lost them)."""
        self._tails.clear()

    def absorb(self, envelope: dict) -> bool:
        """Fold one runtime event into the tails; ``True`` when a redraw is due.

        This is the whole of the session page's ``tool.execution.*`` handling
        for live output::

            if self._live_tails.absorb(envelope):
                self._redraw_transcript()

        ``started`` opens a tail (with the command and its timeout, read from
        the tool's input, so the row can print ``timeout 10m``), ``output``
        buffers a line, and ``completed``/``failed``/``cancelled`` close it —
        after which ``Transcript.add_tool`` draws the 3-line preview and the
        live block disappears. An event for another session is ignored here
        because the page filters on ``session_id`` before calling.
        """
        if not isinstance(envelope, dict):
            return False
        event_type = str(envelope.get("event_type") or "")
        payload = envelope.get("payload") or {}
        if not isinstance(payload, dict):
            return False
        execution_id = str(payload.get("execution_id") or "")
        if not execution_id:
            return False
        if event_type == TOOL_STARTED:
            args = payload.get("args")
            args = args if isinstance(args, dict) else {}
            if _truthy(args.get("run_in_background")):
                # BG-01: the call returned at once and the command keeps running
                # under the process supervisor. A live tail would sit there
                # claiming a tool is still blocking the turn, and its rows would
                # outlive the call; the ``⎿ Running in the background`` result
                # row is what the user manages it from instead.
                return False
            command = _tail_command(str(payload.get("tool") or ""), args)
            if not command:
                # Only a call with a command has output to tail and a timeout
                # to print. A ``Read``/``Grep`` started event must not flash a
                # ``Running… (0s · timeout 2m)`` row it cannot stand behind.
                return False
            timeout = _timeout_of(args)
            self.start(
                execution_id,
                tool=str(payload.get("tool") or ""),
                command=command,
                timeout=timeout,
            )
            return True
        if event_type == TOOL_OUTPUT:
            return self.feed(execution_id, str(payload.get("output") or ""))
        if event_type in _CLOSING_EVENTS:
            had = execution_id in self._tails
            self.finish(execution_id)
            return had
        return False

    def render(
        self,
        width: int = 80,
        *,
        now: float | None = None,
        indent: int = 0,
        header: bool = True,
        single_key: str = BACKGROUND_KEY,
        doubled_key: bool = True,
    ) -> list[Text]:
        """Every running call's live block, in start order.

        A block is the ``● Bash(<command>)`` header (unless *header* is false)
        and then the live window under it, so a caller can append the lot to
        the transcript::

            rows = self._transcript.render(width)
            live = self._live_tails.render(width, indent=INDENT)
            if live:
                rows.append(Text(""))
                rows.extend(live)

        A blank row separates two concurrent blocks, so their tails do not run
        together into one unreadable list.
        """
        rows: list[Text] = []
        for tail in list(self._tails.values()):
            block = tail.header(width) if header else []
            block.extend(
                tail.render(
                    width=width,
                    now=now,
                    tail_lines=self.tail_lines,
                    indent=indent,
                    single_key=single_key,
                    doubled_key=doubled_key,
                )
            )
            if not block:
                continue
            if rows:
                rows.append(Text(""))
            rows.extend(block)
        return rows


# ── the one-second ticker ────────────────────────────────────────────────────


class LiveTailTicker:
    """Repaint once a second while a live tail is on screen.

    The elapsed time has to *tick*, and only a repaint makes it tick. Textual's
    ``set_interval`` is the owner of that cadence (an app-level timer would
    keep firing after the page unmounted); this class only decides when a tick
    is worth doing anything at all::

        self._ticker = LiveTailTicker(self._redraw_transcript)
        ...
        self._ticker.attach(self)        # in on_mount: set_interval(TICK_SECONDS, ...)

    A tick is a no-op while nothing is running, so an idle session repaints
    nothing; and the cadence is :data:`TICK_SECONDS`, the one place it is
    written down. ``redraw`` is a plain callable, so a test can pass a counter
    and call :meth:`tick` directly, without a running app.
    """

    def __init__(
        self,
        redraw: Callable[[], Any],
        *,
        active: Callable[[], bool] | None = None,
        interval: float | None = None,
    ) -> None:
        self._redraw = redraw
        self._active = active
        self.interval = max(0.05, limit("live.tick_seconds", TICK_SECONDS)) if interval is None else interval
        self.ticks = 0

    def attach(self, owner: Any) -> Any:
        """Ask *owner* (a Textual widget) for the repeating timer."""
        set_interval = getattr(owner, "set_interval", None)
        if set_interval is None:
            return None
        return set_interval(self.interval, self.tick)

    def tick(self) -> bool:
        """One cadence step: repaint when something is running; ``True`` when it did."""
        self.ticks += 1
        if self._active is not None and not self._active():
            return False
        self._redraw()
        return True
