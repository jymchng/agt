"""Root test configuration: shared fixtures and helpers."""

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agt.config.models import AgtConfig
from agt.ipc.client import RuntimeClient
from agt.runtime.lifecycle import Runtime


async def wait_for(predicate, timeout: float = 15.0, interval: float = 0.15) -> None:
    """Poll a predicate (sync or async) until truthy or timeout."""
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


@pytest.fixture()
def runtime_config(tmp_path: Path) -> AgtConfig:
    os.environ["XDG_RUNTIME_DIR"] = str(tmp_path)
    return AgtConfig(
        runtime={
            "socket_path": tmp_path / "agt.sock",
            "database_path": tmp_path / "agt.db",
            "log_file": None,
            "log_level": "WARNING",
        },
        agents={
            "spawn_timeout": 15.0,
            "heartbeat_interval": 2.0,
            "heartbeat_timeout": 30.0,
            "restart_backoff_base": 0.05,
            "restart_backoff_max": 0.3,
            "restart_max_attempts": 3,
        },
        broker={"sweep_interval": 0.2, "default_visibility_timeout": 0.5},
    )


@pytest.fixture()
async def runtime(runtime_config: AgtConfig) -> AsyncIterator[Runtime]:
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    yield runtime
    await runtime.shutdown(grace=3.0)


@pytest.fixture()
async def client(runtime: Runtime) -> AsyncIterator[RuntimeClient]:
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    yield client
    await client.close()


@pytest.fixture()
async def tui_app(runtime: Runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot
    app.exit()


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
