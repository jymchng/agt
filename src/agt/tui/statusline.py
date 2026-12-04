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

from agt.tui.formatters import context_percent, short_model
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

#: The parenthetical Claude Code appends while Shift+Tab still has somewhere to go.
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
    #: The detailed-transcript notice (``Showing detailed transcript``).
    transcript: bool = False
    #: A transient line Claude Code shows beside the hint (``draft stashed``).
    flash: str = ""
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

    def segments(self) -> list[tuple[str, str]]:
        """The left side's segments as ``(text, token)``, in Claude Code's order.

        Priority is the reference's (``tui-design.md`` §2.1): the mode never
        goes, then the turn state, the agent count, the background tasks, the
        manage hint and finally ``? for shortcuts``. A ``flash`` line
        (``draft stashed``) and the transcript notice replace the shortcuts
        hint, exactly as in the captures.
        """
        state = self.state
        parts: list[tuple[str, str]] = []
        pill, token = mode_segment(state.mode)
        if pill:
            parts.append((pill, token))
            parts.append((CYCLE_HINT, "subtle"))
        if self.running():
            parts.append((INTERRUPT_HINT, "subtle"))
        if state.transcript:
            parts.append(("Showing detailed transcript", "subtle"))
            parts.append((TRANSCRIPT_HINT, "subtle"))
        if state.agents > 0:
            agents = "1 agent" if state.agents == 1 else f"{state.agents} agents"
            parts.append((f"{glyphs().left} {agents}", "subtle"))
        tasks = self._task_words()
        if tasks:
            parts.append((tasks, "subtle"))
        if state.flash:
            parts.append((state.flash, "subtle"))
        elif not self.running() and not state.transcript:
            parts.append((SHORTCUTS_HINT, "subtle"))
        return parts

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

    def right_segments(self) -> list[str]:
        """The right side: the context fill, then the model, both if reported."""
        parts: list[str] = []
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
        right = "  ".join(self.right_segments())
        room = cols - 2 if not right else cols - 2 - cell_len(right) - 2

        # The left side, dropping whole segments from the right until it fits.
        parts = self.segments()
        while parts:
            rendered = self._join(parts, room)
            if rendered is not None:
                for index, (fragment, token) in enumerate(rendered):
                    if index:
                        line.append(f" {glyphs().sep} ", style=style("subtle"))
                    line.append(fragment, style=style(token))
                    used += cell_len(fragment) + (3 if index else 0)
                break
            # Drop the lowest-priority segment: everything after the mode pill.
            if len(parts) > 2:
                cut = len(parts) - 1
                # The cycle hint belongs to the pill; never leave it dangling.
                if parts[cut][0] == CYCLE_HINT:
                    cut -= 1
                del parts[cut]
            elif len(parts) == 2 and parts[1][0] == CYCLE_HINT:
                del parts[1]
            else:
                text, token = parts[0]
                room_left = max(1, cols - 2)
                line.append(text[:room_left], style=style(token))
                used = 2 + min(cell_len(text), room_left)
                break

        if right and used + 1 + cell_len(right) <= cols:
            line.append(" " * max(1, cols - used - cell_len(right)), style=style("text"))
            line.append(right, style=style("subtle"))
        return line

    @staticmethod
    def _join(
        parts: list[tuple[str, str]], room: int
    ) -> list[tuple[str, str]] | None:
        """*parts* if they fit in *room* cells, else ``None``."""
        if not parts:
            return None
        total = sum(cell_len(text) for text, _ in parts) + 3 * (len(parts) - 1)
        return parts if total <= room else None

    def render_version(self, cols: int) -> Text:
        """The version, alone and right-aligned: the last row of the frame.

        Claude Code puts its version in the welcome header instead of a footer
        row; the TUI keeps it here because every page already reserves the row
        and dropping it would move the composer. An empty version draws nothing.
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
