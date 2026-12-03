"""Git adapter: safe, argv-based subprocess calls (never shell interpolation)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from agt.exceptions import GitError

logger = logging.getLogger(__name__)


class GitAdapter:
    """Runs git commands with explicit argument lists and timeouts."""

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout

    async def run(self, *args: str, cwd: str | Path | None = None) -> tuple[int, str, str]:
        try:
            process = await asyncio.create_subprocess_exec(
                "git",
                *args,
                cwd=str(cwd) if cwd else None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.DEVNULL,
            )
        except (OSError, ValueError) as exc:
            raise GitError(f"cannot execute git: {exc}") from exc
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=self.timeout)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise GitError(f"git {args[0] if args else ''} timed out after {self.timeout}s") from None
        return (
            process.returncode or 0,
            stdout.decode(errors="replace"),
            stderr.decode(errors="replace"),
        )

    async def check(self, *args: str, cwd: str | Path | None = None) -> str:
        """Run git and raise GitError on non-zero exit; returns stdout."""
        code, out, err = await self.run(*args, cwd=cwd)
        if code != 0:
            raise GitError(f"git {args[0]} failed ({code}): {err.strip() or out.strip()}")
        return out

    async def is_repository(self, path: str | Path) -> bool:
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
        args = ["diff", f"-U{context}", "--no-color"]
        if staged:
            args.append("--cached")
        return await self.check(*args, cwd=path)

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

    async def commit_all(self, path: str | Path, message: str, author: str | None = None) -> str:
        await self.check("add", "-A", cwd=path)
        args = ["commit", "-m", message]
        if author:
            args += ["--author", author]
        out = await self.check(*args, cwd=path)
        return out.strip()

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
