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
a palette token. The stock right side carries only the short model name when known. Context
percentage remains available in the screen-reader sentence; captures showing
it use a custom statusLine, not the stock footer.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rich.cells import cell_len
from rich.text import Text

from agt.plugins import registry
from agt.tui import motion
from agt.tui.background_shell import FOCUSED_WORDS, manage_hint
from agt.tui.formatters import context_percent, short_model
from agt.tui.parts import declare_limit, entries, limit, lookup, part, report, say
from agt.tui.sanitize import sanitize
from agt.tui.theme import blend_toward_black, glyphs, style

__all__ = [
    "GOAL_BREATH_DEPTH",
    "GOAL_BREATH_FRAMES",
    "GOAL_BREATH_SECONDS",
    "StatusLine",
    "StatusSegment",
    "StatusState",
    "goal_breath",
    "mode_segment",
    "second_row",
    "status_sentence",
]

#: The states that mean "a turn is running" (the footer then offers the stop key).
_RUNNING = frozenset({"working", "thinking", "recovering"})

#: ``(mode, mark, words, colour token)`` — Claude Code's footer pills, verbatim.
#: ``default`` is Claude Code's "manual": it asks before every tool.
MODE_PILLS = registry(
    "tui.status.modes",
    {
        "default": ("pause", "manual mode on", "muted"),
        "auto": ("go", "auto mode on", "agent"),
        "acceptEdits": ("go", "accept edits on", "agent"),
        "plan": ("pause", "plan mode on", "info"),
        "bypassPermissions": ("go", "bypass permissions on", "danger"),
        "dontAsk": ("go", "don't ask on", "warning"),
    },
    "Permission mode → (mark: go or pause, words, palette token) of its footer pill.",
)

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
    #: Which step of the mark's breathing cycle to draw (BG-26), or ``-1`` for
    #: the static colour. The *app* owns the clock and hands the step here, so
    #: the footer stays a pure function of its state: a renderer that read the
    #: clock itself would draw a different shade for the same screen on every
    #: call, and the diffing that decides whether to repaint would see a change
    #: every frame.
    goal_breath: int = -1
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
    #: it is kept for the screen-reader sentence.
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


@part("format.goal_elapsed", "text")
def goal_elapsed(since: float, *, now: float | None = None) -> str:
    """The goal's age in the largest unit only: ``45s``, ``3m``, ``1h``, ``2d``.

    Empty under a second, and empty for a goal with no recorded start: a
    counter that begins at an invented zero would claim time that did not pass.
    """
    started = float(since or 0.0)
    if started <= 0:
        return ""
    seconds = int(max(0.0, (time.time() if now is None else now) - started))
    if seconds < 1:
        return ""
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


#: One full breath of the goal mark: in to the dimmest shade and back out.
#: ``requirements.md`` BG-26 gives Claude Code's clock (20 frames over 4 s); the
#: *duration* is what a reader perceives, so the breath is measured in seconds
#: rather than in frames. The app's tick rate has changed once already (0.2 s to
#: 0.12 s), and a breath tied to it would have sped up with it.
GOAL_BREATH_SECONDS = declare_limit("goal.breath_seconds", 4.0)

#: How far the mark may dim: Claude Code never takes more than 18 % of the
#: colour away, so the mark stays unmistakably the permission colour. A mark
#: faded toward black reads as a *missing* goal on its darkest frames.
GOAL_BREATH_DEPTH = declare_limit("goal.breath_depth", 0.18)

#: How many shades one breath passes through at full motion — the reference's
#: own "20 frames over 4 s". The phase is quantised, not the shade, so the mark
#: changes exactly this many times per breath whatever the tick rate.
GOAL_BREATH_FRAMES = 20

#: How many shades reduced motion uses: coarser, so the goal still reads as live
#: without a smoothly moving colour, which is the motion the setting stops.
GOAL_BREATH_COARSE_FRAMES = 4


def goal_breath_step(elapsed: float, *, frames: int = GOAL_BREATH_FRAMES) -> int:
    """Which of the *frames* steps of the breath the mark is on, ``0``-based.

    An integer, so the app can compare it between ticks and repaint only when the
    mark would actually look different (BG-26): the breath is four seconds long
    and twenty steps deep, while the tick is 0.12 s.
    """
    breath = limit("goal.breath_seconds", GOAL_BREATH_SECONDS)
    if frames <= 0 or breath <= 0:
        return 0
    phase = (max(0.0, float(elapsed)) % breath) / breath
    return int(phase * frames + 0.5) % frames


def goal_breath(step: int, *, frames: int = GOAL_BREATH_FRAMES) -> float:
    """The mark's brightness on breath *step*: ``1.0`` full, ``1 - DEPTH`` dimmest.

    A triangular wave — full at both ends of the cycle and dimmest in the middle
    — because the value is fed to :func:`agt.tui.theme.blend_toward_black`, and a
    linear ramp is what makes that blend read as steady breathing rather than a
    flicker. Step ``0`` and the last step are both full, so the cycle has no
    visible seam where it wraps.
    """
    if frames <= 1:
        return 1.0
    phase = (max(0, int(step)) % frames) / frames
    triangle = 1.0 - abs(2.0 * phase - 1.0)
    return min(1.0, max(0.0, 1.0 - limit("goal.breath_depth", GOAL_BREATH_DEPTH) * triangle))


def mode_segment(mode: str) -> tuple[str, str]:
    """``("⏵⏵ accept edits on", "agent")``: the pill's text and its colour token."""

    pill = lookup(MODE_PILLS, mode, ("", "", "muted"), tuple)
    mark, words, token = pill if len(pill) == 3 else (*pill, "", "", "muted")[:3]
    if not mark:
        return "", "muted"
    glyph = glyphs()
    symbol = glyph.mode_go if mark == "go" else glyph.mode_pause
    return f"{symbol} {words}", token


@dataclass(frozen=True)
class StatusSegment:
    """One fragment of the footer, placed by *order* on its *side*.

    *render* gets the :class:`StatusLine` (its ``state`` has everything the footer
    knows) and returns ``None``, a string, ``(text, token)``,
    ``(text, token, joiner)``, or a list of those. As the row narrows the left
    side gives up its highest orders first, and the first segment never.
    """

    order: float
    render: Callable[[StatusLine], Any]
    side: str = "left"


class StatusLine:
    """The footer row, laid out at the width it is given."""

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
        return self._side("left")

    def _side(self, side: str) -> list[tuple[str, str, str]]:
        """The fragments of one side, from ``tui.status.segments`` in order."""
        parts: list[tuple[str, str, str]] = []
        for name, segment in _in_order(side):
            own = _OWN_SEGMENTS.get(name)
            if segment is own:
                if drawn := own.render(self):  # most have nothing to say
                    parts.extend(_fragments(drawn))
                continue
            try:
                parts.extend(_fragments(segment.render(self), check=True))
            except Exception as exc:
                report(SEGMENTS, name, exc)
                if own is not None and own.side == side:
                    parts.extend(_fragments(own.render(self)))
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
            # The record says ``met``; Claude Code's word for it is "achieved".
            return f"{mark} /goal {'achieved' if word == 'met' else word}"
        elapsed = goal_elapsed(state.goal_since)
        return f"{mark} /goal active{' (' + elapsed + ')' if elapsed else ''}"

    def _goal_colour(self) -> str:
        """The colour the goal segment is drawn in: ``agent``, or its breath.

        Claude Code fades the mark toward black while a goal is active
        (``requirements.md`` BG-26: 20 steps over 4 s, never more than 18 %), and
        the fade is a *brightness* change, so no palette token can carry it — the
        footer is handed a colour computed for this step.

        It stays the plain token wherever the motion is not wanted or cannot be
        seen: a paused goal, `motion: off`, and a terminal without true colour
        all draw the static ``◎`` BG-26 asks for in those cases. The app decides
        all three and passes ``-1``; this only blends.
        """
        state = self.state
        if str(state.goal_state or "").strip().casefold() != "active":
            return "agent"
        step = int(state.goal_breath)
        if step < 0:
            return "agent"
        frames = GOAL_BREATH_FRAMES if motion.pulses() else GOAL_BREATH_COARSE_FRAMES
        factor = goal_breath(step, frames=frames)
        if factor >= 1.0:
            return "agent"
        return blend_toward_black("agent", factor)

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
        """The right side: the toast, then the short model name when known.

        Claude Code's order (``tui-design.md`` §2.1): a toast *replaces* the
        status while it is up, because a toast is news and the status is
        wallpaper.
        """
        return [text for text, _token in self._right()]

    def _right(self) -> list[tuple[str, str]]:
        if self.state.toast:
            # A toast *replaces* the right status while it is up
            # (``tui-design.md`` §2.1, region 9): it is news, and the model name
            # is wallpaper.
            return [(self.state.toast, "subtle")]
        return [(text, token) for text, token, _joiner in self._side("right")]

    def render(self, cols: int) -> Text:
        """The footer at *cols*, never wider: Claude Code's single mode row.

        The visual footer omits context percentage; screen-reader mode
        includes it in :func:`status_sentence`."""
        cols = max(1, cols)
        if self.state.screen_reader:
            return Text(status_sentence(self.state), style=style("muted"), no_wrap=True)
        line = Text(no_wrap=True, overflow="crop")
        if cols <= 2:
            # Nothing fits: a two-column gutter would itself overflow the row.
            return Text(" " * cols, style=style("muted"), no_wrap=True)
        line.append("  ")
        used = 2
        status = [(sanitize(say(text, "footer")), token) for text, token in self._right()]
        right = "  ".join(text for text, _token in status)
        room = cols - 2 if not right else cols - 2 - cell_len(right) - 2

        # The left side, dropping whole segments from the right until it fits.
        # The parenthetical goes first, then the tail of the list in reverse
        # priority; the pill itself is never dropped.
        parts = [(say(text, "footer"), token, joiner) for text, token, joiner in self.segments()]
        parts = [part for part in parts if part[0]]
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
            for index, (text, token) in enumerate(status):
                line.append(f"  {text}" if index else text, style=style(token))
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


def _fragments(drawn: Any, *, check: bool = False) -> list[tuple[str, str, str]]:
    """What a segment returned, as ``(text, token, joiner)`` fragments.

    *check* is for a plugin's: its unknown token must fail here, not while the row
    is drawn.
    """
    if drawn is None or drawn == "":
        return []
    if isinstance(drawn, str):
        return [(drawn, "subtle", "sep")]
    if isinstance(drawn, tuple):
        if len(drawn) == 2:
            (text, token), joiner = drawn, "sep"
        else:
            text, token, joiner = (*drawn, "subtle", "sep")[:3] if len(drawn) == 1 else (*drawn, "sep")[:3]
        if not isinstance(text, str) or joiner not in ("sep", "space"):
            raise TypeError(f"not a footer fragment: {drawn!r}")
        if check:
            style(token)
        return [(text, token, joiner)] if text else []
    if isinstance(drawn, list):
        return [fragment for item in drawn for fragment in _fragments(item, check=check)]
    raise TypeError(f"not a footer fragment: {drawn!r}")


def _mode(line: StatusLine) -> Any:
    pill, token = mode_segment(line.state.mode)
    return (pill, token)


def _cycle_hint(line: StatusLine) -> Any:
    mode = line.state.mode
    if mode == "default" or not any(lookup(MODE_PILLS, mode, (), tuple)[:1]):
        return None
    return (CYCLE_HINT, "subtle", "space")


def _transcript(line: StatusLine) -> Any:
    return ["Showing detailed transcript", TRANSCRIPT_HINT] if line.state.transcript else None


def _agents(line: StatusLine) -> Any:
    count = line.state.agents
    if count <= 0:
        return None
    return f"{glyphs().left} {'1 agent' if count == 1 else f'{count} agents'}"


def _hint(line: StatusLine) -> Any:
    if line.state.flash:
        return line.state.flash
    return None if line.running() or line.state.transcript else SHORTCUTS_HINT


_OWN_SEGMENTS: dict[str, StatusSegment] = {
    "mode": StatusSegment(0, _mode),
    "cycle_hint": StatusSegment(10, _cycle_hint),
    "interrupt": StatusSegment(20, lambda line: INTERRUPT_HINT if line.running() else None),
    "transcript": StatusSegment(30, _transcript),
    "goal": StatusSegment(40, lambda line: (line._goal_words(), line._goal_colour())),
    "agents": StatusSegment(50, _agents),
    "tasks": StatusSegment(60, lambda line: line._task_words()),
    # ``↓ to manage`` rides with the count in Claude Code's footer
    # (``1 shell · ↓ to manage``, BG-01); it is a segment of its own so
    # the drop order at narrow widths still gives up the hint before
    # the count.
    "manage_hint": StatusSegment(70, lambda line: line._manage_hint()),
    "hint": StatusSegment(80, _hint),
    "model": StatusSegment(
        0, lambda line: short_model(line.state.model) if line.state.model else None, side="right"
    ),
}
SEGMENTS = registry(
    "tui.status.segments", _OWN_SEGMENTS, "Footer segment → StatusSegment(order, render, side)."
)

#: Each side's segments in order, until the table changes. Not kept while a
#: plugin has a say in it: its entries are checked at each use.
_ordered: dict[str, list[tuple[str, StatusSegment]]] = {}
SEGMENTS.on_change(_ordered.clear)


def _in_order(side: str) -> list[tuple[str, StatusSegment]]:
    found = _ordered.get(side)
    if found is None:
        found = [item for item in entries(SEGMENTS, StatusSegment) if item[1].side == side]
        found.sort(key=lambda item: item[1].order)
        if not SEGMENTS.layered():
            _ordered[side] = found
    return found


@part("status.second_row", "row")
def second_row(state: StatusState, width: int) -> Text:
    """The row under the footer: reserved, and blank unless a plugin has a use for it."""
    del state, width
    return Text("")


@part("status.sentence", "text")
def status_sentence(state: StatusState) -> str:
    """Build the screen-reader sentence, including context percentage when known."""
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
