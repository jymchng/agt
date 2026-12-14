"""What Claude Code writes on the ``⎿`` row under a tool call (REND-06).

One function, :func:`result_line`, because the vocabulary is *fixed*: Claude
Code's transcript says ``⎿  Added 4 lines`` or ``⎿  Wrote 3 lines to
scratch.txt``, never ``Edit completed``, and the six states a call can be in —
waiting, running, done, failed, rejected, backgrounded — each have their own
words (captures 16, 19, 20 in ``claude-code-parity/docs/cc-parity/captures/tui``).

Keeping the strings in one place is the point: the transcript, the live tail
and the tool panel all draw the same row, and three copies of "what does a
write say" would drift the first time one changed. Everything here is pure —
a string in, a string out — so a test can pin the wording without a terminal.

The states that are *not* inferable are named by the caller and never guessed:
a call with no result yet is ``Running…`` only when the daemon says it is
running (REND-18's rule), and a rejected call is rejected because a decision
item says so.
"""

from __future__ import annotations

import re

from rich.cells import cell_len, split_graphemes

#: Claude Code's result gutter, read off capture 16 byte for byte: the elbow
#: sits two columns in, one space follows it, and everything under the block —
#: diff lines, a command's further output — is indented six columns, so the
#: elbow hangs in its own margin and never lines up with the payload.
RESULT_INDENT = "  "
RESULT_GAP = " "
RESULT_BODY = "      "

#: Tools whose result is a file change, so the summary counts lines
#: (``Added 4 lines``) rather than quoting the tool's own sentence.
_WRITE_TOOLS = frozenset({"Write", "write_file", "write"})
_EDIT_TOOLS = frozenset({"Edit", "Update", "edit", "edit_file", "apply_patch", "Patch"})
#: Tools whose result is a command's own output and needs no summary: Claude
#: Code prints the output itself under ``⎿`` (``⎿  python3 calc.py``).
_SHELL_TOOLS = frozenset({"Bash", "bash", "shell", "exec", "run_command", "command"})
#: Tools whose result comes from the daemon's record rather than its text.
#: A monitor's ``⎿`` row names the task, and the task id is only in the payload.
RECORD_TOOLS = frozenset({"Monitor", "Skill", "CronCreate", "CronDelete", "Task", "Agent"})

#: Tools Claude Code labels rather than describes: a monitor, a skill, a cron
#: entry and a subagent each have their own sentence (REND-16), because "Done"
#: under a ``● Monitor(...)`` would not tell a reader whether it started.
_MONITOR_TOOLS = frozenset({"Monitor"})
_SKILL_TOOLS = frozenset({"Skill"})
_CRON_TOOLS = frozenset({"CronCreate", "CronDelete", "CronList"})
_TASK_TOOLS = frozenset({"Task", "Agent"})

#: How much of a one-line result is quoted before it is cut.
RESULT_WIDTH = 76
#: Claude Code's diff context: three unchanged lines either side of a change
#: (capture 16 draws lines 13-15 above ``16 +def mod(a, b):``).
DIFF_CONTEXT = 3

_LINES_OF = re.compile(r"\b(\d+)\s+lines?\b")


def result_summary(
    tool: str,
    *,
    ok: bool = True,
    output: str = "",
    before: str = "",
    after: str = "",
    lines: int | None = None,
    path: str = "",
    task_id: str = "",
    timeout: float | None = None,
) -> str:
    """The words on a finished call's ``⎿`` row.

    *tool* is the daemon's tool name, so this works for ``Write``, ``write_file``
    and a name nobody has taught it. *output* is the result text the tool
    returned; *before*/*after* (a file tool's old and new contents) let a change
    be described by its size even when the tool's own sentence does not.

    A failure always starts ``Error:`` — Claude Code's ``⎿  Error: Exit code 2``
    — because a reader scanning the transcript for what went wrong looks for
    that word, and a result that merely *reads* like an error (``command not
    found``) is indistinguishable from output without it.
    """
    if not ok:
        return error_line(output)
    name = (tool or "").strip()
    stem = _basename(path)
    if name in _WRITE_TOOLS:
        count = lines if lines is not None else _line_count(output, after) or _count_lines(after)
        if not count:
            count = _line_count(output, "") or 0
        target = stem or _named_in(output)
        verb = "Updated" if _says_updated(output) else "Wrote"
        # No filename anywhere means no "to ..." clause: ``Wrote 2 lines`` is
        # true, ``Wrote 2 lines to the file`` is a placeholder pretending to be
        # a name.
        return f"{verb} {plural_lines(count)} to {target}" if target else f"{verb} {plural_lines(count)}"
    if name in _EDIT_TOOLS:
        count = lines if lines is not None else _diff_size(before, after) or _line_count(output, "")
        target = stem or _named_in(output)
        if count:
            head = f"Added {plural_lines(count)}"
            return f"{head} to {target}" if target and not stem else head
        return f"Updated {target}" if target else "Updated the file"
    if name in _MONITOR_TOOLS:
        return monitor_line(output, task_id=task_id, timeout=timeout)
    if name in _SKILL_TOOLS:
        return skill_line(output)
    if name in _CRON_TOOLS:
        return cron_line(output)
    if name in _TASK_TOOLS:
        return task_line(output)
    if name in _SHELL_TOOLS:
        first = _first_line(output)
        if first:
            return first
        return "Ran the command" if not _is_no_output(output) else "(no output)"
    if _is_no_output(output):
        return "Done"
    return first_line_cut(output)


def error_line(output: str) -> str:
    """``Error: Exit code 2`` — the failure, quoted and never swallowed."""
    first = _first_line(output)
    if not first:
        return "Error: the tool failed"
    if first.lower().startswith("error"):
        return first_line_cut(first)
    return first_line_cut(f"Error: {first}")


def waiting_line(*, answered: bool = False) -> str:
    """``Waiting…`` while a permission request is open (capture 04, 09).

    *answered* is not a different string: the row is replaced by the call's own
    result as soon as it lands, so an answered request has nothing of its own to
    say. The parameter exists so a caller can express the distinction rather
    than test for it at the call site.
    """
    del answered
    return "Waiting…"


def running_line(*, seconds: float | None = None, timeout: float | None = None) -> str:
    """``Running… (9s · timeout 30s)`` — a timed command says so (capture 06).

    Both parts are optional and only appear when the daemon knows them: a bare
    ``Running…`` is honest about a call with no clock and no deadline.
    """
    parts: list[str] = []
    if seconds is not None and seconds >= 0:
        parts.append(f"{int(seconds)}s")
    if timeout:
        parts.append(f"timeout {int(timeout)}s")
    return f"Running… ({' · '.join(parts)})" if parts else "Running…"


def background_line() -> str:
    """``Running in the background (↓ to manage)`` (BG-01)."""
    return "Running in the background (↓ to manage)"


def rejected_line(reason: str = "") -> str:
    """``Not run · rejected`` — a call the user declined (REND-06).

    *reason* is appended after a middot when the daemon recorded one, which is
    how Claude Code distinguishes its own refusal (``Not run · auto mode's check
    had no usable answer``) from the user's.
    """
    tail = " ".join(str(reason or "").split())
    return f"Not run · {tail}" if tail else "Not run · rejected"


def monitor_line(output: str = "", *, task_id: str = "", timeout: float | None = None) -> str:
    """``Monitor started · task mon_ab12 · timeout 1m`` (documented row U1).

    Every part is optional and the parts that are known are the daemon's own:
    a monitor with no deadline says so by saying nothing, rather than by
    printing ``timeout 0s``.
    """
    said = first_line_cut(output) if output else ""
    if said.lower().startswith("monitor started"):
        return said
    parts = ["Monitor started"]
    if task_id:
        parts.append(f"task {task_id}")
    if timeout:
        parts.append(f"timeout {_span(timeout)}")
    return " · ".join(parts)


def skill_line(output: str = "") -> str:
    """``Loaded skill`` — the reference's row under ``● Skill(<name>)``."""
    said = first_line_cut(output) if output else ""
    return said or "Loaded skill"


def cron_line(output: str = "", *, cron: str = "", prompt: str = "") -> str:
    """``Scheduled <id> (<cron>: <prompt>)`` for a created cron entry."""
    said = first_line_cut(output) if output else ""
    if said:
        return said
    if cron:
        return f"Scheduled {cron}" + (f": {first_line_cut(prompt)}" if prompt else "")
    return "Scheduled"


def task_line(output: str = "", *, status: str = "") -> str:
    """``Backgrounded agent (↓ to manage · ctrl+o to expand)`` or the result.

    A background subagent has no result yet, and Claude Code says exactly that
    instead of drawing an empty row.
    """
    said = first_line_cut(output) if output else ""
    if said:
        return said
    if status.casefold() in ("running", "background", "started"):
        return "Backgrounded agent (↓ to manage · ctrl+o to expand)"
    return "Finished"


def _span(seconds: float) -> str:
    """``1m``, ``30s``, ``90s``: a deadline as Claude Code writes it."""
    whole = int(seconds)
    if whole and whole % 60 == 0:
        return f"{whole // 60}m"
    return f"{whole}s"


def first_line_cut(text: str, width: int = RESULT_WIDTH) -> str:
    """The first non-empty line of *text*, one space per run, cut to *width*."""
    line = _first_line(text)
    if width <= 0:
        return ""
    if cell_len(line) <= width:
        return line
    keep = max(0, width - cell_len("…"))
    out: list[str] = []
    used = 0
    spans, _count = split_graphemes(line)
    for start, end, size in spans:
        if used + size > keep:
            break
        out.append(line[start:end])
        used += size
    return "".join(out).rstrip() + "…"


def plural_lines(count: int) -> str:
    """``1 line`` / ``4 lines``."""
    return f"{count} line" if count == 1 else f"{count} lines"


# ── internals ────────────────────────────────────────────────────────────────


def _first_line(text: str) -> str:
    for line in str(text or "").splitlines():
        squeezed = " ".join(line.split())
        if squeezed:
            return squeezed
    return ""


def _basename(path: str) -> str:
    if not path:
        return ""
    trimmed = str(path).rstrip("/")
    return trimmed.rsplit("/", 1)[-1] if trimmed else ""


def _count_lines(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _line_count(output: str, after: str) -> int | None:
    """A count the tool stated, so a summary never has to recount a file."""
    match = _LINES_OF.search(str(output or ""))
    if match:
        return int(match.group(1))
    if after:
        return _count_lines(after)
    return None


def _diff_size(before: str, after: str) -> int | None:
    """How many lines a change added, or ``None`` when it cannot be told.

    Added lines only, as Claude Code counts them: a replacement of one line by
    another adds one. Counted from a real diff (:func:`added_lines`), because a
    line-by-line comparison of the two texts reports every line *after* an
    insertion as changed too — a three-line insertion would read as "the rest of
    the file".
    """
    if not before or not after:
        return None
    added = added_lines(before, after)
    return added if added >= 0 else None


def added_lines(before: str, after: str) -> int:
    """How many lines a diff inserted or rewrote, the way ``git diff`` counts."""
    import difflib

    old = before.splitlines()
    new = after.splitlines()
    count = 0
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace"):
            count += j2 - j1
    return count


def changed_spans(before: str, after: str) -> list[tuple[int, int]]:
    """``[start, end)`` line ranges in *after* that a diff marked as new."""
    import difflib

    old = before.splitlines()
    new = after.splitlines()
    spans: list[tuple[int, int]] = []
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in ("insert", "replace") and j2 > j1:
            spans.append((j1, j2))
    return spans


def _says_updated(output: str) -> bool:
    return str(output or "").strip().lower().startswith("updated")


def _named_in(output: str) -> str:
    """The file a sentence names: ``Updated 3 lines to scratch.txt`` → ``scratch.txt``.

    Only the last token, and only when it looks like a filename — a path with a
    dot or a slash. Anything else is left alone rather than guessed at.
    """
    words = str(output or "").split()
    if not words:
        return ""
    last = words[-1].strip(".,:")
    return last if ("." in last or "/" in last) else ""


def _is_no_output(output: str) -> bool:
    text = str(output or "").strip()
    return text in ("", "(no output)")
