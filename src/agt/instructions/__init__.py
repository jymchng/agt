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

from agt.plugins import points
from agt.utils import iso_now

logger = logging.getLogger(__name__)

__all__ = ["BASE_SYSTEM_PROMPT", "InstructionLoader"]


class SessionWorkspaceResolver(Protocol):
    """The runtime hook the prompt needs: a session's workspace path."""

    async def _resolve_session_workspace(self, session_id: str) -> str | None: ...


SECTIONS = points.declare(
    "prompt.sections",
    "filter",
    "The system prompt as an ordered dict of texts: base, agent, instructions, memory, skills "
    "(context: session_id, agent, workspace, runtime).",
)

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
IMPORT_MAX_DEPTH = 4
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
        if workspace:
            for directory in self._chain(Path(workspace)):
                for name in PROJECT_FILES:
                    files.extend(self._load(Path(directory) / name, seen, "project"))
                for name in LOCAL_FILES:
                    files.extend(self._load(Path(directory) / name, seen, "local"))
                for rule_dir in RULE_DIRS:
                    files.extend(self._load_rules(Path(directory) / rule_dir, seen))
        for raw, is_file in USER_FILES:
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
        return files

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
        if depth >= IMPORT_MAX_DEPTH:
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
        for raw in ("~/.config/agt/memory/MEMORY.md",):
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
        return out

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
        sections: dict[str, list[str]] = {"base": [BASE_SYSTEM_PROMPT]}
        # A subagent spawned from a definition runs with that definition's body
        # as its prompt; the workspace instructions still follow, unless the
        # definition asked to omit them (`omitClaudeMd`).
        definition = self._definition_for(agent, workspace)
        if definition is not None and definition.body:
            sections["agent"] = [
                f"# Agent: {definition.name}\n",
                definition.description + "\n",
                definition.body + "\n",
            ]
            if definition.omit_claude_md:
                files = []
                self.loaded = []
        if files:
            parts = sections["instructions"] = ["# Instructions\n"]
            for item in files:
                parts.append(f"## {item.path}\n{item.content}\n")
        memories = self.memory_files(workspace, agent=agent)
        self.memory = memories
        if memories:
            parts = sections["memory"] = ["# Memory\n"]
            for mem in memories:
                parts.append(f"## {mem.path} ({mem.kind})\n{mem.content}\n")
        if skills:
            parts = sections["skills"] = ["# Skills\n"]
            for skill in skills:
                parts.append(f"- {skill.get('name')}: {skill.get('description', '')}\n")
        prompt = await points.apply_async(
            SECTIONS,
            {name: "\n".join(parts) for name, parts in sections.items()},
            session_id=session_id,
            agent=agent,
            workspace=workspace,
            runtime=owner,
        )
        return "\n".join(prompt.values())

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
