"""Custom slash commands from Markdown files.

Claude Code lets a project define its own slash commands as Markdown files
(``.claude/commands/<name>.md``) whose body is the prompt and whose ``$1``/
``$ARGUMENTS`` placeholders are filled from what the user typed. agt compiled
every command into the TUI, so a project could not add one at all and an unknown
``/name`` was simply refused (EXT-07, CMD-46).

This module is the loader and the substitution, deliberately small:

* ``.agt/commands/<name>.md`` in the workspace, then ``~/.config/agt/commands``;
  a project file shadows a user file of the same name, and a *subdirectory*
  namespaces the command (``.agt/commands/git/commit.md`` is ``git:commit``),
  which is how two teams keep a ``review`` each;
* frontmatter supplies ``description`` and ``argument-hint`` — the same two
  fields the reference reads — through the agent-definition frontmatter parser,
  so there is one parser and one set of diagnostics rather than two;
* ``$ARGUMENTS`` is everything typed after the name; ``$1``…``$9`` are the
  whitespace-separated arguments. Substitution happens once, left to right, so a
  literal ``$1`` inside an argument is not re-substituted.

A malformed file is a diagnostic on the menu row's source, never a crash and
never a silently missing command.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from agt.agents.definitions import parse_frontmatter
from agt.plugins import points

__all__ = [
    "COMMAND_DIRS",
    "CommandTemplate",
    "TemplateSet",
    "load_templates",
    "substitute",
]

#: Where command files are looked for, most specific first.
COMMAND_DIRS = (
    (".agt/commands", "project"),
    ("~/.config/agt/commands", "user"),
)

DIRECTORIES = points.declare(
    "tui.templates.directories", "filter", "(directory, source) pairs searched for command files (context: workspace)."
)
LOADED = points.declare(
    "tui.templates.loaded", "filter", "The TemplateSet just read; add, change or drop templates (context: workspace)."
)
PROMPT = points.declare(
    "tui.templates.prompt", "filter", "The prompt a command file expanded to (context: template, argument)."
)

_MAX_NAME = 128
_PLACEHOLDER = re.compile(r"\$(ARGUMENTS|[1-9])\b")


def _expand(directory: str, workspace: str | None) -> Path | None:
    """Resolve a command directory against *workspace*.

    ``~`` is the user's home, an absolute path stands alone (which is what makes
    the user directory testable), and a relative path is read under the
    workspace — so with no workspace there is nothing to read.
    """
    if directory.startswith("~"):
        return Path(directory).expanduser()
    candidate = Path(directory)
    if candidate.is_absolute():
        return candidate
    if not workspace:
        return None
    return Path(workspace) / directory


def _command_name(path: Path, base: Path) -> str:
    """``git/commit.md`` under *base* is ``git:commit``; ``review.md`` is ``review``."""
    relative = path.relative_to(base).with_suffix("")
    return ":".join(relative.parts)


@dataclass(frozen=True)
class CommandTemplate:
    """One custom command: its name, its prompt, and where it came from."""

    name: str
    body: str
    description: str = ""
    #: ``$ARGUMENTS``-style hint shown in the menu, e.g. ``<file>``.
    argument_hint: str = ""
    path: str = ""
    source: str = "project"
    #: Set when the file could not be used in full; the command still exists.
    problem: str = ""

    @property
    def syntax(self) -> str:
        hint = f" {self.argument_hint}" if self.argument_hint else ""
        return f"/{self.name}{hint}"

    def detail(self) -> str:
        """The menu row's right-hand column: the description, or its source."""
        return self.description or f"{self.source} command"

    def prompt(self, argument: str) -> str:
        return points.apply(PROMPT, substitute(self.body, argument), template=self, argument=argument)


@dataclass
class TemplateSet:
    """Every custom command for a workspace, with what could not be read."""

    templates: dict[str, CommandTemplate] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)

    def get(self, name: str) -> CommandTemplate | None:
        return self.templates.get(name)

    def names(self) -> list[str]:
        return sorted(self.templates)

    def rows(self) -> list[dict]:
        return [
            {
                "name": tpl.name,
                "description": tpl.description,
                "argument_hint": tpl.argument_hint,
                "source": tpl.source,
                "path": tpl.path,
            }
            for tpl in self.templates.values()
        ]


def load_template(path: Path, *, source: str = "project", base: Path | None = None) -> tuple[CommandTemplate | None, str | None]:
    """Read one command file; return ``(template, problem)``."""
    name = _command_name(path, base) if base is not None else path.stem
    if not name or len(name) > _MAX_NAME:
        return None, f"{path}: command name must be 1 to {_MAX_NAME} characters"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"{path}: {exc}"
    data, body, problem = parse_frontmatter(text)
    if problem is not None:
        # Still usable: the body is the prompt even if the frontmatter is junk.
        template = CommandTemplate(
            name=name,
            body=body.strip(),
            path=str(path),
            source=source,
            problem=problem,
        )
        return template, f"{path}: {problem}"
    if not body.strip():
        return None, f"{path}: the file has no prompt body"
    return (
        CommandTemplate(
            name=name,
            body=body.strip(),
            description=str(data.get("description") or ""),
            argument_hint=str(data.get("argument-hint") or data.get("argument_hint") or ""),
            path=str(path),
            source=source,
        ),
        None,
    )


def load_templates(workspace: str | None = None) -> TemplateSet:
    """Every custom command for *workspace*, project shadowing user."""
    found = TemplateSet()
    seen: dict[str, str] = {}
    for directory, source in points.apply(DIRECTORIES, COMMAND_DIRS, workspace=workspace):
        base = _expand(directory, workspace)
        if base is None or not base.is_dir():
            continue
        for path in sorted(base.rglob("*.md")):
            template, problem = load_template(path, source=source, base=base)
            if problem is not None:
                found.diagnostics.append(problem)
            if template is None:
                continue
            if template.name in seen:
                found.diagnostics.append(
                    f"{template.path}: defines `/{template.name}`, shadowed by {seen[template.name]}"
                )
                continue
            seen[template.name] = template.path
            found.templates[template.name] = template
    return points.apply(LOADED, found, workspace=workspace)


def substitute(body: str, argument: str) -> str:
    """Fill ``$ARGUMENTS`` and ``$1``…``$9`` in *body* from *argument*.

    One pass: a placeholder that arrives *via* an argument is left alone, which
    is what stops ``/echo $1`` from echoing something else entirely.
    """
    parts = argument.split() if argument.strip() else []
    whole = argument.strip()

    def replace(match: re.Match[str]) -> str:
        token = match.group(1)
        if token == "ARGUMENTS":
            return whole
        index = int(token) - 1
        return parts[index] if index < len(parts) else ""

    return _PLACEHOLDER.sub(replace, body)
