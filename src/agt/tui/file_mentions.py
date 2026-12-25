"""The ``@`` file-mention matcher: rank, page, deterministically (COMP-17).

Claude Code's ``@`` popup is a *fuzzy* file list: the token narrows it, matching
happens anywhere in the path, and the list is a page of the best rows rather
than the whole tree. This module is that matcher, and nothing else — no Textual,
no daemon client, no filesystem access — so the ranking can be tested as a pure
function and reused by any front end.

Ranking, highest tier first
---------------------------
1. **name prefix** — the last segment starts with the token (``@comp`` →
   ``src/agt/tui/components/composer.py``).
2. **segment prefix** — some path segment starts with it (``@tui`` →
   ``src/agt/tui/app.py``): a path-segment boundary beats a match in the middle
   of a segment, because people remember directory names.
3. **segment substring** — the token sits inside one segment (``@poser``).
4. **path substring** — it spans segments (``@tui/com``).
5. **subsequence** — the characters appear in order anywhere (``@cmpsr``), which
   is the "I half remember the name" case.

Within a tier the rows are ordered by how early the match starts, then by how
shallow and how short the path is, then alphabetically (case-insensitively, with
the byte order as the final tiebreak). Every one of those keys is a value, not
insertion order, so the same query against the same list always produces the
same page — a property the popup's selection depends on, since a re-render must
not move the row under the cursor.

The query is matched case-insensitively with :meth:`str.casefold`, which is the
Unicode-correct fold (``ß`` matches ``SS``) rather than ``lower``.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from agt.plugins import points

__all__ = [
    "PAGE_SIZE",
    "FileMatch",
    "match_entries",
    "page",
    "rank_entries",
    "score",
]

#: How many rows one page holds. The popup shows one page at a time
#: (``MENTION_LIMIT`` is 8 for the same reason: a taller menu is noise).
PAGE_SIZE = 8

RANK = points.declare(
    "tui.files.rank", "around", "Rank the @ popup's files: (call_next, entries, query) -> best first."
)

#: Tier numbers: lower is better. Named so the test and the code agree.
NAME_PREFIX = 0
SEGMENT_PREFIX = 1
SEGMENT_SUBSTRING = 2
PATH_SUBSTRING = 3
SUBSEQUENCE = 4


@dataclass(frozen=True)
class FileMatch:
    """One ranked row: the entry it came from, plus why it ranked there."""

    path: str
    kind: str = "file"
    tier: int = NAME_PREFIX
    #: Where in the path the match starts (a character index), for the tiebreak.
    position: int = 0

    @property
    def is_dir(self) -> bool:
        return self.kind == "dir"


def fold(text: str) -> str:
    """Case- and accent-insensitive form of *text* for matching.

    ``casefold`` alone is not enough on a filesystem: ``ünïcode`` and ``unicode``
    are the same word to a person, and a user who cannot type ``ï`` on their
    keyboard should still find the file. NFKD decomposition plus removal of the
    combining marks does that, and leaves ASCII untouched (so the common case
    costs nothing but a scan).
    """
    if text.isascii():
        return text.casefold()
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def _segments(path: str) -> list[str]:
    return [part for part in path.split("/") if part]


def _subsequence(needle: str, haystack: str) -> tuple[bool, int]:
    """Whether *needle*'s characters appear in *haystack* in order, and where it starts."""
    start = -1
    cursor = 0
    for char in needle:
        found = haystack.find(char, cursor)
        if found < 0:
            return False, 0
        if start < 0:
            start = found
        cursor = found + 1
    return True, max(start, 0)


def score(query: str, path: str) -> tuple[int, int, int, int, str, str] | None:
    """The sort key for *path* against *query*, or ``None`` when it does not match.

    The key is ``(tier, position, depth, length, folded, path)``: all integers
    first so the ranking is obvious, and the two strings last so the order is a
    total order even for two paths that score identically.
    """
    folded_path = fold(path)
    parts = _segments(folded_path)
    depth = len(parts)
    name = parts[-1] if parts else folded_path

    if not query:
        # No token is "show me the list": alphabetical, shallow things first,
        # which is how a person reads a directory listing.
        return (NAME_PREFIX, 0, depth, len(path), folded_path, path)

    wanted = fold(query).strip("/")
    if not wanted:
        return (NAME_PREFIX, 0, depth, len(path), folded_path, path)

    if name.startswith(wanted):
        return (NAME_PREFIX, 0, depth, len(path), folded_path, path)
    for index, part in enumerate(parts):
        if part.startswith(wanted):
            return (SEGMENT_PREFIX, index, depth, len(path), folded_path, path)
    for _index, part in enumerate(parts):
        found = part.find(wanted)
        if found >= 0:
            return (SEGMENT_SUBSTRING, found, depth, len(path), folded_path, path)
    found = folded_path.find(wanted)
    if found >= 0:
        return (PATH_SUBSTRING, found, depth, len(path), folded_path, path)
    matched, start = _subsequence(wanted, folded_path)
    if matched:
        return (SUBSEQUENCE, start, depth, len(path), folded_path, path)
    return None


def _entry_path(entry) -> tuple[str, str]:
    """``(path, kind)`` from a wire dict or a :class:`FileMatch`-ish object."""
    if isinstance(entry, dict):
        return str(entry.get("path") or ""), str(entry.get("kind") or "file")
    if isinstance(entry, str):
        return entry, "file"
    return str(getattr(entry, "path", "") or ""), str(getattr(entry, "kind", "file") or "file")


def rank_entries(entries, query: str = "") -> list[FileMatch]:
    """Every entry matching *query*, best first, in a deterministic order.

    *entries* is whatever the daemon's ``workspace.files`` returned — dicts with
    ``path`` and ``kind`` — or plain strings, which the tests use.
    """
    return points.call(RANK, _rank_entries, entries, query)


def _rank_entries(entries, query: str) -> list[FileMatch]:
    ranked: list[tuple[tuple, FileMatch]] = []
    seen: set[str] = set()
    for entry in entries:
        path, kind = _entry_path(entry)
        if not path or path in seen:
            continue
        key = score(query, path)
        if key is None:
            continue
        seen.add(path)
        ranked.append((key, FileMatch(path=path, kind=kind, tier=key[0], position=key[1])))
    ranked.sort(key=lambda pair: pair[0])
    return [match for _key, match in ranked]


def page(rows: list[FileMatch], index: int = 0, page_size: int = PAGE_SIZE) -> list[FileMatch]:
    """One page of *rows*; an index past the end is empty, never an error."""
    size = max(1, page_size)
    start = max(0, index) * size
    if start >= len(rows):
        return []
    return rows[start : start + size]


def match_entries(
    entries,
    query: str = "",
    *,
    page_index: int = 0,
    page_size: int = PAGE_SIZE,
) -> list[FileMatch]:
    """The ``page_index``-th page of entries matching *query*, best first."""
    return page(rank_entries(entries, query), page_index, page_size)
