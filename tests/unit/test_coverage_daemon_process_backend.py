"""Coverage for the process backends (``processes.backend``)."""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from agt.processes import backend as backend_mod
from agt.processes.backend import (
    AsyncioBackend,
    ThreadBackend,
    WasmerBackend,
    _AsyncioProcess,
    _suppress_runtime_error,
    _ThreadProcess,
    backend_name,
    child_environment,
    get_backend,
    package_path_env,
    set_backend,
    spawn,
    wasix,
)


@pytest.fixture(autouse=True)
def reset_override():
    set_backend(None)
    yield
    set_backend(None)


# ── backend selection ──────────────────────────────────────────────────────
def test_backend_name_reads_the_environment(monkeypatch):
    monkeypatch.delenv(backend_mod.BACKEND_ENV, raising=False)
    monkeypatch.setattr(backend_mod, "wasix", lambda: False)
    assert backend_name() == "asyncio"
    monkeypatch.setattr(backend_mod, "wasix", lambda: True)
    assert backend_name() == "thread"
    monkeypatch.setenv(backend_mod.BACKEND_ENV, " ASYNCIO ")
    assert backend_name() == "asyncio"
    monkeypatch.setenv(backend_mod.BACKEND_ENV, "nonsense")
    with pytest.raises(ValueError, match="must be asyncio or thread"):
        backend_name()


def test_set_backend_overrides_and_resets(monkeypatch):
    monkeypatch.delenv(backend_mod.BACKEND_ENV, raising=False)
    set_backend("thread")
    assert backend_name() == "thread"
    assert get_backend() is backend_mod._BACKENDS["thread"]
    set_backend(None)
    assert backend_name() == "asyncio"
    with pytest.raises(ValueError, match="unknown process backend"):
        set_backend("wasmer-ish")


def test_wasix_delegates_to_the_sandbox_detection(monkeypatch):
    monkeypatch.setattr(sys, "platform", "wasi")
    assert wasix() is True
    monkeypatch.setattr(sys, "platform", "linux")
    assert wasix() is False


# ── import path and child environment ──────────────────────────────────────
def test_package_path_env_includes_the_checkout_root(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/somewhere/else")
    result = package_path_env()
    parts = result.split(os.pathsep)
    assert parts[0].endswith("src")
    assert "/somewhere/else" in parts
    assert len(parts) == len(set(parts))


def test_package_path_env_is_empty_for_a_namespace_package(monkeypatch, tmp_path):
    import agt

    fake = tmp_path / "agt"
    fake.mkdir()
    monkeypatch.setattr(agt, "__file__", str(fake / "__init__.py"))
    assert package_path_env() == ""


def test_child_environment_adds_the_import_path(monkeypatch):
    monkeypatch.setattr(backend_mod, "package_path_env", lambda: "/checkout/src")
    env = child_environment({"KEEP": "1"})
    assert env == {"KEEP": "1", "PYTHONPATH": "/checkout/src"}
    monkeypatch.setattr(backend_mod, "package_path_env", lambda: "")
    assert child_environment({"KEEP": "1"}) == {"KEEP": "1"}
    assert child_environment() == {}


# ── asyncio backend ───────────────────────────────────────────────────────
async def test_asyncio_backend_spawns_a_real_child():
    process = await AsyncioBackend().spawn(["/bin/sh", "-c", "printf hi"])
    assert process.pid
    assert await process.wait() == 0
    assert process.returncode == 0
    assert await process.stdout.read() == b"hi"


def test_asyncio_process_wraps_the_underlying_process():
    calls = []

    class _Underlying:
        pid = 42
        stdout = "out"
        stderr = "err"
        returncode = 3

        async def wait(self):
            calls.append("wait")
            return 3

        def terminate(self):
            calls.append("terminate")

        def kill(self):
            calls.append("kill")

    wrapper = _AsyncioProcess(_Underlying())
    assert wrapper.pid == 42
    assert wrapper.stdout == "out"
    assert wrapper.stderr == "err"
    assert wrapper.returncode == 3
    wrapper.terminate()
    wrapper.kill()
    assert calls == ["terminate", "kill"]


# ── thread backend ────────────────────────────────────────────────────────
class _Pipe:
    def __init__(self, lines, error=None):
        self.lines = list(lines)
        self.error = error

    def readline(self):
        if self.error is not None:
            raise self.error
        return self.lines.pop(0) if self.lines else b""


class _Popen:
    def __init__(self, *, stdout=None, stderr=None, returncode=None, error=None):
        self.pid = 55
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.terminate_error = error
        self.kill_error = error
        self.terminated = False
        self.killed = False

    def wait(self):
        return self.returncode if self.returncode is not None else 0

    def terminate(self):
        self.terminated = True
        if self.terminate_error is not None:
            raise self.terminate_error

    def kill(self):
        self.killed = True
        if self.kill_error is not None:
            raise self.kill_error


async def test_thread_process_pumps_pipes_into_stream_readers():
    loop = asyncio.get_running_loop()
    process = _ThreadProcess(
        _Popen(stdout=_Pipe([b"one\n", b"two\n"]), stderr=_Pipe([b"err\n"]), returncode=0), loop
    )
    assert process.pid == 55
    assert process.returncode == 0
    assert await process.stdout.read() == b"one\ntwo\n"
    assert await process.stderr.read() == b"err\n"
    assert await process.wait() == 0
    process.terminate()
    process.kill()
    for thread in process._threads:
        thread.join(timeout=2)


async def test_thread_process_without_pipes():
    loop = asyncio.get_running_loop()
    process = _ThreadProcess(_Popen(returncode=1), loop)
    assert process.stdout is None and process.stderr is None
    assert process._threads == []


async def test_thread_process_pump_survives_a_broken_pipe():
    loop = asyncio.get_running_loop()
    process = _ThreadProcess(_Popen(stdout=_Pipe([], error=OSError("broken"))), loop)
    assert await asyncio.wait_for(process.stdout.read(), timeout=2) == b""
    for thread in process._threads:
        thread.join(timeout=2)


async def test_thread_process_swallows_lookup_errors_when_signalling():
    loop = asyncio.get_running_loop()
    process = _ThreadProcess(_Popen(error=ProcessLookupError()), loop)
    process.terminate()
    process.kill()
    assert process._process.terminated is True
    assert process._process.killed is True


async def test_thread_backend_spawns_a_real_child():
    process = await ThreadBackend().spawn(["/bin/sh", "-c", "printf hi"])
    assert process.pid
    assert await process.wait() == 0
    assert await process.stdout.read() == b"hi"


def test_suppress_runtime_error_only_swallows_runtime_error():
    with _suppress_runtime_error():
        raise RuntimeError("Event loop is closed")
    with pytest.raises(ValueError):
        with _suppress_runtime_error():
            raise ValueError("not swallowed")


# ── wasmer backend ───────────────────────────────────────────────────────
async def test_wasmer_backend_needs_the_cli(monkeypatch):
    from agt.processes import sandbox

    monkeypatch.setattr(sandbox, "wasmer_binary", lambda: None)
    with pytest.raises(ValueError, match="wasmer CLI"):
        await WasmerBackend().spawn([sys.executable, "-V"])


async def test_wasmer_backend_builds_the_sandbox_command(monkeypatch):
    from agt.processes import sandbox

    recorded = []

    class _FakePopen:
        pid = 321
        stdout = None
        stderr = None
        returncode = 0

        def __init__(self, command, **kwargs):
            recorded.append((command, kwargs))

        def wait(self):
            return 0

        def terminate(self):
            pass

        def kill(self):
            pass

    monkeypatch.setattr(sandbox, "wasmer_binary", lambda: "/bin/wasmer")
    monkeypatch.setattr(backend_mod.subprocess, "Popen", _FakePopen)
    process = await WasmerBackend().spawn(
        ["python3", "-m", "agt.examples.echo_agent"],
        env={"AGT_IPC_ADDRESS": "tcp://127.0.0.1:9", "AGT_MODEL": "m1"},
    )
    assert process.pid == 321
    command, kwargs = recorded[0]
    assert command[0] == "/bin/wasmer"
    assert "--net" in command
    assert "AGT_IPC_ADDRESS=tcp://127.0.0.1:9" in command
    assert command[-1] == "agt.examples.echo_agent"
    assert kwargs["start_new_session"] is True
    assert kwargs["cwd"] is None


# ── spawn() dispatch and fallback ─────────────────────────────────────────
async def test_spawn_rejects_an_unknown_explicit_backend():
    with pytest.raises(ValueError, match="unknown process backend"):
        await spawn(["/bin/true"], backend="nope")


async def test_spawn_uses_an_explicit_backend(monkeypatch):
    calls = []

    async def fake_spawn(self, argv, *, cwd=None, env=None, new_session=True):
        calls.append((argv, cwd, env, new_session))
        return "process"

    monkeypatch.setattr(ThreadBackend, "spawn", fake_spawn)
    result = await spawn(["/bin/true"], backend="thread", cwd="/tmp", env={"A": "1"}, new_session=False)
    assert result == "process"
    assert calls == [(["/bin/true"], "/tmp", {"A": "1"}, False)]


async def test_spawn_falls_back_to_thread_when_asyncio_cannot_do_pipes(monkeypatch):
    async def broken(self, argv, *, cwd=None, env=None, new_session=True):
        raise ValueError("Pipe transport is for pipes/sockets only")

    async def thread_spawn(self, argv, *, cwd=None, env=None, new_session=True):
        return "thread process"

    monkeypatch.setattr(AsyncioBackend, "spawn", broken)
    monkeypatch.setattr(ThreadBackend, "spawn", thread_spawn)
    assert await spawn(["/bin/true"]) == "thread process"
    assert backend_mod._OVERRIDE == "thread"


async def test_spawn_does_not_fall_back_for_other_errors(monkeypatch):
    async def broken(self, argv, *, cwd=None, env=None, new_session=True):
        raise OSError("no such file")

    monkeypatch.setattr(AsyncioBackend, "spawn", broken)
    with pytest.raises(OSError, match="no such file"):
        await spawn(["/bin/true"])
    assert backend_mod._OVERRIDE is None


async def test_spawn_on_the_thread_backend_never_falls_back(monkeypatch):
    async def broken(self, argv, *, cwd=None, env=None, new_session=True):
        raise ValueError("Pipe transport is for pipes/sockets only")

    monkeypatch.setattr(ThreadBackend, "spawn", broken)
    set_backend("thread")
    with pytest.raises(ValueError, match="Pipe transport"):
        await spawn(["/bin/true"])
