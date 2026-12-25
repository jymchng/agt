"""Process domain models: specs, instances, statuses and restart history."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from agt.plugins import registry
from agt.utils import iso_now, new_id


class ProcessStatus(StrEnum):
    SPAWNING = "spawning"
    STARTING = "starting"
    READY = "ready"
    RUNNING = "running"
    EXITED = "exited"
    FAILED = "failed"
    RESTARTING = "restarting"
    STOPPING = "stopping"
    STOPPED = "stopped"


class ProcessExitKind(StrEnum):
    NORMAL = "normal"
    FAILURE = "failure"
    SIGNAL = "signal"
    DISCONNECT = "disconnect"
    EXPLICIT = "explicit"


class ProcessKind(StrEnum):
    """What a supervised process *is* — it decides how it is watched.

    An ``agent`` registers over IPC and then heartbeats, so the supervisor treats
    a missing registration or a silent heartbeat as a failure. A
    ``background_shell`` (BG-01) or a ``monitor`` script is a plain child: it
    never registers and never heartbeats, and killing it for "not registering"
    would kill exactly the work the user asked to keep running. Only an
    ``agent`` is a candidate for restart either.
    """

    AGENT = "agent"
    BACKGROUND_SHELL = "background_shell"
    MONITOR = "monitor"


#: Read by :attr:`ProcessInstance.heartbeats`; a plugin adds its own kinds here.
PROCESS_KINDS = registry(
    "processes.kinds",
    {ProcessKind.AGENT: True, ProcessKind.BACKGROUND_SHELL: False, ProcessKind.MONITOR: False},
    "Process kinds: name -> whether it registers over IPC and then heartbeats.",
)


@dataclass
class ProcessSpec:
    """Everything the supervisor needs to spawn one agent process."""

    agent_id: str
    session_id: str
    argv: list[str]
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    restart_policy: str = "on_failure"
    #: Which process backend starts *this* process. Empty means the daemon's
    #: configured default. ``wasmer`` runs the child inside a Wasmer sandbox —
    #: the isolation belongs to the process being spawned, not to whatever it
    #: goes on to spawn, which is why this is a field and not an inherited
    #: environment variable.
    backend: str = ""
    #: ``agent`` (the default), ``background_shell`` or ``monitor``. See
    #: :class:`ProcessKind`: a non-agent process is not expected to register
    #: over IPC or to heartbeat, so the liveness monitor leaves it alone.
    kind: str = ProcessKind.AGENT
    #: The spec as the supervisor was asked for it, before any plugin changed
    #: it: a restart asks for the same again, and is changed the same way once.
    requested: ProcessSpec | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.argv:
            raise ValueError("ProcessSpec.argv must not be empty")


@dataclass
class ProcessInstance:
    instance_id: str = field(default_factory=lambda: new_id("proc"))
    agent_id: str = ""
    session_id: str | None = None
    parent_instance_id: str | None = None
    os_pid: int | None = None
    status: ProcessStatus = ProcessStatus.SPAWNING
    argv: list[str] = field(default_factory=list)
    restart_policy: str = "on_failure"
    restart_count: int = 0
    #: ``agent``, ``background_shell`` or ``monitor`` (see :class:`ProcessKind`).
    kind: str = ProcessKind.AGENT
    created_at: str = field(default_factory=iso_now)
    last_heartbeat: str | None = None
    exit_code: int | None = None
    exit_signal: str | None = None
    exit_kind: ProcessExitKind | None = None
    exit_at: str | None = None
    # Runtime-only state
    spec: ProcessSpec | None = field(default=None, repr=False, compare=False)
    output_buffer: list[str] = field(default_factory=list)

    @property
    def heartbeats(self) -> bool:
        """Whether this process is expected to register and then heartbeat."""
        return PROCESS_KINDS.get(self.kind, False)


@dataclass
class RestartRecord:
    instance_id: str
    agent_id: str
    attempt: int
    reason: str
    at: str = field(default_factory=iso_now)
