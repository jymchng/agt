"""Composer editing rules that are pure functions: paste, kill ring, stash.

Three Claude Code composer behaviours live here, separated from the widget so
they can be tested without a terminal:

* **Paste hygiene** (:func:`sanitize_pasted`) — zero-width, bidi-override and
  tag characters are invisible but change what the model reads, so a paste is
  cleaned before it enters the draft (COMP-11).
* **Paste collapse** (:class:`PasteCache`) — a bracketed paste over the
  threshold becomes one atomic token ``[Pasted text #N +L lines]``, the full
  text is kept beside the draft and substituted back on submit, and pasting
  again expands it in place (COMP-09).
* **The kill ring** (:class:`KillRing`) — every kill is remembered, ``Ctrl+Y``
  yanks the newest and ``Alt+Y`` walks back through the older ones (COMP-03).
* **The stash** (:class:`Stash`) — ``Ctrl+S`` puts the draft aside with its
  cursor and ``Ctrl+S`` again brings it back (COMP-07).
* **The mid-prompt ``/`` token** (:func:`command_token`) — the trigger that
  makes ``/`` complete in the middle of a sentence (COMP-15), beside the two
  rules that turn one candidate into ghost text (:func:`command_ghost`) and an
  accepted row into a draft with only the token replaced
  (:func:`accept_command_token`).

Nothing here draws anything: each rule returns the value and the *toast* the
composer should show, so the wording is decided once and the footer stays the
only place it appears.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agt.tui.parts import declare_limit, limit

__all__ = [
    "PASTE_CHAR_THRESHOLD",
    "PASTE_LINE_THRESHOLD",
    "CommandToken",
    "KillRing",
    "PasteCache",
    "PastedText",
    "Stash",
    "StashedDraft",
    "accept_command_token",
    "collapse_pasted",
    "command_ghost",
    "command_token",
    "expand_pasted",
    "sanitize_pasted",
    "stripped_note",
]

#: Claude Code's documented collapse threshold: a paste over this many
#: characters *or* this many lines becomes one ``[Pasted text …]`` token.
PASTE_CHAR_THRESHOLD = declare_limit("composer.paste_characters", 800)
PASTE_LINE_THRESHOLD = declare_limit("composer.paste_lines", 3)

#: The characters a paste may carry that must never reach the model. Grouped by
#: what they do, because the notice says how many were removed, not why:
#:
#: * zero-width and other invisible formatting characters (``U+200B``–``U+200F``,
#:   ``U+2060``–``U+2064``, the BOM, the soft hyphen);
#: * bidi overrides and isolates (``U+202A``–``U+202E``, ``U+2066``–``U+2069``),
#:   which can make source code read backwards in a terminal;
#: * the Unicode *tag* block (``U+E0000``–``U+E007F``), the "invisible ASCII"
#:   smuggling channel used to hide text inside an emoji.
_INVISIBLE = re.compile(
    "["
    "\u200b-\u200f"  # ZWSP, ZWNJ, ZWJ, LRM, RLM
    "\u2060-\u2064"  # word joiner, invisible times/separator/plus
    "\u202a-\u202e"  # bidi embedding and override
    "\u2066-\u2069"  # bidi isolates
    "\ufeff"  # zero-width no-break space / BOM
    "\u00ad"  # soft hyphen
    "\U000e0000-\U000e007f"  # tag characters
    "]"
)


def sanitize_pasted(text: str) -> tuple[str, int]:
    """Remove invisible and bidi characters from *text*; ``(clean, removed)``.

    A paste is the one input the user did not type, so it is the one place
    where characters that render as nothing can arrive. Removing them keeps
    what the model reads identical to what the user sees.
    """
    if not text:
        return "", 0
    clean = _INVISIBLE.sub("", text)
    return clean, len(text) - len(clean)


def stripped_note(removed: int) -> str:
    """The one-line notice for a cleaned paste, or ``""`` when nothing was removed."""
    if removed <= 0:
        return ""
    noun = "character" if removed == 1 else "characters"
    return f"removed {removed} invisible {noun}"


@dataclass
class PastedText:
    """One collapsed paste: the token in the draft and the text behind it."""

    #: The paste's number, as it appears in ``[Pasted text #N …]``.
    number: int
    #: The full text, with any leading newline trimmed (the token implies one).
    text: str = ""
    #: Whether the paste ended with a newline, restored on expansion.
    trailing_newline: bool = False

    @property
    def lines(self) -> int:
        """How many lines the token advertises as ``+L``."""
        return self.text.count("\n") + (1 if self.text else 0)

    @property
    def token(self) -> str:
        """``[Pasted text #1 +30 lines]`` — the atomic chip the draft carries."""
        count = self.lines
        noun = "line" if count == 1 else "lines"
        return f"[Pasted text #{self.number} +{count} {noun}]"


def collapse_pasted(text: str, number: int) -> PastedText | None:
    """The collapsed form of a paste, or ``None`` when it is small enough to inline.

    Claude Code's documented rule: more than 800 characters or more than three
    lines collapses. A two-line paste is inserted verbatim, so the threshold is
    over *lines*, not at them.
    """
    if not text:
        return None
    carries_newline = text.endswith("\n")
    body = text[:-1] if carries_newline else text
    characters = limit("composer.paste_characters", PASTE_CHAR_THRESHOLD)
    if len(body) <= characters and body.count("\n") + 1 <= limit("composer.paste_lines", PASTE_LINE_THRESHOLD):
        return None
    return PastedText(number=number, text=body, trailing_newline=carries_newline)


@dataclass
class PasteCache:
    """The pastes a draft refers to, keyed by their ``#N``.

    The draft holds a token, the cache holds the text. Submitting substitutes
    every token back, and a second paste of the same size — or a click on the
    token — expands it in place, which is what makes ``paste again to expand``
    true rather than decorative.
    """

    #: ``token → the paste it stands for``, in insertion order.
    entries: dict[str, PastedText] = field(default_factory=dict)
    #: The highest number handed out, so a number is never reused.
    _next: int = 1

    def next_number(self) -> int:
        number = self._next
        self._next += 1
        return number

    def add(self, pasted: PastedText) -> str:
        """Remember *pasted* and return the token to put in the draft."""
        self.entries[pasted.token] = pasted
        return pasted.token

    def expand(self, token: str) -> str:
        """The full text behind *token* (the token itself when it is not a paste)."""
        pasted = self.entries.get(token)
        if pasted is None:
            return token
        text = pasted.text + ("\n" if pasted.trailing_newline else "")
        del self.entries[token]
        return text

    def expand_all(self, draft: str) -> str:
        """*draft* with every paste token replaced by its text.

        This is the form the turn receives, so the model reads what the user
        pasted rather than the chip that stood in for it.
        """
        if not self.entries:
            return draft
        out = draft
        for token in sorted(self.entries, key=len, reverse=True):
            out = out.replace(token, self.expand(token))
        return out

    def clear(self) -> None:
        """Forget every paste (after a submit, when the draft is gone)."""
        self.entries.clear()

    def __len__(self) -> int:
        return len(self.entries)


@dataclass
class StashedDraft:
    """A draft put aside by ``Ctrl+S``: the text, where the caret was, and the pastes."""

    text: str = ""
    cursor: tuple[int, int] = (0, 0)
    pastes: dict[str, PastedText] = field(default_factory=dict)
    shell_mode: bool = False


@dataclass
class Stash:
    """The one draft ``Ctrl+S`` is holding, if any."""

    held: StashedDraft | None = None

    @property
    def filled(self) -> bool:
        return self.held is not None

    def put(self, draft: StashedDraft) -> None:
        self.held = draft

    def take(self) -> StashedDraft | None:
        held, self.held = self.held, None
        return held


@dataclass
class KillRing:
    """Emacs' kill ring: every kill is kept, and ``Alt+Y`` walks back through it.

    ``Ctrl+Y`` yanks the newest kill. ``Alt+Y`` straight afterwards replaces
    that yank with the next older one, and keeps cycling, which is the whole
    point of a *ring* rather than a single clipboard.
    """

    #: Newest last, so ``kills[-1]`` is what ``Ctrl+Y`` gives.
    kills: list[str] = field(default_factory=list)
    #: Where ``Alt+Y`` currently is, counted from the end. ``0`` = the newest.
    index: int = 0
    #: Whether the last editing command was a yank, which is what makes a
    #: following ``Alt+Y`` a yank-pop rather than an unrelated kill.
    yanked: bool = False
    capacity: int = 60

    def push(self, text: str) -> None:
        """Record a kill (empty kills are not recorded) and leave yank-pop mode."""
        self.yanked = False
        self.index = 0
        if not text:
            return
        if self.kills and self.kills[-1] == text:
            # A repeated kill of the same text is one entry, as Emacs does.
            return
        self.kills.append(text)
        if len(self.kills) > self.capacity:
            del self.kills[0]

    def yank(self) -> str:
        """The newest kill, and mark that a yank-pop may follow."""
        if not self.kills:
            return ""
        self.index = 0
        self.yanked = True
        return self.kills[-1]

    def yank_pop(self) -> str:
        """The next older kill; ``""`` when the last command was not a yank.

        Cycling wraps, so repeated ``Alt+Y`` walks the whole ring rather than
        stopping at the oldest entry.
        """
        if not self.kills or not self.yanked:
            return ""
        self.index = min(self.index + 1, len(self.kills) - 1)
        if self.index >= len(self.kills) and len(self.kills):
            self.index = 0
        return self.kills[-1 - self.index]

    def end_yank(self) -> None:
        """Any non-yank command ends the yank-pop window."""
        self.yanked = False
        self.index = 0


def expand_pasted(draft: str, cache: PasteCache) -> str:
    """Module-level alias kept for callers that do not want the method form."""
    return cache.expand_all(draft)


# ── COMP-15: a ``/`` token anywhere in the prompt ────────────────────────────


@dataclass(frozen=True)
class CommandToken:
    """The ``/name`` the caret sits inside, wherever it is in the draft.

    ``start``/``end`` are the token's bounds in the whole draft, so accepting a
    row can replace exactly ``draft[start:end]`` and leave every other byte — the
    sentence before it and the words after it — untouched. ``query`` is only what
    is typed *before the caret*: the caret is the cursor, so ``/com|pact``
    filters on ``com`` and accepting replaces the rest of the word too, exactly
    as a shell completes the word it is in.
    """

    query: str
    start: int
    end: int


def command_token(text: str, cursor: int) -> CommandToken | None:
    """The ``/`` command token the caret is inside, or ``None``.

    Claude Code completes a command in the middle of a prompt (COMP-15), so the
    trigger is *a slash that opens a word*, not *a prompt that starts with a
    slash*: a ``/`` at the start of the draft, or one directly after whitespace,
    with no whitespace between it and the caret.

    A slash inside a word never fires — ``src/agt/tui``, ``a/b`` and the ``//``
    of ``https://…`` are paths and URLs, and the slash menu opening on somebody
    typing a path is the bug this rule exists to prevent. A slash followed by a
    space (``a / b``) does not fire either: there is no name being typed.
    """
    cursor = max(0, min(cursor, len(text)))
    if cursor <= 0:
        return None
    head = text[:cursor]
    slash = head.rfind("/")
    if slash < 0:
        return None
    # The ``/`` opens the word: ``a/b`` and ``src/agt`` are not commands.
    if slash > 0 and not head[slash - 1].isspace():
        return None
    # The caret must be inside the token: ``word / `` and ``hi /status more``
    # (caret at the end) are not completion states.
    if any(char.isspace() for char in head[slash + 1 :]):
        return None
    end = cursor
    while end < len(text) and not text[end].isspace():
        end += 1
    return CommandToken(query=head[slash + 1 :], start=slash, end=end)


def accept_command_token(text: str, syntax: str, *, start: int, end: int) -> tuple[str, int]:
    """*text* with ``[start:end)`` replaced by *syntax*; ``(draft, caret)``.

    This is the whole of COMP-15's accept rule: only the token is replaced, so
    ``please /com| more words`` becomes ``please /compact more words`` and the
    sentence around it survives byte for byte. The caret lands just past the
    completed name — before whatever whitespace was already there.

    A command that *is* the whole draft gets one space after it, which is what
    lets the next keystroke be its argument; a command inside a sentence does
    not, because the rest of the sentence is already what follows it.
    """
    body = text[:start] + syntax + text[end:]
    caret = start + len(syntax)
    if start == 0 and end >= len(text):
        body = body[:caret] + " " + body[caret:]
        caret += 1
    return body, caret


def caret_in_code_fence(text: str, cursor: int) -> bool:
    """Whether the caret sits inside a fenced code block of *text*.

    Counted the way Markdown renders it: fences above the caret's own line are
    matched in pairs, so an unmatched opening fence leaves the caret inside a
    block. This exists so a draft that quotes code — where ``# /usr/bin/env`` and
    ``// comment`` are the *content* — does not get command completion painted
    over it.
    """
    cursor = max(0, min(cursor, len(text)))
    fences = 0
    for line in text[:cursor].split("\n")[:-1]:
        if line.lstrip().startswith(("```", "~~~")):
            fences += 1
    return fences % 2 == 1


def command_ghost(text: str, cursor: int, candidates: list[str]) -> str:
    """The dim remainder completion would add at the caret, or ``""``.

    Claude Code shows the rest of an unambiguous command as ghost text after the
    caret, accepted with Enter, Tab or Right (COMP-15). Four rules keep it honest:

    * only a *single* candidate produces a ghost. The ghost is a claim about what
      the user meant; with two rows still in play there is no such claim, and a
      guess painted into a prompt is worse than no hint at all. A row with
      nothing left to add ghosts nothing either.
    * the caret must *end* the token. A ghost is inserted at the caret, so with
      the caret inside the name (``/com|pact``) the drawn remainder plus the
      letters after the caret would spell a different command.
    * never in a multi-line draft. A multi-line draft is a paste (a verbatim one;
      a collapsed ``[Pasted text …]`` token carries no slash at all) or a prompt
      written out over several lines, and a completion painted into somebody's
      pasted block is agt editing their text rather than hinting at it.
    * never inside a fenced code block, for the same reason one step further: the
      slash there is a path or a comment in code the user is quoting
      (``# /usr/bin/env``, ``// note``).

    The **menu** still opens in both of the last two cases: it replaces exactly
    the token the user is typing and nothing else, which is what they asked for.
    """
    token = command_token(text, cursor)
    if token is None or len(candidates) != 1 or token.end != cursor:
        return ""
    if "\n" in text or caret_in_code_fence(text, cursor):
        return ""
    name = candidates[0]
    if not name.startswith("/"):
        return ""
    body = name[1:]
    if not body.lower().startswith(token.query.lower()):
        return ""
    return body[len(token.query) :]
