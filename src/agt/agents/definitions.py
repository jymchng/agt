"""Agent definitions: Markdown-with-frontmatter files that describe a subagent.

A definition is the difference between ``agent.spawn`` (which makes a blank
child called whatever you passed) and *an agent that knows what it is*. The
file is Markdown, its frontmatter carries the metadata and its body is the
system prompt the agent runs with::

    ---
    name: reviewer
    description: Reviews a diff for correctness and style
    model: sonnet
    tools: Read, Grep, Bash
    color: blue
    ---

    You review code. Be specific and terse.

Discovery, required fields and the field names follow Claude Code's
``sub-agents#frontmatter-reference`` (the spec's AGENT-10): ``name`` (at most
256 characters, no ``:``) and ``description`` are required, unknown fields are
ignored silently rather than rejected, and precedence runs project over user
over built-in on a name clash.

The parser is deliberately small and strict. agt has no YAML dependency, and a
half-YAML library would be worse than an honest subset: scalars, quoted
scalars, inline lists (``[a, b]``) and block lists (``- a``). Anything else is
reported in :attr:`DefinitionSet.diagnostics` and ignored, so a typo in one
definition never stops the session from starting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from agt.agents.tool_limits import problems_of
from agt.plugins import points, registry
from agt.seams import limit

__all__ = [
    "AGENT_DIRS",
    "MAX_NAME",
    "Definition",
    "DefinitionSet",
    "load_definition",
    "load_definitions",
    "parse_frontmatter",
]

#: Where definitions live, most specific first. A project definition shadows a
#: user one of the same name, which is what ``sub-agents#choose-the-subagent-scope``
#: means by "higher wins on a name clash".
AGENT_DIRS: tuple[tuple[str, str], ...] = (
    (".agt/agents", "project"),
    ("~/.config/agt/agents", "user"),
)

#: ``name`` is capped by the reference (``sub-agents#frontmatter-reference``).
MAX_NAME = 256

DEFINITIONS = registry("agents.definitions", {}, "Name -> Definition (or its Markdown text): subagents a plugin provides.")
SOURCES = registry(
    "agents.sources", {}, "Name -> function(workspace) returning Definitions, asked whenever definitions are read."
)
DIRECTORIES = points.declare(
    "agents.directories", "filter", "Where definition files are read: ((directory, source), ...), first wins (context: workspace)."
)
LOADED = points.declare(
    "agents.loaded", "filter", "The DefinitionSet for a workspace, files and plugins together (context: workspace)."
)

#: Fields the reference documents (A10). A field outside this set is ignored,
#: which is what "unknown fields are ignored silently" asks for — but it is
#: listed in the diagnostics so a user can see the typo.
KNOWN_FIELDS = registry(
    "agents.fields",
    dict.fromkeys((
        "name",
        "description",
        "tools",
        "disallowedTools",
        "model",
        "permissionMode",
        "maxTurns",
        "autoCompactWindow",
        "skills",
        "mcpServers",
        "hooks",
        "memory",
        "background",
        "omitClaudeMd",
        "effort",
        "isolation",
        "color",
        "initialPrompt",
    ), True),
    "Frontmatter fields a definition may use without a diagnostic; every field is kept in Definition.raw."
    " The value is \"list\" or \"boolean\" for a field that is read as one, here and in skills.",
)

#: Frontmatter fields whose value is a list.
_LIST_FIELDS = frozenset({"tools", "disallowedTools", "skills", "mcpServers"})


@dataclass
class Definition:
    """One parsed agent definition."""

    name: str
    description: str = ""
    #: The Markdown body: the agent's system prompt.
    body: str = ""
    #: Where it was read from, for ``/agents`` and diagnostics.
    path: str = ""
    #: ``project`` or ``user``.
    source: str = ""
    model: str = ""
    effort: str = ""
    color: str = ""
    permission_mode: str = ""
    isolation: str = ""
    background: bool = False
    omit_claude_md: bool = False
    max_turns: int | None = None
    tools: list[str] = field(default_factory=list)
    disallowed_tools: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    #: Every frontmatter key as written, so nothing is silently lost.
    raw: dict = field(default_factory=dict)

    def to_row(self) -> dict:
        """The shape ``session.get``/``agents.list`` rows carry for the TUI."""
        return {
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "source": self.source,
            "model": self.model,
            "effort": self.effort,
            "color": self.color,
            "tools": list(self.tools),
            "disallowed_tools": list(self.disallowed_tools),
        }


@dataclass
class DefinitionSet:
    """Every definition found, plus the problems met while reading them."""

    definitions: dict[str, Definition] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)

    def get(self, name: str) -> Definition | None:
        return self.definitions.get(name)

    def names(self) -> list[str]:
        return sorted(self.definitions)

    def rows(self) -> list[dict]:
        return [self.definitions[name].to_row() for name in self.names()]


def _unquote(value: str) -> str:
    """Strip one matching pair of quotes, if there is one."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


#: The fields whose values are booleans, so ``no``/``off`` mean false there.
#: Coercing *every* key would turn an unknown ``futureKey: on`` into ``True`` and
#: quietly change what a file says; coercing only the known booleans keeps
#: ``background: no`` honest without touching anything else.
_BOOLEAN_FIELDS = frozenset({"background", "omitClaudeMd", "omit_claude_md"})


def _scalar(value: str, *, key: str = "") -> str | bool | int:
    """Interpret a frontmatter scalar.

    Only the shapes the reference actually uses: booleans, integers and text.
    ``true``/``false`` (and YAML's ``yes``/``no``/``on``/``off``) are booleans on
    the fields that are booleans, because ``background: no`` meaning *true* — the
    string ``"no"`` is truthy — would be an invisible inversion; a number is a
    number because ``maxTurns`` is one.
    """
    raw = value.strip()
    text = _unquote(raw)
    if text is not raw:
        # Quoted is a string on purpose: `description: "on"` must stay "on".
        return text
    lowered = text.lower()
    boolean = key in _BOOLEAN_FIELDS or KNOWN_FIELDS.get(key) == "boolean"
    if boolean or lowered in ("true", "false"):
        if lowered in ("true", "yes", "on"):
            return True
        if lowered in ("false", "no", "off"):
            return False
        if boolean:
            return text
    if text.isdigit():
        return int(text)
    return text


def _inline_list(value: str) -> list[str]:
    """``[a, b]`` or ``a, b`` → ``["a", "b"]``."""
    inner = value.strip()
    if inner.startswith("[") and inner.endswith("]"):
        inner = inner[1:-1]
    # Not at a comma inside parentheses: ``Agent(worker, researcher)`` is one entry.
    pieces = re.split(r",(?![^()]*\))", inner)
    return [piece.strip().strip("\"'") for piece in pieces if piece.strip()]


def parse_frontmatter(text: str) -> tuple[dict, str, str | None]:
    """Split *text* into its frontmatter mapping, its body and a problem.

    The problem is a sentence when the file has frontmatter that cannot be read
    (unterminated, or a line that is not ``key: value``); the caller reports it
    rather than dropping the file silently.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, None
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, text, "frontmatter is not closed with a second `---`"
    data: dict = {}
    current_list: str | None = None
    for offset, raw in enumerate(lines[1:end], start=1):
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- "):
            # A block list continues the previous ``key:`` line.
            if current_list is None:
                return {}, text, f"line {offset + 1}: list item with no key"
            data[current_list].append(_unquote(stripped[2:].strip()))
            continue
        if ":" not in stripped:
            return {}, text, f"line {offset + 1}: expected `key: value`"
        key, _, value = stripped.partition(":")
        key = key.strip()
        value = value.strip()
        current_list = None
        if not value:
            # ``key:`` alone opens a block list.
            data[key] = []
            current_list = key
            continue
        is_list = key in _LIST_FIELDS or KNOWN_FIELDS.get(key) == "list"
        data[key] = _inline_list(value) if is_list else _scalar(value, key=key)
    body = "\n".join(lines[end + 1 :]).strip("\n")
    return data, body, None


def load_definition(path: Path | str, *, source: str = "") -> tuple[Definition | None, str | None]:
    """Read one definition file.

    Returns ``(definition, problem)``. A problem is a sentence naming the file
    and what is wrong with it; the definition is then ``None``. A file that is
    missing ``name`` or ``description`` is a problem, because the reference
    makes both required — a nameless definition cannot be spawned and a
    descriptionless one cannot be chosen by the model.
    """
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"{file_path}: {exc}"
    return parse_definition(text, path=str(file_path), source=source)


def parse_definition(text: str, *, path: str, source: str = "") -> tuple[Definition | None, str | None]:
    """:func:`load_definition` for text that is already in hand; *path* names it in problems."""
    file_path = path
    data, body, problem = parse_frontmatter(text)
    if problem is not None:
        return None, f"{file_path}: {problem}"
    if not data:
        return None, f"{file_path}: no frontmatter, so no name or description"

    name = str(data.get("name") or "").strip()
    if not name:
        return None, f"{file_path}: `name` is required"
    if ":" in name:
        return None, f"{file_path}: `name` may not contain a colon"
    if len(name) > limit("agents.name_chars", MAX_NAME):
        return None, f"{file_path}: `name` is longer than {limit('agents.name_chars', MAX_NAME)} characters"
    description = str(data.get("description") or "").strip()
    if not description:
        return None, f"{file_path}: `description` is required"

    unknown = sorted(set(data) - set(KNOWN_FIELDS))
    definition = Definition(
        name=name,
        description=description,
        body=body,
        path=file_path,
        source=source,
        model=str(data.get("model") or ""),
        effort=str(data.get("effort") or ""),
        color=str(data.get("color") or ""),
        permission_mode=str(data.get("permissionMode") or ""),
        isolation=str(data.get("isolation") or ""),
        background=bool(data.get("background") or False),
        omit_claude_md=bool(data.get("omitClaudeMd") or False),
        max_turns=data.get("maxTurns") if isinstance(data.get("maxTurns"), int) else None,
        tools=[str(item) for item in data.get("tools") or []],
        disallowed_tools=[str(item) for item in data.get("disallowedTools") or []],
        skills=[str(item) for item in data.get("skills") or []],
        raw=data,
    )
    # Unknown fields are ignored, but saying so is the difference between
    # "silently ignored" and "silently lost".
    note = f"ignored unknown field(s) {', '.join(unknown)}" if unknown else None
    return definition, (f"{file_path}: {note}" if note else None)


def _expand(directory: str, workspace: str | None) -> Path | None:
    if directory.startswith("~"):
        # ``~`` needs a home directory, which a WASIX app does not have; with no
        # home there is simply no user-level tree to read.
        from agt.config.paths import expand_home

        expanded = expand_home(directory)
        return None if str(expanded).startswith("~") else expanded
    if not workspace:
        return None
    return Path(workspace) / directory


def load_definitions(workspace: str | None = None) -> DefinitionSet:
    """Every definition for *workspace*, project shadowing user on a name clash."""
    found = DefinitionSet()
    seen: dict[str, str] = {}
    for directory, source in points.apply(DIRECTORIES, AGENT_DIRS, workspace=workspace):
        base = _expand(directory, workspace)
        if base is None or not base.is_dir():
            continue
        for path in sorted(base.glob("*.md")):
            definition, problem = load_definition(path, source=source)
            if problem is not None:
                found.diagnostics.append(problem)
            if definition is None:
                continue
            if definition.name in seen:
                # Shadowing, not a mistake: the more specific source wins and
                # the shadowed file is named so it is not a mystery.
                found.diagnostics.append(
                    f"{definition.path}: defines `{definition.name}`, shadowed by {seen[definition.name]}"
                )
                continue
            seen[definition.name] = definition.path
            found.definitions[definition.name] = definition
    _add_provided(found, workspace)
    found = points.apply(LOADED, found, workspace=workspace)
    for definition in found.definitions.values():
        found.diagnostics.extend(f"{definition.path or definition.name}: {text}" for text in problems_of(definition))
    return found


def _add_provided(found: DefinitionSet, workspace: str | None) -> None:
    """What plugins provide, below every file: a user's own definition wins."""
    provided: list[Definition] = []
    for name, value in DEFINITIONS.items():
        if isinstance(value, str):
            parsed, problem = parse_definition(value, path=f"<plugin:{name}>", source="plugin")
            if problem is not None:
                found.diagnostics.append(problem)
            if parsed is None:
                continue
            value = parsed
        provided.append(value)
    for name, source in SOURCES.items():
        try:
            provided.extend(source(workspace))
        except Exception as exc:
            found.diagnostics.append(f"agents source {name!r}: {exc}")
    for definition in provided:
        found.definitions.setdefault(definition.name, definition)
