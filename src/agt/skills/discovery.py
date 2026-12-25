"""Discovering skills: ``<dir>/<name>/SKILL.md`` files on disk.

A skill is a directory named after the skill with one manifest in it::

    .agt/skills/pdf/SKILL.md
    ---
    name: pdf
    description: Extract text and tables from PDF files
    when_to_use: The user asks about a PDF
    ---

    Use pdftotext for the text layer, then fall back to OCR.

The manifest is ``SKILL.md`` because that is the name Claude Code reads, and the
frontmatter is parsed by the same small parser the agent definitions and custom
commands use (:func:`agt.agents.definitions.parse_frontmatter`) — one parser,
one set of rules about what a ``key: value`` line is, rather than a second
YAML-ish dialect that disagrees with the first. The choice is deliberate: agt
has no YAML dependency and a half-YAML library would be worse than an honest
subset, and every file this loader accepts is a file Claude Code would accept
too.

Directories are searched most specific first — the workspace's own
``.agt/skills`` (then Claude Code's ``.claude/skills``, read for compatibility
the way the instruction loader already reads ``.claude/rules`` inside a
workspace), then the user's ``~/.config/agt/skills``. The home directory is
agt's own and not Claude Code's, which is the rule the agent-definition and
instruction loaders already follow: a workspace gets the compatibility
directory, a machine gets agt's. A project skill shadows a user skill of the
same name, and the shadowed file is named in :attr:`SkillSet.diagnostics` so
"my edit did nothing" has an answer.

Nothing here raises. A directory that cannot be listed, a manifest that cannot
be read, a frontmatter that cannot be parsed and a skill with no ``name`` or
``description`` all become a sentence in the diagnostics: a broken skill is
reported, never silently missing, and never stops the daemon.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from agt.agents.definitions import parse_frontmatter
from agt.plugins import points, registry
from agt.seams import limit

__all__ = [
    "MANIFEST",
    "MAX_NAME",
    "SKILL_DIRS",
    "Skill",
    "SkillSet",
    "load_skill",
    "load_skills",
]

#: The manifest's file name. A skill's directory name is only a default; the
#: ``name`` in the frontmatter is what the user types.
MANIFEST = "SKILL.md"

#: Where skills are looked for, most specific first. The order *is* the
#: precedence rule, and the second entry of each pair is what
#: ``Skill.source`` reports. ``.claude/skills`` is read *inside the workspace*
#: only: that is the compatibility directory for a project that came from
#: Claude Code, whereas a machine-level directory is agt's own — the same split
#: the agent-definition and instruction loaders make.
SKILL_DIRS: tuple[tuple[str, str], ...] = (
    (".agt/skills", "project"),
    (".claude/skills", "project"),
    ("~/.config/agt/skills", "user"),
)

SKILLS = registry("skills", {}, "Name -> Skill (or its SKILL.md text): skills a plugin provides.")
SOURCES = registry(
    "skills.sources", {}, "Name -> function(workspace) returning Skills. Asked on every read, so keep it quick."
)
DIRECTORIES = points.declare(
    "skills.directories", "filter", "Where skills are read: ((directory, source), ...), first wins (context: workspace)."
)
LOADED = points.declare(
    "skills.loaded", "filter", "The SkillSet for a workspace, files and plugins together (context: workspace)."
)

#: A name is typed after a slash and stored in a settings row, so it is kept
#: short and free of the characters that would make either ambiguous.
MAX_NAME = 128

#: The rough characters-per-token ratio ``agt.runtime.usage`` uses. It is
#: repeated here rather than imported because the runtime imports *this* module,
#: so reaching back into it would close an import cycle; and the number is a
#: deliberate rough estimate in both places, not a shared setting.
CHARS_PER_TOKEN = 4

#: Frontmatter keys this loader reads. Names use Claude Code's spelling and its
#: dash/underscore variants, because both are written in the wild.
_NAME_KEYS = ("name",)
_DESCRIPTION_KEYS = ("description",)
_WHEN_KEYS = ("when_to_use", "when-to-use")
_HINT_KEYS = ("argument-hint", "argument_hint")
_USER_KEYS = ("user-invocable", "user_invocable")
_MODEL_KEYS = ("disable-model-invocation", "disable_model_invocation")


@dataclass(frozen=True)
class Skill:
    """One discovered skill: its identity, its manifest and what it costs."""

    name: str
    description: str = ""
    #: The manifest itself (``…/pdf/SKILL.md``), for ``/skills`` and diagnostics.
    path: str = ""
    #: The package directory, which is what a later ``/<name>`` invocation reads
    #: alongside the manifest.
    directory: str = ""
    #: ``project`` or ``user``.
    source: str = ""
    #: The Markdown body: what the skill does once it is loaded.
    body: str = ""
    when_to_use: str = ""
    argument_hint: str = ""
    #: Whether a person may run ``/<name>`` (Claude Code's ``user-invocable``).
    user_invocable: bool = True
    #: Whether the model may load it from the index (``disable-model-invocation``).
    model_invocable: bool = True
    #: Estimated tokens the skill's index line costs in the system prompt. It is
    #: an estimate for the same reason every other token count in agt is: no
    #: endpoint reports what it charged (see :mod:`agt.runtime.usage`).
    tokens: int = 0
    #: Every frontmatter key as written, so nothing is silently lost.
    raw: dict = field(default_factory=dict)

    def to_row(self) -> dict:
        """The shape ``skills.list`` hands a client."""
        return {
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "directory": self.directory,
            "source": self.source,
            "when_to_use": self.when_to_use,
            "argument_hint": self.argument_hint,
            "user_invocable": self.user_invocable,
            "model_invocable": self.model_invocable,
            "tokens": self.tokens,
        }

    def index_line(self) -> str:
        """The one-line index entry a system prompt would carry for this skill."""
        return f"- {self.name}: {self.description}"


@dataclass
class SkillSet:
    """Every skill found for one workspace, plus what went wrong and where."""

    skills: dict[str, Skill] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)
    #: Every directory that was searched, in order, whether or not it exists.
    #: A client needs it to say *where* it looked when the list is empty.
    directories: list[str] = field(default_factory=list)

    def get(self, name: str) -> Skill | None:
        return self.skills.get(name)

    def names(self) -> list[str]:
        return sorted(self.skills)

    def rows(self) -> list[dict]:
        return [self.skills[name].to_row() for name in self.names()]

    def __len__(self) -> int:
        return len(self.skills)


def _first(data: dict, keys: tuple[str, ...]) -> str:
    """The first of *keys* that is present, as text.

    Spelling variants exist because people write ``when_to_use`` and
    ``when-to-use`` for the same field, and a loader that accepted only one would
    ignore half the manifests in the wild without saying so.
    """
    for key in keys:
        if key in data:
            return str(data[key]).strip()
    return ""


def _flag(data: dict, keys: tuple[str, ...], *, default: bool) -> bool:
    """A boolean frontmatter field, accepting ``false``/``no``/``off`` as false."""
    for key in keys:
        if key in data:
            value = data[key]
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() not in ("false", "no", "off", "0", "")
    return default


def _valid_name(name: str) -> str:
    """Why *name* cannot be used, or ``""`` when it can."""
    if not name:
        return "`name` is required"
    if len(name) > limit("skills.name_chars", MAX_NAME):
        return f"`name` is longer than {limit('skills.name_chars', MAX_NAME)} characters"
    if any(char.isspace() for char in name):
        return "`name` may not contain spaces"
    if "/" in name or "\\" in name:
        return "`name` may not contain a path separator"
    return ""


def load_skill(
    path: Path | str, *, source: str = "", fallback_name: str = ""
) -> tuple[Skill | None, str | None]:
    """Read one ``SKILL.md``; return ``(skill, problem)``.

    A problem is a sentence naming the file and what is wrong with it, and the
    skill is then ``None``. *fallback_name* is the directory name, used when the
    frontmatter omits ``name`` — a package directory already names the skill, so
    refusing the file would be pedantry — but a file with no description is
    refused, because the description is the only thing that tells a reader (or
    the model) what the skill is for.
    """
    manifest = Path(path)
    try:
        text = manifest.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"{manifest}: {exc}"
    except UnicodeDecodeError as exc:
        return None, f"{manifest}: not UTF-8 text ({exc.reason})"
    return parse_skill(
        text, path=str(manifest), directory=str(manifest.parent), source=source, fallback_name=fallback_name
    )


def parse_skill(
    text: str, *, path: str, directory: str = "", source: str = "", fallback_name: str = ""
) -> tuple[Skill | None, str | None]:
    """:func:`load_skill` for text that is already in hand; *path* names it in problems."""
    manifest = path
    data, body, problem = parse_frontmatter(text)
    if problem is not None:
        return None, f"{manifest}: {problem}"

    name = _first(data, _NAME_KEYS) or fallback_name.strip()
    invalid = _valid_name(name)
    if invalid:
        return None, f"{manifest}: {invalid}"
    description = _first(data, _DESCRIPTION_KEYS)
    if not description:
        return None, f"{manifest}: `description` is required"

    skill = Skill(
        name=name,
        description=description,
        path=path,
        directory=directory,
        source=source,
        body=body.strip("\n"),
        when_to_use=_first(data, _WHEN_KEYS),
        argument_hint=_first(data, _HINT_KEYS),
        user_invocable=_flag(data, _USER_KEYS, default=True),
        model_invocable=not _flag(data, _MODEL_KEYS, default=False),
        # The index line is what a prompt pays for, so it is what is counted;
        # the body is only read once the skill is actually loaded.
        tokens=(len(f"- {name}: {description}") + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN,
        raw=data,
    )
    return skill, None


def _manifest_paths(base: Path, found: SkillSet) -> list[Path]:
    """``<base>/*/SKILL.md``, in name order; a directory that will not list is reported.

    One level of subdirectories only: that is the layout Claude Code's skill
    packages use, and a deeper walk would need symlink-cycle protection for a
    structure nobody writes. Each child is entered through ``is_file()``, which
    follows a symlink to a manifest — the way the skills on this machine are
    installed — while never walking into a directory tree.
    """
    try:
        children = sorted(base.iterdir())
    except OSError as exc:
        found.diagnostics.append(f"{base}: {exc}")
        return []
    paths: list[Path] = []
    for child in children:
        if child.name.startswith("."):
            continue
        manifest = child / MANIFEST
        try:
            if manifest.is_file():
                paths.append(manifest)
        except OSError as exc:  # a dangling symlink, or a race with a delete
            found.diagnostics.append(f"{manifest}: {exc}")
    return paths


def _expand(directory: str, workspace: str | None) -> Path | None:
    """Resolve a skill directory against *workspace*.

    ``~`` is the user's home and an absolute path stands alone (which is what
    makes the user directories testable); a relative path is read under the
    workspace, so with no workspace there is no project tree to read.
    """
    if directory.startswith("~"):
        # ``~`` needs a home directory, which a WASIX app does not have. There
        # is then no user tree to read, so the directory simply does not exist.
        from agt.config.paths import expand_home

        expanded = expand_home(directory)
        return expanded if not str(expanded).startswith("~") else None
    candidate = Path(directory)
    if candidate.is_absolute():
        return candidate
    if not workspace:
        return None
    return Path(workspace) / directory


def load_skills(workspace: str | None = None) -> SkillSet:
    """Every skill for *workspace*, project shadowing user on a name clash."""
    return with_plugins(scan_skills(workspace), workspace)


def with_plugins(scanned: SkillSet, workspace: str | None) -> SkillSet:
    """*scanned* plus what plugins provide, below every file: a user's own skill wins.

    Separate from the scan so that a cached scan does not outlive a plugin.
    """
    if not (SKILLS or SOURCES or points.has("filter", LOADED)):
        return scanned
    found = SkillSet(dict(scanned.skills), list(scanned.diagnostics), list(scanned.directories))
    provided: list[Skill] = []
    for name, value in SKILLS.items():
        if isinstance(value, str):
            parsed, problem = parse_skill(value, path=f"<plugin:{name}>", source="plugin", fallback_name=name)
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
            found.diagnostics.append(f"skills source {name!r}: {exc}")
    for skill in provided:
        found.skills.setdefault(skill.name, skill)
    return points.apply(LOADED, found, workspace=workspace)


def scan_skills(workspace: str | None = None) -> SkillSet:
    """The skills on disk for *workspace*."""
    found = SkillSet()
    seen: dict[str, str] = {}
    for directory, source in points.apply(DIRECTORIES, SKILL_DIRS, workspace=workspace):
        base = _expand(directory, workspace)
        if base is None:
            continue
        found.directories.append(str(base))
        try:
            if not base.is_dir():
                continue
        except OSError:
            continue
        for manifest in _manifest_paths(base, found):
            skill, problem = load_skill(manifest, source=source, fallback_name=manifest.parent.name)
            if problem is not None:
                found.diagnostics.append(problem)
            if skill is None:
                continue
            if skill.name in seen:
                # Shadowing is not a mistake: the more specific source wins, and
                # naming the loser is the only way a user learns their edit to
                # the user-level copy has no effect.
                found.diagnostics.append(
                    f"{skill.path}: defines `{skill.name}`, shadowed by {seen[skill.name]}"
                )
                continue
            seen[skill.name] = skill.path
            found.skills[skill.name] = skill
    return found
