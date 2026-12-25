"""Workspace file listing: the data behind the ``@`` mention popup (COMP-17).

Claude Code's ``@`` menu lists files and directories of the workspace, marked
``+``, and the list has to come from somewhere authoritative. In agt that is the
daemon: a client does not walk the filesystem itself, because the daemon may be
remote and because the session's workspace root (and its ``.gitignore``) is a
daemon fact (ARCH-01/02).

Three rules shape this module, and each is a way the naive walk goes wrong:

* **Bounded.** A checkout with a million files must not stall the keystroke that
  opened the popup, and it must not be shipped down a socket in one frame. The
  listing therefore stops at :data:`MAX_ENTRIES` entries and :data:`MAX_DEPTH`
  path segments and reports ``truncated`` so the client can say so instead of
  silently showing a partial tree as if it were complete.
* **``.gitignore``-aware.** Inside a git repository the listing is
  ``git ls-files -co --exclude-standard`` — the fast, correct answer: tracked
  files plus untracked-but-not-ignored ones. Outside a repository (or when git
  is unavailable) :func:`walk_entries` walks, applying the ``.gitignore`` files
  it meets on the way. ``honour_gitignore=False`` is the escape hatch for a
  workspace whose ignore rules hide files the user wants to mention.
* **Confined to the root.** Nothing outside the workspace root is ever listed:
  paths are built by joining names to the root, symlinked directories are not
  descended into (a link to ``/`` would otherwise make the listing unbounded and
  the assistant's view of "the workspace" a lie), and every entry is a
  root-relative POSIX path, never an absolute one.

Directories are offered as well as files, with ``kind == "dir"``, because
``@src/`` is how a user narrows the list — and because Tab on a directory in the
menu descends into it (``tui-design.md`` §5.4).
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from agt.plugins import points
from agt.seams import limit, operation

__all__ = [
    "MAX_DEPTH",
    "MAX_ENTRIES",
    "SKIP_DIRS",
    "ListingEntry",
    "collect",
    "derive_directories",
    "git_entries",
    "walk_entries",
]

logger = logging.getLogger(__name__)

#: How many entries one listing may contain. The popup only ever shows a page,
#: but the *matcher* needs the whole (bounded) list to fuzzy-match against, so
#: the cap has to be generous enough to be useful and small enough to ship.
MAX_ENTRIES = 5000
#: How deep a path may go before the walk stops descending. Deep enough for
#: ``src/agt/tui/components/composer.py``, shallow enough not to crawl into a
#: vendored tree five levels down.
MAX_DEPTH = 12
#: How long ``git ls-files`` may take before the walk takes over.
GIT_TIMEOUT = 5.0
#: Directories never walked: generated, huge, or private, and never what a user
#: meant to mention.
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        ".sxh-worktrees",
        ".agt-worktrees",
        ".tox",
        ".nox",
        "dist",
        "build",
        ".idea",
        ".vscode",
    }
)
#: Hidden directories are skipped (except this one, which holds the session's own
#: agent definitions and commands) but hidden *files* are kept: ``.gitignore``
#: and ``.env.example`` are things a user mentions.
ALLOWED_HIDDEN_DIRS = frozenset({".agt"})


SKIPPED = points.declare(
    "workspace.skip_dirs", "filter", "Directory names never listed (a set of names, asked once per listing)."
)
SHOWN = points.declare(
    "workspace.hidden_dirs", "filter", "Dot-directories that are listed all the same (a set, asked once per listing)."
)


@dataclass(frozen=True)
class ListingEntry:
    """One row of the listing: a root-relative POSIX path and what it is."""

    path: str
    kind: str = "file"  # "file" | "dir"
    size: int | None = None

    def to_dict(self) -> dict:
        row: dict = {"path": self.path, "kind": self.kind}
        if self.size is not None:
            row["size"] = self.size
        return row


# ── gitignore ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Rule:
    pattern: str
    regex: re.Pattern[str]
    negated: bool
    dir_only: bool
    anchored: bool
    #: Directory the rule was read from, root-relative, with a trailing ``/``
    #: (empty for the root ``.gitignore``).
    base: str


def _translate(pattern: str) -> re.Pattern[str]:
    """A gitignore glob as a regex over a root-relative path.

    ``**`` crosses ``/``, ``*`` and ``?`` do not — the two differences from
    :mod:`fnmatch` that matter, since ``sub/*.pyc`` must not match
    ``sub/deep/x.pyc``.
    """
    out: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            if pattern.startswith("**", index):
                index += 2
                if pattern.startswith("/", index):
                    out.append("(?:.*/)?")
                    index += 1
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[":
            end = pattern.find("]", index + 1)
            if end == -1:
                out.append(re.escape(char))
            else:
                out.append(pattern[index : end + 1])
                index = end
        else:
            out.append(re.escape(char))
        index += 1
    return re.compile("".join(out) + r"\Z")


def _compile(line: str, base: str) -> _Rule | None:
    text = line.rstrip("\r")
    if not text.strip() or text.lstrip().startswith("#"):
        return None
    text = text.strip()
    negated = False
    if text.startswith("!"):
        negated, text = True, text[1:]
    elif text.startswith("\\!") or text.startswith("\\#"):
        text = text[1:]
    dir_only = text.endswith("/")
    text = text.rstrip("/")
    if not text:
        return None
    anchored = text.startswith("/") or "/" in text
    text = text.lstrip("/")
    try:
        regex = _translate(text)
    except re.error:  # pragma: no cover - a pathological bracket expression
        return None
    return _Rule(text, regex, negated, dir_only, anchored, base)


def _read_rules(directory: Path, base: str) -> list[_Rule]:
    """The rules in ``directory/.gitignore``, anchored to their own directory."""
    try:
        text = (directory / ".gitignore").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rules: list[_Rule] = []
    for line in text.splitlines():
        rule = _compile(line, base)
        if rule is not None:
            rules.append(rule)
    return rules


def _rule_matches(rule: _Rule, rel: str, is_dir: bool) -> bool:
    """Whether *rule* matches the root-relative path *rel*."""
    sub = rel[len(rule.base) :] if rule.base else rel
    if not sub:
        return False
    parts = sub.split("/")
    if rule.anchored:
        if rule.regex.match(sub):
            # A directory rule matches the directory and everything under it.
            return True
        if rule.dir_only:
            for index in range(1, len(parts)):
                if rule.regex.match("/".join(parts[:index])):
                    return True
        return False
    # An unanchored rule matches a name at any depth.
    names = parts[:-1] if not is_dir else parts
    if rule.dir_only:
        return any(rule.regex.match(name) for name in names)
    # ``*.log`` also ignores everything inside a matched directory, so a file
    # rule is tested against the file name and against every ancestor.
    return any(rule.regex.match(name) for name in parts) or any(
        rule.regex.match(part) for part in parts[:-1]
    )


def is_ignored(rules: list[_Rule], rel: str, is_dir: bool) -> bool:
    """Whether *rel* is ignored, with the last matching rule winning."""
    ignored = False
    for rule in rules:
        if _rule_matches(rule, rel, is_dir):
            ignored = not rule.negated
    return ignored


def _prefilter(needle: str, path: str) -> bool:
    """Whether *path* survives the daemon's cheap pre-filter for *needle*."""
    folded = path.casefold()
    if needle in folded:
        return True
    cursor = 0
    for char in needle:
        found = folded.find(char, cursor)
        if found < 0:
            return False
        cursor = found + 1
    return True


# ── sources ──────────────────────────────────────────────────────────────────


def _is_repository(root: Path) -> bool:
    return (root / ".git").exists()


def git_entries(
    root: Path | str,
    *,
    max_entries: int | None = None,
    max_depth: int | None = None,
) -> list[ListingEntry] | None:
    """``git ls-files`` inside *root*, or ``None`` when that is not possible.

    ``--cached`` keeps tracked files (which ``.gitignore`` must not hide: a
    tracked ``dist/`` artifact is still in the repository) and
    ``--others --exclude-standard`` adds the untracked-but-not-ignored ones —
    exactly Claude Code's ``git ls-files -co --exclude-standard``.
    """
    max_entries = limit("workspace.listing_entries", MAX_ENTRIES) if max_entries is None else max_entries
    max_depth = limit("workspace.listing_depth", MAX_DEPTH) if max_depth is None else max_depth
    root = Path(root)
    if not _is_repository(root):
        return None
    try:
        completed = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ],
            capture_output=True,
            timeout=limit("workspace.git_listing_seconds", GIT_TIMEOUT),
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # git missing or hung
        logger.debug("git ls-files failed in %s: %s", root, exc)
        return None
    if completed.returncode != 0:
        logger.debug("git ls-files exited %s in %s", completed.returncode, root)
        return None
    skipped = points.apply(SKIPPED, SKIP_DIRS)
    names = [name for name in completed.stdout.decode("utf-8", "replace").split("\0") if name]
    entries: list[ListingEntry] = []
    for name in names:
        if len(entries) >= max_entries:
            break
        parts = name.split("/")
        if len(parts) > max_depth:
            continue
        if any(part in skipped for part in parts[:-1]):
            continue
        entries.append(ListingEntry(name))
    return entries


def walk_entries(
    root: Path | str,
    *,
    honour_gitignore: bool = True,
    max_entries: int | None = None,
    max_depth: int | None = None,
) -> list[ListingEntry]:
    """Walk *root* ourselves: files and directories, bounded and ignored-aware.

    Used outside a git repository, and when ``git ls-files`` could not answer.
    Symlinked directories are recorded but never entered, so the walk cannot
    leave the workspace.
    """
    max_entries = limit("workspace.listing_entries", MAX_ENTRIES) if max_entries is None else max_entries
    max_depth = limit("workspace.listing_depth", MAX_DEPTH) if max_depth is None else max_depth
    root = Path(root)
    skipped = points.apply(SKIPPED, SKIP_DIRS)
    shown = points.apply(SHOWN, ALLOWED_HIDDEN_DIRS)
    found: list[ListingEntry] = []
    # (directory, root-relative prefix with trailing slash, depth, rule stack)
    stack: list[tuple[Path, str, int, list[_Rule]]] = [(root, "", 0, [])]
    seen: set[str] = set()
    while stack and len(found) < max_entries:
        directory, prefix, depth, rules = stack.pop()
        real = str(directory)
        if real in seen:  # a symlink loop
            continue
        seen.add(real)
        if honour_gitignore:
            rules = [*rules, *_read_rules(directory, prefix)]
        try:
            children = sorted(directory.iterdir(), key=lambda path: path.name)
        except OSError:
            continue
        for entry in children:
            if len(found) >= max_entries:
                break
            name = entry.name
            rel = f"{prefix}{name}"
            try:
                is_dir = entry.is_dir()
            except OSError:
                continue
            if honour_gitignore and is_ignored(rules, rel, is_dir):
                continue
            if is_dir:
                if name in skipped:
                    continue
                if name.startswith(".") and name not in shown:
                    continue
                found.append(ListingEntry(rel, "dir"))
                if depth + 1 < max_depth and not entry.is_symlink():
                    stack.append((entry, f"{rel}/", depth + 1, rules))
                continue
            if not entry.is_file():
                continue
            found.append(ListingEntry(rel))
    return found


def derive_directories(entries: list[ListingEntry], *, max_depth: int | None = None) -> list[ListingEntry]:
    """Every directory implied by *entries*, so a listing can offer ``src/``.

    Cheap and ignore-correct: a directory is offerable exactly when something
    under it survived the listing, which is what a user means by "the files in
    it".
    """
    max_depth = limit("workspace.listing_depth", MAX_DEPTH) if max_depth is None else max_depth
    known = {entry.path for entry in entries if entry.kind == "dir"}
    derived: dict[str, ListingEntry] = {}
    for entry in entries:
        parts = entry.path.split("/")
        for index in range(1, min(len(parts), max_depth)):
            parent = "/".join(parts[:index])
            if parent in known or parent in derived:
                continue
            derived[parent] = ListingEntry(parent, "dir")
    return sorted(derived.values(), key=lambda item: item.path)


@operation(
    "workspace.files", "The files @ offers: (root, honour_gitignore=, include_dirs=, max_entries=, query=) -> listing."
)
def collect(
    root: Path | str,
    *,
    honour_gitignore: bool = True,
    include_dirs: bool = True,
    max_entries: int | None = None,
    max_depth: int | None = None,
    query: str = "",
) -> dict:
    """The bounded listing of *root*: files (and directories) as a wire dict.

    The return value is what ``workspace.files`` answers with:
    ``{root, entries: [{path, kind, size?}], truncated, source, ignored}``.
    ``source`` names where the list came from (``git``, ``walk`` or ``none``) so
    a surprising list can be explained rather than guessed at.
    """
    max_entries = limit("workspace.listing_entries", MAX_ENTRIES) if max_entries is None else max_entries
    max_depth = limit("workspace.listing_depth", MAX_DEPTH) if max_depth is None else max_depth
    path = Path(root)
    source = "none"
    rows: list[ListingEntry] = []
    if path.is_dir():
        # ``git ls-files --exclude-standard`` *is* the gitignore-aware answer, so
        # it can only serve the call that wants ignore rules honoured. A caller
        # that turned them off gets the walk, which does not consult git at all.
        git_rows = (
            git_entries(path, max_entries=max_entries, max_depth=max_depth)
            if honour_gitignore
            else None
        )
        if git_rows is not None:
            source = "git"
            rows = git_rows
        else:
            source = "walk"
            rows = walk_entries(
                path,
                honour_gitignore=honour_gitignore,
                max_entries=max_entries,
                max_depth=max_depth,
            )
    truncated = len(rows) >= max_entries
    if query:
        # A cheap server-side pre-filter for a huge tree. The *ranking* lives in
        # the client (``agt.tui.file_mentions``), which owns the popup; this only
        # keeps the frame small. It must therefore never hide a row the client
        # would have matched: a substring hit and a subsequence hit are both
        # kept, because ``@cmpsr`` (subsequence) is a legitimate query.
        needle = query.casefold().strip("/")
        rows = [entry for entry in rows if _prefilter(needle, entry.path)]
    if include_dirs:
        directories = derive_directories(rows, max_depth=max_depth)
        if source == "git":
            directories = [*directories, *[r for r in rows if r.kind == "dir"]]
            rows = [row for row in rows if row.kind != "dir"]
        rows = [*directories, *rows]
    else:
        rows = [row for row in rows if row.kind != "dir"]
    if len(rows) > max_entries:
        truncated = True
        rows = rows[:max_entries]
    rows.sort(key=lambda entry: entry.path)
    return {
        "root": str(path),
        "entries": [entry.to_dict() for entry in rows],
        "truncated": truncated,
        "source": source,
        "ignored": honour_gitignore,
    }
