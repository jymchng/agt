"""Everything agt knows about Wasmer, in one place.

The rest of the codebase should not carry Wasmer trivia. What it needs is a
*decision*: "is this the sandboxed environment, and if so do this instead". This
module supplies both — :func:`is_wasmer_environment` for detection and
:func:`sandbox_command` for the launch — and the two call sites that care
(``agt.processes.backend`` and ``agt.agents.orchestrator``) branch on them rather
than reaching for constants of their own.

Why detection rather than configuration: agt may run *inside* a Wasmer sandbox
(the Edge image), where ``sys.platform`` is ``wasi`` and there is no
``start_new_session``, no asyncio pipe transports and no ``AF_UNIX``. It may
also run *on the host* while spawning children *into* a sandbox. Those are two
different questions and the code asks them separately:

``in_sandbox()`` / ``is_wasix()``
    Where is this process running? Selects the ``thread`` process backend (no
    ``start_new_session`` on WASIX) and forbids a Unix-socket IPC transport.

``sandbox_available()``
    Can this host launch children into a sandbox? Needs the ``wasmer`` CLI, and
    is what selects the ``wasmer`` process backend for a child.

The measurements these functions encode were taken on Wasmer 7.5.0 with
``python/python`` (WASIX CPython 3.13.15) on 2026-12-07 and are recorded in
``docs/wasmer-experiment.md``:

* the image's entry point *is* CPython, so a leading ``python3`` in argv makes
  the guest open a file called ``python3``;
* ``--volume`` needs an absolute host path and a *directory* (a file is
  rejected), and it is the only way a guest sees host files;
* ``--env KEY=VALUE`` works; ``-e KEY=VALUE`` fails with ``Unable to get
  metadata``; an inherited environment does not reach the guest;
* there is no ``AF_UNIX``, so a guest cannot reach a Unix socket at all;
* a guest's filesystem is its own — no ``pydantic``, no agt, unless the volumes
  supplied them.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys

from agt.plugins import points, registry

__all__ = [
    "BINARY_ENV",
    "CACHE_DIR_ENV",
    "TARGET_ENV",
    "WORKSPACE_ENV",
    "WORKSPACE_HOST_ENV",
    "guest_environment",
    "guest_pythonpath",
    "in_sandbox",
    "is_wasix",
    "prepare",
    "sandbox_available",
    "sandbox_command",
    "sandbox_environment",
    "sandbox_mounts",
    "sandbox_target",
    "sandbox_workspace",
    "token_mounts",
    "wasmer_binary",
]

logger = logging.getLogger(__name__)

#: The ``wasmer`` CLI to use, when ``PATH`` does not have it.
BINARY_ENV = "AGT_WASMER_BIN"
#: A writable Wasmer cache. The default is often root-owned, which fails with
#: ``Permission denied`` before the guest starts.
CACHE_DIR_ENV = "AGT_WASMER_CACHE_DIR"
#: The package to run inside the sandbox (``python/python`` by default).
TARGET_ENV = "AGT_WASMER_TARGET"
#: Where the host workspace appears inside the sandbox.
WORKSPACE_ENV = "AGT_WASMER_WORKSPACE"
#: Set on a child's environment by the orchestrator: the *host* directory to
#: mount, once ``cwd`` has become the guest path.
WORKSPACE_HOST_ENV = "AGT_WASMER_WORKSPACE_HOST"

DEFAULT_TARGET = "python/python"
DEFAULT_WORKSPACE = "/workspace"

COMMAND = points.declare("sandbox.command", "filter", "The command line that runs a child in a sandbox (context: argv, env).")
MOUNTS = points.declare("sandbox.mounts", "filter", "The (host, guest) volumes of a sandboxed child (context: env).")
PREPARE = points.declare(
    "sandbox.prepare", "around", "A process spec is rewritten to run in a sandbox: (spec, *, checkout) -> bool."
)
HOST_ENV = points.declare("sandbox.host_environment", "filter", "The environment of the sandbox launcher itself.")

#: Keys a sandboxed child needs from its parent. Passing the whole environment
#: through ``--env`` would be hundreds of arguments and would leak host state
#: into the sandbox, so only the agt transport and the model settings cross.
_GUEST_KEYS = registry(
    "sandbox.guest_env",
    dict.fromkeys(
        (
            "AGT_SOCKET_PATH",
            "AGT_AGENT_ID",
            "AGT_PROCESS_INSTANCE_ID",
            "AGT_IPC_TRANSPORT",
            "AGT_IPC_ADDRESS",
            "AGT_IPC_TOKEN_PATH",
            "AGT_CONFIG",
            "AGT_NO_PLUGINS",
            "AGT_HOME",
            "AGT_MODEL",
            "AGT_MODEL_BASE_URL",
            "AGT_MODEL_API_KEY",
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "HOME",
            "PYTHONPATH",
            "PYTHONUNBUFFERED",
            "PYTHONDONTWRITEBYTECODE",
        ),
        True,
    ),
    "Environment variables that cross into a sandbox (the keys; a false value withholds one).",
)


# ── detection ────────────────────────────────────────────────────────────────


def is_wasix() -> bool:
    """Is this process itself running on WASIX? (CPython reports ``wasi``.)"""
    return sys.platform.startswith("wasi")


def in_sandbox() -> bool:
    """Is agt running inside a sandbox rather than on a normal host?"""
    return is_wasix()


def wasmer_binary() -> str | None:
    """The ``wasmer`` CLI path, or ``None`` when it is not available."""
    configured = os.environ.get(BINARY_ENV, "").strip()
    if configured:
        return configured if os.path.isfile(configured) else None
    return shutil.which("wasmer")


def sandbox_available() -> bool:
    """Can this host launch a child *into* a Wasmer sandbox?"""
    return wasmer_binary() is not None


# ── the launch ───────────────────────────────────────────────────────────────


def sandbox_target() -> str:
    return os.environ.get(TARGET_ENV, DEFAULT_TARGET).strip() or DEFAULT_TARGET


def sandbox_workspace() -> str:
    return os.environ.get(WORKSPACE_ENV, DEFAULT_WORKSPACE).strip() or DEFAULT_WORKSPACE


def guest_environment(env: dict | None) -> dict[str, str]:
    """The subset of *env* that crosses into the sandbox."""
    source = env or {}
    return {
        key: str(source[key])
        for key, crosses in _GUEST_KEYS.items()
        if crosses and source.get(key) not in (None, "")
    }


def token_mounts(env: dict | None) -> list[tuple[str, str]]:
    """The IPC token's directory mounted at its own host path.

    ``--volume`` takes directories only (a file is rejected with "exists, but it
    is not a directory"), so the token's parent is mounted and the guest reads
    the token by the same absolute path the daemon wrote it to.
    """
    token = str((env or {}).get("AGT_IPC_TOKEN_PATH") or "").strip()
    if not token:
        return []
    parent = os.path.dirname(os.path.abspath(token))
    return [(parent, parent)] if os.path.isdir(parent) else []


def sandbox_mounts(env: dict | None = None) -> list[tuple[str, str]]:
    """Every ``(host, guest)`` volume a sandboxed child needs."""
    mounts: list[tuple[str, str]] = []
    host = str((env or {}).get(WORKSPACE_HOST_ENV) or "").strip()
    if host and os.path.isdir(host):
        mounts.append((host, sandbox_workspace()))
    mounts.extend(token_mounts(env))
    return points.apply(MOUNTS, mounts, env=env)


def sandbox_environment(base: dict | None = None) -> dict:
    """What a sandboxed agent needs in its environment to register.

    Raises :class:`ValueError` when the transport cannot work: WASIX has no
    ``AF_UNIX``, so a child pointed at a Unix socket would start, fail to
    connect, and leave the daemon waiting for a registration that never comes.
    Better to refuse, with the reason, than to spawn a child that cannot work.
    """
    env = dict(base or {})
    env.setdefault("AGT_PROCESS_BACKEND", "wasmer")
    if not env.get("AGT_IPC_ADDRESS"):
        raise ValueError(
            "a Wasmer-sandboxed agent cannot reach the daemon's Unix socket "
            "(WASIX has no AF_UNIX); configure runtime.transport = 'tcp' so the "
            "child gets a TCP endpoint"
        )
    return env


def guest_pythonpath(workspace: str, host_entries: list[str] | None = None) -> str:
    """The guest's ``PYTHONPATH``: the mount, its ``src``, and the wasix wheels.

    A sandboxed process has none of agt's dependencies in its own filesystem, so
    the mounted checkout and the ``.wasix/site`` installed for it are the only
    things that make an import work. *host_entries* are dropped rather than
    translated: a host path does not exist inside the sandbox, and passing one
    through produced ``No module named 'agt'`` with a confusing traceback.
    """
    _ = host_entries
    return os.pathsep.join([workspace, f"{workspace}/src", f"{workspace}/.wasix/site"])


def prepare(spec, *, checkout: str | None = None) -> bool:
    """Rewrite a :class:`ProcessSpec` so its child runs inside a sandbox.

    Called by the orchestrator just before spawning, and the *only* place that
    knows what a sandboxed agent needs:

    * a TCP endpoint, because WASIX has no ``AF_UNIX`` (raises when absent — a
      child that connects to nothing would otherwise look like a spawn timeout);
    * the checkout mounted at :func:`sandbox_workspace`, because a guest has
      neither agt nor its dependencies in its own filesystem;
    * ``cwd`` and ``PYTHONPATH`` translated to the guest's paths, with the host
      directory remembered in :data:`WORKSPACE_HOST_ENV` so the volume can
      still be attached;
    * ``HOME`` pointed somewhere writable — a host home path does not exist in
      the guest.

    Returns ``False`` when there is nothing to mount (a pip-installed agt has no
    checkout), so the caller falls back instead of starting a guest that cannot
    import anything.
    """
    return points.call(PREPARE, _prepare, spec, checkout=checkout)


def _prepare(spec, *, checkout: str | None = None) -> bool:
    env = spec.env
    env.update(sandbox_environment(dict(env)))
    host_dir = checkout or (str(spec.cwd) if spec.cwd else None)
    if not host_dir or not os.path.isdir(host_dir):
        logger.warning("no checkout to mount: a sandboxed agent could not import agt")
        return False
    workspace = sandbox_workspace()
    env[WORKSPACE_HOST_ENV] = host_dir
    env["PYTHONPATH"] = guest_pythonpath(workspace)
    spec.cwd = workspace
    # A host home path means nothing inside the sandbox; leaving it made the
    # guest write to directories that do not exist.
    for key in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"):
        env.pop(key, None)
    env["HOME"] = "/tmp"
    return True


def host_environment() -> dict:
    """The environment the ``wasmer`` *launcher* itself needs.

    Only its own: a writable cache (the default one may be root-owned, which
    fails with ``Permission denied`` before the guest starts) and a PATH that can
    find the CLI. The guest's environment travels in ``--env`` instead.
    """
    host = dict(os.environ)
    if not host.get("WASMER_CACHE_DIR"):
        configured = os.environ.get(CACHE_DIR_ENV, "").strip()
        if configured:
            host["WASMER_CACHE_DIR"] = configured
        else:
            host.pop("WASMER_CACHE_DIR", None)
    return points.apply(HOST_ENV, host)


def sandbox_command(
    argv: list[str],
    *,
    env: dict | None = None,
    mounts: list[tuple[str, str]] | None = None,
    binary: str | None = None,
    target: str | None = None,
) -> list[str]:
    """The ``wasmer run`` command line that runs *argv* inside a sandbox."""
    command = [binary or wasmer_binary() or "wasmer", "run"]
    for host_path, guest_path in mounts or []:
        if os.path.exists(host_path):
            command.extend(["--volume", f"{os.path.abspath(host_path)}:{guest_path}"])
    command.append("--net")
    for key, value in guest_environment(env).items():
        command.extend(["--env", f"{key}={value}"])
    command.append(target or sandbox_target())
    command.append("--")
    command.extend(guest_argv(argv))
    return points.apply(COMMAND, command, argv=argv, env=env)


def guest_argv(argv: list[str]) -> list[str]:
    """*argv* with a leading interpreter removed (the image is the interpreter)."""
    if argv and _is_python(argv[0]):
        return list(argv[1:])
    return list(argv)


def _is_python(executable: str) -> bool:
    name = os.path.basename(executable).lower()
    return name in {"python", "python3"} or (
        name.startswith("python3.") and name[len("python3.") :].isdigit()
    )
