"""The monitor line filter (STANCE-04).

A monitor wakes the model with the output of a command it is watching. Without a
filter, every burst of output costs a turn — including the bursts the model did
not ask for and cannot use, which is what makes an unfiltered monitor expensive
on a chatty command (``claude-code-monitor.md``). The filter is the reference's
answer: name what you care about, and the lines that do not match are *seen* but
never spend a turn.

Two things this deliberately does not do:

* it never suppresses a line that *ends* the monitor. A command that exits is
  news whatever the pattern says, so the end-of-process event bypasses the
  filter entirely;
* it never rewrites what was seen. The unmatched lines are still recorded in the
  monitor's own output, so a user who asks "what did it print?" gets the truth
  rather than a filtered answer.
"""

from __future__ import annotations

import re

from agt.plugins import build

__all__ = [
    "LineFilter",
    "compile_filter",
    "matches",
]


class LineFilter:
    """A compiled monitor filter, or ``None`` where the monitor takes everything.

    ``pattern`` is a plain substring by default and a regular expression when
    ``is_regex`` is set, because a user who types ``ERROR`` means the word and a
    user who types ``error:\\s+\\w+`` means the pattern. An invalid regular
    expression is *not* silently treated as a substring: it raises when the
    filter is built, which is the moment there is a user to tell.
    """

    __slots__ = ("_regex", "is_regex", "pattern")

    def __init__(self, pattern: str, *, is_regex: bool = False) -> None:
        self.pattern = pattern
        self.is_regex = is_regex
        self._regex = re.compile(pattern) if is_regex else None

    def matches(self, line: str) -> bool:
        """Whether *line* is one the model should be woken for."""
        if self._regex is not None:
            return self._regex.search(line) is not None
        return self.pattern in line

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        kind = "regex" if self.is_regex else "substring"
        return f"LineFilter({self.pattern!r}, {kind})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, LineFilter):
            return NotImplemented
        return (self.pattern, self.is_regex) == (other.pattern, other.is_regex)

    def __hash__(self) -> int:
        return hash((self.pattern, self.is_regex))


def compile_filter(pattern: str | None, *, is_regex: bool = False) -> LineFilter | None:
    """Build the filter for *pattern*, or ``None`` when no filter was asked for.

    An empty or whitespace-only pattern is no filter: a monitor told to watch
    for "" would match every line and behave exactly like the unfiltered one,
    but it would *say* it was filtering, which is worse than saying nothing.
    """
    if pattern is None:
        return None
    text = str(pattern)
    if not text.strip():
        return None
    return build("monitor.filter", LineFilter, text, is_regex=is_regex)


def matches(line_filter: LineFilter | None, line: str) -> bool:
    """Whether *line* passes *line_filter*; ``True`` when there is no filter."""
    if line_filter is None:
        return True
    return line_filter.matches(line)
