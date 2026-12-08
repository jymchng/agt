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


@pytest.fixture(autouse=True)
def _never_touch_the_real_data_directory(tmp_path_factory, monkeypatch):
    """Keep every test out of the user's real ``~/.local/share/agt``.

    A test that resolves :func:`agt.auth.credentials.session_path` or
    :func:`agt.config.paths.data_dir` without overriding ``XDG_DATA_HOME`` used
    to reach the credential, the database and the log of the person running the
    suite. That was not hypothetical: the full suite deleted a real signed-in
    ChatGPT session, because ``agt logout`` in a test wrote to the live path.

    ``XDG_RUNTIME_DIR`` is redirected for the same reason — the daemon socket
    must not land where a running daemon's socket lives.
    """
    base = tmp_path_factory.mktemp("isolated-xdg")
    home = base / "home"
    # The sandbox mirrors a real machine's layout instead of inventing one:
    # ``XDG_DATA_HOME`` sits *under* the home directory, so a path derived from
    # ``Path.home()`` and a path derived from ``XDG_DATA_HOME`` agree, exactly as
    # they do outside a test. Pointing them at unrelated directories made
    # ``data_dir()`` disagree with ``~/.local/share`` and broke a config test
    # that asserts the default database path lives under home.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(base / "run"))
    monkeypatch.delenv("AGT_CHATGPT_SESSION", raising=False)
    yield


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
    # No ``app.exit()`` here: leaving ``run_test()`` already shuts the app down,
    # and calling exit() afterwards reaches for a screen on a stack that has been
    # emptied. It raised ``ScreenStackError: No screens on stack`` from the
    # fixture's finalizer — an ERROR *at teardown* for a test whose body passed,
    # which is why it surfaced only occasionally and never in isolation.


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
