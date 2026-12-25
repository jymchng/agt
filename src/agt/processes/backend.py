"""How the runtime starts and watches child processes.

Everything the daemon runs as a child - agent processes, ``Bash`` commands,
monitor scripts, ``git`` - used to be ``asyncio.create_subprocess_exec`` with
piped output and ``start_new_session=True``. That is the right call on a normal
host: the child gets its own process group, so a timeout kills the command's
whole tree, and asyncio hands back non-blocking pipes.

WASIX has neither assumption. The Wasmer Edge probe reproduced both failures on
the real runtime:

* ``start_new_session is not supported on wasix`` when spawning the root agent;
* with that flag disabled, ``ValueError: Pipe transport is for pipes/sockets
  only`` - asyncio cannot wrap the child's stdio as pipe transports.

So the *mechanism* is a backend, and the daemon asks for one instead of calling
asyncio directly. Two exist:

``asyncio``
    The default everywhere: ``asyncio.create_subprocess_exec``, pipes, a new
    session.

``thread``
    ``subprocess.Popen`` with no ``start_new_session``, its stdout/stderr read on
    daemon threads and fed into ordinary :class:`asyncio.StreamReader` objects.
    Every consumer downstream (the supervisor's output pump, the shell runner's
    ordered buffer) keeps working unchanged because it still sees a
    ``StreamReader``; only the mechanism changed. Termination degrades from
    ``killpg`` to ``terminate``/``kill``, because there is no process group to
    signal - reported, not hidden (see :attr:`ProcessBackend.has_process_groups`).

The backend is chosen once per process: ``AGT_PROCESS_BACKEND`` if set, else
``thread`` on WASIX, else ``asyncio``. :func:`spawn` also *falls back* to the
thread backend if the asyncio spawn fails for the WASIX reason, so the runtime
recovers instead of reporting an unavailable capability - and logs why.

``wasmer``
    A third backend, for running a child *inside a Wasmer sandbox* rather than on
    the host. All of its detail — the ``wasmer run`` command line, the volumes,
    the ``--env`` filtering, and the refusal when there is no TCP endpoint —
    lives in :mod:`agt.processes.sandbox`, so this module only decides *when* to
    use it and the sandbox module knows *how*. The detection
    (:func:`agt.processes.sandbox.in_sandbox`) is asked, not assumed: agt may run
    on a host and spawn into a sandbox, which is a different question from
    whether agt itself is inside one.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Protocol

from agt.plugins import points, registry

logger = logging.getLogger(__name__)

__all__ = [
    "AsyncioBackend",
    "ProcessBackend",
    "SpawnedProcess",
    "ThreadBackend",
    "WasmerBackend",
    "backend_name",
    "child_environment",
    "get_backend",
    "package_path_env",
    "set_backend",
    "spawn",
]

SPAWN = points.declare(
    "process.exec",
    "around",
    "Any child process is started, a shell command's included: (argv, *, cwd, env, new_session, backend).",
)
CHILD_ENV = points.declare("process.child_environment", "filter", "What every child's environment gains.")
BACKEND = points.declare("process.backend", "filter", "The name of the daemon's default process backend.")

#: The environment override, for tests and for a host that needs the fallback
#: before the runtime discovers it.
BACKEND_ENV = "AGT_PROCESS_BACKEND"

#: The message asyncio raises when it cannot build pipe transports, which is
#: exactly what WASIX does.
_PIPE_TRANSPORT_ERROR = "Pipe transport is for pipes/sockets only"


def package_path_env() -> str:
    """PYTHONPATH entries that let a child import the daemon's own ``agt``.

    Usually just one entry: on a normal host agt is installed and an inherited
    environment already finds it. It matters on a host that runs agt from a
    source directory (the Wasmer Edge image puts the package at ``/app/src``),
    where a spawned agent dies with ``No module named 'agt'`` unless the daemon
    passes its own import path on - which is exactly what the Edge probe
    reproduced.

    Every *other* ``sys.path`` entry the daemon has but a bare child would not
    is passed along too. That is what makes a dependency installed with
    ``pip --target`` usable by a spawned agent: ``pydantic`` lives in
    ``/app/.wasix/site``, is found by the daemon only because it was put on
    ``sys.path``, and the child inherits neither the directory nor the
    knowledge. Entry order is preserved, so a child resolves the same module
    the parent did.
    """
    import agt

    package_dir = os.path.dirname(os.path.abspath(agt.__file__))
    root = os.path.dirname(package_dir)
    if not os.path.isfile(os.path.join(package_dir, "__init__.py")):
        return ""
    existing = os.environ.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p]
    ordered = [root]
    for entry in sys.path:
        if not entry or entry in ordered or entry in parts:
            continue
        # Only directories a child could actually import from, and never the
        # interpreter's own stdlib (which a child finds by itself): passing
        # those would add noise and can shadow a different stdlib version.
        if not os.path.isdir(entry):
            continue
        # A stdlib entry a child finds by itself would only add noise here, and
        # passing one can shadow a different stdlib version.
        stdlib_entry = any(Path(entry).is_relative_to(home) for home in (sys.prefix, sys.base_prefix))
        third_party = "site-packages" in entry or "dist-packages" in entry
        if stdlib_entry and not third_party:
            continue
        ordered.append(entry)
    parts = [p for p in parts if p not in ordered]
    return os.pathsep.join([*ordered, *parts])


def child_environment(base: dict | None = None) -> dict:
    """Environment additions every spawned child needs, regardless of platform."""
    env = dict(base or {})
    path = package_path_env()
    if path:
        env["PYTHONPATH"] = path
    return points.apply(CHILD_ENV, env)


def wasix() -> bool:
    """Is this the WASIX runtime? (CPython reports ``sys.platform == 'wasi'``.)

    Delegates to :func:`agt.processes.sandbox.is_wasix`, which owns every
    platform detection, so "where am I running" is answered in one place.
    """
    from agt.processes.sandbox import is_wasix

    return is_wasix()


class SpawnedProcess(Protocol):
    """What a consumer needs from a child, whichever backend started it.

    The members are read-only properties: a property (as the asyncio wrapper
    has for ``returncode``) cannot satisfy a writable attribute, and no
    consumer writes to a child's pid or streams.
    """

    @property
    def pid(self) -> int | None: ...

    @property
    def returncode(self) -> int | None: ...

    @property
    def stdout(self) -> asyncio.StreamReader | None: ...

    @property
    def stderr(self) -> asyncio.StreamReader | None: ...

    async def wait(self) -> int: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...


class ProcessBackend(Protocol):
    """A way to start and watch child processes."""

    name: str
    #: Whether :meth:`SpawnedProcess.kill` reaches the child's descendants. When
    #: false, a timed-out shell's own children may outlive it, and the caller
    #: says so rather than pretending the tree is gone.
    has_process_groups: bool

    async def spawn(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict | None = None,
        new_session: bool = True,
    ) -> SpawnedProcess: ...


class _AsyncioProcess:
    """The historic path: an ``asyncio.subprocess.Process``, unchanged."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self.pid: int | None = process.pid
        self.stdout = process.stdout
        self.stderr = process.stderr

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    async def wait(self) -> int:
        return await self._process.wait()

    def terminate(self) -> None:
        try:
            self._process.terminate()
        except ProcessLookupError:  # the child already exited
            pass

    def kill(self) -> None:
        try:
            self._process.kill()
        except ProcessLookupError:  # the child already exited
            pass


class _ThreadProcess:
    """``subprocess.Popen`` whose pipes are pumped by thread into StreamReaders.

    The readers are real :class:`asyncio.StreamReader` objects, so a consumer
    that awaited ``stream.readline()`` before still does. Feeding them is the
    only cross-thread hop, and it goes through ``call_soon_threadsafe`` - the
    one asyncio API that is safe to call from a thread.
    """

    def __init__(self, process: subprocess.Popen, loop: asyncio.AbstractEventLoop) -> None:
        self._process = process
        self._loop = loop
        self.pid: int | None = process.pid
        self.stdout: asyncio.StreamReader | None = None
        self.stderr: asyncio.StreamReader | None = None
        self._threads: list[threading.Thread] = []
        self._wait_future: asyncio.Future | None = None
        if process.stdout is not None:
            self.stdout = asyncio.StreamReader(loop=loop)
            self._pump(process.stdout, self.stdout, "stdout")
        if process.stderr is not None:
            self.stderr = asyncio.StreamReader(loop=loop)
            self._pump(process.stderr, self.stderr, "stderr")

    def _pump(self, pipe, reader: asyncio.StreamReader, name: str) -> None:
        def run() -> None:
            try:
                for chunk in iter(lambda: pipe.readline(), b""):
                    self._loop.call_soon_threadsafe(reader.feed_data, chunk)
            except (OSError, ValueError):
                logger.debug("output pump for %s ended with an error", name, exc_info=True)
            finally:
                with _suppress_runtime_error():
                    self._loop.call_soon_threadsafe(reader.feed_eof)

        thread = threading.Thread(target=run, name=f"agt-{name}-pump", daemon=True)
        thread.start()
        self._threads.append(thread)

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    async def wait(self) -> int:
        # One thread per process, parked in ``wait()``, so asyncio is never
        # blocked and the caller gets a normal awaitable.
        return await asyncio.to_thread(self._process.wait)

    def terminate(self) -> None:
        try:
            self._process.terminate()
        except ProcessLookupError:
            pass

    def kill(self) -> None:
        try:
            self._process.kill()
        except ProcessLookupError:
            pass


class _suppress_runtime_error:
    """Swallow "Event loop is closed" from a pump thread at shutdown."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type, exc, tb) -> bool:
        return exc_type is not None and issubclass(exc_type, RuntimeError)


class AsyncioBackend:
    """The default: asyncio subprocesses, pipes, and a new session per child."""

    name = "asyncio"
    has_process_groups = True

    async def spawn(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict | None = None,
        new_session: bool = True,
    ) -> SpawnedProcess:
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL,
            start_new_session=new_session,
        )
        return _AsyncioProcess(process)


class ThreadBackend:
    """``subprocess.Popen`` with thread-pumped pipes; no session, no killpg.

    ``new_session`` is accepted and ignored: the platform has no such concept,
    which is the whole reason this backend exists.
    """

    name = "thread"
    has_process_groups = False

    async def spawn(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict | None = None,
        new_session: bool = True,
    ) -> SpawnedProcess:
        _ = new_session
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            bufsize=0,
        )
        loop = asyncio.get_running_loop()
        return _ThreadProcess(process, loop)


class WasmerBackend:
    """Run the child *inside a Wasmer sandbox*.

    Every Wasmer-specific decision — the command line, the mounts, the ``--env``
    filtering, and the refusal when there is no TCP endpoint — lives in
    :mod:`agt.processes.sandbox`. This class only starts the launcher and adapts
    it to :class:`SpawnedProcess`, so nothing here has to be re-read when a
    Wasmer version changes a flag.

    A sandboxed child is an ordinary host process from the daemon's point of
    view — a pid, two pipes and an exit status — so it reuses ``_ThreadProcess``
    and every consumer downstream keeps working unchanged.
    """

    name = "wasmer"
    #: ``wasmer run`` is an ordinary host process in its own group; killing it
    #: takes the guest with it, and the guest's own children die with the guest.
    has_process_groups = True

    async def spawn(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        env: dict | None = None,
        new_session: bool = True,
    ) -> SpawnedProcess:
        from agt.processes import sandbox

        binary = sandbox.wasmer_binary()
        if binary is None:
            raise ValueError(
                f"the wasmer backend needs the wasmer CLI on PATH or in {sandbox.BINARY_ENV}"
            )
        _ = cwd
        command = sandbox.sandbox_command(
            list(argv), env=env, mounts=sandbox.sandbox_mounts(env), binary=binary
        )
        logger.debug("spawning a sandboxed child: %s", " ".join(command))
        process = subprocess.Popen(
            command,
            cwd=None,
            env=sandbox.host_environment(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            bufsize=0,
            # ``has_process_groups`` is a promise that the child leads its own
            # group; without this it shared the daemon's, and stopping it
            # signalled the daemon too.
            start_new_session=new_session,
        )
        loop = asyncio.get_running_loop()
        return _ThreadProcess(process, loop)


_BACKENDS = registry(
    "processes.backends",
    {"asyncio": AsyncioBackend(), "thread": ThreadBackend(), "wasmer": WasmerBackend()},
    "Ways to start a child process: name -> ProcessBackend.",
)
_OVERRIDE: str | None = None


def backend_name() -> str:
    """Which backend this process uses, by configuration or by platform."""
    if _OVERRIDE:
        return _OVERRIDE
    configured = os.environ.get(BACKEND_ENV, "").strip().lower()
    if configured:
        if configured not in _BACKENDS:
            raise ValueError(f"{BACKEND_ENV} must be asyncio or thread, got {configured!r}")
        return configured
    default = "thread" if wasix() else "asyncio"
    chosen = points.apply(BACKEND, default)
    return chosen if chosen in _BACKENDS else default


def get_backend() -> ProcessBackend:
    return _BACKENDS[backend_name()]


def set_backend(name: str | None) -> None:
    """Force a backend (tests, or a host with an unusual runtime). ``None`` resets."""
    global _OVERRIDE
    if name is not None and name not in _BACKENDS:
        raise ValueError(f"unknown process backend {name!r}")
    _OVERRIDE = name


async def spawn(
    argv: list[str],
    *,
    cwd: str | None = None,
    env: dict | None = None,
    new_session: bool = True,
    backend: str | None = None,
) -> SpawnedProcess:
    """Start a child with the configured backend, falling back if WASIX refuses.

    *backend* picks the mechanism for *this* child only (``"wasmer"`` sands it),
    leaving the daemon's own default untouched — the isolation belongs to the
    process being spawned, and a child must not inherit "run everything in a
    sandbox" just because it was itself sandboxed.

    The fallback is not silent: the asyncio path failing with the pipe-transport
    message means this host cannot do pipes, and every later spawn would fail
    the same way, so the process switches backends once and logs the reason.
    """
    return await points.call(SPAWN, _spawn, argv, cwd=cwd, env=env, new_session=new_session, backend=backend)


async def _spawn(
    argv: list[str],
    *,
    cwd: str | None = None,
    env: dict | None = None,
    new_session: bool = True,
    backend: str | None = None,
) -> SpawnedProcess:
    global _OVERRIDE
    if backend is not None:
        chosen = _BACKENDS.get(backend)
        if chosen is None:
            raise ValueError(f"unknown process backend {backend!r}")
        return await chosen.spawn(argv, cwd=cwd, env=env, new_session=new_session)
    selected = get_backend()
    try:
        return await selected.spawn(argv, cwd=cwd, env=env, new_session=new_session)
    except (OSError, ValueError) as exc:
        if selected.name == "thread" or _PIPE_TRANSPORT_ERROR not in str(exc):
            raise
        logger.warning(
            "asyncio subprocess pipes are unavailable on this host (%s);"
            " switching to the thread process backend",
            exc,
        )
        _OVERRIDE = "thread"
        return await _BACKENDS["thread"].spawn(argv, cwd=cwd, env=env, new_session=new_session)
