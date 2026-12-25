"""Which tools an agent may use: what its definition says, inside what its parent has.

The limits are worked out once, when the agent is created, and kept in its row
(``agents.tools``). An agent that can write to its workspace can write to
``.agt/agents`` too, so a file read again later would be a limit that the agent
sets for itself.

The row holds ``{"layers": [{"allow": [...] | null, "deny": [...]}, ...]}``, one
layer for the agent and one for each ancestor that had limits; a tool has to
pass all of them, so a child has at most what its parent has. ``NULL`` is no
limit. Everything that cannot be read is no tools at all.

:func:`may_use` is the one place that decides, for the model's tools
(``TurnEngine``) and for those of an agent process (``ToolExecutor``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

from agt.plugins import points, registry

if TYPE_CHECKING:
    from agt.agents.definitions import Definition, DefinitionSet

__all__ = ["child_limits", "layer_of", "may_use", "no_tools", "problems_of", "why_not"]

ALIASES = registry(
    "agents.tool_aliases", {"Agent": "Task"}, "A name a definition may use for a tool -> the tool's name in agt."
)
GO_WITH = registry(
    "agents.tools_denied_with",
    {"Bash": ("Monitor",)},
    "Tool -> tools that do the same by another way, and go with it when a definition takes it away.",
)
ALLOWED = points.declare(
    "agent.tool_allowed", "filter", "May this agent use this tool (context: agent, tool)? tool is the model's name for it."
)

#: A whole tool, or several: ``Read``, ``*``, ``mcp__github__*``.
_WHOLE = re.compile(r"[\w.*?-]+")


def _patterns(name: str) -> list[str]:
    name = ALIASES.get(name, name)
    # ``mcp__github`` is every tool of that server.
    return [name, f"{name}__*"] if name.startswith("mcp__") and "*" not in name else [name]


def _matches(tool: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(tool, pattern) for pattern in patterns)


def _denied(entry: str) -> list[str]:
    """What a ``disallowedTools`` entry takes away: ``Bash(rm *)`` is all of ``Bash``, as in Claude Code."""
    found = _WHOLE.match(entry)
    if found is None:
        return []
    by_name = {name.casefold(): name for name in (*_known(), *ALIASES)}
    return _patterns(by_name.get(found.group().casefold(), found.group()))


def _known() -> set[str]:
    from agt.runtime.tools import RUNTIME_TOOLS
    from agt.turns.tools import BUILTIN_TOOLS

    return set(BUILTIN_TOOLS) | {tool.model_tool or name for name, tool in RUNTIME_TOOLS.items()}


def _limits_tools(definition: Definition) -> bool:
    return bool(definition.tools) or "tools" in definition.raw


def _entries(written: Iterable[str] | None) -> list[str]:
    """A list of a definition; one that a plugin made may hold anything."""
    return [str(entry).strip() for entry in written or ()]


def layer_of(definition: Definition) -> dict | None:
    """What *definition* limits, or ``None`` when it leaves everything its parent has."""
    allow = None
    if _limits_tools(definition):
        whole = [entry for entry in _entries(definition.tools) if _WHOLE.fullmatch(entry)]
        allow = [pattern for entry in whole for pattern in _patterns(entry)]
    deny = [pattern for entry in _entries(definition.disallowed_tools) for pattern in _denied(entry)]
    for name, others in GO_WITH.items():
        if _matches(name, deny):
            deny.extend(others)
    return None if allow is None and not deny else {"allow": allow, "deny": deny, "from": definition.name}


def problems_of(definition: Definition) -> list[str]:
    """What *definition* asks for that agt does differently, one sentence each."""
    found = []
    known = _known()
    if _limits_tools(definition) and not definition.tools:
        found.append("`tools` is empty, so its agent has no tools")
    for entry in _entries(definition.tools):
        if not _WHOLE.fullmatch(entry):
            found.append(f"`tools: {entry}` is not a tool name; agt gives whole tools only, so this one is not given")
        elif not any(_matches(name, _patterns(entry)) for name in known):
            found.append(f"`tools` names `{entry}`, which agt does not have")
    for entry in _entries(definition.disallowed_tools):
        if not any(_matches(name, _denied(entry)) for name in known):
            found.append(f"`disallowedTools` names `{entry}`, which agt does not have")
    return found


def no_tools(reason: str) -> str:
    return json.dumps({"layers": [_nothing(reason)]})


def _nothing(reason: str) -> dict:
    return {"allow": [], "deny": [], "reason": reason}


def _layers(agent: dict) -> list[dict]:
    """The limits in an agent's row. A plain list of names is an ``allow`` list."""
    stored = agent.get("tools")
    if stored is None:
        if agent.get("definition"):
            return [_nothing(f"what its definition {agent['definition']!r} allows was never recorded")]
        return []
    try:
        value = json.loads(stored) if isinstance(stored, str) else stored
        layers = value["layers"] if isinstance(value, dict) else [{"allow": value}]
        for layer in layers:
            for names in (layer.get("allow"), layer.get("deny")):
                if names is not None and not (isinstance(names, list) and all(isinstance(n, str) for n in names)):
                    raise ValueError(f"not a list of names: {names!r}")
        return list(layers)
    except (AttributeError, KeyError, TypeError, ValueError):
        return [_nothing("its recorded limits cannot be read")]


def child_limits(parent: dict | None, definition: Definition | None) -> str | None:
    """The ``tools`` of a new agent: its parent's limits, and its definition's own."""
    layers = _layers(parent) if parent is not None else []
    own = layer_of(definition) if definition is not None else None
    if own is not None:
        layers.append(own)
    # A definition without limits is recorded as such: ``NULL`` beside a
    # definition is an agent from before this column.
    return json.dumps({"layers": layers}) if layers or definition is not None else None


def _refusal(agent: dict, tool: str) -> str | None:
    for layer in _layers(agent):
        allow = layer.get("allow")
        if (allow is not None and not _matches(tool, allow)) or _matches(tool, layer.get("deny") or ()):
            return str(layer.get("reason") or f"the definition {layer.get('from') or 'it runs as'!r} does not give it")
    return None


def may_use(agent: dict, tool: str) -> bool:
    """Whether *agent* (its row) may use *tool*, by the name the model has for it."""
    return points.apply(ALLOWED, _refusal(agent, tool) is None, agent=agent, tool=tool) is True


def why_not(agent: dict, tool: str) -> str:
    """The reason for a refusal, for the model and the log."""
    return _refusal(agent, tool) or "a plugin does not allow it"


def for_recorded(rows: list[dict], read: Callable[[str | None], DefinitionSet]) -> dict[str, str]:
    """``id -> tools`` for agents created before limits were recorded.

    *rows* are all agents, oldest first; *read* gives the definitions of a
    workspace. An agent whose definition is gone gets no tools.
    """
    found: dict[str, str] = {}
    by_id: dict[str, dict] = {}
    for row in rows:
        by_id[row["id"]] = row
        if row.get("tools") is not None:
            continue
        parent = by_id.get(row.get("parent_id") or "")
        name = row.get("definition")
        definition = read(row.get("workspace_path")).get(name) if name else None
        if name and definition is None:
            tools: str | None = no_tools(f"its definition {name!r} is gone")
        else:
            tools = child_limits(parent, definition)
        if tools is not None:
            row["tools"] = found[row["id"]] = tools
    return found
