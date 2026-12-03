"""Shared helper functions (fixtures live in tests/conftest.py)."""

from __future__ import annotations

from pathlib import Path


def make_git_workspace(tmp_path: Path) -> Path:
    """Create a minimal git repository for workspace tests."""
    import subprocess

    repo = tmp_path / "project"
    repo.mkdir(exist_ok=True)

    def run(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    run("init", "-q")
    run("config", "user.email", "test@agt.local")
    run("config", "user.name", "agt test")
    (repo / "README.md").write_text("demo\n")
    run("add", "-A")
    run("commit", "-q", "-m", "init")
    return repo


async def wait_for(predicate, timeout: float = 15.0, interval: float = 0.15) -> None:
    """Poll a predicate (sync or async) until truthy or timeout."""
    import asyncio

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        result = predicate()
        if asyncio.iscoroutine(result) or asyncio.isfuture(result):
            result = await result
        if result:
            return
        if loop.time() > deadline:
            raise TimeoutError("condition not met in time")
        await asyncio.sleep(interval)
