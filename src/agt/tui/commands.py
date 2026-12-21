"""Composer commands: the ``/`` namespace, resolved by the app.

The composer is where the TUI is driven from, so ``/`` typed at the start of a
prompt is a **command**, never chat text. This module owns the vocabulary:
:data:`NAVIGATION` maps a command name to the page it opens, :data:`ACTIONS`
maps a command name to its menu row, and :data:`ALIASES` resolves the names
Claude Code accepts without listing. The palette, the ``/help`` surface and the
composer's menu all read the same tables, so they cannot disagree.

The command set and every description are **Claude Code's**
(``claude-code-parity/docs/research/tui/claude-code-tui-features.md`` §2.4, and
the ``07-slash-menu-builtin.txt`` capture of the ``/`` menu). Rows the doc marks
as not in the menu are not listed here; the ones Claude Code only resolves (the
"hidden aliases") live in :data:`ALIASES` so typing them still works.

A command agt cannot back with real behaviour still exists and still answers —
it reports the capability it is missing rather than pretending
(:mod:`agt.tui.command_actions`) — because a missing command and a command that
lies are both worse than one that says so.
"""

from __future__ import annotations

__all__ = [
    "ACTIONS",
    "ALIASES",
    "NAVIGATION",
    "PALETTE_COMMANDS",
    "CommandInfo",
    "CommandSuggestion",
    "parse_command",
    "resolve_alias",
    "resolve_command",
    "resolve_command_name",
    "suggestions",
]

#: ``/name`` → the page it opens. These are agt's own pages; Claude Code reaches
#: the same places with ``/resume``, ``/config`` and ``/tasks``.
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

#: The ``/`` menu, in Claude Code's own wording: every row Claude Code lists,
#: plus the two agt-only controls at the end (its page refresher and ``back``,
#: which Claude Code reaches with keys).
ACTIONS: dict[str, str] = {
    # Built-ins, in the order the reference menu lists them.
    "add-dir": "Add a working directory",
    "auto-mode-setup": "Teach auto mode about your environment",
    "autocompact": "Set the auto-compact window",
    "background": "Detach session to run as a background agent",
    "branch": "Branch the conversation at this point",
    "btw": "Ask a side question without interrupting Claude",
    "bug": "Report a bug or share your session",
    "cd": "Move this session to a new working directory",
    "clear": "Start a new session with empty context",
    "color": "Set the prompt bar colour for this session",
    "compact": "Free up context by summarizing the conversation so far",
    "config": "Open settings",
    "context": "Show what fills the context",
    "copy": "Copy the last response to clipboard",
    "diff": "Toggle the diff panel showing uncommitted changes",
    "effort": "Set the model's effort level",
    "exit": "Exit the CLI",
    "export": "Export this session to a file or clipboard",
    "fast": "Toggle fast mode",
    "feedback": "Send feedback to Anthropic or report a bug",
    "focus": "Toggle focus view",
    "fork": "Copy this conversation into a new background session",
    "goal": "Set a goal and work toward it",
    "help": "Show help and available commands",
    "hooks": "View hook configurations for tool events",
    "ide": "Manage IDE integrations and show status",
    "keybindings": "Open your keyboard shortcuts file",
    "list-agents": "List subagents, teammates, and other sessions",
    "login": "Sign in with your Anthropic account",
    "logout": "Sign out from your Anthropic account",
    "mcp": "Manage MCP servers",
    "memory": "Edit CLAUDE.md files and memory settings",
    "mobile": "Show QR code to download the mobile app",
    "model": "Switch model",
    "output-style": "List output styles or switch to one",
    "permissions": "Manage allow and deny tool permission rules",
    "plan": "Turn on plan mode or view the plan",
    "plugin": "Manage Claude Code plugins",
    "powerup": "Learn Claude Code features in short lessons",
    "radio": "Listen to Claude FM lo-fi radio",
    "recap": "Generate a one-line session recap",
    "release-notes": "View release notes",
    "reload-plugins": "Activate pending plugin changes",
    "reload-skills": "Pick up skills added or changed on disk",
    "rename": "Rename the current conversation",
    "resume": "Resume a previous session",
    "rewind": "Restore earlier code, conversation, or both",
    "sandbox": "Sandbox configuration",
    "skills": "List available skills",
    "status": "Show version, account, model, MCP servers",
    "stickers": "Check Claude Code sticker availability",
    "subtask": "Send a subagent off with your full context",
    "tasks": "View and manage this session's background work",
    "terminal-setup": "Set up Shift+Enter for newlines",
    "theme": "Change the theme",
    "scroll-speed": "Set the wheel scroll speed and acceleration",
    "tui": "Set the terminal UI renderer (classic | fullscreen)",
    "usage": "Show session cost, plan usage, activity",
    "workflows": "Browse running and completed workflows",
    # Bundled skills and workflows, which the reference menu lists after the
    # built-ins (the menu shows them in one flat list).
    "batch": "Plan a large change; background agents each open a PR",
    "claude-api": "Build and debug apps that use the Claude API",
    "code-review": "Review the current diff or a PR for bugs",
    "dataviz": "Chart and dashboard design guidance",
    "debug": "Turn on debug logging and investigate problems",
    "deep-research": "Deep research harness — fan-out web searches",
    "doctor": "Health-check your setup and fix issues",
    "fewer-permission-prompts": "Pre-approve safe read-only commands",
    "init": "Initialize a CLAUDE.md file with codebase docs",
    "insights": "Generate a report analyzing your sessions",
    "loop": "Repeat a prompt or command on an interval",
    "plugin-authoring": "Write a mod: a pane, view or behaviour change",
    "run": "Launch this project's app to see it working",
    "run-skill-generator": "Create a skill that runs this project's app",
    "security-review": "Security review of the pending changes",
    "simplify": "Clean up the changed code without changing behavior",
    "statusline": "Set up the status line",
    "team-onboarding": "Help teammates ramp on Claude Code",
    "update-config": "Change settings: hooks, permissions, environment",
    "verify": "Try your change and report if it works",
    "workflow-authoring": "Load the reference for writing Workflow scripts",
    # agt's own controls. Claude Code reaches these with keys instead; the rows
    # are agt's, not OpenCode's, so nothing here advertises another product.
    "refresh": "Refresh the page",
    "back": "Go back",
}

#: Names Claude Code resolves but does not list: ``/new`` for ``/clear``,
#: ``/quit`` for ``/exit``, ``/stats`` and ``/cost`` for ``/usage``, and so on.
#: Typing one runs the command it stands for; :func:`suggestions` never shows it.
ALIASES: dict[str, str] = {
    "new": "clear",
    "quit": "exit",
    "cost": "usage",
    "stats": "usage",
    "bashes": "tasks",
    "peers": "list-agents",
    "bg": "background",
    "review": "code-review",
    "checkpoint": "rewind",
    "undo": "rewind",
    "ios": "mobile",
    "android": "mobile",
}

#: The placeholder drawn after a command that takes an argument (COMP-16).
#: Claude Code hints the shape of what follows (``/model [name]``), so a user who
#: has just completed a command knows it wants something. Only commands with a
#: real argument are listed: a hint that lies is worse than no hint, so every
#: entry here is one whose handler reads its argument.
ARGUMENT_HINTS: dict[str, str] = {
    "add-dir": "<path>",
    "autocompact": "[auto|150k]",
    "background": "[prompt]",
    "cd": "<dir>",
    "code-review": "[path]",
    "compact": "[instructions]",
    "config": "[key value]",
    "context": "[clear]",
    "effort": "[low|medium|high]",
    "export": "[file]",
    "fork": "[name|prompt]",
    "goal": "[condition|clear]",
    "help": "[command]",
    "hooks": "[event]",
    "mcp": "[add|list|remove]",
    "model": "[name]",
    "permissions": "[allow|deny]",
    "rename": "<name>",
    "resume": "[session]",
    "rewind": "[n]",
    "theme": "[name]",
    "scroll-speed": "[1-10|accelerate|noaccelerate]",
}


def argument_hint(name: str) -> str:
    """The placeholder after ``/name`` — ``""`` when the command takes nothing.

    An alias resolves first, so ``/new`` does not lose ``/clear``'s hint.
    """
    resolved = ALIASES.get(name, name).lstrip("/")
    return ARGUMENT_HINTS.get(resolved, "")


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
    #: The bare name, without the slash or the argument; canonical, so an alias
    #: reports the command it stands for.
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


def resolve_alias(name: str) -> str:
    """The canonical command *name* stands for: ``"/new"`` → ``"clear"``.

    One hop only: an alias points at a listed command, never at another alias,
    so the table cannot hide a cycle.
    """
    return ALIASES.get(name.lower(), name.lower())


def resolve_command_name(name: str) -> str:
    """The command a typed name *runs*, hidden aliases included.

    ``/cost`` is the one alias that keeps its own handler: it shares
    ``/usage``'s vocabulary but reports a price, and folding it into the usage
    display would silently drop that. Everything else resolves as usual.
    """
    lowered = name.lower()
    if lowered == "cost":
        return lowered
    return resolve_alias(lowered)


def resolve_command(text: str) -> CommandInfo | None:
    """Resolve a prompt into a command, or ``None`` when it should reach the agent.

    A leading slash always wins: an unknown name still resolves to an ``action``
    so the app can answer it, and it can never fall through to the agent as
    chat. Hidden aliases resolve to their canonical name, so ``/new`` runs
    ``/clear``'s handler. The caller tells the two cases apart with
    :data:`ACTIONS`, which is also what the help page lists.
    """
    parsed = parse_command(text)
    if parsed is None:
        return None
    typed, argument = parsed
    if typed in NAVIGATION:
        return CommandInfo("navigate", typed, target=NAVIGATION[typed], argument=argument)
    return CommandInfo("action", resolve_command_name(typed), argument=argument)


class CommandSuggestion:
    """One row of the slash menu: a command, its syntax and what it does."""

    __slots__ = ("description", "syntax")

    def __init__(self, syntax: str, description: str) -> None:
        self.syntax = syntax
        self.description = description

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"CommandSuggestion({self.syntax!r})"


def suggestions(
    prefix: str = "", custom: list[dict] | None = None
) -> list[CommandSuggestion]:
    """Commands whose name starts with *prefix*, navigation, actions, then custom.

    *prefix* may be given with or without the leading slash, so the palette and
    the composer's menu can both call it with what the user has typed so far.

    Every *listed* command appears exactly once: a page alias (``/session`` for
    ``/sessions``) is collapsed onto its page, a name that is both a page and an
    action (``/tasks``) keeps the action's row, and the hidden aliases in
    :data:`ALIASES` are never listed — they only resolve.
    """
    wanted = prefix.lstrip("/").strip().lower()
    rows: list[CommandSuggestion] = []
    seen: set[str] = set()
    # A project's own commands go last: they are extensions, so a built-in of the
    # same name wins and the shadowing is reported by the loader (CMD-46).
    for row in custom or []:
        name = str(row.get("name") or "")
        if not name or not name.startswith(wanted) or name in ACTIONS or name in NAVIGATION:
            continue
        detail = row.get("description") or f"{row.get('source') or 'project'} command"
        rows.append(CommandSuggestion(f"/{name}", str(detail)))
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
