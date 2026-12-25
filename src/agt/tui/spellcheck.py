"""Spell check for the composer (COMP-25), delegated to the system checker.

Claude Code's spell check is not a built-in dictionary: it "underlines
misspellings using a system checker" and is off by default (``claude-code-tui-
features.md`` §1). The consequence shapes this module — a misspelling is only
reported when the machine actually has a checker, and a machine that has none
gets no underline rather than a guess. That is also why the checker is invoked
once per *word*, cached, and only for the words on screen: a dictionary lookup
per keystroke would make typing feel broken.

The search order is the one every editor uses: ``aspell``, ``hunspell``, then
``ispell``. ``ASPELL_CONF``/``DICPATH`` are passed through untouched so a user's
own dictionary setup works as it does everywhere else.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache

from agt.plugins import points
from agt.tui.parts import declare_limit, limit

__all__ = [
    "CHECKERS",
    "Word",
    "checker_available",
    "find_checker",
    "misspellings",
    "underline_spans",
    "words_in",
]

#: Checkers in the order they are tried. ``aspell`` first because it is the one
#: most distributions ship with a dictionary already configured.
CHECKERS = ("aspell", "hunspell", "ispell")

SPELLCHECK = points.declare(
    "tui.spellcheck", "around", "Find misspellings: (call_next, text, *, preferred) -> [(start, end)] offsets."
)

#: How long one checker run may take. A hung checker must not freeze the
#: composer — typing cannot wait on a subprocess, so a timeout means "no
#: underline", which is the same answer as a machine without a checker.
TIMEOUT_SECONDS = declare_limit("spellcheck.seconds", 2.0)


def find_checker(preferred: str = "") -> str | None:
    """The path of the first available checker, or ``None``.

    *preferred* is ``ui.checker``: a named program wins, and if it is not
    installed nothing is underlined. Falling back to another checker would mean
    the user's choice of dictionary was silently overridden, which is exactly
    the kind of quiet substitution that makes a tool untrustworthy.
    """
    if preferred.strip():
        return shutil.which(preferred.strip())
    for name in CHECKERS:
        path = shutil.which(name)
        if path:
            return path
    return None


def checker_available(preferred: str = "") -> bool:
    """Whether this machine can check spelling at all."""
    return find_checker(preferred) is not None


def words_in(text: str) -> list[Word]:
    """The candidate words of *text*, with their offsets.

    Words shorter than two characters and words made only of digits are skipped:
    ``a`` and ``12`` are not misspellings, and asking a dictionary about them
    costs a subprocess round trip per keystroke for an answer that is always no.
    """
    spans: list[Word] = []
    start = -1
    for index, char in enumerate(text + " "):
        if char.isalpha() or (start >= 0 and (char.isdigit() or char in "'-")):
            if start < 0:
                start = index
            continue
        if start >= 0:
            word = text[start:index]
            if len(word) > 1 and not word.isdigit():
                spans.append(Word(word=word, start=start, end=index))
            start = -1
    return spans


class Word:
    """One candidate word and where it sits in the draft."""

    __slots__ = ("end", "start", "word")

    def __init__(self, *, word: str, start: int, end: int) -> None:
        self.word = word
        self.start = start
        self.end = end

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Word):
            return NotImplemented
        return (self.word, self.start, self.end) == (other.word, other.start, other.end)

    def __hash__(self) -> int:
        return hash((self.word, self.start, self.end))

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Word({self.word!r}, {self.start}, {self.end})"


@lru_cache(maxsize=4096)
def _is_misspelled(word: str, checker: str) -> bool:
    """Ask *checker* about one word. Cached: the same word repeats constantly."""
    try:
        run = subprocess.run(
            [checker, "-a"],
            input=f"{word}\n",
            text=True,
            capture_output=True,
            timeout=limit("spellcheck.seconds", TIMEOUT_SECONDS),
            env=_checker_env(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        # A checker that cannot run is a machine without a checker: no underline
        # is the honest answer, and it must never crash a keystroke.
        return False
    for line in run.stdout.splitlines():
        # Every checker in the list speaks ispell's pipe protocol: ``&`` is a
        # misspelling with suggestions, ``#`` one without, and ``*``/``+``/``-``
        # mean the word is fine.
        if line.startswith(("&", "#")):
            return True
        if line.startswith(("*", "+", "-")):
            return False
    return False


def _checker_env() -> dict[str, str]:
    """The environment a checker expects, with the dictionary path preserved."""
    env = dict(os.environ)
    # ``LANG`` decides which dictionary is used; without it ispell-family tools
    # fall back to whatever they were built with, which may not exist.
    env.setdefault("LANG", "en_US.UTF-8")
    return env


def misspellings(text: str, *, preferred: str = "") -> list[Word]:
    """The words of *text* this machine's checker rejects; ``[]`` without one."""
    checker = find_checker(preferred)
    if checker is None:
        return []
    return [word for word in words_in(text) if _is_misspelled(word.word, checker)]


def underline_spans(text: str, *, preferred: str = "") -> list[tuple[int, int]]:
    """The ``(start, end)`` offsets a renderer underlines."""
    return points.call(SPELLCHECK, _underline_spans, text, preferred=preferred)


def _underline_spans(text: str, *, preferred: str) -> list[tuple[int, int]]:
    return [(word.start, word.end) for word in misspellings(text, preferred=preferred)]
