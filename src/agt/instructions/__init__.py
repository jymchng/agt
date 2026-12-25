"""Instruction files and memory (WP2, MEM-01..MEM-18).

Claude Code loads a chain of instruction files (``CLAUDE.md``, ``AGENTS.md``,
rule directories) from the filesystem root down to the workspace, plus user
files and ``@`` imports (D11). agt implements the same order, with its own
file names as an equivalent for Claude Code's.

``system_prompt`` assembles the text the model sees: the base prompt, the
loaded instruction files, the memory files, and the skills index.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from agt.plugins import points, registry
from agt.seams import limit, operation, wording
from agt.utils import iso_now

logger = logging.getLogger(__name__)

__all__ = ["BASE_SYSTEM_PROMPT", "InstructionLoader"]


class SessionWorkspaceResolver(Protocol):
    """The runtime hook the prompt needs: a session's workspace path."""

    async def _resolve_session_workspace(self, session_id: str) -> str | None: ...


#: The base system prompt (Claude Code's structural equivalent, agt wording).
BASE_SYSTEM_PROMPT = """\
You are agt, a terminal coding agent. You help the user with software
engineering tasks in their workspace: reading and editing files, running shell
commands, searching the codebase, and explaining what you find.

Work autonomously. Prefer doing over asking. When a task can be completed with
the tools you have, complete it and report the result. Ask the user a question
only when a decision genuinely needs them (use AskUserQuestion).

Tool use rules:
- Use Read to inspect files; use Edit for targeted changes and Write for new or
  fully rewritten files.
- Use Bash for shell commands. Prefer non-interactive forms.
- Use TodoWrite to keep a task checklist when work spans several steps.
- Keep responses concise and in the user's language.
- Never fabricate command output or file contents.

"""

#: The instruction file names agt loads at each directory level, in order.
PROJECT_FILES = ("CLAUDE.md", "AGENTS.md", ".agt/instructions.md", ".agt/AGENTS.md")
LOCAL_FILES = ("CLAUDE.local.md", ".agt/instructions.local.md")
RULE_DIRS = (".agt/rules", ".claude/rules")
USER_FILES = (
    ("~/.config/agt/instructions.md", True),
    ("~/.config/agt/AGENTS.md", True),
    ("~/.config/agt/rules", False),
)
#: The user's own memory file.
USER_MEMORY = ("~/.config/agt/memory/MEMORY.md",)
IMPORT_MAX_DEPTH = 4

SOURCES = registry(
    "instructions.sources",
    {},
    "Name -> function(workspace) returning InstructionFiles, or one text. Read for every prompt, after the files.",
)
NAMES = points.declare(
    "instructions.names",
    "filter",
    "The file names looked for, a dict of tuples: project, local, rules, user, memory (context: workspace).",
)
FILES = points.declare(
    "instructions.files", "filter", "The InstructionFiles a prompt will include, in order (context: workspace)."
)
MEMORY = points.declare(
    "instructions.memory", "filter", "The MemoryFiles a prompt will include (context: workspace, agent)."
)
SECTIONS = points.declare(
    "instructions.sections",
    "filter",
    "The system prompt as an ordered dict of name -> text: base, agent, instructions, memory, skills"
    " (context: session_id, agent, workspace, runtime). Add, reorder, change or drop sections.",
)

_INCLUDE = re.compile(r"^@([\w./~-]+)$")


@dataclass
class InstructionFile:
    path: str
    content: str
    tokens: int
    kind: str = "project"
    source: str = ""


@dataclass
class MemoryFile:
    path: str
    content: str
    kind: str = "user"  # or "project" or "agent"


@dataclass
class InstructionLoader:
    """Discovers, loads and lists instruction files for a workspace."""

    user_config_dir: Path | None = None
    read_claude_user: bool = True
    loaded: list[InstructionFile] = field(default_factory=list)
    memory: list[MemoryFile] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    #: The runtime this loader belongs to, when there is one. It is only used to
    #: turn a ``session_id`` into a directory, which is what makes the
    #: session-scoped prompt see the session's own instructions and definitions.
    runtime: SessionWorkspaceResolver | None = None

    # ── discovery ───────────────────────────────────────────────────────────
    def discover(self, workspace: str | None) -> list[InstructionFile]:
        files: list[InstructionFile] = []
        seen: set[str] = set()
        names = self._names(workspace)
        if workspace:
            for directory in self._chain(Path(workspace)):
                for name in names["project"]:
                    files.extend(self._load(Path(directory) / name, seen, "project"))
                for name in names["local"]:
                    files.extend(self._load(Path(directory) / name, seen, "local"))
                for rule_dir in names["rules"]:
                    files.extend(self._load_rules(Path(directory) / rule_dir, seen))
        for raw, is_file in names["user"]:
            from agt.config.paths import expand_home

            path = expand_home(raw)
            if str(path).startswith("~"):
                # No home directory on this host (WASIX): there are no user-level
                # instructions to read, which is a normal state, not a failure.
                continue
            if is_file:
                files.extend(self._load(path, seen, "user"))
            else:
                files.extend(self._load_rules(path, seen, kind="user"))
        for name, source in SOURCES.items():
            try:
                provided = source(workspace)
            except Exception as exc:
                self.diagnostics.append(f"instructions source {name!r}: {exc}")
                continue
            if isinstance(provided, str):
                provided = [InstructionFile(f"<{name}>", provided, (len(provided) + 3) // 4, "plugin", name)]
            files.extend(provided or ())
        return points.apply(FILES, files, workspace=workspace)

    @staticmethod
    def _names(workspace: str | None) -> dict[str, tuple]:
        names = {
            "project": PROJECT_FILES,
            "local": LOCAL_FILES,
            "rules": RULE_DIRS,
            "user": USER_FILES,
            "memory": USER_MEMORY,
        }
        return {**names, **points.apply(NAMES, dict(names), workspace=workspace)}

    @staticmethod
    def _chain(workspace: Path) -> list[Path]:
        parts = [workspace, *workspace.parents]
        return list(reversed(parts))

    def _load(self, path: Path, seen: set[str], kind: str) -> list[InstructionFile]:
        try:
            if not path.is_file():
                return []
        except OSError:
            return []
        resolved = str(path.resolve())
        if resolved in seen:
            return []
        seen.add(resolved)
        try:
            content = path.read_text(errors="replace")
        except OSError as exc:
            self.diagnostics.append(f"could not read {path}: {exc}")
            return []
        content = self._expand_imports(content, path, seen, depth=0)
        return [
            InstructionFile(
                path=resolved,
                content=content,
                tokens=(len(content) + 3) // 4,
                kind=kind,
                source="claude" if path.name.startswith("CLAUDE") else "agt",
            )
        ]

    def _load_rules(self, directory: Path, seen: set[str], kind: str = "rule") -> list[InstructionFile]:
        out: list[InstructionFile] = []
        if not directory.is_dir():
            return out
        for child in sorted(directory.glob("*.md")):
            out.extend(self._load(child, seen, kind))
        return out

    def _expand_imports(self, content: str, base: Path, seen: set[str], depth: int) -> str:
        if depth >= limit("instructions.import_depth", IMPORT_MAX_DEPTH):
            return content
        lines: list[str] = []
        for line in content.splitlines():
            match = _INCLUDE.match(line.strip())
            if not match:
                lines.append(line)
                continue
            target = Path(match.group(1)).expanduser()
            if not target.is_absolute():
                target = base.parent / target
            resolved = str(target.resolve())
            if not target.is_file() or resolved in seen:
                continue
            seen.add(resolved)
            lines.append(target.read_text(errors="replace"))
        return "\n".join(lines)

    # ── memory ──────────────────────────────────────────────────────────────
    def memory_files(self, workspace: str | None, *, agent: dict | None = None) -> list[MemoryFile]:
        out: list[MemoryFile] = []
        for raw in self._names(workspace)["memory"]:
            from agt.config.paths import expand_home

            path = expand_home(raw)
            if str(path).startswith("~"):
                # No home directory (WASIX): there is no user-level memory file.
                continue
            if path.is_file():
                out.append(MemoryFile(path=str(path), content=path.read_text(errors="replace"), kind="user"))
        if workspace:
            path = Path(workspace) / ".agt" / "memory" / "MEMORY.md"
            if path.is_file():
                out.append(
                    MemoryFile(path=str(path), content=path.read_text(errors="replace"), kind="project")
                )
        if workspace:
            for child in sorted((Path(workspace) / ".agt" / "memory").glob("*.md")):
                if child.name == "MEMORY.md":
                    continue
                out.append(
                    MemoryFile(path=str(child), content=child.read_text(errors="replace"), kind="project")
                )
        if agent and agent.get("memory"):
            out.append(MemoryFile(path="<agent>", content=str(agent["memory"]), kind="agent"))
        return points.apply(MEMORY, out, workspace=workspace, agent=agent)

    @operation("instructions.write_memory", "Save a note: (loader, workspace, text, kind=) -> MemoryFile.")
    def write_memory(self, workspace: str | None, text: str, *, kind: str = "project") -> MemoryFile:
        """Append one note to the project (or user) memory file."""
        if kind == "user" or not workspace:
            from agt.config.paths import data_dir_guard, expand_home

            target = expand_home("~/.config/agt/memory/MEMORY.md")
            if str(target).startswith("~"):
                # No home directory (WASIX): a user-level memory has nowhere to
                # live, so it goes under the data directory the platform does
                # provide rather than inventing a home.
                target = data_dir_guard() / "memory" / "MEMORY.md"
        else:
            target = Path(workspace) / ".agt" / "memory" / "MEMORY.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        stamp = iso_now()[:10]
        with target.open("a", encoding="utf-8") as handle:
            handle.write(f"\n- ({stamp}) {text.strip()}\n")
        return MemoryFile(path=str(target), content=text, kind=kind)

    # ── system prompt ───────────────────────────────────────────────────────
    async def system_prompt(
        self,
        *,
        session_id: str | None = None,
        agent: dict | None = None,
        session: dict | None = None,
        workspace: str | None = None,
        runtime: SessionWorkspaceResolver | None = None,
        skills: list[dict] | None = None,
    ) -> str:
        owner = runtime if runtime is not None else self.runtime
        if workspace is None and owner is not None and session_id:
            workspace = await owner._resolve_session_workspace(session_id)
        files = self.discover(workspace)
        self.loaded = files
        sections = {"base": wording("system.base", BASE_SYSTEM_PROMPT)}
        # A subagent spawned from a definition runs with that definition's body
        # as its prompt; the workspace instructions still follow, unless the
        # definition asked to omit them (`omitClaudeMd`).
        definition = self._definition_for(agent, workspace)
        if definition is not None and definition.body:
            sections["agent"] = "\n".join(
                (f"# Agent: {definition.name}\n", definition.description + "\n", definition.body + "\n")
            )
            if definition.omit_claude_md:
                files = []
                self.loaded = []
        if files:
            sections["instructions"] = "\n".join(
                ("# Instructions\n", *(f"## {item.path}\n{item.content}\n" for item in files))
            )
        memories = self.memory_files(workspace, agent=agent)
        self.memory = memories
        if memories:
            sections["memory"] = "\n".join(
                ("# Memory\n", *(f"## {mem.path} ({mem.kind})\n{mem.content}\n" for mem in memories))
            )
        if skills:
            sections["skills"] = "\n".join(
                ("# Skills\n", *(f"- {skill.get('name')}: {skill.get('description', '')}\n" for skill in skills))
            )
        sections = await points.apply_async(
            SECTIONS, sections, session_id=session_id, agent=agent, workspace=workspace, runtime=owner
        )
        return "\n".join(text for text in sections.values() if text)

    def _definition_for(self, agent: dict | None, workspace: str | None):
        """The definition *agent* was spawned from, when there is one.

        The agent row carries the definition's *name* (``agent.spawn``'s
        ``definition`` argument), not a path: a name survives a workspace move
        and two agents of the same type share one file.
        """
        if not agent:
            return None
        wanted = str(agent.get("definition") or agent.get("role") or "").strip()
        if not wanted:
            return None
        from agt.agents.definitions import load_definitions

        return load_definitions(workspace).get(wanted)

    def listing(self) -> list[dict]:
        rows = [
            {"path": item.path, "kind": item.kind, "tokens": item.tokens, "source": item.source}
            for item in self.loaded
        ]
        rows += [
            {"path": item.path, "kind": f"memory:{item.kind}", "tokens": (len(item.content) + 3) // 4}
            for item in self.memory
        ]
        return rows
