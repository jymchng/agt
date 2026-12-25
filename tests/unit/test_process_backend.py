"""Process backends: the asyncio default, and the thread fallback WASIX needs.

The Edge probe found two hard failures on the real runtime: ``start_new_session
is not supported on wasix`` and, with that disabled, ``ValueError: Pipe
transport is for pipes/sockets only``. These tests hold down both halves of the
answer - a backend that does not depend on either assumption, and a default that
does not change on a normal host - plus the property that made the naive fix
dangerous: a child sharing the daemon's process group must never be killed with
``killpg``.
"""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from agt.processes import backend as backend_module
from agt.processes.backend import (
    AsyncioBackend,
    backend_name,
    get_backend,
    set_backend,
    spawn,
)


@pytest.fixture(autouse=True)
def _reset_backend():
    """Every test starts on the platform default, whatever the last one forced."""
    set_backend(None)
    yield
    set_backend(None)


def test_the_default_is_asyncio_off_wasix(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing changes on a normal host: asyncio, with process groups."""
    monkeypatch.delenv(backend_module.BACKEND_ENV, raising=False)
    monkeypatch.setattr(backend_module, "wasix", lambda: False)
    assert backend_name() == "asyncio"
    assert get_backend().has_process_groups


def test_wasix_defaults_to_the_thread_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """The platform that cannot do asyncio pipes gets the backend that can."""
    monkeypatch.delenv(backend_module.BACKEND_ENV, raising=False)
    monkeypatch.setattr(backend_module, "wasix", lambda: True)
    assert backend_name() == "thread"
    assert not get_backend().has_process_groups


def test_the_environment_selects_the_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(backend_module.BACKEND_ENV, "thread")
    assert backend_name() == "thread"
    monkeypatch.setenv(backend_module.BACKEND_ENV, "asyncio")
    assert backend_name() == "asyncio"


def test_an_unknown_backend_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(backend_module.BACKEND_ENV, "fork-and-pray")
    with pytest.raises(ValueError, match="must be asyncio or thread"):
        backend_name()


async def test_the_thread_backend_delivers_both_streams() -> None:
    """Both pipes reach a consumer as StreamReaders, which is the whole point."""
    set_backend("thread")
    process = await spawn(
        [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"],
        new_session=False,
    )
    assert process.stdout is not None and process.stderr is not None
    code = await asyncio.wait_for(
        asyncio.gather(process.wait(), process.stdout.read(), process.stderr.read()),
        timeout=30,
    )
    assert code[0] == 0
    assert b"out" in code[1]
    assert b"err" in code[2]


async def test_the_thread_backend_reports_a_failing_child() -> None:
    """A non-zero exit is the child's, not a pipe error."""
    set_backend("thread")
    process = await spawn(
        [sys.executable, "-c", "import sys; sys.exit(3)"], new_session=False
    )
    assert await asyncio.wait_for(process.wait(), timeout=30) == 3


async def test_the_thread_backend_needs_no_start_new_session() -> None:
    """The flag that WASIX refuses is not passed at all on this path.

    The child is started with plain ``Popen``; patching ``Popen`` to fail if the
    flag appears proves the backend never asks for it.
    """
    set_backend("thread")
    seen: list[dict] = []
    real_popen = backend_module.subprocess.Popen

    def spy(argv, **kwargs):
        seen.append(kwargs)
        return real_popen(argv, **kwargs)

    backend_module.subprocess.Popen = spy
    try:
        process = await spawn([sys.executable, "-c", "print('ok')"], new_session=True)
        assert process.stdout is not None
        await asyncio.wait_for(asyncio.gather(process.wait(), process.stdout.read()), timeout=30)
    finally:
        backend_module.subprocess.Popen = real_popen
    assert seen, "the thread backend must start the child with Popen"
    for kwargs in seen:
        assert "start_new_session" not in kwargs
        assert not kwargs.get("start_new_session")


async def test_a_pipe_transport_failure_switches_backend_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The WASIX error is recovered from, and the switch is not silent."""

    async def refused(*args, **kwargs):
        raise ValueError("Pipe transport is for pipes/sockets only")

    monkeypatch.setattr(AsyncioBackend, "spawn", refused)
    set_backend("asyncio")
    process = await spawn([sys.executable, "-c", "print('recovered')"], new_session=True)
    # The runtime kept going on the other backend, with a working pipe.
    assert process.stdout is not None
    await asyncio.wait_for(asyncio.gather(process.wait(), process.stdout.read()), timeout=30)
    assert backend_name() == "thread"


async def test_an_unrelated_spawn_error_is_not_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the WASIX pipe error justifies a fallback; a missing binary does not."""

    async def broken(*args, **kwargs):
        raise FileNotFoundError("no such executable")

    monkeypatch.setattr(AsyncioBackend, "spawn", broken)
    set_backend("asyncio")
    with pytest.raises(FileNotFoundError):
        await spawn(["/nonexistent/binary"], new_session=True)
    assert backend_name() == "asyncio"


async def test_the_asyncio_backend_still_uses_a_new_session() -> None:
    """A host with process groups keeps the behaviour ``_kill_tree`` relies on.

    The child prints its own process *group* id; it must equal its pid, which is
    only true when it was started as a group leader (``start_new_session``).
    Comparing against the group as seen from here would race the child's exit.
    """
    set_backend("asyncio")
    process = await spawn(
        [
            sys.executable,
            "-c",
            "import os, sys; sys.stdout.write(f'{os.getpid()} {os.getpgrp()}')",
        ],
        new_session=True,
    )
    assert process.stdout is not None
    _code, out = await asyncio.wait_for(
        asyncio.gather(process.wait(), process.stdout.read()), timeout=30
    )
    pid, pgid = (int(part) for part in out.split())
    assert pgid == pid, "the child was not made a process-group leader"


def test_the_supervisor_only_signals_a_group_the_backend_created() -> None:
    """The trap the naive fix walks into: killpg on a shared group kills us.

    With the thread backend the child shares the daemon's process group, so
    signalling that group would terminate the daemon and every sibling. The
    supervisor's helper must refuse, and fall back to the child alone.
    """
    from agt.processes.supervisor import _signal_group

    set_backend("thread")
    called: list = []

    class FakeOS:
        def killpg(self, pgid, sig):  # pragma: no cover - must not be reached
            called.append((pgid, sig))

    real_killpg = getattr(os, "killpg", None)
    try:
        os.killpg = FakeOS().killpg
        assert _signal_group(os.getpid(), 15) is False
        assert not called
    finally:
        if real_killpg is not None:
            os.killpg = real_killpg
        else:
            del os.killpg


async def test_the_thread_backend_terminates_a_running_child() -> None:
    """Cancellation still reaches the child without a process group."""
    set_backend("thread")
    process = await spawn(
        [sys.executable, "-c", "import time; time.sleep(60)"], new_session=False
    )
    process.terminate()
    assert await asyncio.wait_for(process.wait(), timeout=30) != 0


def test_a_child_is_told_where_the_daemons_package_lives() -> None:
    """The Edge failure in one test: ``No module named 'agt'`` in the child.

    The daemon imports ``agt`` from somewhere; a child process inherits only the
    environment, so unless that directory is passed on it cannot import the same
    package and dies before registering. The helper names the real parent
    directory of the installed package, not a guess.
    """
    import agt
    from agt.processes.backend import child_environment, package_path_env

    root = str(__import__("pathlib").Path(agt.__file__).resolve().parent.parent)
    assert package_path_env().split(os.pathsep)[0] == root
    assert child_environment()["PYTHONPATH"].split(os.pathsep)[0] == root


def test_the_package_path_does_not_duplicate_an_existing_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An inherited PYTHONPATH entry is kept, not repeated."""
    import agt
    from agt.processes.backend import package_path_env

    root = str(__import__("pathlib").Path(agt.__file__).resolve().parent.parent)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(["/somewhere/else", root]))
    parts = package_path_env().split(os.pathsep)
    assert parts.count(root) == 1
    assert "/somewhere/else" in parts
    assert parts[0] == root


def test_a_directory_that_only_shares_the_interpreters_prefix_reaches_the_child(monkeypatch, tmp_path):
    """``/opt/py-libs`` is not part of an interpreter installed in ``/opt/py``."""
    from agt.processes.backend import package_path_env

    prefix, libs = tmp_path / "py", tmp_path / "py-libs"
    stdlib = prefix / "lib"
    stdlib.mkdir(parents=True)
    libs.mkdir()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "base_prefix", str(prefix))
    monkeypatch.setattr(sys, "path", [str(stdlib), str(libs)])
    entries = package_path_env().split(os.pathsep)
    assert str(libs) in entries and str(stdlib) not in entries
