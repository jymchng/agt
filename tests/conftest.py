"""Root test configuration: shared fixtures and helpers."""

import asyncio
import os
import signal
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


# ── keeping a stuck test from wedging the run ────────────────────────────────
#
# One test waiting on something that never arrives used to hold the whole suite
# at 2% for twenty minutes: ``faulthandler_timeout`` prints a stack dump and
# never fails anything, so the run only ended when an outer ``timeout`` killed
# it — and left the agent children it had spawned running. Three guards, all
# test-side, none of which changes what the daemon does:
#
# * a hard per-test limit that fails the test *by name* (below);
# * a runtime whose unanswered permission request fails with a message that says
#   so, rather than waiting forever (``runtime`` fixture);
# * a SIGTERM handler that stops the children this run spawned.

#: Seconds one test may run. The slowest legitimate ones spawn a real child and
#: wait on it (about 6 s each); this leaves room for a loaded machine without
#: letting a hang cost more than three minutes. ``AGT_TEST_TIMEOUT`` overrides it
#: and ``0`` turns it off; ``@pytest.mark.timeout(n)`` overrides it per test.
DEFAULT_TEST_TIMEOUT = 180.0

#: Seconds a permission request may sit unanswered in a test before it is
#: reported. A test that answers one does so in milliseconds.
PERMISSION_WAIT_LIMIT = 20.0


def pytest_configure(config) -> None:
    config.addinivalue_line(
        "markers", "timeout(seconds): fail this test if it runs longer than *seconds*"
    )
    _install_sigterm_cleanup()


def _children_of(pid: int) -> list[int]:
    """Direct children of *pid*, from ``/proc`` (empty where there is none)."""
    found: list[int] = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", encoding="utf-8") as stat:
                # ``pid (comm) state ppid ...`` — comm may hold spaces, so split
                # after the closing parenthesis.
                fields = stat.read().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if len(fields) > 1 and fields[1] == str(pid):
            found.append(int(name))
    return found


def _stop_children(pid: int) -> list[int]:
    """SIGKILL every direct child of *pid*; return the pids signalled."""
    stopped: list[int] = []
    for child in _children_of(pid):
        try:
            os.kill(child, signal.SIGKILL)
            stopped.append(child)
        except OSError:
            pass
    return stopped


def _install_sigterm_cleanup() -> None:
    """On SIGTERM, stop the processes this run started, then exit as asked.

    Agent children are spawned in their own session, so nothing sends them the
    signal that stopped pytest, and the fixture teardown that would stop them
    never runs once the runner is killed. They were still alive half an hour
    later, holding nothing the next run could use.
    """
    previous = signal.getsignal(signal.SIGTERM)

    def handler(signum, frame) -> None:
        _stop_children(os.getpid())
        if callable(previous):
            previous(signum, frame)
            return
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTERM)

    try:
        signal.signal(signal.SIGTERM, handler)
    except ValueError:  # not the main thread (an embedding runner)
        pass


class TestTimedOut(Exception):
    """A test ran past its limit. Raised from the signal handler."""

    __test__ = False


def _limit_for(item) -> float:
    marker = item.get_closest_marker("timeout")
    if marker is not None and marker.args:
        return float(marker.args[0])
    return float(os.environ.get("AGT_TEST_TIMEOUT", DEFAULT_TEST_TIMEOUT))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    """Fail the test, by name, if it outlives its limit.

    ``SIGALRM`` is delivered to the main thread, which is where the event loop
    of an async test runs, so the exception surfaces out of the awaiting test
    body — the same mechanism ``pytest-timeout`` uses, without the dependency.
    """
    limit = _limit_for(item)
    if limit <= 0 or not hasattr(signal, "SIGALRM"):
        yield
        return

    def expired(signum, frame) -> None:
        raise TestTimedOut(
            f"{item.nodeid} was still running after {limit:g}s. It is probably waiting "
            "for something nothing will deliver (a permission request no one answers, "
            "a child that never registers, a turn that never ends)."
        )

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, limit)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture(autouse=True)
def _no_plugin_outlives_its_test():
    """Plugins are process-wide; undo whatever a test loaded."""
    from agt.plugins import host

    yield
    host.reset()


@pytest.fixture
def plugin(tmp_path):
    """Activate an inline plugin: ``plugin(activate, name=..., config=...)``."""
    from types import SimpleNamespace

    from agt.plugins import Plugin, host

    def load(activate, *, name="test-plugin", config=None, priority=0, requires=()):
        module = SimpleNamespace(activate=activate)
        record = Plugin(name, "test", lambda: module, module=module, priority=priority, requires=requires)
        assert host.activate(record, config or {}), record.error
        return record

    return load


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
    # Set rather than deleted, so that a test running ``--no-plugins`` (which
    # exports it for the daemon) has it put back.
    monkeypatch.setenv("AGT_NO_PLUGINS", "")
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
    _report_unanswered_permissions(runtime)
    yield runtime
    await runtime.shutdown(grace=3.0)


def _report_unanswered_permissions(runtime: Runtime) -> None:
    """Fail a permission request nobody answers instead of waiting for it forever.

    A new session is in ``default`` mode, where a tool that needs approval parks
    a request until a client responds. A test with no client attached never
    responds, so a call that reached the gate hung the test (``wait_idle`` never
    returned) and, with it, the suite. A test that really answers a prompt does
    so within milliseconds; one that does not is told what it forgot.
    """
    manager = runtime.permissions
    manager.request = _answer_deadline(manager.request, lambda: PERMISSION_WAIT_LIMIT)  # type: ignore[method-assign]


def _answer_deadline(original, limit):
    """Wrap a permission ``request`` so an unanswered one fails with the fix named.

    *limit* is a callable returning seconds, read at each call, so a test can
    pass a constant without reaching into module state.
    """

    async def request(*args, **kwargs):
        seconds = limit()
        try:
            return await asyncio.wait_for(original(*args, **kwargs), timeout=seconds)
        except TimeoutError:
            raise AssertionError(
                f"a permission request for {kwargs.get('operation')!r} "
                f"({kwargs.get('category')!r}) was not answered within "
                f"{seconds:g}s. This test has no client to answer it: "
                "set the session mode (e.g. runtime.modes.set(session_id, "
                '"bypassPermissions")) or respond to the request.'
            ) from None

    return request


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
        # The first page opens from a worker, after the daemon has answered. A
        # test that opens another before that would find the first on top of it.
        for _ in range(1000):
            if app.navigator is not None and app.navigator.history:
                break
            await asyncio.sleep(0.01)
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
