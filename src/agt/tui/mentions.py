"""``@`` mentions: the completion source for the composer's mention popup.

Two kinds of ``@`` target exist in agt and both are offered by typing ``@``:

* **agents** — every agent in the current session, by name. This is real
  routing: ``@reviewer please look`` sends the rest of the line to that
  subagent instead of the root agent (``SessionPage._send_message``), so the
  popup is not decoration, it is the only discoverable way to learn the names.
* **files** — paths under the workspace, which the agent reads as context. A
  mention is expanded to a workspace-relative path in the message, so the
  agent can open it without guessing.

The design follows Claude Code's ``@`` popup: it opens on ``@`` anywhere in the
line (a mention is not tied to the start of the prompt), filters as the token
grows, matches on any subsequence of the path rather than only a prefix so
``@httpx`` finds ``src/agt/http/client.py``, and Tab or Enter accepts the
highlighted row.

A mention token is the run of non-space characters before the cursor, so
``read @src/ag`` offers ``src/agt/…`` and completion replaces only ``@src/ag``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "MENTION_LIMIT",
    "Mention",
    "agents_mention",
    "definitions_mention",
    "files_mention",
    "mention_token",
    "route_mention",
    "unknown_mention_at_start",
]

#: How many rows the popup shows at once. A popup taller than this is noise:
#: the token is the filter, and a user who wants a shorter list types more.
MENTION_LIMIT = 8

#: Directories never walked for file mentions: they are large, generated, and
#: a match inside one is never what the user meant.
_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        ".sxh-worktrees",
        "dist",
        "build",
        ".tox",
    }
)

#: The walk stops here so ``@`` on a large checkout stays instant.
_MAX_WALK = 20000


@dataclass(frozen=True)
class Mention:
    """One row of the mention popup."""

    #: What replaces the typed token, including the ``@``.
    insert: str
    #: The name the popup lists (agent name, or the path as typed).
    label: str
    #: The row's dim right-hand text: ``agent``, ``subagent`` or ``file``.
    kind: str = ""
    #: Where the agent sits, so the same name in two places stays distinct.
    detail: str = ""


def mention_token(text: str, cursor: int) -> tuple[str, int] | None:
    """The ``@`` token before *cursor*, as ``(query, start)``, or ``None``.

    ``start`` is the index of the ``@`` itself, so completion can replace
    exactly the typed token and leave the rest of the line alone. ``None`` means
    the cursor is not in a mention: no ``@`` since the last space, or an ``@``
    with a space between it and the cursor.
    """
    if cursor <= 0:
        return None
    head = text[:cursor]
    at = head.rfind("@")
    if at < 0:
        return None
    # The ``@`` must open the token: ``mail@host`` is an address, not a mention.
    if at > 0 and not head[at - 1].isspace():
        return None
    query = head[at + 1 :]
    if any(char.isspace() for char in query):
        return None
    return query, at


def _subsequence(needle: str, haystack: str) -> bool:
    """Whether *needle*'s characters appear in *haystack* in order."""
    it = iter(haystack)
    return all(char in it for char in needle)


def _rank(query: str, candidate: str) -> tuple[int, int] | None:
    """A sort key for *candidate* against *query*, or ``None`` when it misses.

    Prefix beats segment-prefix beats substring beats subsequence, and a
    shorter candidate wins a tie: ``@com`` should offer ``composer.py`` before
    ``commands_data.py`` even though both contain the letters.
    """
    if not query:
        # No query means "show me everything": order it the way a person would
        # read a list, alphabetically, not by how short the name happens to be.
        return (0, 0, 0)
    lowered, wanted = candidate.lower(), query.lower()
    if lowered.startswith(wanted):
        return (0, 0, len(candidate))
    # Match at a path-segment boundary: ``@tui`` finds ``src/agt/tui/app.py``.
    if any(part.startswith(wanted) for part in lowered.split("/")):
        return (1, lowered.find(wanted), len(candidate))
    if wanted in lowered:
        return (2, lowered.index(wanted), len(candidate))
    if _subsequence(wanted, lowered):
        return (3, 0, len(candidate))
    return None


def agents_mention(
    agents: list[dict],
    query: str = "",
    *,
    limit: int = MENTION_LIMIT,
) -> list[Mention]:
    """Agent rows matching *query*, ready for the popup.

    *agents* are ``session.get``'s rows: ``{"name", "id", "role"}``. A row's
    kind says whether it is the session's root (``agent``) or one of its
    children (``subagent``), because addressing the root is the same as not
    addressing at all and the popup should say so rather than hide it.
    """
    rows: list[tuple[tuple, Mention]] = []
    for agent in agents:
        name = str(agent.get("name") or "").strip()
        agent_id = str(agent.get("id") or "")
        if not name or not agent_id:
            continue
        key = _rank(query, name)
        if key is None:
            continue
        role = str(agent.get("role") or "").lower()
        kind = "agent" if role == "root" else "subagent"
        detail = str(agent.get("status") or "")
        rows.append((key, Mention(f"@{name}", name, kind, detail)))
    rows.sort(key=lambda pair: (pair[0], pair[1].label.lower()))
    return [mention for _key, mention in rows[:limit]]


def definitions_mention(
    definitions: list[dict],
    query: str = "",
    *,
    limit: int = MENTION_LIMIT,
) -> list[Mention]:
    """Agent-*definition* rows matching *query*.

    A definition is not a running agent: it is a file the session can spawn
    from (``.agt/agents/<name>.md``). Listing both means ``@rev`` offers the
    live ``reviewer`` when it exists and the ``reviewer`` *type* when it does
    not, which is the difference between "message it" and "spawn it".
    """
    rows: list[tuple[tuple, Mention]] = []
    for definition in definitions:
        name = str(definition.get("name") or "").strip()
        if not name:
            continue
        key = _rank(query, name)
        if key is None:
            continue
        detail = str(definition.get("source") or "file")
        rows.append((key, Mention(f"@{name}", name, "definition", detail)))
    rows.sort(key=lambda pair: (pair[0], pair[1].label.lower()))
    return [mention for _key, mention in rows[:limit]]


def _walk(root: Path) -> list[str]:
    """Workspace-relative file paths under *root*, skipping generated trees.

    Sorted, so the popup's order is stable between two identical ``@`` presses;
    capped at :data:`_MAX_WALK` entries so a huge checkout cannot stall the
    keystroke that opened the popup.
    """
    found: list[str] = []
    stack = [root]
    while stack and len(found) < _MAX_WALK:
        directory = stack.pop()
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            continue
        for entry in entries:
            if len(found) >= _MAX_WALK:
                break
            name = entry.name
            if name.startswith(".") and name not in (".agt",):
                continue
            try:
                if entry.is_dir():
                    if name in _SKIP_DIRS:
                        continue
                    stack.append(entry)
                    continue
            except OSError:
                continue
            try:
                found.append(str(entry.relative_to(root)))
            except ValueError:
                continue
    return found


def files_mention(
    root: Path | str | None,
    query: str = "",
    *,
    limit: int = MENTION_LIMIT,
    paths: list[str] | None = None,
) -> list[Mention]:
    """File rows matching *query*, relative to *root*.

    *paths* overrides the walk, which is what tests and callers that already
    hold a file list should pass. Directories are offered too (with a trailing
    slash) because ``@src/`` is how a user narrows the list.
    """
    if paths is None:
        if root is None:
            return []
        base = Path(root)
        if not base.is_dir():
            return []
        paths = _walk(base)
    rows: list[tuple[tuple, Mention]] = []
    for path in paths:
        key = _rank(query, path)
        if key is None:
            continue
        rows.append((key, Mention(f"@{path}", path, "file")))
    rows.sort(key=lambda pair: (pair[0], pair[1].label.lower()))
    return [mention for _key, mention in rows[:limit]]


def route_mention(text: str, agents: list[dict]) -> tuple[str | None, str]:
    """Split a message into its addressed agent id and what is left to send.

    Returns ``(None, text)`` when no ``@name`` in *text* names an agent, so an
    ``@`` that is just prose (an email address, a decorator) passes through
    untouched.

    A mention may sit anywhere in the line, because the popup offers it
    anywhere; the *first* one that names an agent wins, and only that token is
    removed. ``@`` of an unknown name is prose, not an error — except at the
    very start of the message, where it is almost certainly a mistyped address
    and the caller reports it (:func:`unknown_mention_at_start`).
    """
    by_name = {
        str(agent.get("name") or ""): str(agent.get("id") or "")
        for agent in agents
        if agent.get("name") and agent.get("id")
    }
    if not by_name:
        return None, text
    for index, char in enumerate(text):
        if char != "@":
            continue
        if index and not text[index - 1].isspace():
            continue
        end = index + 1
        while end < len(text) and not text[end].isspace():
            end += 1
        name = text[index + 1 : end]
        target = by_name.get(name)
        if target is None:
            continue
        # Drop the token and the single space that separated it, keeping the
        # rest byte-for-byte: the words around a mention are the user's, and
        # collapsing their spacing would be an edit they did not ask for.
        before, after = text[:index], text[end:]
        if before.endswith(" ") and after.startswith(" "):
            after = after[1:]
        rest = f"{before}{after}".strip()
        return target, rest
    return None, text


def unknown_mention_at_start(text: str, agents: list[dict]) -> str | None:
    """The unknown ``@name`` that opens *text*, when no agent answers to it.

    ``None`` when the message does not open with a mention, when it opens with
    one that names an agent, or when there are no agents to compare against.
    """
    if not text.startswith("@") or not agents:
        return None
    head = text.split(None, 1)[0]
    name = head[1:]
    if not name or name in {str(agent.get("name") or "") for agent in agents}:
        return None
    return name
