"""The words of the ``/goal`` status dialog, as pure functions.

The dialog's shape is Claude Code's (capture ``23-goal-achieved``)::

    Goal
    1m · 1 turn · 1k tokens

    ✔ Goal achieved
      the file notes.txt exists in the current directory

    /goal <condition> to set another goal

    Esc to close

Keeping the rows here rather than in the widget means the anatomy is
testable at any width, with no terminal, and the widget has almost nothing
left to get wrong.
"""

from __future__ import annotations

from dataclasses import dataclass

from agt.plugins import registry
from agt.tui.parts import lookup, part
from agt.tui.theme import glyphs

__all__ = [
    "STATES",
    "GoalState",
    "compact_count",
    "duration_words",
    "goal_lines",
    "goal_summary",
    "state_token",
    "state_words",
]


@dataclass(frozen=True)
class GoalState:
    """How a goal's state is shown: a field of ``Glyphs``, words, a palette token."""

    glyph: str
    words: str
    token: str


_ACTIVE = GoalState("goal", "Goal active", "agent")

#: The words are Claude Code's, except ``active``, which has no reference
#: wording (the capture is of a met goal).
STATES = registry(
    "tui.goal.states",
    {
        "active": _ACTIVE,
        "paused": GoalState("mode_pause", "Goal paused", "warning"),
        "blocked": GoalState("fail", "Goal blocked", "danger"),
        "met": GoalState("ok", "Goal achieved", "success"),
    },
    "Goal state -> GoalState(glyph, words, token) in the /goal dialog.",
)


def _state(state: object) -> GoalState:
    return lookup(STATES, str(state or "active").strip().casefold(), _ACTIVE, GoalState)


def state_words(state: object) -> str:
    """``✔ Goal achieved``: the state line, mark first."""
    shown = _state(state)
    return f"{getattr(glyphs(), shown.glyph, glyphs().bullet)} {shown.words}"


def state_token(state: object) -> str:
    """The palette token the state line is drawn in."""
    return _state(state).token


def compact_count(value: int) -> str:
    """``1234`` → ``1.2k``: a count short enough for a one-line summary."""
    number = int(value)
    for limit, suffix in ((1_000_000_000, "b"), (1_000_000, "m"), (1_000, "k")):
        if abs(number) >= limit:
            text = f"{number / limit:.1f}".rstrip("0").rstrip(".")
            return f"{text}{suffix}"
    return str(number)


def duration_words(seconds: float) -> str:
    """The largest unit only: ``45s``, ``3m``, ``2h``, ``1d`` (as the footer)."""
    total = int(max(0.0, float(seconds or 0)))
    if total < 1:
        return ""
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m"
    if total < 86400:
        return f"{total // 3600}h"
    return f"{total // 86400}d"


@part("goal.summary", "text")
def goal_summary(stats: dict | None) -> str:
    """``1m · 1 turn · 1k tokens``, omitting what the daemon did not record.

    A zero is omitted rather than shown: "0 turns" on a goal that was just set
    is noise, and "0 tokens" would claim a measurement where there is none.
    """
    data = stats or {}
    parts: list[str] = []
    elapsed = duration_words(data.get("elapsed_seconds") or 0)
    if elapsed:
        parts.append(elapsed)
    turns = int(data.get("turns") or 0)
    if turns:
        parts.append(f"{turns} turn" if turns == 1 else f"{turns} turns")
    tokens = int(data.get("tokens") or 0)
    if tokens:
        parts.append(f"{compact_count(tokens)} tokens")
    return " · ".join(parts)


def goal_lines(
    goal: dict, stats: dict | None = None, reason: str = ""
) -> list[tuple[str, str]]:
    """The dialog's rows as ``(text, palette token)``, in order."""
    state = (goal or {}).get("state")
    condition = str((goal or {}).get("condition") or "").strip()
    summary = goal_summary(stats)
    lines: list[tuple[str, str]] = [("Goal", "text")]
    if summary:
        lines.append((summary, "muted"))
    lines.append(("", "muted"))
    lines.append((state_words(state), state_token(state)))
    if condition:
        lines.append((f"  {condition}", "text"))
    if reason and str(state or "").casefold() in {"paused", "blocked"}:
        # A pause without its reason is a dead end; the daemon recorded why
        # and this is where the user can read it.
        lines.append((f"  {reason}", "warning"))
    lines.append(("", "muted"))
    lines.append(("/goal <condition> to set another goal", "muted"))
    lines.append(("", "muted"))
    lines.append(("Esc to close", "subtle"))
    return lines
