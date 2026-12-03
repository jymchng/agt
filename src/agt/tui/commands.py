"""Composer commands: the ``/`` namespace, resolved by the app.

The composer is where the TUI is driven from, so ``/`` typed at the start of a
prompt is a **command**, never chat text. This module owns the vocabulary:
:data:`NAVIGATION` maps a command name to the page it opens, so the palette, the
``/help`` listing and the composer all agree on what exists.

Anything that is not a bare command is left alone and sent to the agent, which
keeps ``/`` usable in ordinary prose (``fix the bug in src/agt``).

Commands that need an argument (``/rename``) are not page navigations; they are
handled by the app's slash dispatcher and advertised here so the help text and
the palette never drift from what actually works.
"""

from __future__ import annotations

__all__ = [
    "NAVIGATION",
    "PALETTE_COMMANDS",
    "CommandInfo",
    "parse_command",
    "resolve_command",
    "suggestions",
]

#: ``/name`` → the page it opens.
NAVIGATION: dict[str, str] = {
    "home": "home",
    "sessions": "sessions",
    "session": "sessions",
    "agents": "agents",
    "agent": "agents",
    "tasks": "tasks",
    "task": "tasks",
    "workspace": "workspace",
    "approvals": "approvals",
    "activity": "activity",
    "settings": "settings",
}

#: Commands the app handles itself rather than by navigating.
ACTIONS: dict[str, str] = {
    "help": "show the key handling and page list",
    "theme": "switch between the dark and light themes",
    "refresh": "re-read the current page from the runtime",
    "back": "return to the previous page",
    "new": "start a new session and open it",
}

#: The palette's labels, kept in the order a reader scans them.
PALETTE_COMMANDS: list[tuple[str, str]] = [
    ("home", "Go to Home"),
    ("sessions", "Go to Sessions"),
    ("agents", "Go to Agents"),
    ("tasks", "Go to Tasks"),
    ("workspace", "Go to Workspace"),
    ("approvals", "Go to Approvals"),
    ("activity", "Go to Activity"),
    ("settings", "Go to Settings"),
    ("/help", "Show help"),
    ("/theme", "Switch theme"),
    ("/refresh", "Refresh the page"),
    ("/new", "New session"),
]


class CommandInfo:
    """A resolved command: what it is and the argument it was given."""

    __slots__ = ("argument", "kind", "name", "target")

    #: ``navigate``, ``action`` or ``message`` (send to the agent).
    kind: str
    #: The bare name, without the slash or the argument.
    name: str
    #: The page a ``navigate`` command opens, else ``""``.
    target: str
    #: Everything after the name, stripped.
    argument: str

    def __init__(self, kind: str, name: str, target: str = "", argument: str = "") -> None:
        self.kind = kind
        self.name = name
        self.target = target
        self.argument = argument

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"CommandInfo(kind={self.kind!r}, name={self.name!r}, target={self.target!r})"


def parse_command(text: str) -> tuple[str, str] | None:
    """Split ``"/name rest"`` into ``("name", "rest")``; ``None`` when not a command.

    A command is a slash at the very start of the prompt followed by a name made
    of letters, digits and dashes. ``" /sessions"``, ``"/sessions"`` and
    ``"/rename  x"`` resolve; ``"fix src/agt"`` and ``"a / b"`` do not.
    """
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None
    head, _, rest = stripped.partition(" ")
    name = head[1:].strip().lower()
    if not name or not all(char.isalnum() or char in "-_" for char in name):
        return None
    return name, rest.strip()


def resolve_command(text: str) -> CommandInfo | None:
    """Resolve a prompt into a command, or ``None`` when it should reach the agent."""
    parsed = parse_command(text)
    if parsed is None:
        return None
    name, argument = parsed
    if name in NAVIGATION:
        return CommandInfo("navigate", name, target=NAVIGATION[name], argument=argument)
    if name in ACTIONS:
        return CommandInfo("action", name, argument=argument)
    return CommandInfo("action", name, argument=argument)


class CommandSuggestion:
    """One row of the slash menu: a command, its syntax and what it does."""

    __slots__ = ("description", "syntax")

    def __init__(self, syntax: str, description: str) -> None:
        self.syntax = syntax
        self.description = description

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"CommandSuggestion({self.syntax!r})"


def suggestions(prefix: str = "") -> list[CommandSuggestion]:
    """Commands whose name starts with *prefix*, navigation first, then actions.

    *prefix* may be given with or without the leading slash, so the palette and
    the composer's menu can both call it with what the user has typed so far.
    """
    wanted = prefix.lstrip("/").strip().lower()
    rows: list[CommandSuggestion] = []
    seen: set[str] = set()
    for name, page in NAVIGATION.items():
        if not name.startswith(wanted) or page in seen:
            continue
        seen.add(page)
        rows.append(CommandSuggestion(f"/{name}", page_label(page)))
    for name, description in ACTIONS.items():
        if name.startswith(wanted):
            rows.append(CommandSuggestion(f"/{name}", description))
    return rows


def page_label(page: str) -> str:
    """``sessions`` → ``Sessions``, for the menu's description column."""
    return page.replace("_", " ").capitalize()
