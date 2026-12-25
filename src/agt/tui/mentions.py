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

Where the file rows come from (COMP-17)
---------------------------------------
The daemon, not a local walk. ``workspace.files`` lists the *session's*
workspace (bounded, ``.gitignore``-aware — :mod:`agt.workspaces.listing`), and
:func:`file_entries_mention` ranks those rows with the pure matcher in
:mod:`agt.tui.file_mentions` so they can be matched anywhere in the path, paged
and ordered deterministically. Directory rows are marked ``+`` and insert with
a trailing slash, so Tab on a directory descends into it
(``tui-design.md`` §5.4). :func:`file_references` then turns the tokens the user
actually sent into the structured references the turn carries — the mention is
not only text.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agt.plugins import points, registry
from agt.tui.emoji import EMOJI_LIMIT, MIN_QUERY
from agt.tui.file_mentions import rank_entries
from agt.tui.sanitize import sanitize

__all__ = [
    "FILE_MARKER",
    "MENTION_LIMIT",
    "Mention",
    "MentionContext",
    "agents_mention",
    "collect_completions",
    "collect_mentions",
    "definitions_mention",
    "file_entries_mention",
    "file_references",
    "files_mention",
    "looks_like_path",
    "mention_token",
    "route_mention",
    "unknown_mention_at_start",
]

#: Claude Code's mark for a workspace path in the ``@`` menu. Agents and agent
#: definitions carry their own marks; a path is ``+`` (``tui-design.md`` §5.4),
#: and a directory is ``+ path/`` so pressing Tab on it descends.
FILE_MARKER = "+"

#: How many rows the popup shows at once. A popup taller than this is noise:
#: the token is the filter, and a user who wants a shorter list types more.
MENTION_LIMIT = 8

#: The popups' sizes, for a plugin to change: ``mentions`` rows of each kind,
#: ``emoji`` rows, ``emoji_query``, the characters that open the emoji popup, and
#: ``walk``, how many files are looked at when the daemon cannot list them.
LIMITS = registry(
    "tui.completion.limits",
    {"mentions": MENTION_LIMIT, "emoji": EMOJI_LIMIT, "emoji_query": MIN_QUERY, "walk": 20_000},
    "How much the completion popups show, and when the emoji one opens.",
)


def _limit(limit: int | None) -> int:
    return LIMITS["mentions"] if limit is None else limit


WALK = points.declare(
    "tui.files.walk", "around", "List a local workspace for @ when no daemon does: (call_next, root) -> paths."
)
ROUTE = points.declare(
    "tui.mention.route", "around", "Pick the addressee: (call_next, text, agents) -> (agent id or None, text)."
)
REFERENCES = points.declare(
    "tui.mention.references", "filter", "The files a prompt references (context: text, entries, agents)."
)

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
    #: The mark the row draws before its label (``+`` for a workspace path).
    marker: str = ""


@dataclass(frozen=True)
class MentionContext:
    """What a mention source may draw on, beside the query."""

    #: ``session.get``'s agent rows and the workspace's agent definitions.
    agents: list[dict] = field(default_factory=list)
    definitions: list[dict] = field(default_factory=list)
    #: The file rows already ranked for this query.
    files: list[Mention] = field(default_factory=list)
    #: The composer that asks (``.app``, ``.text``); ``None`` when a sent prompt
    #: is only being checked for a name some source knows.
    composer: Any = None


#: What ``@`` offers, in order: ``name -> source(query, context)``, giving
#: :class:`Mention` rows, mappings of its fields, or plain names. A source runs on
#: each keystroke of a mention, so one that must fetch keeps its answer and calls
#: ``context.composer.refresh_menu()`` when it lands.
MENTION_SOURCES = registry(
    "tui.mention_sources",
    {
        "agents": lambda query, context: agents_mention(context.agents, query),
        "definitions": lambda query, context: definitions_mention(context.definitions, query),
        "files": lambda query, context: context.files,
    },
    "What @ offers: name -> source(query, MentionContext) giving rows.",
)

#: Completions with a trigger of their own: ``name -> source(text, cursor,
#: composer)``, giving ``(start, rows)`` or ``None``. The accepted row replaces
#: ``text[start:cursor]``. Asked before agt's own menus, in order; first one wins.
COMPLETION_SOURCES = registry(
    "tui.completion_sources",
    {},
    "Popups with their own trigger: name -> source(text, cursor, composer) giving (start, rows) or None.",
)


def _as_mention(row: Any, prefix: str = "") -> Mention:
    if isinstance(row, Mention):
        return row
    if isinstance(row, str):
        return Mention(f"{prefix}{row}", row)
    fields = dict(row)
    label = str(fields.pop("label", "") or fields.get("insert", ""))
    return Mention(str(fields.pop("insert", "") or f"{prefix}{label}"), label, **fields)


def _ask[T](table: Any, key: str, ask: Callable[[Any], T]) -> T | None:
    """One source's answer; a failing one is reported and costs only its rows."""
    try:
        return ask(table[key])
    except Exception as exc:
        points.report(table.owners(key)[-1], f"{table.name} {key}", exc)
        return None


def collect_mentions(query: str, context: MentionContext) -> list[Mention]:
    """The ``@`` popup's rows for *query*, from every registered source."""
    rows: list[Mention] = []
    for key in list(MENTION_SOURCES):
        rows += _ask(MENTION_SOURCES, key, lambda source: _rows(source(query, context), "@")) or []
    return rows


def _rows(found: Iterable[Any] | None, prefix: str = "") -> list[Mention]:
    return [_as_mention(row, prefix) for row in found or ()]


def collect_completions(text: str, cursor: int, composer: Any) -> tuple[int, list[Mention]] | None:
    """What the first plugin completion source with rows offers at *cursor*."""

    def ask(source: Any) -> tuple[int, list[Mention]] | None:
        found = source(text, cursor, composer)
        return None if found is None else (max(0, min(int(found[0]), cursor)), _rows(found[1]))

    for key in list(COMPLETION_SOURCES):
        offered = _ask(COMPLETION_SOURCES, key, ask)
        if offered is not None and offered[1]:
            return offered
    return None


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


def _rank(query: str, candidate: str) -> tuple[int, int, int] | None:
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
    limit: int | None = None,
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
    return [mention for _key, mention in rows[: _limit(limit)]]


def definitions_mention(
    definitions: list[dict],
    query: str = "",
    *,
    limit: int | None = None,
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
    return [mention for _key, mention in rows[: _limit(limit)]]


def _walk(root: Path) -> list[str]:
    """Workspace-relative file paths under *root*, skipping generated trees.

    Sorted, so the popup's order is stable between two identical ``@`` presses;
    capped at :data:`_MAX_WALK` entries so a huge checkout cannot stall the
    keystroke that opened the popup.
    """
    found: list[str] = []
    stack = [root]
    most = LIMITS.get("walk", _MAX_WALK)
    while stack and len(found) < most:
        directory = stack.pop()
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            continue
        for entry in entries:
            if len(found) >= most:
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
    limit: int | None = None,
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
        paths = points.call(WALK, _walk, base)
    rows: list[tuple[tuple, Mention]] = []
    for path in paths:
        key = _rank(query, path)
        if key is None:
            continue
        rows.append((key, Mention(f"@{path}", path, "file")))
    rows.sort(key=lambda pair: (pair[0], pair[1].label.lower()))
    return [mention for _key, mention in rows[: _limit(limit)]]


def file_entries_mention(
    entries: list[dict] | list[str],
    query: str = "",
    *,
    limit: int | None = None,
    page_index: int = 0,
) -> list[Mention]:
    """File rows from the daemon's ``workspace.files`` listing (COMP-17).

    *entries* is the listing's ``entries`` list: dicts with ``path`` and
    ``kind``, or plain path strings. Ranking, paging and determinism all come
    from :mod:`agt.tui.file_mentions` — the popup shows one page of the best
    rows, not the whole tree.

    A row's ``insert`` is the path *with* its trailing slash when it is a
    directory: completing ``@src`` to ``@src/`` is what lets the next keystroke
    narrow into it instead of re-listing the root. Its ``label`` stays the bare
    path, because that is what the row reads as.
    """
    from agt.tui.file_mentions import page as page_of

    ranked = rank_entries(entries, query)
    rows: list[Mention] = []
    for match in page_of(ranked, page_index, _limit(limit)):
        # A path is a *daemon-sourced string*, and a filename may contain
        # anything the filesystem allows — including ESC. Sanitising here (not
        # only at draw time) matters because ``insert`` is pasted into the
        # prompt and then sent back to the daemon as a reference.
        path = sanitize(match.path).strip()
        if not path:
            continue
        if match.is_dir:
            insert = f"@{path.rstrip('/')}/"
            rows.append(Mention(insert, path, "dir", "", FILE_MARKER))
        else:
            rows.append(Mention(f"@{path}", path, "file", "", FILE_MARKER))
    return rows


def file_references(
    text: str,
    entries: list[dict] | list[str],
    *,
    agents: list[dict] | None = None,
) -> list[dict]:
    """The ``@`` tokens in *text* that name a workspace path, as references.

    This is the "not only text" half of COMP-17: the composer sends the words
    the user typed *and* the paths they actually meant, so the daemon can put
    the files' contents in front of the model instead of leaving it to guess
    which ``mentions.py`` was meant.

    Only a token that is an exact entry path counts (a bare ``@rev`` that names
    an agent must not become a reference to ``rev``). An agent name wins over a
    file of the same name, because the mention is routed to that agent — the
    same precedence :func:`route_mention` applies.
    """
    if not text:
        return []
    kinds: dict[str, str] = {}
    for entry in entries:
        if isinstance(entry, dict):
            path = str(entry.get("path") or "")
            kind = str(entry.get("kind") or "file")
        else:
            path, kind = str(entry), "file"
        if path:
            kinds[path.rstrip("/")] = kind
    agent_names = {
        str(agent.get("name") or "")
        for agent in (agents or [])
        if agent.get("name")
    }
    found: list[dict] = []
    seen: set[str] = set()
    index = 0
    while index < len(text):
        char = text[index]
        if char != "@" or (index and not text[index - 1].isspace()):
            index += 1
            continue
        end = index + 1
        while end < len(text) and not text[end].isspace():
            end += 1
        token = text[index + 1 : end].rstrip("/")
        index = end
        if not token or token in seen or token in agent_names:
            continue
        kind = kinds.get(token)
        if kind is None:
            continue
        seen.add(token)
        found.append({"path": token, "kind": kind})
    return points.apply(REFERENCES, found, text=text, entries=entries, agents=agents or [])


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
    return points.call(ROUTE, _route_mention, text, agents)


def _route_mention(text: str, agents: list[dict]) -> tuple[str | None, str]:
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


#: A final path segment with a short alphanumeric extension (``.py``, ``.md``,
#: ``.env``): the shape people type when they mean a file.
_EXTENSION = None


def _entry_path(row) -> str:
    """The path of a listing row: a dict, a ``FileMatch``/``Mention``, or a string."""
    if isinstance(row, str):
        return row
    if isinstance(row, dict):
        return str(row.get("path") or "")
    return str(getattr(row, "path", "") or "")


def looks_like_path(token: str) -> bool:
    """Whether a mention token reads as a workspace path rather than a name.

    ``@src/agt/tui/mentions.py`` and ``@README.md`` are files, not agents, and a
    prompt that opens with one must not be reported as a mistyped address
    (COMP-17). The test is deliberately narrow — a slash, or a final segment
    whose extension is 1-10 alphanumeric characters — so an agent called
    ``reviewer.ts`` is still addressable by its full name, and the caller that
    knows the real listing (:func:`unknown_mention_at_start`'s ``known_paths``)
    always wins over this heuristic.
    """
    global _EXTENSION
    if _EXTENSION is None:
        import re

        _EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,10}\Z")
    if not token:
        return False
    if "/" in token:
        return True
    return bool(_EXTENSION.search(token))


def unknown_mention_at_start(
    text: str,
    agents: list[dict],
    known_paths=None,
) -> str | None:
    """The unknown ``@name`` that opens *text*, when no agent answers to it.

    ``None`` when the message does not open with a mention, when it opens with
    one that names an agent, when there are no agents to compare against, or
    when the token is a workspace path (COMP-17: ``@README.md summarise this``
    is a file mention, not a mistyped agent name).

    *known_paths* is the daemon listing — a collection of root-relative paths —
    and is the authority when it is passed; without it
    :func:`looks_like_path` decides, so a page that has not been taught about
    file mentions still behaves sensibly.
    """
    if not text.startswith("@") or not agents:
        return None
    head = text.split(None, 1)[0]
    name = head[1:]
    if not name or name in {str(agent.get("name") or "") for agent in agents}:
        return None
    if known_paths is not None:
        listed = {_entry_path(row).rstrip("/") for row in known_paths}
        if name.rstrip("/") in listed:
            return None
    if looks_like_path(name):
        return None
    if any(row.insert.strip() == head for row in collect_mentions(name, MentionContext())):
        # A plugin's source offers exactly this: it is a mention, just not of an
        # agent. (agt's own sources have nothing to offer without a context.)
        return None
    return name
