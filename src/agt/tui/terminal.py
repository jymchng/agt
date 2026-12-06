"""Terminal integration: the escape sequences and tmux facts the TUI needs.

Claude Code's terminal rows are mostly about *not* guessing (``TERM-12`` ..
``TERM-22`` in the parity matrix):

* **Title** (TERM-14) — the tab names the app and the session, and the terminal
  is put back the way it was on exit, so a shell tab is not left reading
  ``agt``.
* **Progress** (TERM-15) — ``OSC 9;4`` while a turn runs, a channel the user can
  switch off.
* **Focus reporting** (TERM-18) — ``CSI ?1004``, so a blurred window can stop
  decorative animation after two seconds.
* **Full redraw** (TERM-12) — ``Ctrl+L``, the escape hatch for a terminal that
  painted garbage.
* **Suspend** (TERM-21) — ``Ctrl+Z`` gives the shell the terminal back and
  repaints on ``SIGCONT``.
* **tmux awareness** (TERM-22) — detect ``$TMUX`` and *hint*, never write tmux
  configuration.

Every function here is pure: it returns the bytes to write, or the sentence to
show. The app owns the writing, which keeps this module testable without a
terminal.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

__all__ = [
    "FOCUS_IN",
    "FOCUS_OFF_EVENT",
    "FOCUS_ON",
    "FORCE_REDRAW",
    "PROGRESS_CLEAR",
    "SYNC_BEGIN",
    "SYNC_END",
    "SYNC_OFF",
    "SYNC_ON",
    "TmuxAdvice",
    "clear_title",
    "focus_sequence",
    "forces_redraw",
    "progress_sequence",
    "restore_title",
    "set_title",
    "supports_sync",
    "tmux_advice",
]

#: ``CSI ?1004 h/l``: ask the terminal to report focus changes.
FOCUS_ON = "\x1b[?1004h"
FOCUS_OFF = "\x1b[?1004l"
#: ``CSI I`` / ``CSI O``: the terminal now has focus / lost it.
FOCUS_IN = "\x1b[I"
FOCUS_OFF_EVENT = "\x1b[O"

#: ``OSC 9;4`` progress states, as the terminals that support it read them.
PROGRESS_STATES = {"clear": 0, "normal": 1, "error": 2, "warning": 4}

#: DEC private mode 2026: while it is set the terminal holds the frame it has
#: and shows it only when the frame is complete, so a paint cannot be caught
#: half-drawn (a torn screen of old and new rows on a slow link or a remote
#: terminal). Textual paints many small updates; on a terminal without the mode
#: these writes are ignored, which is what makes enabling it unconditional and
#: cheap.
SYNC_ON = "\x1b[?2026h"
SYNC_OFF = "\x1b[?2026l"
#: ``CSI ? 2026 h`` / ``l``: the begin and end of one synchronised frame.
SYNC_BEGIN = "\x1b[?2026h"
SYNC_END = "\x1b[?2026l"


def supports_sync(terminal: str | None) -> bool:
    """Whether *terminal* is known to honour DEC mode 2026.

    A short list rather than a guess: the sequences are harmless where they are
    not understood (they are ignored), but a *test* needs to know what to assert,
    and a user debugging a repaint needs to know whether the mode was even
    available. ``$TERM_PROGRAM`` and ``$TERM`` between them name every terminal
    that implements it today; anything else is reported as unsupported and the
    caller may fall back to a full repaint.
    """
    name = (terminal or "").strip().casefold()
    if not name:
        return False
    return any(
        known in name
        for known in (
            "iterm",
            "wezterm",
            "kitty",
            "ghostty",
            "alacritty",
            "foot",
            "vscode",
            "tmux",
            "xterm",
            "screen",
            "rio",
            "contour",
            "mintty",
        )
    )


#: What ``Ctrl+L`` writes: clear the visible area and home the cursor, then let
#: the next frame draw everything. Textual owns the repaint; the sequence only
#: has to make the screen blank enough that nothing stale survives underneath.
FORCE_REDRAW = "\x1b[2J\x1b[H"


def focus_sequence(enabled: bool) -> str:
    """The sequence that turns focus reporting on (or off)."""
    return FOCUS_ON if enabled else FOCUS_OFF


def _printable(text: str) -> str:
    """*text* with every control character removed (safe inside an OSC sequence)."""
    return "".join(ch for ch in text if ch.isprintable())


def set_title(title: str) -> str:
    """``OSC 0 ; <title> BEL``: name the tab, on both the icon and the title.

    ``OSC 0`` sets the icon name *and* the window title, which is what every
    terminal implements; ``OSC 2`` is title-only and leaves some tabs stale.
    Control characters are removed first: a session title is user text, and a
    title that could carry ``BEL`` would end the sequence early and let the
    rest run as terminal input.
    """
    return f"\x1b]0;{_printable(title)}\x07"


def clear_title() -> str:
    """Clear the tab's title (the shell's prompt will name itself again)."""
    return "\x1b]0;\x07"


def restore_title(previous: str) -> str:
    """Put *previous* back, so an exit leaves the tab as it was found."""
    return set_title(previous) if previous else clear_title()


def progress_sequence(*, running: bool, percent: int | None = None) -> str:
    """``OSC 9;4;<state>;<percent>`` for the taskbar/dock progress indicator.

    ``running`` false clears it; a running turn with no percentage reports the
    indeterminate state (``1`` with no value), which every supporting terminal
    draws as a spinner in the tab. ``percent`` is clamped to ``0..100`` because
    a value outside it is undefined behaviour, and a bad number must never be
    able to print a stray sequence.
    """
    if not running:
        return PROGRESS_CLEAR
    value = "" if percent is None else f";{max(0, min(100, int(percent)))}"
    return f"\x1b]9;4;1{value}\x07"


#: The sequence that clears the indicator.
PROGRESS_CLEAR = "\x1b]9;4;0\x07"


def forces_redraw(raw: str) -> bool:
    """Whether *raw* is Ctrl+L, which asks for a full repaint.

    Ctrl+L is ``\\x0c`` (form feed). Claude Code binds it because a terminal
    that has scrolled or been resized badly can leave debris that no ordinary
    refresh clears; the key is the user's escape hatch, so it is recognised
    here rather than relying on Textual to have bound it.
    """
    return raw == "\x0c"


@dataclass(frozen=True)
class TmuxAdvice:
    """What to tell a user running inside tmux: hints, never edits.

    Claude Code does not touch the user's tmux configuration (TERM-22); it
    names the settings that make the experience right and leaves the choice to
    them. Each item is ``(what is missing, the line to add)``.
    """

    inside: bool = False
    #: ``set -g focus-events on``: without it the tab cannot report focus, so
    #: the app cannot stop animation when the window is in the background.
    needs_focus_events: bool = False
    #: ``set -g extended-keys on`` (and ``extended-keys-format csi-u``): without
    #: it Shift+Enter and the shifted arrows are indistinguishable from their
    #: plain forms.
    needs_extended_keys: bool = False
    #: The configured prefix, so a doubled ``Ctrl+B`` hint matches the user's.
    prefix: str = "C-b"
    #: Whether terminal focus reporting is on at all (tmux forwards it only
    #: when the pane asked and the user allows it).
    focus_reported: bool = False
    #: Whether the pane forwards extended keys (``None`` = not known here).
    extended_keys: bool | None = None

    def hints(self) -> list[str]:
        """The sentences to show, in the order they matter."""
        if not self.inside:
            return []
        out: list[str] = []
        if not self.focus_reported or self.needs_focus_events:
            out.append("tmux focus-events off · add 'set -g focus-events on' and restart tmux")
        if self.needs_extended_keys:
            out.append(
                "tmux extended-keys off · add 'set -g extended-keys on' for shift+enter"
            )
        return out

    def footer(self) -> str:
        """The one-line version for the footer's warning row (empty when fine)."""
        hints = self.hints()
        if not hints:
            return ""
        first = hints[0]
        return f"⚠ {first}" if len(first) <= 78 else f"⚠ {first[:77]}{glyph_ellipsis()}"


def glyph_ellipsis() -> str:
    """``…`` — the one truncation mark the TUI uses (TERM-26)."""
    return "…"


def tmux_advice(
    env: dict[str, str] | None = None,
    *,
    focus_reported: bool = False,
    extended_keys: bool | None = None,
) -> TmuxAdvice:
    """Work out what a tmux user is missing, from the environment and the terminal.

    ``$TMUX`` presence is the only detection needed to know we are inside a
    tmux pane, and ``$TERM`` naming ``screen``/``tmux`` is the second signal
    (a pane started with ``-L`` still inherits it). Detecting rather than
    probing keeps this honest: a setting we cannot see is reported as unknown,
    never as broken.
    """
    environment = os.environ if env is None else env
    term = environment.get("TERM", "")
    inside = bool(environment.get("TMUX")) or term.startswith(("screen", "tmux"))
    if not inside:
        return TmuxAdvice(inside=False, extended_keys=extended_keys)
    prefix = environment.get("AGT_TMUX_PREFIX") or "C-b"
    return TmuxAdvice(
        inside=True,
        needs_focus_events=not focus_reported,
        needs_extended_keys=bool(extended_keys is False),
        prefix=prefix or "C-b",
        focus_reported=focus_reported,
    )
