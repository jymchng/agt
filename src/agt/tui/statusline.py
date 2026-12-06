"""The footer row, in Claude Code's shape: a mode pill, the hints, the status.

Claude Code's footer is one row whose *left* side is the permission mode and
whose right side is a short status. Every capture in
``claude-code-parity/docs/cc-parity/captures/`` has the same grammar::

      ⏵⏵ accept edits on (shift+tab to cycle) · ? for shortcuts gpt-6-luna

      ⏸ manual mode on · ? for shortcuts

      ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt · ← 3 agents

Segments are joined with `` · `` and dropped from the right as the row narrows,
so the mode always survives (``claude-code-subagent-panel.md`` §3, which lists
the drop order). While a turn runs the mode is followed by ``esc to interrupt``
— not by a marquee: Claude Code has no fill meter, so neither does agt.

The mode marks are glyphs of the theme (``⏵⏵`` auto-approving, ``⏸`` asking
first, ``>>``/``||`` in a terminal that cannot draw them), and every colour is
a palette token. The right side carries the model and, when the daemon reports
a real usage number, the context percentage — a stock Claude Code footer shows
neither, so both are optional and appear only when the runtime knows them.
"""

from __future__ import annotations

from dataclasses import dataclass

from rich.cells import cell_len
from rich.text import Text

from agt.tui.background_shell import FOCUSED_WORDS, manage_hint
from agt.tui.formatters import context_percent, short_model
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, style

__all__ = ["StatusLine", "StatusState", "mode_segment", "status_sentence"]

#: The states that mean "a turn is running" (the footer then offers the stop key).
_RUNNING = frozenset({"working", "thinking", "recovering"})

#: ``(mode, mark, words, colour token)`` — Claude Code's footer pills, verbatim.
#: ``default`` is Claude Code's "manual": it asks before every tool.
MODE_PILLS: dict[str, tuple[str, str, str]] = {
    "default": ("pause", "manual mode on", "muted"),
    "acceptEdits": ("go", "accept edits on", "agent"),
    "plan": ("pause", "plan mode on", "info"),
    "bypassPermissions": ("go", "bypass permissions on", "danger"),
    "dontAsk": ("go", "don't ask on", "warning"),
}

#: The parenthetical Claude Code attaches to modes Shift+Tab can leave. It is not
#: a segment of its own: it hugs the pill with a space, and it is the first thing
#: dropped at narrow widths (``tui-design.md`` §2.1). ``manual`` has none —
#: every capture of ``⏸ manual mode on`` shows no parenthetical.
CYCLE_HINT = "(shift+tab to cycle)"

#: What the footer offers while a turn runs.
INTERRUPT_HINT = "esc to interrupt"

#: The idle hint, and the only footer text Claude Code always shows.
SHORTCUTS_HINT = "? for shortcuts"

#: The key that toggles the detailed transcript, shown while it is on.
TRANSCRIPT_HINT = "ctrl+o to toggle"


@dataclass
class StatusState:
    """What the footer draws: fed by the app from the runtime and the store."""

    #: ``idle``, ``working``, ``thinking``, ``recovering``, ``waiting``,
    #: ``error``, ``offline``, ``connecting``.
    state: str = "connecting"
    #: A short word for *what* is running (``read_file``), unused by the footer.
    detail: str = ""
    model: str = ""
    context_tokens: int = 0
    context_window: int = 0
    #: The session's permission mode; empty hides the pill (the daemon does not
    #: report modes for every page, and a pill that lies is worse than none).
    mode: str = ""
    #: How many child agents are live, drawn as ``← N agents``.
    agents: int = 0
    #: How many background shells and monitors are live (``1 shell``, ``2 monitors``).
    shells: int = 0
    monitors: int = 0
    #: The goal the session is working toward (BG-26): ``active``, ``paused``,
    #: ``achieved`` … — empty when there is none, because a footer that named a
    #: goal the session does not have would be the worst kind of wrong.
    goal_state: str = ""
    #: When the goal was set (epoch seconds). The footer counts from it, so the
    #: elapsed time is the goal's age rather than the turn's.
    goal_since: float = 0.0
    #: Whether Down has moved focus into the background pill. The hint changes
    #: with it (``↓ to manage`` -> ``enter to view tasks``), because the reader
    #: who got here by pressing the arrow needs the next key, not the last one.
    pill_focused: bool = False
    #: The detailed-transcript notice (``Showing detailed transcript``).
    transcript: bool = False
    #: A transient line Claude Code shows beside the hint (``draft stashed``).
    flash: str = ""
    #: A right-aligned toast (``ctrl+y to paste deleted text``). Claude Code
    #: puts the toast on the *right* of the footer, in front of the status
    #: fields, so it never shoves the mode pill off the left edge
    #: (``tui-design.md`` §2.1).
    toast: str = ""
    #: The directory the session works in. Claude Code's stock footer omits it;
    #: it is kept for the screen reader sentence and the version row.
    cwd: str = ""
    version: str = ""
    #: Kept for callers that set it; the footer's own hint is fixed now.
    hint: str = SHORTCUTS_HINT
    #: The spinner frame; unused by the footer, kept so page code need not change.
    frame: int = 0
    animated: bool = True
    screen_reader: bool = False
    #: A transient notice, drawn above this row by the app (never here).
    notice: str = ""


def goal_elapsed(since: float, *, now: float | None = None) -> str:
    """The goal's age in the largest unit only: ``45s``, ``3m``, ``1h``, ``2d``.

    Empty under a second, and empty for a goal with no recorded start: a
    counter that begins at an invented zero would claim time that did not pass.
    """
    import time as _time

    started = float(since or 0.0)
    if started <= 0:
        return ""
    seconds = int(max(0.0, (_time.time() if now is None else now) - started))
    if seconds < 1:
        return ""
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def mode_segment(mode: str) -> tuple[str, str]:
    """``("⏵⏵ accept edits on", "agent")``: the pill's text and its colour token."""
    mark, words, token = MODE_PILLS.get(mode, ("", "", "muted"))
    if not mark:
        return "", "muted"
    glyph = glyphs()
    symbol = glyph.mode_go if mark == "go" else glyph.mode_pause
    return f"{symbol} {words}", token


class StatusLine:
    """The footer row and the version row, laid out at the width they are given."""

    def __init__(self, state: StatusState | None = None) -> None:
        self.state = state or StatusState()

    def running(self) -> bool:
        """Whether a turn is in flight (the mode is then followed by the stop key)."""
        return self.state.state.casefold() in _RUNNING

    # ── the row ──────────────────────────────────────────────────────────────

    def segments(self) -> list[tuple[str, str, str]]:
        """The left side's segments as ``(text, token, joiner)``, in CC's order.

        Priority is the reference's (``tui-design.md`` §2.1): the mode never
        goes, then the turn state, the agent count, the background tasks, the
        manage hint and finally ``? for shortcuts``. A ``flash`` line
        (``draft stashed``) and the transcript notice replace the shortcuts
        hint, exactly as in the captures.

        *joiner* is ``"sep"`` for a `` · ``-joined segment and ``"space"`` for
        the one fragment that hugs the pill (``(shift+tab to cycle)``).
        """
        state = self.state
        parts: list[tuple[str, str, str]] = []
        pill, token = mode_segment(state.mode)
        if pill:
            parts.append((pill, token, "sep"))
            if state.mode != "default":
                parts.append((CYCLE_HINT, "subtle", "space"))
        if self.running():
            parts.append((INTERRUPT_HINT, "subtle", "sep"))
        if state.transcript:
            parts.append(("Showing detailed transcript", "subtle", "sep"))
            parts.append((TRANSCRIPT_HINT, "subtle", "sep"))
        goal = self._goal_words()
        if goal:
            parts.append((goal, "agent", "sep"))
        if state.agents > 0:
            agents = "1 agent" if state.agents == 1 else f"{state.agents} agents"
            parts.append((f"{glyphs().left} {agents}", "subtle", "sep"))
        tasks = self._task_words()
        if tasks:
            parts.append((tasks, "subtle", "sep"))
            hint = self._manage_hint()
            # ``↓ to manage`` rides with the count in Claude Code's footer
            # (``1 shell · ↓ to manage``, BG-01); it is a segment of its own so
            # the drop order at narrow widths still gives up the hint before
            # the count.
            if hint:
                parts.append((hint, "subtle", "sep"))
        if state.flash:
            parts.append((state.flash, "subtle", "sep"))
        elif not self.running() and not state.transcript:
            parts.append((SHORTCUTS_HINT, "subtle", "sep"))
        return parts

    def _goal_words(self) -> str:
        """``◎ /goal active (3m)`` or ``◎ /goal paused`` — the goal segment.

        Claude Code puts it immediately after the permission-mode pill and its
        cycle hint, in the permission colour, and counts elapsed from when the
        goal was *set*, so ``3m`` is the goal's age rather than the turn's. A
        paused goal carries no counter: a paused clock that kept counting would
        report time the goal did not spend working.

        The elapsed is dropped under a second and in the largest unit only
        (``45s``, ``3m``, ``1h``): a footer with ``1h 47m 12s`` in it shoves the
        hint off the end of a narrow terminal, and the precision buys nothing.
        """
        state = self.state
        if not state.goal_state:
            return ""
        mark = glyphs().goal
        word = str(state.goal_state).strip().casefold()
        if word != "active":
            return f"{mark} /goal {word}"
        elapsed = goal_elapsed(state.goal_since)
        return f"{mark} /goal active{' (' + elapsed + ')' if elapsed else ''}"

    def _task_words(self) -> str:
        """``1 shell``, ``2 monitors`` or ``1 shell, 1 monitor`` — the pill's count."""
        counts: list[str] = []
        if self.state.shells:
            noun = "shell" if self.state.shells == 1 else "shells"
            counts.append(f"{self.state.shells} {noun}")
        if self.state.monitors:
            noun = "monitor" if self.state.monitors == 1 else "monitors"
            counts.append(f"{self.state.monitors} {noun}")
        return ", ".join(counts)

    def _manage_hint(self) -> str:
        """``↓ to manage`` — the background pill's key hint (BG-01).

        Claude Code's footer calls the background panel out by key: with one
        shell running it reads ``⏸ manual mode on · 1 shell · ↓ to manage``
        (``claude-code-subagent-panel.md`` §2.1), so the hint follows the count
        and is drawn only while something is running. The words live in
        :mod:`agt.tui.background_shell`, the one place the three background
        strings are built.
        """
        if not (self.state.shells or self.state.monitors):
            return ""
        # Down moves focus into the pill, and focus changes what the key does:
        # ``↓ to manage`` invites the press, ``enter to view tasks`` says the
        # press has happened and something else acts now. Repeating the arrow
        # would name the key the reader had just pressed
        # (``claude-code-monitor.md`` U2).
        if self.state.pill_focused:
            return FOCUSED_WORDS
        return manage_hint()

    def right_segments(self) -> list[str]:
        """The right side: the toast, then the context fill, then the model.

        Claude Code's order (``tui-design.md`` §2.1): a toast *replaces* the
        status while it is up, because a toast is news and the status is
        wallpaper.
        """
        parts: list[str] = []
        if self.state.toast:
            # A toast *replaces* the right status while it is up
            # (``tui-design.md`` §2.1, region 9): it is news, and the model name
            # is wallpaper.
            return [self.state.toast]
        percent = context_percent(self.state.context_tokens, self.state.context_window)
        if percent is not None:
            parts.append(f"ctx {percent}%")
        if self.state.model:
            parts.append(short_model(self.state.model))
        return parts

    def render(self, cols: int) -> Text:
        """The footer at *cols*, never wider: Claude Code's single mode row."""
        cols = max(1, cols)
        if self.state.screen_reader:
            return Text(status_sentence(self.state), style=style("muted"), no_wrap=True)
        line = Text(no_wrap=True, overflow="crop")
        if cols <= 2:
            # Nothing fits: a two-column gutter would itself overflow the row.
            return Text(" " * cols, style=style("muted"), no_wrap=True)
        line.append("  ")
        used = 2
        right = sanitize("  ".join(self.right_segments()))
        room = cols - 2 if not right else cols - 2 - cell_len(right) - 2

        # The left side, dropping whole segments from the right until it fits.
        # The parenthetical goes first, then the tail of the list in reverse
        # priority; the pill itself is never dropped.
        parts = self.segments()
        while parts:
            rendered = self._join(parts, room)
            if rendered is not None:
                for index, (fragment, token, joiner) in enumerate(rendered):
                    if index:
                        if joiner == "space":
                            line.append(" ", style=style("subtle"))
                            used += 1
                        else:
                            line.append(f" {glyphs().sep} ", style=style("subtle"))
                            used += 3
                    # A segment can carry daemon text (the model name, a
                    # notice), so it goes through the sanitiser like every
                    # other row (TERM-25).
                    fragment = sanitize(fragment)
                    line.append(fragment, style=style(token))
                    used += cell_len(fragment)
                break
            if any(joiner == "space" for _text, _token, joiner in parts):
                parts = [part for part in parts if part[2] != "space"]
                continue
            if len(parts) > 1:
                del parts[-1]
                continue
            text, token, _joiner = parts[0]
            room_left = max(1, cols - 2)
            text = sanitize(text)
            line.append(text[:room_left], style=style(token))
            used = 2 + min(cell_len(text), room_left)
            break

        if right and used + 1 + cell_len(right) <= cols:
            line.append(" " * max(1, cols - used - cell_len(right)), style=style("text"))
            line.append(right, style=style("subtle"))
        return line

    @staticmethod
    def _join(
        parts: list[tuple[str, str, str]], room: int
    ) -> list[tuple[str, str, str]] | None:
        """*parts* if they fit in *room* cells, else ``None``."""
        if not parts:
            return None
        total = sum(cell_len(text) for text, _token, _joiner in parts)
        total += sum(3 if joiner == "sep" else 1 for _text, _token, joiner in parts[1:])
        return parts if total <= room else None

    def render_version(self, cols: int) -> Text:
        """The version, alone and right-aligned: the last row of the frame.

        Claude Code puts its version in the welcome header instead of a footer
        row. agt used to keep it here because every page already reserved the
        row, but the owner asked for it gone: the build number is the same in
        every terminal and tells a user nothing about *this* session, so the
        frame no longer carries it (``/status`` and ``/release-notes`` still
        name it exactly). The method stays — it is the one place a caller can
        want a right-aligned build string, and the row is still reserved so a
        page that sets a version can draw it.
        """
        version = self.state.version
        if not version:
            return Text("")
        pad = max(0, cols - cell_len(version))
        return Text(" " * pad + version, style=style("subtle"), no_wrap=True, overflow="crop")


def status_sentence(state: StatusState) -> str:
    """The footer as a screen reader hears it: ``Idle. gpt-6-luna. Context 8 percent.``"""
    words = ["Working" if state.state.casefold() in _RUNNING else "Idle"]
    pill, _token = mode_segment(state.mode)
    if pill:
        words.append(pill)
    if state.agents:
        words.append(f"{state.agents} agents")
    if state.model:
        words.append(state.model)
    percent = context_percent(state.context_tokens, state.context_window)
    if percent is not None:
        words.append(f"Context {percent} percent")
    return ". ".join(words) + "."
