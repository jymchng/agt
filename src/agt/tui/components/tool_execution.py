"""Tool activity rendering: one quiet row per call, detail only where it earns it.

The widget is a thin, event-driven view of the same shape
:func:`agt.tui.transcript.tool_row` draws::

    ● Read src/agt/broker/queue.py                    12 ms
    └ 84 lines
    ✗ Exec
    └ boom

Visual contract
---------------
* **Running call** — ``● Verb target …``: the bullet in ``muted``, the verb in
  bold ``text``, the target in ``muted`` and the ellipsis in ``muted``. A dim
  row announces the call; the finished row replaces it in the reader's mind.
* **Completed call** — ``● Verb target ……… duration``: the duration is
  right-aligned in ``muted``; a result, when there is one, expands under a
  ``└ `` elbow in ``muted``. A result that is a unified diff (an edit or write
  tool's change) goes through :func:`agt.tui.diff.render_diff`, so an edit
  result is numbered and banded exactly like ``/diff`` (REND-08).
* **Failed call** — ``✗ Verb target``: the cross bold ``danger``, the verb bold
  ``text``, the target ``muted``; the error itself sits on the next row after a
  ``└ `` elbow, in ``danger``.
* **Verb** — the tool name title-cased on its underscores: ``read_file`` →
  ``Read``, ``exec`` → ``Exec``, ``my-tool`` → ``My Tool``. An empty name reads
  as ``Tool``.

Every colour is a theme token and every non-ASCII character a
:func:`agt.tui.theme.glyphs` glyph, resolved at render time, so a theme change
restyles the activity view too. Raw protocol JSON is never rendered: arguments
are summarised by :func:`summarise_args` to their first meaningful value.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rich.text import Text
from textual.widget import Widget
from textual.widgets import RichLog

from agt.tui.diff import is_unified_diff, render_diff
from agt.tui.parts import part
from agt.tui.theme import glyphs, style

__all__ = ["ToolActivity", "summarise_args"]

#: Argument keys that make the best one-word description of a call, best first.
_TARGET_KEYS: tuple[str, ...] = ("path", "command", "pattern", "url")

#: Width used when the widget has not been laid out yet.
_FALLBACK_WIDTH = 80


@part("activity.verb", "text")
def _verb(tool: str) -> str:
    """The word that names the action: ``read_file`` → ``Read File``, ``exec`` → ``Exec``."""
    name = (tool or "").strip()
    if not name:
        return "Tool"
    words = [word for word in name.replace("-", "_").split("_") if word]
    if not words:
        return "Tool"
    return " ".join(word[:1].upper() + word[1:] for word in words)


@part("activity.target", "text")
def summarise_args(args: Any) -> str:
    """One short description of a call's arguments.

    The first of ``path``, ``command``, ``pattern`` or ``url`` wins, because
    those are what name a call; otherwise the first value is used. A plain
    string is returned as it is, and ``None`` or an empty mapping gives ``""``.
    Whitespace is collapsed so the summary stays on one row.
    """
    if args is None:
        return ""
    if isinstance(args, str):
        text = args
    elif isinstance(args, Mapping):
        chosen: Any = ""
        for key in _TARGET_KEYS:
            value = args.get(key)
            if value not in (None, ""):
                chosen = value
                break
        else:
            for value in args.values():
                if value not in (None, "", [], {}):
                    chosen = value
                    break
        if isinstance(chosen, (list, tuple)):
            chosen = " ".join(str(part) for part in chosen)
        text = "" if chosen in (None, "") else str(chosen)
    else:
        text = str(args)
    return " ".join(text.split())


def _duration_text(duration_ms: Any) -> str:
    """``12 ms`` under a second, ``1.2s`` beyond it; ``""`` when unknown."""
    if duration_ms is None:
        return ""
    try:
        milliseconds = max(0.0, float(duration_ms))
    except (TypeError, ValueError):
        return ""
    if milliseconds < 1_000:
        return f"{milliseconds:.0f} ms"
    seconds = milliseconds / 1_000
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}m {rest}s"


def _cut(text: str, room: int) -> str:
    """*text* in at most *room* cells, ended with the glyph set's ellipsis."""
    if room <= 0:
        return ""
    if len(text) <= room:
        return text
    ellipsis = glyphs().ellipsis
    keep = max(0, room - len(ellipsis))
    return text[:keep].rstrip() + ellipsis


@part("activity.line", "row")
def _tool_line(
    verb: str,
    target: str,
    *,
    ok: bool,
    duration_ms: Any = None,
    width: int = _FALLBACK_WIDTH,
    running: bool = False,
) -> Text:
    """``● Verb target ……… duration``: one quiet row for one call."""
    g = glyphs()
    width = max(8, width)
    duration = _duration_text(duration_ms)
    marker = g.bullet if ok else g.fail

    row = Text()
    row.append(f"{marker} ", style=style("muted" if ok else "danger", bold=not ok))
    row.append(verb, style=style("text", bold=True))
    tail = f" {g.ellipsis}" if running else ""
    room = width - row.cell_len - len(tail) - (len(duration) + 2 if duration else 0) - 1
    shown = _cut(target, room)
    if shown:
        row.append(" ")
        row.append(shown, style=style("muted"))
    if tail:
        row.append(tail, style=style("subtle"))
    if duration:
        row.append(" " * max(2, width - row.cell_len - len(duration)))
        row.append(duration, style=style("muted"))
    if row.cell_len > width:
        row.truncate(width, overflow="ellipsis")
    return row


@part("activity.error", "row")
def _detail_line(text: str, *, ok: bool, width: int = _FALLBACK_WIDTH) -> Text:
    """A ``└ detail`` row: the elbow in ``muted``, the error itself in ``danger``."""
    g = glyphs()
    body = " ".join((text or "").split())
    from agt.tui.tool_result import RESULT_GAP, RESULT_INDENT

    row = Text(f"{RESULT_INDENT}{g.elbow}{RESULT_GAP}", style=style("muted"))
    row.append(_cut(body, max(1, max(8, width) - 2)), style=style("muted" if ok else "danger"))
    return row


@part("activity.result")
def _result_rows(output: str, *, ok: bool, width: int = _FALLBACK_WIDTH, limit: int = 6) -> list[Text]:
    """A tool result's rows: a unified diff through the renderer, else the preview.

    Edit and write tools report their change as unified diff text, and REND-08
    requires one renderer for edit results as well as for ``/diff``. So a
    result that :func:`agt.tui.diff.is_unified_diff` recognises is rendered
    numbered and banded, indented under the tool row's ``⎿``/``└`` elbow; any
    other result keeps the plain preview.
    """
    body = (output or "").strip()
    if not body:
        return []
    if ok and is_unified_diff(body):
        rows = render_diff(body, max(8, width - 2))
        if rows:
            gutter = style("muted")
            out: list[Text] = []
            for index, row in enumerate(rows[: limit * 4]):
                line = Text("  " if index else f"{glyphs().elbow} ", style=gutter)
                line.append_text(row)
                out.append(line)
            if len(rows) > limit * 4:
                tail = Text("  ", style=gutter)
                tail.append(
                    f"{glyphs().ellipsis} +{len(rows) - limit * 4} lines",
                    style=style("muted"),
                )
                out.append(tail)
            return out
    return _output_lines(output, ok=ok, width=width, limit=limit)


def _output_lines(output: str, *, ok: bool, width: int = _FALLBACK_WIDTH, limit: int = 6) -> list[Text]:
    """A result's rows under ``└ ``: at most *limit* lines, the first prefixed."""
    if not output or not output.strip():
        return []
    lines = output.strip().splitlines()
    shown = lines[:limit] if ok else lines[-limit:]
    rows: list[Text] = []
    g = glyphs()
    for index, line in enumerate(shown):
        from agt.tui.tool_result import RESULT_BODY, RESULT_GAP, RESULT_INDENT

        gutter = f"{RESULT_INDENT}{g.elbow}{RESULT_GAP}" if index == 0 else RESULT_BODY
        row = Text(gutter, style=style("muted"))
        row.append(_cut(" ".join(line.split()), max(1, max(8, width) - 2)), style=style("muted"))
        rows.append(row)
    return rows


class ToolActivity(Widget):
    """Renders tool execution events as one quiet row per call.

    Running executions show a dim row with an ellipsis, completed executions
    collapse to a single row with their duration, and failures show the error
    under a ``└ `` elbow in ``danger``. Raw protocol JSON is never rendered: the
    target comes from :func:`summarise_args`.
    """

    DEFAULT_CSS = """
    ToolActivity {
        height: auto;
        max-height: 40%;
        border: round $secondary;
    }
    ToolActivity RichLog { height: auto; max-height: 12; }
    """

    def __init__(self, title: str = "tool activity", **kwargs) -> None:
        super().__init__(**kwargs)
        self._title = title
        #: Running executions, by execution id: ``{"tool": str, "target": str}``.
        self._pending: dict[str, dict] = {}

    def compose(self):
        """The scrollable log; it holds :class:`rich.text.Text`, never markup."""
        yield RichLog(id="tool-log", markup=False, wrap=False, highlight=False)

    def clear(self) -> None:
        """Forget running calls and empty the log."""
        self._pending.clear()
        self.query_one("#tool-log", RichLog).clear()

    # ── rendering helpers ────────────────────────────────────────────────────

    def _width(self, log: RichLog) -> int:
        """The width rows are drawn to: the log's, the widget's, else a fallback."""
        for candidate in (log, self):
            try:
                size = candidate.size.width
            except Exception:
                continue
            if size and size > 0:
                return int(size)
        return _FALLBACK_WIDTH

    def _write(self, log: RichLog, rows: list[Text]) -> None:
        """Write each row, never letting a rendering problem break dispatch."""
        for row in rows:
            try:
                log.write(row)
            except Exception:
                continue

    # ── events ───────────────────────────────────────────────────────────────

    def on_tool_event(self, envelope: dict) -> None:
        """Render one ``tool.execution.*`` envelope; unknown shapes are ignored.

        A ``started`` event records a running call and prints a dim
        ``● Verb target …`` row; ``completed`` prints the final row with its
        duration (and any result under ``└ ``); ``failed`` prints
        ``✗ Verb target`` followed by the error in ``danger``. Missing payload
        fields fall back to ``Tool``/``""`` and never raise.
        """
        if not isinstance(envelope, dict):
            return
        event_type = envelope.get("event_type", "")
        payload = envelope.get("payload") or {}
        if not isinstance(payload, Mapping):
            payload = {}
        try:
            log = self.query_one("#tool-log", RichLog)
        except Exception:
            return
        width = self._width(log)
        execution_id = payload.get("execution_id")
        key = str(execution_id) if execution_id is not None else ""

        if event_type == "tool.execution.started":
            tool = str(payload.get("tool") or "")
            target = summarise_args(payload.get("args"))
            self._pending[key] = {"tool": tool, "target": target}
            self._write(
                log,
                [_tool_line(_verb(tool), target, ok=True, width=width, running=True)],
            )
        elif event_type == "tool.execution.completed":
            state = self._pending.pop(key, {})
            tool = str(payload.get("tool") or state.get("tool") or "")
            if "args" in payload:
                target = summarise_args(payload.get("args"))
            else:
                target = str(state.get("target") or "")
            output = payload.get("result") or payload.get("output") or ""
            rows = [
                _tool_line(
                    _verb(tool),
                    target,
                    ok=True,
                    duration_ms=payload.get("duration_ms"),
                    width=width,
                )
            ]
            rows.extend(_result_rows(str(output), ok=True, width=width))
            self._write(log, rows)
        elif event_type == "tool.execution.failed":
            state = self._pending.pop(key, {})
            tool = str(payload.get("tool") or state.get("tool") or "")
            if "args" in payload:
                target = summarise_args(payload.get("args"))
            else:
                target = str(state.get("target") or "")
            error = payload.get("error") or payload.get("message") or "failed"
            rows = [
                _tool_line(
                    _verb(tool),
                    target,
                    ok=False,
                    duration_ms=payload.get("duration_ms"),
                    width=width,
                )
            ]
            if str(error).strip():
                rows.append(_detail_line(str(error), ok=False, width=width))
            self._write(log, rows)
