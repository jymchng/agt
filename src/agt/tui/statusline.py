"""One prioritised status line: the TUI's state, model, context and attention (TUX-02).

The line under the composer frame is a single row of segments in a fixed
priority order. When it is too narrow the lowest-priority segments are dropped
— never cut mid-word — so what remains always fits::

     ● Idle · opus-4.8 · ctx 12% ▰▱▱▱▱ · 2 sessions · main*        ? shortcuts

- **Segment 1** is the state, the only animated one: a spinner glyph from the
  theme's set while work runs, a still bullet when idle. ``Working`` and
  ``Waiting for you`` are said in words.
- **Segments 3–7** are the context meter, the model, counts, tokens and the git
  branch, in that priority order.

Every colour is a theme token and every non-ASCII character a theme glyph.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from rich.cells import cell_len
from rich.text import Text

from agt.tui.formatters import (
    METER_CELLS,
    compact_token_count,
    context_band,
    context_percent,
    cost_text,
    meter_cells,
    short_model,
)
from agt.tui.theme import glyphs, style

__all__ = ["StatusLine", "StatusState", "status_sentence"]

#: Below this width only the state shows.
_STATE_ONLY_BELOW = 32
#: Below this width the low-priority segments go.
#: Segments at or above this priority are dropped before any shortening.
_RULES_BELOW = 50
_NARROW_PRIORITY = 4
_DROP_FIRST = 5


@dataclass
class StatusState:
    """What the status line draws: fed by the app from the runtime and the store."""

    #: ``idle``, ``working``, ``waiting``, ``thinking``, ``recovering``, ``error``,
    #: ``offline``, ``connecting``.
    state: str = "connecting"
    #: A short word for *what* is running (``read_file``, ``Waiting for you``).
    detail: str = ""
    model: str = ""
    context_tokens: int = 0
    context_window: int = 0
    sessions: int = 0
    agents: int = 0
    approvals: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    cost_status: str = "unavailable"
    usage_status: str = "unavailable"
    branch: str = ""
    dirty: bool = False
    #: Work that awaits the user, said in words (counts, ``needs you``).
    attention: str = ""
    #: A transient notice under the line (``runtime disconnected``).
    notice: str = ""
    #: The hint at the right edge (``? shortcuts``).
    hint: str = "? shortcuts"
    #: The spinner frame counter; the app advances it while work runs.
    frame: int = 0
    animated: bool = True
    screen_reader: bool = False


@dataclass(frozen=True, slots=True)
class _Part:
    """One segment: its priority, its forms (longest first) and its colour token."""

    priority: int
    forms: tuple[str, ...] = field(default=())
    #: A theme token overriding the priority-derived one (``success``/``warning``).
    token: str = ""


_STATE_TOKENS = {
    "idle": "success",
    "working": "info",
    "thinking": "warning",
    "waiting": "warning",
    "recovering": "danger",
    "error": "danger",
    "offline": "danger",
    "connecting": "warning",
}


class StatusLine:
    """The single status row, laid out at the width it is given."""

    def __init__(self, state: StatusState | None = None) -> None:
        self.state = state or StatusState()

    # ── segment 1: the state ─────────────────────────────────────────────────

    #: The states that turn a spinner; every other state rests on a glyph.
    _ANIMATED = frozenset({"working", "thinking", "recovering"})

    def _spinner(self) -> str:
        g = glyphs()
        if not self.state.animated or self.state.state.casefold() not in self._ANIMATED:
            return self._state_glyph()
        return g.spinner[self.state.frame % len(g.spinner)]

    def _state_glyph(self) -> str:
        g = glyphs()
        state = self.state.state.casefold()
        if state in ("waiting",):
            return g.diamond
        if state in ("error", "offline"):
            return g.fail
        if state == "connecting":
            return g.bullet
        return g.bullet

    def state_segments(self) -> tuple[str, ...]:
        """The state as plain words, longest first (the narrow fallbacks)."""
        state = self.state.state.casefold()
        detail = self.state.detail
        if state in ("working", "thinking"):
            word = "Working" if state == "working" else "Thinking"
            if detail and state == "working":
                return (f"Working · {detail}", "Working", "Busy")
            return (word,)
        if state in ("waiting",):
            return ("Waiting for you", "Waiting")
        if state == "recovering":
            return ("Recovering",)
        if state == "error":
            return ("Error",)
        if state == "offline":
            return ("Runtime offline", "Offline")
        if state == "connecting":
            return ("Connecting",)
        return ("Idle",)

    def _state_token(self) -> str:
        return _STATE_TOKENS.get(self.state.state.casefold(), "muted")

    # ── segments 3–7 ─────────────────────────────────────────────────────────

    def static_parts(self) -> list[_Part]:
        """Segments 2–7, in priority order."""
        g = glyphs()
        parts: list[_Part] = []
        if self.state.attention:
            # The reference prefixes the attention label with the diamond, bold.
            parts.append(_Part(2, (f"{g.diamond} {self.state.attention}",), "warning"))
        if self.state.approvals:
            count = self.state.approvals
            word = "approval" if count == 1 else "approvals"
            parts.append(_Part(2, (f"{g.diamond} {count} {word} waiting", f"{g.diamond} {count}")))

        percent = context_percent(self.state.context_tokens, self.state.context_window)
        if percent is not None:
            cells = meter_cells(percent)
            bar = g.meter_full * cells + g.meter_empty * (METER_CELLS - cells)
            # Percent and bar escalate with the fill, as the reference's do.
            parts.append(
                _Part(3, (f"ctx {percent}% {bar}", f"ctx {percent}%"), context_band(percent))
            )

        if self.state.model:
            parts.append(_Part(4, (short_model(self.state.model, ""),)))

        counts: list[str] = []
        if self.state.sessions:
            counts.append(f"{self.state.sessions} session" + ("s" if self.state.sessions != 1 else ""))
        if self.state.agents:
            counts.append(f"{self.state.agents} agent" + ("s" if self.state.agents != 1 else ""))
        if counts:
            long = " · ".join(counts)
            parts.append(_Part(5, (long, *counts)))

        if self.state.usage_status in {"complete", "partial"} and (
            self.state.tokens_in or self.state.tokens_out
        ):
            approx = "≈" if self.state.usage_status == "partial" else ""
            label = (
                f"{approx}{g.up}{compact_token_count(self.state.tokens_in)} "
                f"{g.down}{compact_token_count(self.state.tokens_out)}"
            )
            parts.append(_Part(6, (label,)))
        cost = cost_text(self.state.cost_usd, self.state.cost_status)
        if cost:
            parts.append(_Part(6, (cost,)))

        if self.state.branch:
            mark = "*" if self.state.dirty else ""
            parts.append(_Part(7, (f"{self.state.branch}{mark}",)))
        return parts

    # ── layout ───────────────────────────────────────────────────────────────

    def render(self, cols: int) -> Text:
        """The status line at *cols* columns, never wider than *cols*."""
        if self.state.screen_reader:
            return Text(status_sentence(self.state), style=style("muted"), no_wrap=True)

        g = glyphs()
        state_forms = self.state_segments()
        parts = self.static_parts()
        sep = f" {g.sep} "
        sep_width = cell_len(sep)
        hint = self.state.hint
        hint_width = cell_len(hint) + 2 if hint and cols >= _RULES_BELOW else 0

        if cols < _STATE_ONLY_BELOW:
            visible: list[int] = []
        elif cols < _RULES_BELOW:
            visible = [i for i, part in enumerate(parts) if part.priority <= _NARROW_PRIORITY]
        else:
            visible = list(range(len(parts)))

        chosen = dict.fromkeys(visible, 0)
        state_form = 0

        def width() -> int:
            # The row opens with a space, the spinner and a space, then the state.
            total = 1 + cell_len(self._spinner()) + 1 + cell_len(state_forms[state_form])
            total += sum(sep_width + cell_len(parts[i].forms[chosen[i]]) for i in visible)
            return total + hint_width

        while width() > cols:
            if visible and parts[visible[-1]].priority >= _DROP_FIRST:
                chosen.pop(visible.pop())
                continue
            if hint_width:
                hint, hint_width = "", 0
                continue
            shortened = next(
                (i for i in reversed(visible) if chosen[i] + 1 < len(parts[i].forms)), None
            )
            if shortened is not None:
                chosen[shortened] += 1
                continue
            if state_form + 1 < len(state_forms):
                state_form += 1
                continue
            if visible:
                chosen.pop(visible.pop())
                continue
            break

        token = self._state_token()
        line = Text()
        line.append(" ")
        line.append(self._spinner(), style(token))
        line.append(f" {state_forms[state_form]}", style(token))
        for index in visible:
            line.append(sep, style("muted"))
            part = parts[index]
            text = part.forms[chosen[index]]
            line.append(text, style(_part_token(index, parts, self.state)))
        if hint and hint_width:
            room = cols - line.cell_len - cell_len(hint)
            line.append(" " * max(2, room))
            line.append(hint, style("subtle"))
        if self.state.notice and cols >= _STATE_ONLY_BELOW:
            return line
        return line


def _part_token(index: int, parts: Sequence[_Part], state: StatusState) -> str:
    """The token a segment's text wears: counts muted, attention in warning."""
    part = parts[index]
    if part.token:
        return part.token
    if part.priority == 2:
        return "warning"
    return "muted"


def status_sentence(state: StatusState) -> str:
    """The status as a screen reader hears it: ``Idle. opus-4.8. Context 12 percent.``"""
    state_forms = StatusLine(state).state_segments()
    sentences = [state_forms[-1]]
    if state.attention:
        sentences.append(state.attention)
    if state.approvals:
        sentences.append(f"{state.approvals} approvals waiting")
    if state.model:
        words = " ".join(state.model.replace("/", " ").replace("-", " ").split())
        sentences.append(words[:1].upper() + words[1:])
    percent = context_percent(state.context_tokens, state.context_window)
    if percent is not None:
        sentences.append(f"Context {percent} percent")
    return " ".join(f"{sentence}." for sentence in sentences)


def context_meter(state: StatusState) -> Text:
    """The context meter alone (pages may show it in a summary row)."""
    percent = context_percent(state.context_tokens, state.context_window)
    if percent is None:
        return Text("ctx —", style=style("muted"))
    g = glyphs()
    cells = meter_cells(percent)
    bar = g.meter_full * cells + g.meter_empty * (METER_CELLS - cells)
    line = Text()
    line.append("ctx ", style("muted"))
    line.append(f"{percent}%", style(context_band(percent)))
    line.append(" ")
    line.append(bar, style(context_band(percent)))
    return line
