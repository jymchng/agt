"""The background-shell rows (BG-01): the tool result, the footer pill, the close.

When the model's shell tool runs a command in the background, Claude Code tells
the user in three places, each with its own wording:

* under the tool call, as a *result* row —
  ``⎿ Running in the background (↓ to manage)`` (T-BG-01);
* in the footer, as the background pill — ``1 shell · ↓ to manage``, which
  names the kind of work when no agent runs (``3 shells, 1 monitor``);
* in the turn's closing line — ``✻ Worked for 10s · done 12:58 PM ·
  1 shell still running``.

This module is the single place those three strings are built. It is pure: no
Textual import, no widget, no runtime call, so the same text is what a ``Static``
draws, what a test asserts and what a screen reader is handed. Glyphs come from
the active theme (:func:`agt.tui.theme.glyphs`), so the ASCII theme says
``v to manage`` and ``` ` `` instead of ``↓`` and ``⎿``.

Two rules are load-bearing and are why this is a function rather than an f-string
at each call site:

**Counts come from the daemon.** :func:`counts_from_status` reads the
``background`` block of ``runtime.status()`` — the same number the footer is fed
— and returns ``None`` when the daemon reports nothing, so a page cannot invent a
``0 shell`` pill. A pill with no count is *omitted*, never drawn as zero.

**Every daemon-sourced string is sanitised.** The counts are integers, but the
composition still goes through :func:`agt.tui.sanitize.sanitize` (TERM-25): it is
cheap, idempotent, and it means this module cannot become the one row that
forgets the rule if it later learns to carry a command description.
"""

from __future__ import annotations

from typing import Any

from agt.tui.parts import part
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs

__all__ = [
    "BACKGROUND_WORDS",
    "FOCUSED_WORDS",
    "MANAGE_WORDS",
    "background_row",
    "background_text",
    "counts_from_status",
    "focused_pill",
    "footer_pill",
    "footer_pill_from_status",
    "manage_hint",
    "summary_fragment",
    "summary_suffix",
]

#: The words of the result row, without the ``⎿`` elbow: the transcript draws
#: that marker itself, so the tool's result text carries only what follows it.
BACKGROUND_WORDS = "Running in the background"

#: What the key does, after the arrow: ``↓ to manage``.
MANAGE_WORDS = "to manage"

#: What the pill says once Down has focused it: the verb changes from the key
#: that gets you there (``↓ to manage``) to the key that acts now
#: (``enter to view tasks``), because the arrow has already been pressed and
#: repeating it would name a key that is no longer the next move
#: (``claude-code-monitor.md`` U2).
FOCUSED_WORDS = "enter to view tasks"


@part("background.manage_hint", "text")
def manage_hint() -> str:
    """``↓ to manage`` — the arrow is the theme's down glyph, not a literal."""
    return sanitize(f"{glyphs().down} {MANAGE_WORDS}")


@part("background.text", "text")
def background_text() -> str:
    """``Running in the background (↓ to manage)``, without the result marker.

    This is the form the Bash tool's result carries: ``agt.tui.transcript``
    prefixes a tool result's first line with the theme's ``⎿`` elbow, so adding
    a second one here would draw ``⎿ ⎿ Running…``.
    """
    return sanitize(f"{BACKGROUND_WORDS} ({manage_hint()})")


def background_row() -> str:
    """``⎿ Running in the background (↓ to manage)``: the whole row, marker and all.

    For a caller that has no marker of its own (a plain-text export, the CLI's
    ``-p`` printer); the transcript builds the same line from
    :func:`background_text` and its own elbow.
    """
    return sanitize(f"{glyphs().elbow} {background_text()}")


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


@part("background.pill", "text")
def footer_pill(shells: int | None, monitors: int | None = 0) -> str:
    """``1 shell · ↓ to manage`` — the footer's background pill.

    The count words are Claude Code's: the kind is named when it is known
    (``3 shells, 1 monitor``, capture 19), and the manage hint is the last
    segment. Nothing running means no pill at all: an empty string, not
    ``0 shells``. A ``None`` count is "the daemon did not say", which is also no
    pill — a missing number is not zero.
    """
    counts: list[str] = []
    if shells:
        counts.append(_plural(int(shells), "shell"))
    if monitors:
        counts.append(_plural(int(monitors), "monitor"))
    if not counts:
        return ""
    return sanitize(f"{', '.join(counts)} {glyphs().sep} {manage_hint()}")


@part("background.focused_pill", "text")
def focused_pill(shells: int | None, monitors: int | None = 0) -> str:
    """``1 monitor · enter to view tasks`` — the pill while Down has focused it.

    Same counts, same separator, different last segment: focus is the only thing
    that changes, because the reader who pressed Down already knows how they got
    here and now needs to know what acts. Nothing running still means no pill —
    there is nothing to focus, so there is nothing to say.
    """
    counts: list[str] = []
    if shells:
        counts.append(_plural(int(shells), "shell"))
    if monitors:
        counts.append(_plural(int(monitors), "monitor"))
    if not counts:
        return ""
    return sanitize(f"{', '.join(counts)} {glyphs().sep} {FOCUSED_WORDS}")


def counts_from_status(status: dict[str, Any] | None) -> tuple[int, int] | None:
    """``(shells, monitors)`` from ``runtime.status()``; ``None`` if it said nothing.

    The daemon owns the count (it knows which supervised processes are alive),
    so the TUI never guesses from what it happened to see in an event stream. A
    status payload without a ``background`` block — an older daemon, or a
    client that has not polled yet — yields ``None`` so the pill is left out
    rather than drawn as ``0``.
    """
    if not isinstance(status, dict):
        return None
    background = status.get("background")
    if not isinstance(background, dict):
        return None
    if "shells" not in background and "monitors" not in background:
        return None
    try:
        shells = int(background.get("shells") or 0)
        monitors = int(background.get("monitors") or 0)
    except (TypeError, ValueError):
        return None
    return shells, monitors


def footer_pill_from_status(status: dict[str, Any] | None) -> str:
    """:func:`footer_pill` fed straight from a ``runtime.status()`` payload."""
    counts = counts_from_status(status)
    if counts is None:
        return ""
    return footer_pill(counts[0], counts[1])


@part("background.summary", "text")
def summary_fragment(shells: int | None, monitors: int | None = 0) -> str:
    """``1 shell still running`` — the turn summary's background fragment.

    No separator and no ``✻``: ``agt.tui.transcript.turn_summary`` joins its
    segments with `` · `` itself, so a caller appends this with
    :func:`summary_suffix`. Zero (or an unknown count) is nothing to say.
    """
    pieces: list[str] = []
    if shells:
        pieces.append(f"{_plural(int(shells), 'shell')} still running")
    if monitors:
        pieces.append(f"{_plural(int(monitors), 'monitor')} still running")
    return sanitize(", ".join(pieces))


def summary_suffix(shells: int | None, monitors: int | None = 0) -> str:
    """``· 1 shell still running`` — the fragment with its separator, or ``""``."""
    fragment = summary_fragment(shells, monitors)
    if not fragment:
        return ""
    return sanitize(f"{glyphs().sep} {fragment}")
