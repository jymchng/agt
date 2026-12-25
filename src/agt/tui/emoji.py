"""Emoji shortcodes: ``:name:`` → the character (COMP-21).

Claude Code substitutes a shortcode at the prompt — ``:tada:`` becomes 🎉 — and
offers a popup after two characters of one. Both halves need the same table, so
it lives here: :func:`complete` answers "what could this colon mean" for the
menu, and :func:`substitute` rewrites a finished draft on submit.

Why a hand-written table rather than every Unicode name: a shortcode is a
*shortcut for typing*, so it only earns its keep for emoji a person reaches for.
The set below is the one the reference's own shortcode list draws on — GitHub's
vocabulary, which is what a developer's fingers already know. An unknown name is
left exactly as typed: silently deleting someone's ``:wip:`` would be worse than
drawing it, and inventing a character for it would be worse still.

Substitution is deliberately conservative — only ``:name:`` with nothing word-like
touching either colon, so ``12:30:45``, ``::1`` and ``http://x`` are untouched.
"""

from __future__ import annotations

import re

from agt.plugins import registry

#: The shortcodes. GitHub's vocabulary, minus the flag and skin-tone families
#: (they are hundreds of entries and almost never typed at a prompt).
SHORTCODES = registry("tui.emoji", {
    "+1": "👍",
    "-1": "👎",
    "100": "💯",
    "alert": "🚨",
    "arrow_down": "⬇️",
    "arrow_left": "⬅️",
    "arrow_right": "➡️",
    "arrow_up": "⬆️",
    "art": "🎨",
    "beer": "🍺",
    "book": "📖",
    "books": "📚",
    "bug": "🐛",
    "bulb": "💡",
    "check": "✔️",
    "checkered_flag": "🏁",
    "clap": "👏",
    "coffee": "☕",
    "confused": "😕",
    "construction": "🚧",
    "eyes": "👀",
    "fire": "🔥",
    "gear": "⚙️",
    "gem": "💎",
    "gift": "🎁",
    "hammer": "🔨",
    "heart": "❤️",
    "heavy_check_mark": "✔️",
    "hourglass": "⌛",
    "information_source": "ℹ️",
    "key": "🔑",
    "label": "🏷️",
    "link": "🔗",
    "lock": "🔒",
    "mag": "🔍",
    "memo": "📝",
    "no_entry": "⛔",
    "ok_hand": "👌",
    "package": "📦",
    "pencil": "✏️",
    "point_right": "👉",
    "pray": "🙏",
    "pushpin": "📌",
    "question": "❓",
    "recycle": "♻️",
    "rocket": "🚀",
    "rotating_light": "🚨",
    "sparkles": "✨",
    "star": "⭐",
    "sunny": "☀️",
    "tada": "🎉",
    "thinking": "🤔",
    "thumbsdown": "👎",
    "thumbsup": "👍",
    "todo": "📋",
    "triangular_flag_on_post": "🚩",
    "trophy": "🏆",
    "warning": "⚠️",
    "wave": "👋",
    "white_check_mark": "✅",
    "wrench": "🔧",
    "x": "❌",
    "zap": "⚡",
}, "Emoji shortcodes: name -> character.")

#: A finished shortcode: two colons with a shortcode's characters between them,
#: and nothing word-like against either colon (so ``12:30:45`` and ``::1`` stay).
_SUB = re.compile(r"(?<![\w:]):([a-zA-Z0-9_+-]{1,40}):(?![\w:])")

#: A shortcode closed at the caret, which is the state after typing the last colon.
_CLOSED_BEFORE_CARET = re.compile(r":([a-zA-Z0-9_+-]{1,40}):$")

#: How many characters of a shortcode open the popup (the reference: two).
MIN_QUERY = 2

#: How many rows the popup lists. Both numbers are the base of the
#: ``tui.completion.limits`` table (:mod:`agt.tui.mentions`).
EMOJI_LIMIT = 12
_LIMITS = registry("tui.completion.limits")


def lookup(name: str) -> str | None:
    """The character for *name*, or ``None`` — never an empty string."""
    return SHORTCODES.get((name or "").strip().lower())


def complete(query: str, limit: int | None = None) -> list[tuple[str, str]]:
    """``(name, character)`` pairs whose name contains *query*, prefixes first.

    A prefix match is what the user is probably typing; a containment match is
    there because people remember ``check`` from ``white_check_mark``. Ordering
    is stable (prefix hits first, then alphabetical) so the highlighted row does
    not jump between keystrokes.
    """
    wanted = (query or "").strip().lower()
    starts = [(name, char) for name, char in SHORTCODES.items() if name.startswith(wanted)]
    starts.sort(key=lambda pair: (len(pair[0]), pair[0]))
    contains = [
        (name, char)
        for name, char in sorted(SHORTCODES.items())
        if wanted and wanted in name and name not in {n for n, _c in starts}
    ]
    return (starts + contains)[: max(0, _LIMITS.get("emoji", EMOJI_LIMIT) if limit is None else limit)]


def token_at(text: str, cursor: int) -> tuple[int, str] | None:
    """The shortcode being typed at *cursor*: its start index and its query.

    ``(":ta|da")`` gives ``(index of ':', "ta")``. ``None`` when the colon before
    the caret is not opening a shortcode — preceded by a word character, or when
    the text between is too long or contains whitespace, which is a sentence and
    not a name.
    """
    if cursor <= 0:
        return None
    head = (text or "")[:cursor]
    index = head.rfind(":")
    if index < 0:
        return None
    if index > 0 and (head[index - 1].isalnum() or head[index - 1] == "_"):
        return None
    query = head[index + 1 :]
    if not query or len(query) > 40:
        return None
    if not all(char.isalnum() or char in "_-+" for char in query):
        return None
    return index, query


def opens_menu(text: str, cursor: int) -> bool:
    """Whether the popup should be up: a shortcode of at least :data:`MIN_QUERY`."""
    found = token_at(text, cursor)
    return bool(found and len(found[1]) >= _LIMITS.get("emoji_query", MIN_QUERY))


def substitute(text: str) -> str:
    """Replace every finished ``:name:`` with its character, leaving the rest.

    An unknown name is left exactly as written. The rewrite is a single pass, so
    a substitution's own output is never re-read as a shortcode.
    """

    def replace(match: re.Match[str]) -> str:
        char = lookup(match.group(1))
        return char if char else match.group(0)

    return _SUB.sub(replace, text or "")


def expand_token(text: str, cursor: int, name: str) -> tuple[str, int]:
    """The text and caret after choosing shortcode *name* at *cursor*.

    Replaces the half-typed ``:qu`` with ``:name: `` (a trailing space, because
    the next thing typed is prose, not more of the name) or, when the name is
    already finished, with the character itself.
    """
    char = lookup(name)
    found = token_at(text, cursor)
    if char is None:
        return text, cursor
    if found is None:
        # The caret is *after* the closing colon — ``:tada:|`` — which is where a
        # user who finished the name by hand is. ``token_at`` refuses a closed
        # token, so the start is found the other way: back to the opening colon.
        closed = _CLOSED_BEFORE_CARET.search(text or "", 0, cursor)
        if closed is None:
            return text, cursor
        start = closed.start()
    else:
        start, _query = found
    tail = (text or "")[cursor:]
    replacement = char if tail.startswith(":") else f"{char} "
    consumed = cursor + (1 if tail.startswith(":") else 0)
    return f"{text[:start]}{replacement}{text[consumed:]}", start + len(replacement)
