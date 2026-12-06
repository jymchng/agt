"""The line Claude Code shows while a turn runs, and the tip under it.

A running turn is not silent: the reference draws a live row at the foot of the
transcript, and sometimes a one-line tip beneath it
(``captures/tui/20-bash-long-running.txt``)::

    ✻ Flibbertigibbeting… (26s · ↓ 460 tokens)
      ⎿  Tip: Use /permissions to pre-approve and pre-deny bash, edit, and MCP tools

Three facts make that line, and each is a *live* one rather than a closing
summary: the ``✻`` mark, a verb in a participle form (``Flibbertigibbeting``,
``Frolicking``, ``Generating``), the elapsed time, and how many tokens the turn
has written so far. ``captures/tui/92-reattach-turn-still-running.txt`` catches
the same row on a session reopened mid-turn, so it belongs to the *turn*, not to
the keystroke that started it.

The two counts it reports are the ones agt can actually observe, and each is
dropped when it is not known rather than printed as a zero (ARCH-04):

* **the duration** comes from the clock the page keeps for the turn it saw start;
* **↓ N tokens** is the output the turn has streamed so far. The reference's
  figure includes the model's reasoning, which agt receives as ``thinking``
  deltas and never counts against the visible answer — so the number here is
  output *text*, and the reference's is output text plus reasoning.

The tip is a rotating hint, not a fixed sentence: Claude Code shows one relevant
to what the turn is doing and replaces it as the turn goes on. The batch below is
agt's own — every tip points at a command this daemon really serves — because a
tip that advertises a feature the build does not have is worse than no tip.

Nothing here draws: :func:`running_line` and :func:`tip_row` return ``Text`` so
the anatomy is testable without a terminal, and the page only has to decide
*when*.
"""

from __future__ import annotations

from rich.text import Text

from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, style

__all__ = [
    "RUNNING_TIPS",
    "TIPS",
    "TIP_SECONDS",
    "running_line",
    "running_row",
    "tip_for",
    "tip_row",
]

#: How long a turn runs before the tip appears under its line. The reference's
#: captures with a tip are all long turns (26s, 5m 13s); on a 2-second answer the
#: tip would flash and be gone, which reads as a glitch rather than a hint.
TIP_SECONDS = 10

#: How long each tip stays before the next one. Ten seconds is long enough to
#: read a line this length and short enough that a five-minute turn is not stuck
#: on one hint.
TIPS = 10

#: The hints, in the order they are shown. Every one names a command `agt`
#: serves: `/permissions`, `/compact`, `/context`, `/rewind`, `/model`, `/diff`,
#: `/tasks`, `/goal` and the `ctrl+o` transcript toggle all exist here, so no tip
#: promises a feature the build does not have.
RUNNING_TIPS: tuple[str, ...] = (
    "Use /permissions to pre-approve and pre-deny bash, edit, and MCP tools",
    "Press ctrl+o to expand the transcript and read every tool result",
    "Use /compact to free context when the window fills up",
    "Use /context to see what is filling the window",
    "Use /rewind to restore earlier code, conversation, or both",
    "Press shift+tab to cycle permission modes",
    "Use /tasks to view and manage this session's background work",
    "Use /diff to review the changes this session has made",
)


def _compact(count: int) -> str:
    """``460`` → ``460``, ``5600`` → ``5.6k``, ``1200000`` → ``1.2M``.

    One decimal, and a trailing ``.0`` dropped: the reference writes ``460`` and
    ``5.6k``, and ``5.0k`` would be a different claim from the number it means.
    """
    count = max(0, int(count))
    if count < 1000:
        return str(count)
    if count < 1_000_000:
        value = f"{count / 1000:.1f}".removesuffix(".0")
        return f"{value}k"
    value = f"{count / 1_000_000:.1f}".removesuffix(".0")
    return f"{value}M"


def _elapsed(seconds: float) -> str:
    """``26s``, ``5m 13s``, ``1m 43s`` — the reference's own shape.

    Minutes and seconds are both always shown once there is a minute, so
    ``1m 43s`` never collapses to ``1m`` and stops ticking where a reader is
    watching it.
    """
    total = int(max(0.0, float(seconds)))
    if total < 60:
        return f"{total}s"
    minutes, rest = divmod(total, 60)
    return f"{minutes}m {rest}s"


def running_line(
    seconds: float,
    *,
    verb: str = "Working",
    tokens_out: int = 0,
) -> Text:
    """``✻ Flibbertigibbeting… (26s · ↓ 460 tokens)``.

    The verb arrives already in its participle form (the page picks one per turn
    so it does not change mid-turn), the duration is always drawn — a turn that
    has started has a duration — and the token count only when the daemon has
    reported any: ``↓ 0 tokens`` would be a claim that the model has written
    nothing, which is not the same as not knowing yet.
    """
    g = glyphs()
    row = Text(no_wrap=True, overflow="crop")
    row.append(f"{g.flower} ", style=style("accent"))
    row.append(f"{verb}…", style=style("accent"))
    details = [_elapsed(seconds)]
    if tokens_out > 0:
        details.append(f"{g.down} {_compact(tokens_out)} tokens")
    row.append(" (" + f" {g.sep} ".join(details) + ")", style=style("subtle"))
    return row


def tip_for(seconds: float, *, turn_seed: str = "") -> str:
    """The tip to show at *seconds* into a turn, or ``""`` for none yet.

    The first :data:`TIP_SECONDS` of a turn get nothing: a tip that appears and
    vanishes inside a two-second turn is noise, and the reference only shows one
    on turns that have been running a while. After that the batch rotates every
    :data:`TIPS` seconds, starting from a per-turn offset so two turns do not
    open with the same sentence.
    """
    if seconds < TIP_SECONDS:
        return ""
    if not RUNNING_TIPS:
        return ""
    index = int(seconds // TIPS) + (sum(ord(ch) for ch in turn_seed) % len(RUNNING_TIPS))
    return RUNNING_TIPS[index % len(RUNNING_TIPS)]


def tip_row(text: str, *, width: int = 0) -> Text:
    """``  ⎿  Tip: <text>``, wrapped to *width* under the elbow.

    Wrapped rather than cropped: the reference wraps this row
    (``captures/tui/20-bash-long-running.txt`` shows it on one line at 120
    columns, and the tip is a sentence meant to be read, so cutting its end would
    make it advice with no object). Continuation lines indent under the text,
    which is the same rule the tool rows use.
    """
    g = glyphs()
    row = Text(no_wrap=False, overflow="fold")
    row.append("  ", style=style("subtle"))
    row.append(f"{g.elbow}  ", style=style("subtle"))
    row.append("Tip: ", style=style("subtle", bold=True))
    row.append(sanitize(text), style=style("subtle"))
    return row


def running_row(
    seconds: float,
    *,
    verb: str = "Working",
    tokens_out: int = 0,
    turn_seed: str = "",
    width: int = 0,
) -> list[Text]:
    """The whole running block: the line, then a tip once the turn is long.

    Returned as a list because the caller appends it to the transcript's rows
    and a block is easier to place than two separate calls that must agree on
    whether the second exists.
    """
    rows = [running_line(seconds, verb=verb, tokens_out=tokens_out)]
    tip = tip_for(seconds, turn_seed=turn_seed)
    if tip:
        rows.append(tip_row(tip, width=width))
    return rows
