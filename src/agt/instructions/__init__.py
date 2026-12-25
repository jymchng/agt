"""Instruction files and memory (WP2, MEM-01..MEM-18).

Claude Code loads a chain of instruction files (``CLAUDE.md``, ``AGENTS.md``,
rule directories) from the filesystem root down to the workspace, plus user
files and ``@`` imports (D11). agt implements the same order, with its own
file names as an equivalent for Claude Code's.

``system_prompt`` assembles the text the model sees: the base prompt, the
loaded instruction files, the memory files, and the skills index.

What a project's files name outside the project is *external* and loads only
once the user has approved it for that project (:mod:`.external`).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

from agt.instructions.external import ExternalFile, NetworkPathError, confine, follow, is_within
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
#: The project's own memory: a folder of notes, ``MEMORY.md`` first.
PROJECT_MEMORY = Path(".agt", "memory")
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


@dataclass(frozen=True)
class _Scope:
    """What the files being loaded may lead to."""

    #: The project, with links resolved.
    workspace: Path | None = None
    #: Directories whose own machine may be read, when that is a network one.
    roots: tuple[str, ...] = ()
    #: The user approved files outside the project.
    external: bool = False
    #: The user's own files: nothing they name needs approval.
    trusted: bool = False

    @classmethod
    def of(cls, workspace: str | None, home: Path | None, external: bool) -> _Scope:
        own = [path for path in (Path(workspace) if workspace else None, home) if path is not None]
        real = [path.resolve() for path in own]
        return cls(real[0] if workspace else None, tuple(str(path) for path in (*own, *real)), external)


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


@dataclass
class InstructionLoader:
    """Discovers, loads and lists instruction files for a workspace."""

    user_config_dir: Path | None = None
    read_claude_user: bool = True
    loaded: list[InstructionFile] = field(default_factory=list)
    memory: list[MemoryFile] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    #: What the last discovery found outside the project, loaded or not.
    external: list[ExternalFile] = field(default_factory=list)
    #: The runtime this loader belongs to, when there is one. It is only used to
    #: turn a ``session_id`` into a directory, which is what makes the
    #: session-scoped prompt see the session's own instructions and definitions.
    runtime: SessionWorkspaceResolver | None = None

    # ── discovery ───────────────────────────────────────────────────────────
    async def load(
        self, workspace: str | None, runtime: object | None = None, *, agent: dict | None = None
    ) -> tuple[list[InstructionFile], list[MemoryFile]]:
        """:meth:`discover` and :meth:`memory_files`, with the user's answer about external files.

        Without a runtime to ask there is no answer, and they stay out.
        """
        trust = getattr(runtime if runtime is not None else self.runtime, "trust", None)
        approved = bool(
            workspace and trust is not None and await trust.external_imports(workspace) == "approved"
        )
        files = self.discover(workspace, external=approved)
        return files, self.memory_files(workspace, agent=agent, external=approved)

    def discover(self, workspace: str | None, *, external: bool = False) -> list[InstructionFile]:
        """The files for *workspace*; those outside it only with *external*."""
        from agt.config.paths import home_or_none

        files: list[InstructionFile] = []
        seen: set[str] = set()
        self.diagnostics = []
        self.external = []
        home = home_or_none()
        homes = () if home is None else (home, home.resolve())
        scope = _Scope.of(workspace, home, external)
        trusted = replace(scope, trusted=True)
        names = self._names(workspace)
        if workspace:
            for directory in self._chain(Path(workspace)):
                for name in names["project"]:
                    files.extend(self._load(Path(directory) / name, seen, "project", scope))
                for name in names["local"]:
                    files.extend(self._load(Path(directory) / name, seen, "local", scope))
                for rule_dir in names["rules"]:
                    # ``~/.claude/rules`` on the way down to a project in the
                    # home directory: the user's own, not the project's.
                    own = directory in homes and Path(rule_dir).parts[:1] == (".claude",)
                    files.extend(
                        self._load_rules(Path(directory), rule_dir, seen, "rule", trusted if own else scope)
                    )
        for raw, is_file in names["user"]:
            from agt.config.paths import expand_home

            path = expand_home(raw)
            if str(path).startswith("~"):
                # No home directory on this host (WASIX): there are no user-level
                # instructions to read, which is a normal state, not a failure.
                continue
            if is_file:
                files.extend(self._load(path, seen, "user", trusted))
            else:
                files.extend(self._load_rules(path.parent, path.name, seen, "user", trusted))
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

    def _follow(self, path: Path, scope: _Scope) -> Path | None:
        """Where *path* leads, or None when there is nothing there to read."""
        try:
            return follow(path, scope.roots)
        except NetworkPathError as exc:
            self.diagnostics.append(f"not loaded: {exc}")
        except (OSError, ValueError):
            pass
        return None

    def _admit(self, written: str, target: Path, source: Path, scope: _Scope) -> bool:
        """Whether something a project's file or link names may be read."""
        if scope.trusted or (scope.workspace is not None and is_within(target, scope.workspace)):
            return True
        found = ExternalFile(written, str(target), str(source))
        if all(item.target != found.target for item in self.external):
            self.external.append(found)
            if not scope.external:
                self.diagnostics.append(
                    f"not loaded: {written} in {source} leads outside the project, to {target};"
                    " external imports are not approved here"
                )
        return scope.external

    def _load(self, path: Path, seen: set[str], kind: str, scope: _Scope) -> list[InstructionFile]:
        target = self._follow(path, scope)
        return [] if target is None else self._read(path, target, seen, kind, scope)

    def _read(
        self, path: Path, target: Path, seen: set[str], kind: str, scope: _Scope
    ) -> list[InstructionFile]:
        """One file, already followed from *path* to *target*, with its imports."""
        content = self._content(path, target, seen)
        if content is None:
            return []
        content = self._expand_imports(content, path, seen, 0, scope)
        return [
            InstructionFile(
                path=str(target),
                content=content,
                tokens=(len(content) + 3) // 4,
                kind=kind,
                source="claude" if path.name.startswith("CLAUDE") else "agt",
            )
        ]

    def _content(self, path: Path, target: Path, seen: set[str]) -> str | None:
        """The text at *target*, once: None for a file seen before or not readable."""
        try:
            if str(target) in seen or not target.is_file():
                return None
        except OSError:
            return None
        seen.add(str(target))
        try:
            return target.read_text(errors="replace")
        except OSError as exc:
            self.diagnostics.append(f"could not read {path}: {exc}")
            return None

    def _load_rules(
        self, directory: Path, rule_dir: str, seen: set[str], kind: str, scope: _Scope
    ) -> list[InstructionFile]:
        """The ``*.md`` files of a rules directory and of the directories in it."""
        out: list[InstructionFile] = []
        top = directory / rule_dir
        # An absolute name is a plugin's: where that directory is, is its choice.
        base = self._follow(top if Path(rule_dir).is_absolute() else directory, scope)
        if base is None:
            return out
        walked: set[Path] = set()

        def visit(path: Path, expected: Path) -> None:
            try:
                visit_one(path, expected)
            except OSError as exc:
                self.diagnostics.append(f"could not read {path}: {exc}")

        def visit_one(path: Path, expected: Path) -> None:
            """*expected* is where *path* is if no link leads elsewhere."""
            target = self._follow(path, scope)
            if target is None:
                return
            is_dir = target.is_dir()
            if not is_dir and not (path.name.endswith(".md") and target.is_file()):
                return
            if target != expected and not self._admit(str(path.relative_to(directory)), target, top, scope):
                return
            if not is_dir:
                out.extend(self._read(path, target, seen, kind, scope))
            elif target not in walked:
                walked.add(target)
                for child in sorted(target.iterdir()):
                    visit(path / child.name, target / child.name)

        visit(top, base if Path(rule_dir).is_absolute() else base / rule_dir)
        return out

    def _expand_imports(
        self, content: str, base: Path, seen: set[str], depth: int, scope: _Scope | None = None
    ) -> str:
        if depth >= limit("instructions.import_depth", IMPORT_MAX_DEPTH):
            return content
        scope = scope or _Scope()
        lines: list[str] = []
        for line in content.splitlines():
            match = _INCLUDE.match(line.strip())
            if not match:
                lines.append(line)
                continue
            try:
                path = base.parent / Path(match.group(1)).expanduser()
            except RuntimeError:  # no home directory
                continue
            target = self._follow(path, scope)
            if target is None or not _is_file(target) or not self._admit(match.group(0), target, base, scope):
                continue
            text = self._content(path, target, seen)
            if text is not None:
                lines.append(self._expand_imports(text, path, seen, depth + 1, scope))
        return "\n".join(lines)

    # ── memory ──────────────────────────────────────────────────────────────
    def memory_files(
        self, workspace: str | None, *, agent: dict | None = None, external: bool = False
    ) -> list[MemoryFile]:
        """The memory for *workspace*; what its links name outside it only with *external*."""
        from agt.config.paths import expand_home, home_or_none

        out: list[MemoryFile] = []
        scope = _Scope.of(workspace, home_or_none(), external)

        def add(path: Path, target: Path | None, kind: str) -> None:
            if target is None or not _is_file(target):
                return
            try:
                content = target.read_text(errors="replace")
            except OSError as exc:
                self.diagnostics.append(f"could not read {path}: {exc}")
                return
            out.append(MemoryFile(path=str(path), content=content, kind=kind))

        for raw in self._names(workspace)["memory"]:
            path = expand_home(raw)
            if str(path).startswith("~"):
                # No home directory (WASIX): there is no user-level memory file.
                continue
            add(path, self._follow(path, scope), "user")
        if workspace:
            root = Path(workspace)
            directory = root / PROJECT_MEMORY
            folder = self._follow(directory, scope)
            if folder is not None and folder.is_dir() and self._admit(str(PROJECT_MEMORY), folder, directory, scope):
                notes = sorted(child.name for child in folder.glob("*.md"))
                for name in sorted(notes, key=lambda name: name != "MEMORY.md"):
                    path = directory / name
                    target = self._follow(path, scope)
                    if target is None or not _is_file(target):
                        continue
                    # A plain file is where its folder is; only a link leads elsewhere.
                    if target == folder / name or self._admit(
                        str(path.relative_to(root)), target, directory, scope
                    ):
                        add(path, target, "project")
        if agent and agent.get("memory"):
            out.append(MemoryFile(path="<agent>", content=str(agent["memory"]), kind="agent"))
        return points.apply(MEMORY, out, workspace=workspace, agent=agent)

    @operation("instructions.write_memory", "Save a note: (loader, workspace, text, kind=) -> MemoryFile.")
    def write_memory(self, workspace: str | None, text: str, *, kind: str = "project") -> MemoryFile:
        """Append one note to the project (or user) memory file.

        Raises :class:`PathSafetyError` when a link takes the project's file
        out of the project.
        """
        if kind == "user" or not workspace:
            from agt.config.paths import data_dir_guard, expand_home

            target = expand_home("~/.config/agt/memory/MEMORY.md")
            if str(target).startswith("~"):
                # No home directory (WASIX): a user-level memory has nowhere to
                # live, so it goes under the data directory the platform does
                # provide rather than inventing a home.
                target = data_dir_guard() / "memory" / "MEMORY.md"
        else:
            target = Path(workspace) / PROJECT_MEMORY / "MEMORY.md"
        # Whatever the user answered: that was about reading.
        place = target if kind == "user" or not workspace else confine(workspace, target)
        place.parent.mkdir(parents=True, exist_ok=True)
        stamp = iso_now()[:10]
        with place.open("a", encoding="utf-8") as handle:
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
        files, memories = await self.load(workspace, owner, agent=agent)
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
