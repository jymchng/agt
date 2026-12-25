"""Composer commands: the ``/`` namespace, resolved by the app.

The composer is where the TUI is driven from, so ``/`` typed at the start of a
prompt is a **command**, never chat text. This module owns the vocabulary: one
registry, :data:`COMMANDS`, which plugins change (``docs/plugins/tui-commands.md``),
and live views of it. :data:`NAVIGATION` maps a command name to the page it
opens, :data:`ACTIONS` maps a command name to its menu row, and :data:`ALIASES`
resolves the names Claude Code accepts without listing. The palette, the
``/help`` surface and the composer's menu all read the same views, so they
cannot disagree.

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

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from agt.plugins import points, registry

__all__ = [
    "ACTIONS",
    "ALIASES",
    "ARGUMENT_HINTS",
    "COMMANDS",
    "NAVIGATION",
    "PALETTE_COMMANDS",
    "TABLE",
    "UNAVAILABLE",
    "Command",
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
_PAGES: dict[str, str] = {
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
_DESCRIPTIONS: dict[str, str] = {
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
_ALIASES: dict[str, str] = {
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
_ARGUMENT_HINTS: dict[str, str] = {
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
    "login": "[account]",
    "logout": "[account]",
    "mcp": "[add|list|remove]",
    "model": "[name]",
    "permissions": "[allow|deny]",
    "plugin": "[reload]",
    "rename": "<name>",
    "resume": "[session]",
    "rewind": "[n]",
    "theme": "[name]",
    "scroll-speed": "[1-10|accelerate|noaccelerate]",
}


#: agt has no MCP support at all, so this one line is the whole, honest answer.
NO_MCP = "No MCP servers"

#: Commands Claude Code lists that agt has no backend for. The value is the
#: reason, and :class:`~agt.tui.command_actions.CommandActions` turns it into the
#: answer ``/name is unavailable: <reason>`` — the same shape every other refusal
#: uses, so a reader cannot mistake it for a success.
_UNAVAILABLE: dict[str, str] = {
    "auto-mode-setup": "agt has no auto mode; shift+tab cycles one permission mode per session",
    "background": "agt runs every session inside the daemon already; there is no terminal to detach from",
    "bug": "agt has no report endpoint to send a bug to",
    "color": "agt has no per-session prompt-bar colour; the theme sets every colour",
    "fast": "agt has no fast mode: speed is a property of the endpoint it is pointed at",
    "feedback": "agt has no feedback endpoint",
    "hooks": "agt has no hook configuration",
    "ide": "agt has no IDE integration",
    "insights": "agt has no report generator over past sessions",
    "keybindings": "agt has no keybindings file; a plugin changes them (docs/plugins/tui-shell.md) and '?' lists them",
    "mobile": "agt has no mobile app",
    "output-style": "agt has no output styles",
    "powerup": "agt has no lessons feature",
    "radio": "agt has no radio",
    "sandbox": "agt confines tool calls to the workspace root but has no sandbox policy to configure",
    "security-review": "agt has no security-review pass: that needs a model turn agt does not run",
    "simplify": "agt has no simplify pass: that needs a model turn agt does not run",
    "statusline": "agt's footer is fixed; there is no status line to configure",
    "stickers": "agt has no stickers",
    "subtask": "agt cannot hand this conversation to a background subagent from the TUI",
    "team-onboarding": "agt has no onboarding guide generator",
    "terminal-setup": "agt needs no terminal setup: it reads keys through the terminal's own protocol",
    "tui": "agt has one renderer (Textual fullscreen); there is nothing to switch",
    "update-config": "agt's settings live in ~/.config/agt/config.toml; /config shows the live values",
    "verify": "agt cannot launch and verify a project's app",
    "run": "agt cannot launch a project's app",
    "run-skill-generator": "agt has no skill system",
    "workflow-authoring": "agt has no workflows to author",
    "workflows": "agt has no workflow engine beyond scheduled prompts (/loop)",
    "batch": "agt has no cloud batch runner",
    "claude-api": "agt bundles no Claude API reference skill",
    "dataviz": "agt bundles no design skills",
    "deep-research": "agt bundles no research workflow",
    "fewer-permission-prompts": "agt does not mine transcripts for an allowlist; /permissions lists what is granted",
    "mcp": NO_MCP,
}

#: The commands that answer while a turn runs (CMD-51): every one of them only
#: *reads* daemon state, so their answer is true whatever the turn is doing.
#: ``/context`` is here on the row's own instruction (``adapted: /context may
#: also open at once``); ``/autocompact`` is Claude Code's list, and the window
#: it writes (CMD-12) is one row no turn in flight ever consults — the automatic
#: trigger is SESS-10 — so setting it mid-turn cannot change what that turn does.
#: ``/plugin`` is agt's own addition: it only lists.
_IMMEDIATE = frozenset(
    {"status", "tasks", "usage", "cost", "model", "effort", "context", "autocompact", "plugin"}
)

#: Commands with a handler that no menu lists: ``/cost`` shares ``/usage``'s
#: vocabulary but reports a price, so it is a command as well as an alias, and
#: ``/restart`` stops the daemon, which is not something to offer in passing.
_HIDDEN = ("cost", "restart")


@dataclass(frozen=True)
class Command:
    """One slash command, complete: everything the TUI knows about ``/name``.

    A plugin adds, replaces, wraps or removes these in the ``tui.commands``
    registry. A plain mapping of the same fields, or just a function, is accepted
    there too, so a plugin need not import this class.
    """

    #: ``run(actions, argument)``, sync or async; *actions* is the
    #: :class:`~agt.tui.command_actions.CommandActions` of this invocation. A
    #: string it returns becomes the notice. ``None`` with a *page* navigates.
    run: Callable[[Any, str], Any] | None = None
    #: The menu's right-hand column; the handler's docstring when left empty.
    description: str = ""
    #: The dim placeholder after the completed name (COMP-16).
    argument_hint: str = ""
    #: Other names that run this command and are never listed.
    aliases: tuple[str, ...] = ()
    #: Whether it answers while a turn runs instead of waiting (CMD-51).
    immediate: bool = False
    #: The page it opens when it has no handler.
    page: str = ""
    #: Whether the ``/`` menu, ``/help`` and the palette show it.
    listed: bool = True
    #: Why agt cannot do this; the command then answers with the reason.
    unavailable: str = ""


def _own(name: str) -> Callable[[Any, str], Any]:
    """agt's handler for *name*, looked up when it runs so a subclass may override it."""
    method = f"_do_{name.replace('-', '_')}"

    def run(actions: Any, argument: str) -> Any:
        return getattr(actions, method)(argument)

    return run


def _builtins() -> dict[str, Command]:
    commands: dict[str, Command] = {}
    # A page that is also a listed action (``/tasks``) takes the action's place
    # in the order, which is the menu's.
    for name in (*(page for page in _PAGES if page not in _DESCRIPTIONS), *_DESCRIPTIONS, *_HIDDEN):
        reason = _UNAVAILABLE.get(name, "")
        # ``/agents`` names a page *and* has a handler, which scopes the page.
        handled = not reason and (name not in _PAGES or name == "agents")
        commands[name] = Command(
            run=_own(name) if handled else None,
            description=_DESCRIPTIONS.get(name, ""),
            argument_hint=_ARGUMENT_HINTS.get(name, ""),
            aliases=tuple(alias for alias, target in _ALIASES.items() if target == name),
            immediate=name in _IMMEDIATE,
            page=_PAGES.get(name, ""),
            listed=name not in _HIDDEN,
            unavailable=reason,
        )
    return commands


#: Every command there is. Everything below is derived from it on use, so the
#: menu, ``/help``, the palette and the dispatch cannot disagree.
COMMANDS = registry("tui.commands", _builtins(), "Slash commands: name -> agt.tui.commands.Command.")

SUGGESTIONS = points.declare(
    "tui.commands.suggestions", "filter", "The / menu's rows (CommandSuggestion list; context: prefix, custom)."
)
PALETTE = points.declare("tui.palette.entries", "filter", "The command palette's (command, label) pairs.")


def as_command(value: Any) -> Command:
    """What a plugin put in the registry, as a :class:`Command`."""
    if isinstance(value, Mapping):
        fields: dict[str, Any] = dict(value)
        aliases = fields.get("aliases", ())
        fields["aliases"] = (aliases,) if isinstance(aliases, str) else tuple(aliases)
        value = Command(**fields)
    elif callable(value):
        value = Command(run=value)
    if not isinstance(value, Command):
        raise TypeError(f"a command must be a Command, a mapping or a function, not {type(value).__name__}")
    if value.listed and not value.description and value.run is not None and not value.page:
        doc = (getattr(value.run, "__doc__", None) or "").strip().partition("\n")[0]
        return replace(value, description=doc or "Plugin command")
    return value


class _Live(Mapping[str, Any]):
    """A mapping computed from :data:`COMMANDS`, again only after it changed."""

    def __init__(self, compute: Callable[[], dict[str, Any]]) -> None:
        self._compute = compute
        self._cache: dict[str, Any] | None = None
        COMMANDS.on_change(self._forget)

    def _forget(self) -> None:
        self._cache = None

    def _view(self) -> dict[str, Any]:
        cache = self._cache
        if cache is None:
            cache = self._cache = self._compute()
        return cache

    def __getitem__(self, key: str) -> Any:
        return self._view()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._view())

    def __len__(self) -> int:
        return len(self._view())


def _table() -> dict[str, Command]:
    table: dict[str, Command] = {}
    for key, value in COMMANDS.items():
        try:
            table[key.lstrip("/").lower()] = as_command(value)
        except Exception as exc:
            points.report(COMMANDS.owners(key)[-1], f"tui.commands /{key}", exc)
    return table


#: The registry with every entry a :class:`Command`; an unusable one is reported
#: against its plugin and left out.
TABLE: Mapping[str, Command] = _Live(_table)

#: ``/name`` → the page it opens.
NAVIGATION: Mapping[str, str] = _Live(lambda: {name: item.page for name, item in TABLE.items() if item.page})

#: ``/name`` → its row in the menu. A bare page has no row of its own: the menu
#: shows one per page (:func:`suggestions`).
ACTIONS: Mapping[str, str] = _Live(
    lambda: {name: item.description for name, item in TABLE.items() if item.listed and item.description}
)

#: Hidden name → the command it runs.
ALIASES: Mapping[str, str] = _Live(
    lambda: {alias.lower(): name for name, item in TABLE.items() for alias in item.aliases}
)

#: ``/name`` → the placeholder after it.
ARGUMENT_HINTS: Mapping[str, str] = _Live(
    lambda: {name: item.argument_hint for name, item in TABLE.items() if item.argument_hint}
)

#: ``/name`` → why agt cannot do it.
UNAVAILABLE: Mapping[str, str] = _Live(
    lambda: {name: item.unavailable for name, item in TABLE.items() if item.unavailable and item.run is None}
)


def argument_hint(name: str) -> str:
    """The placeholder after ``/name`` — ``""`` when the command takes nothing.

    An alias resolves first, so ``/new`` does not lose ``/clear``'s hint.
    """
    return ARGUMENT_HINTS.get(resolve_command_name(name.lstrip("/")), "")


class _Palette(Sequence[tuple[str, str]]):
    """The palette's labels, kept in the order a reader scans them.

    Pages first, then every listed command: derived, so the two cannot drift.
    """

    def _rows(self) -> list[tuple[str, str]]:
        pages = dict.fromkeys(NAVIGATION.values())
        rows = [(page, f"Go to {page_label(page)}") for page in pages]
        rows.extend((f"/{name}", description) for name, description in ACTIONS.items())
        return points.apply(PALETTE, rows)

    def __getitem__(self, index: Any) -> Any:
        return self._rows()[index]

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self._rows())

    def __len__(self) -> int:
        return len(self._rows())


PALETTE_COMMANDS: Sequence[tuple[str, str]] = _Palette()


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

    A name that is a command itself is never rewritten, even when another
    command also claims it as an alias. ``/cost`` is agt's one case: it shares
    ``/usage``'s vocabulary but reports a price, and folding it into the usage
    display would silently drop that.
    """
    lowered = name.lower()
    return lowered if lowered in TABLE else resolve_alias(lowered)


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
    return points.apply(SUGGESTIONS, rows, prefix=wanted, custom=custom or [])


def page_label(page: str) -> str:
    """``sessions`` → ``Sessions``, for the menu's description column."""
    return page.replace("_", " ").capitalize()
