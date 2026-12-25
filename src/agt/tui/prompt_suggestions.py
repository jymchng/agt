"""Prompt suggestions: the greyed example and the ghost completion (COMP-24).

Claude Code offers two things that look alike and are not:

* a **placeholder example** at session start — ``Ask anything… "Fix broken
  tests"`` — which is drawn in the empty prompt and disappears when typing
  begins. It suggests *what kind of thing to ask*.
* **ghost text** after a response: the next plausible prompt, shown dimmed after
  the draft's last character, which Tab or Right accepts. It suggests *this
  prompt*, continuing what has been typed.

The distinction matters because accepting them differs: a placeholder cannot be
accepted at all (it is not text in the buffer, it is the absence of text), while
ghost text becomes the buffer on one keystroke. So this module keeps them apart:
:func:`example_placeholder` builds the first, :func:`ghost_for` the second, and
:func:`accept_ghost` performs the only edit either of them causes.

Everything is pure — a draft in, a string out — so the suggestion can be tested
without a terminal, and a caller that has no suggestion to offer gets an empty
string rather than an invented one.
"""

from __future__ import annotations

from agt.plugins import points

PLACEHOLDER = points.declare(
    "tui.prompt.placeholder", "filter", "The empty prompt's text (context: shell_mode, index, enabled)."
)
GHOST = points.declare(
    "tui.prompt.ghost", "filter", "The dim continuation of a draft (context: draft, last_prompt, enabled)."
)

#: Claude Code's default placeholder, quoted example included.
DEFAULT_PLACEHOLDER = 'Ask anything… "Fix broken tests"'

#: What the prompt says in shell mode (``!``), where an example prompt would be
#: the wrong suggestion: the next thing typed is a command, not a message.
SHELL_PLACEHOLDER = "Run a shell command…"

#: Suggestions offered in an empty prompt, in order. Claude Code shows a
#: *different* example each session rather than always the same one, so the
#: blank prompt does not read like a canned demo.
EXAMPLES: tuple[str, ...] = (
    "Fix broken tests",
    "Explain this codebase",
    "Review the changes on this branch",
    "Write a test for src/agt/tui/composer.py",
)

#: What ghost text may suggest at the start of a draft. Each entry is a whole
#: prompt, not a fragment: the ghost is appended to what was typed, so a
#: fragment that assumed a particular prefix would produce nonsense.
GHOST_STARTERS: tuple[str, ...] = (
    " and add a test for it",
    " and explain why",
    " one step at a time",
    " in this repo",
)

#: Ghost text longer than this is not offered: a suggestion that fills the
#: prompt is a command the user did not ask for.
GHOST_MAX = 60


def example_placeholder(index: int = 0) -> str:
    """The empty prompt's greyed example, rotated by *index*.

    *index* is whatever seed the caller has — the session id's hash, a counter —
    and it only chooses among :data:`EXAMPLES`, so the same session always sees
    the same example while two sessions differ.
    """
    example = EXAMPLES[abs(int(index)) % len(EXAMPLES)]
    return f'Ask anything… "{example}"'


def ghost_for(draft: str, *, last_prompt: str = "", enabled: bool = True) -> str:
    """The dim completion for *draft* that Tab accepts, or ``""``."""
    ghost = _ghost_for(draft, last_prompt=last_prompt, enabled=enabled)
    return points.apply(GHOST, ghost, draft=draft or "", last_prompt=last_prompt, enabled=enabled)


def _ghost_for(draft: str, *, last_prompt: str, enabled: bool) -> str:
    """The dim completion for *draft*, or ``""`` when there is none to offer.

    A ghost is only offered when it is *useful*: the draft must be non-empty (an
    empty prompt already wears its placeholder), must not be whitespace, and must
    not already be a command (``/``, ``!``, ``@`` — those have their own menus,
    and a ghost over a completion menu is two suggestions fighting for Tab).
    """
    if not enabled:
        return ""
    text = draft or ""
    if not text.strip():
        return ""
    first = text.lstrip()[0]
    if first in "/!@":
        return ""
    stripped = text.rstrip()
    # Already accepted: the draft ends with the suggestion, so there is nothing
    # left to add and offering it again would make Tab a no-op that looks broken.
    for suggestion in GHOST_STARTERS:
        if stripped.endswith(suggestion.rstrip()):
            return ""
    if not last_prompt:
        # A ghost continues the *conversation*: with no previous turn there is
        # nothing to continue, so the placeholder is the only suggestion.
        return ""
    for suggestion in GHOST_STARTERS:
        if len(stripped) + len(suggestion) <= GHOST_MAX:
            return suggestion
    return ""


def accept_ghost(draft: str, ghost: str) -> str:
    """The draft with *ghost* accepted — the text Tab or Right produces.

    Appending rather than replacing, because the ghost is a continuation: the
    user keeps every character they typed.
    """
    if not ghost:
        return draft or ""
    return f"{draft or ''}{ghost}"


def placeholder_for(shell_mode: bool = False, *, index: int = 0, enabled: bool = True) -> str:
    """The placeholder the composer should show right now."""
    text = _placeholder_for(shell_mode, index=index, enabled=enabled)
    return points.apply(PLACEHOLDER, text, shell_mode=shell_mode, index=index, enabled=enabled)


def _placeholder_for(shell_mode: bool, *, index: int, enabled: bool) -> str:
    """agt's own placeholder.

    *enabled* is Claude Code's ``promptSuggestions`` setting: off means the
    placeholder names the action without quoting an example, because a user who
    turned the feature off asked not to be shown prompts to copy.
    """
    if shell_mode:
        return SHELL_PLACEHOLDER
    if not enabled:
        return "Ask anything…"
    return example_placeholder(index)
