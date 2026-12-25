"""Git adapter: safe, argv-based subprocess calls (never shell interpolation).

``diff`` reports *all* uncommitted work, which means it has to add one thing
git's own ``git diff`` cannot: a file git has never seen. ``git diff`` compares
the index and the worktree, and an untracked file is in neither, so ``/diff``
used to show nothing at all for a file an agent had just created (STANCE-08,
Claude Code synthesises the addition instead). The synthesis is git's own
``git diff --no-index -- /dev/null <path>`` output — ``new file mode``, a
``@@ -0,0 +1,N @@`` hunk, every line ``+``-prefixed, ``Binary files … differ``
for a binary, the real mode for an executable or a symlink — rather than a
hand-built imitation, so the shape matches every other file in the diff, modes
and no-newline notes included. Only two things are agt's own: the byte cap
(:data:`MAX_DIFF_BYTES`, so a huge generated file cannot make a reply undeliverable)
and the ``untracked`` flag per file, which is what lets a renderer badge it.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from agt.exceptions import GitError
from agt.seams import limit, operation

logger = logging.getLogger(__name__)

#: The most diff bytes one reply may carry. The IPC frame limit is a megabyte
#: (``BrokerSection.max_message_size``), and a diff that overruns it is not a
#: reply at all — the client would see a protocol error instead of a change.
#: So the diff is cut, and *says* it was cut (:attr:`DiffResult.truncated`),
#: rather than being silently huge.
MAX_DIFF_BYTES = 512_000

#: How many untracked files one diff may synthesise. A checkout with 40 000
#: build artefacts would otherwise turn every ``/diff`` into a megabyte of
#: ``+`` lines; the rest are counted and reported, never dropped silently.
MAX_UNTRACKED_FILES = 200


@dataclass
class DiffFile:
    """One file in a diff: its path, whether git has it, and whether it is text."""

    path: str
    untracked: bool = False
    binary: bool = False

    def to_dict(self) -> dict:
        return {"path": self.path, "untracked": self.untracked, "binary": self.binary}


@dataclass
class DiffResult:
    """The structured diff ``workspace.diff`` returns.

    ``diff`` is the unified diff text, which is what a renderer draws; ``files``
    is the per-file list a renderer needs to *badge* a file (``untracked``) and
    that a client needs to count changes without parsing the text. ``truncated``
    and ``untracked_omitted`` are present so a client can say what is missing
    instead of believing it has seen everything.
    """

    diff: str = ""
    files: list[DiffFile] = field(default_factory=list)
    staged: bool = False
    truncated: bool = False
    untracked_omitted: int = 0

    @property
    def empty(self) -> bool:
        return not self.diff.strip()

    def to_dict(self) -> dict:
        return {
            "diff": self.diff,
            "files": [file.to_dict() for file in self.files],
            "staged": self.staged,
            "truncated": self.truncated,
            "untracked_omitted": self.untracked_omitted,
            "empty": self.empty,
        }


def _mentions_file(diff: str, name: str) -> bool:
    """Whether *diff* still carries a block for *name* (a cut may remove one)."""
    return any(
        line.startswith("diff --git ") and line.endswith(f" b/{name}")
        for line in diff.splitlines()
    )


class GitAdapter:
    """Runs git commands with explicit argument lists and timeouts.

    ``git`` is an *optional* host capability. A WASIX image ships no ``git``
    binary (measured on the Wasmer Python package: ``shutil.which("git")`` is
    ``None``), and while a workspace can still be registered, read from and
    written to, there is no repository to ask about. :meth:`is_repository`
    therefore answers ``False`` when the binary is absent instead of raising:
    a caller deciding "should I make a worktree?" wants a no, not an error that
    aborts the whole ``session.create``. Commands a *user* asked for still
    raise (:class:`GitError`), because silently answering "no changes" to
    ``/diff`` would be a fabricated result.
    """

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout

    @staticmethod
    def available() -> bool:
        """Whether a ``git`` executable exists on this host at all."""
        return shutil.which("git") is not None

    @operation(
        "git.run", "Every git command of the workspace layer: (adapter, *args, cwd=) -> (code, stdout, stderr)."
    )
    async def run(self, *args: str, cwd: str | Path | None = None) -> tuple[int, str, str]:
        from agt.processes.backend import spawn

        if not self.available():
            # Checked first, so the failure is the same on every backend: the
            # thread backend's Popen raises FileNotFoundError, the asyncio one
            # raises its own OSError, and neither message says which command.
            raise GitError(f"cannot execute git: no git executable on this host (command: {args[:1]})")
        try:
            # Through the process backend: a WASIX host has no asyncio pipe
            # transports, so git would otherwise be unable to run at all.
            process = await spawn(
                ["git", *args],
                cwd=str(cwd) if cwd else None,
                new_session=False,
            )
        except (OSError, ValueError) as exc:
            raise GitError(f"cannot execute git: {exc}") from exc
        assert process.stdout is not None and process.stderr is not None
        try:
            _code, out_bytes, err_bytes = await asyncio.wait_for(
                asyncio.gather(
                    process.wait(), process.stdout.read(), process.stderr.read()
                ),
                timeout=self.timeout,
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            raise GitError(f"git {args[0] if args else ''} timed out after {self.timeout}s") from None
        return (
            process.returncode or 0,
            out_bytes.decode(errors="replace"),
            err_bytes.decode(errors="replace"),
        )

    async def check(self, *args: str, cwd: str | Path | None = None) -> str:
        """Run git and raise GitError on non-zero exit; returns stdout."""
        code, out, err = await self.run(*args, cwd=cwd)
        if code != 0:
            raise GitError(f"git {args[0]} failed ({code}): {err.strip() or out.strip()}")
        return out

    async def is_repository(self, path: str | Path) -> bool:
        if not self.available():
            logger.info("git is not installed on this host; %s has no repository", path)
            return False
        code, _, _ = await self.run("rev-parse", "--is-inside-work-tree", cwd=path)
        return code == 0

    async def repository_root(self, path: str | Path) -> str | None:
        code, out, _ = await self.run("rev-parse", "--show-toplevel", cwd=path)
        return out.strip() if code == 0 else None

    async def current_branch(self, path: str | Path) -> str | None:
        code, out, _ = await self.run("branch", "--show-current", cwd=path)
        return out.strip() if code == 0 and out.strip() else None

    async def status(self, path: str | Path) -> dict:
        """Porcelain status parsed into a structured dict."""
        out = await self.check("status", "--porcelain=v1", "--branch", cwd=path)
        lines = out.splitlines()
        branch = ""
        changes: list[dict] = []
        for line in lines:
            if line.startswith("## "):
                branch = line[3:].split("...")[0].strip("[] ")
                continue
            if not line.strip():
                continue
            state, filename = line[:2], line[3:].strip()
            changes.append({"state": state, "file": filename, "staged": state[0] != " "})
        return {"branch": branch, "changes": changes, "clean": not changes}

    async def changed_files(self, path: str | Path) -> list[str]:
        status = await self.status(path)
        return [c["file"] for c in status["changes"]]

    async def diff(self, path: str | Path, *, staged: bool = False, context: int = 3) -> str:
        """The unified diff text for *path*, untracked files included (STANCE-08).

        A plain string for callers that only draw the text; use
        :meth:`diff_files` when the per-file ``untracked`` flags are needed,
        which is what ``workspace.diff`` returns and what a renderer badges
        from.
        """
        return (await self.diff_files(path, staged=staged, context=context)).diff

    @operation("git.diff", "(adapter, path, staged=, context=, ...) -> DiffResult.")
    async def diff_files(
        self,
        path: str | Path,
        *,
        staged: bool = False,
        context: int = 3,
        max_bytes: int | None = None,
        max_untracked: int | None = None,
    ) -> DiffResult:
        """Tracked changes from ``git diff`` plus a synthesised diff per untracked file.

        ``staged`` keeps its exact old meaning (``git diff --cached``): a staged
        diff is what is *in the index*, and an untracked file is by definition
        not in the index, so ``staged=True`` returns git's own output untouched.
        Deleting, renaming and a partially staged file all keep working because
        the tracked half is still git's own ``git diff``; nothing is added to it
        except the untracked files, which is what the row asks for.
        """
        if max_bytes is None:
            max_bytes = limit("workspace.diff_bytes", MAX_DIFF_BYTES)
        if max_untracked is None:
            max_untracked = limit("workspace.untracked_files", MAX_UNTRACKED_FILES)
        args = ["diff", f"-U{context}", "--no-color"]
        if staged:
            args.append("--cached")
        tracked = await self._git_check_owned("diff", *args[1:], cwd=path)
        files = await self._numstat_files(path, staged=staged)
        blocks: list[str] = [tracked.rstrip("\n")] if tracked.strip() else []
        omitted = 0
        if not staged:
            untracked = await self.untracked_files(path)
            omitted = max(0, len(untracked) - max(0, max_untracked))
            for name in untracked[: max(0, max_untracked)]:
                block, file = await self._untracked_block(path, name, context=context)
                if not block:
                    continue
                files.append(file)
                blocks.append(block.rstrip("\n"))
        result = DiffResult(diff="\n".join(blocks) + ("\n" if blocks else ""), staged=staged)
        result.untracked_omitted = omitted
        result.files = files
        return self._cap(result, max_bytes)

    async def untracked_files(self, path: str | Path) -> list[str]:
        """Untracked, non-ignored paths under the repository, root-relative.

        Run from the repository root, because ``git diff`` is: a workspace can be
        a subdirectory of its repository, and ``git diff`` run there reports the
        *whole* repository, so an untracked listing scoped to the subdirectory
        would hide exactly the files beside the ones the diff shows. ``--full-name``
        and the root cwd together are what make every path in the reply share
        ``git diff``'s base.
        """
        root = await self.repository_root(path)
        if not root:
            # Not a repository: there is nothing to synthesise, and the tracked
            # diff has already reported git's own complaint.
            return []
        code, out, _ = await self.run(
            "-c", "core.quotepath=false",
            "ls-files", "--others", "--exclude-standard", "--full-name", "-z",
            cwd=root,
        )
        if code != 0:
            return []
        # ``ls-files`` lists a collapsed directory as one name with a trailing
        # slash; that is a directory, not a file whose addition can be drawn.
        return sorted(name for name in out.split("\0") if name and not name.endswith("/"))

    async def _untracked_block(
        self, path: str | Path, name: str, *, context: int
    ) -> tuple[str, DiffFile]:
        """``(unified diff text, file)`` for one untracked path.

        ``git diff --no-index -- /dev/null <path>`` *is* the addition diff, and
        running it is what keeps agt honest: git writes the ``new file mode``
        (``100755`` for an executable, ``120000`` for a symlink), the
        ``@@ -0,0 +1,N @@`` hunk, the ``\\ No newline at end of file`` note, and
        ``Binary files /dev/null and b/<path> differ`` for a file it considers
        binary — so a synthesised file is shaped exactly like the tracked files
        beside it, and a binary is never dumped as text. ``--no-index`` exits 1
        whenever the two sides differ, which against ``/dev/null`` is always, so
        a non-zero exit is the expected answer here; only an empty answer is
        treated as nothing to say.
        """
        file = DiffFile(path=name, untracked=True)
        root = await self.repository_root(path)
        if not root:
            return "", file
        absolute = Path(root) / name
        if not absolute.exists() and not absolute.is_symlink():
            # ``ls-files`` is a snapshot: the file can be gone by the time it is
            # read. Say nothing rather than claiming a change that is not there.
            logger.debug("untracked file %s vanished before its diff", name)
            return "", file
        # Run from the repository root with the root-relative *name*, so the
        # header lines come out already labelled ``a/<name>``/``b/<name>`` —
        # the same base ``git diff`` uses two commands above. An absolute path
        # here would print an absolute one in the header.
        code, out, err = await self.run(
            "-c", "core.quotepath=false",
            "diff", "--no-index", f"-U{context}", "--no-color", "--", "/dev/null", name,
            cwd=root,
        )
        if not out.strip():
            logger.debug("untracked diff for %s produced nothing (exit %s): %s", name, code, err.strip())
            return "", file
        file.binary = any(line.startswith("Binary files ") for line in out.splitlines())
        return out, file

    async def _numstat_files(self, path: str | Path, *, staged: bool) -> list[DiffFile]:
        """The tracked files of a diff, from ``git diff --numstat -z``.

        Parsing ``diff --git`` headers would mean unquoting git's canonical
        path escapes; ``--numstat`` names each file in a NUL-separated record
        and reports a binary as ``-\\t-\\t<path>``, which is git's own answer
        rather than agt guessing from bytes.
        """
        args = ["diff", "--numstat", "-z"]
        if staged:
            args.append("--cached")
        out = await self._git_check_owned("diff", *args[1:], cwd=path)
        files: list[DiffFile] = []
        fields = out.split("\0")
        index = 0
        while index < len(fields):
            record = fields[index]
            index += 1
            if not record.strip():
                continue
            parts = record.split("\t")
            if len(parts) < 3:
                continue
            added, removed, name = parts[0], parts[1], parts[2]
            if not name and index + 1 <= len(fields):
                # A rename: the new name is the second of the two records that
                # follow, so the diff is listed under the path it now has.
                name = fields[index + 1] if index + 1 < len(fields) else ""
                index += 2
            if name:
                files.append(DiffFile(path=name, binary=added == "-" and removed == "-"))
        return files

    async def _git_check_owned(self, command: str, *args: str, cwd: str | Path | None = None) -> str:
        """``git <command> <args>`` with paths left unquoted; raises on failure."""
        code, out, err = await self.run("-c", "core.quotepath=false", command, *args, cwd=cwd)
        if code != 0:
            raise GitError(f"git {command} failed ({code}): {err.strip() or out.strip()}")
        return out

    def _cap(self, result: DiffResult, max_bytes: int) -> DiffResult:
        """Cut *result* to *max_bytes*, saying so rather than silently shrinking."""
        encoded = result.diff.encode("utf-8", "replace")
        if max_bytes <= 0 or len(encoded) <= max_bytes:
            return result
        kept = encoded[:max_bytes].decode("utf-8", "replace")
        # Cut at a line boundary: half a ``+`` line is not a line of the file.
        result.diff = kept.rsplit("\n", 1)[0] + "\n"
        result.truncated = True
        # A file whose block did not survive the cut must not be listed as if it
        # had, so the per-file list stays a description of the text returned.
        result.files = [file for file in result.files if _mentions_file(result.diff, file.path)]
        return result

    async def log(self, path: str | Path, limit: int = 20) -> list[dict]:
        out = await self.check(
            "log", f"-{limit}", "--pretty=format:%H%x1f%h%x1f%an%x1f%at%x1f%s", cwd=path
        )
        entries: list[dict] = []
        for line in out.splitlines():
            parts = line.split("\x1f")
            if len(parts) == 5:
                entries.append(
                    {
                        "hash": parts[1],
                        "full_hash": parts[0],
                        "author": parts[2],
                        "timestamp": int(parts[3]),
                        "subject": parts[4],
                    }
                )
        return entries

    async def worktree_list(self, repo_root: str | Path) -> list[dict]:
        out = await self.check("worktree", "list", "--porcelain", cwd=repo_root)
        worktrees: list[dict] = []
        current: dict = {}
        for line in out.splitlines():
            if line.startswith("worktree "):
                if current:
                    worktrees.append(current)
                current = {"path": line[len("worktree ") :]}
            elif line.startswith("HEAD "):
                current["head"] = line[len("HEAD ") :]
            elif line.startswith("branch "):
                current["branch"] = line[len("branch ") :].replace("refs/heads/", "")
            elif line.startswith("bare"):
                current["bare"] = True
            elif line.startswith("detached"):
                current["detached"] = True
        if current:
            worktrees.append(current)
        return worktrees

    async def worktree_add(self, repo_root: str | Path, path: str | Path, branch: str | None) -> None:
        args = ["worktree", "add"]
        if branch:
            args += ["-b", branch]
        args.append(str(path))
        await self.check(*args, cwd=repo_root)

    async def worktree_remove(self, path: str | Path, *, force: bool = True) -> None:
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(path))
        code, out, err = await self.run(*args, cwd=path)
        if code != 0:
            logger.debug("worktree remove reported: %s", (err or out).strip())

    @operation("git.commit", "(adapter, path, message, author) -> output.")
    async def commit_all(self, path: str | Path, message: str, author: str | None = None) -> str:
        await self.check("add", "-A", cwd=path)
        args = ["commit", "-m", message]
        if author:
            args += ["--author", author]
        out = await self.check(*args, cwd=path)
        return out.strip()

    @operation("git.merge", "(adapter, repo_root, branch, into=) -> {merged, conflicts}.")
    async def merge_branch(self, repo_root: str | Path, branch: str, *, into: str | None = None) -> dict:
        """Merge ``branch``; returns conflict information instead of raising."""
        if into:
            await self.check("checkout", into, cwd=repo_root)
        code, out, err = await self.run("merge", "--no-edit", branch, cwd=repo_root)
        if code == 0:
            return {"merged": True, "conflicts": []}
        conflicts: list[str] = []
        for line in (err + out).splitlines():
            if line.startswith("CONFLICT"):
                conflicts.append(line)
        return {"merged": False, "conflicts": conflicts, "output": (err or out).strip()}

    async def default_branch(self, repo_root: str | Path) -> str:
        code, out, _ = await self.run(
            "symbolic-ref", "--short", "HEAD", cwd=repo_root
        )
        if code == 0 and out.strip():
            return out.strip()
        return "main"
