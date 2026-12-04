"""Composer commands: the ``/`` namespace, resolved by the app.

The composer is where the TUI is driven from, so ``/`` typed at the start of a
prompt is a **command**, never chat text. This module owns the vocabulary:
:data:`NAVIGATION` maps a command name to the page it opens, so the palette, the
``/help`` listing and the composer all agree on what exists.

Anything that is not a bare command is left alone and sent to the agent, which
keeps ``/`` usable in ordinary prose (``fix the bug in src/agt``).

Commands that need an argument (``/rename``, ``/cd``) are not page navigations;
the app's slash dispatcher handles them (:mod:`agt.tui.command_actions`) and they
are advertised here so the help page and the composer's menu never drift from
what actually works.

The command set and every description are OpenCode's, verbatim
(``.reference/oc-commands.txt``, captured from OpenCode 2.4.3). A command agt
cannot back with real behaviour still exists and still answers — it reports its
state honestly rather than pretending (:mod:`agt.tui.command_actions`) — because
a missing command and a command that lies are both worse than one that says so.
"""

from __future__ import annotations

__all__ = [
    "ACTIONS",
    "NAVIGATION",
    "PALETTE_COMMANDS",
    "CommandInfo",
    "CommandSuggestion",
    "parse_command",
    "resolve_command",
    "suggestions",
]

#: ``/name`` → the page it opens. These are agt's own pages; OpenCode's
#: equivalents (``/sessions``, ``/settings``, ``/agents``) name the same places.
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

#: Commands the app settles itself instead of navigating. The values are the
#: menu rows, so they are kept in OpenCode's wording wherever OpenCode has the
#: command; the agt-only entries at the end are the TUI's own controls.
ACTIONS: dict[str, str] = {
    # OpenCode 2.4.3 slash commands, descriptions verbatim.
    "auth": "Connect an integration",
    "automation": "create an automation, or list, pause, resume and delete this project's automations",
    "btw": "One-shot answer from the session's context without adding to the conversation",
    "cd": "Change working directory",
    "clear": "Clear session",
    "compact": "Compact session",
    "connect": "Connect an integration",
    "continue": "Switch session",
    "copy": "Copy last assistant message",
    "debug": "View debug info",
    "diff": "Open diff viewer",
    "editor": "Open editor",
    "effort": "Switch model variant",
    "exit": "Exit the app",
    "export": "Export session transcript",
    "fork": "Fork session",
    "goal": "keep working until an objective is met [pause|resume|clear]",
    "help": "Help",
    "highlights": "Show release highlights",
    "init": "guided AGENTS.md setup",
    "login": "Connect an integration",
    "mcps": "MCP servers",
    "models": "Switch model",
    "new": "New session",
    "open": "Open session or project",
    "pair": "Pair device",
    "plugins": "Plugins",
    "project": "Open session or project",
    "projects": "Open session or project",
    "q": "Exit the app",
    "quit": "Exit the app",
    "reload": "Reload configuration",
    "rename": "Rename session",
    "restart": "Restart service",
    "resume": "Switch session",
    "review": "review changes [commit|branch|pr], defaults to uncommitted",
    "skills": "Skills",
    "stats": "Usage statistics",
    "status": "View status",
    "terminal": "New terminal",
    "themes": "Switch theme",
    "thinking": "Switch model variant",
    "timeline": "Jump to message",
    "undo": "Undo previous message",
    "update": "Update OpenCode",
    "usage": "View usage",
    "variants": "Switch model variant",
    "web": "Pair device",
    "worktrees": "Manage workspaces",
    # agt's own controls, which OpenCode reaches with keys instead.
    "theme": "Switch theme",
    "refresh": "Refresh the page",
    "back": "Go back",
}

#: The palette's labels, kept in the order a reader scans them: pages first,
#: then every slash command straight from :data:`ACTIONS` so the two cannot
#: drift apart.
PALETTE_COMMANDS: list[tuple[str, str]] = [
    ("home", "Go to Home"),
    ("sessions", "Go to Sessions"),
    ("agents", "Go to Agents"),
    ("tasks", "Go to Tasks"),
    ("workspace", "Go to Workspace"),
    ("approvals", "Go to Approvals"),
    ("activity", "Go to Activity"),
    ("settings", "Go to Settings"),
    *((f"/{name}", description) for name, description in ACTIONS.items()),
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
    """Resolve a prompt into a command, or ``None`` when it should reach the agent.

    A leading slash always wins: an unknown name still resolves to an ``action``
    so the app can answer it, and it can never fall through to the agent as
    chat. The caller tells the two cases apart with :data:`ACTIONS`, which is
    also what the help page lists.
    """
    parsed = parse_command(text)
    if parsed is None:
        return None
    name, argument = parsed
    if name in NAVIGATION:
        return CommandInfo("navigate", name, target=NAVIGATION[name], argument=argument)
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

    Every command the app can run is listed exactly once: a page alias
    (``/session`` for ``/sessions``) is collapsed onto its page, and a name that
    is both a page and an action (``/agents``) keeps only the action's row, so
    the row carries OpenCode's description and the menu has no duplicates.
    """
    wanted = prefix.lstrip("/").strip().lower()
    rows: list[CommandSuggestion] = []
    seen: set[str] = set()
    for name, page in NAVIGATION.items():
        if name in ACTIONS or not name.startswith(wanted) or page in seen:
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
