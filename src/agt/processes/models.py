"""Process domain models: specs, instances, statuses and restart history."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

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


@dataclass
class ProcessSpec:
    """Everything the supervisor needs to spawn one agent process."""

    agent_id: str
    session_id: str
    argv: list[str]
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    restart_policy: str = "on_failure"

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
    created_at: str = field(default_factory=iso_now)
    last_heartbeat: str | None = None
    exit_code: int | None = None
    exit_signal: str | None = None
    exit_kind: ProcessExitKind | None = None
    exit_at: str | None = None
    # Runtime-only state
    output_buffer: list[str] = field(default_factory=list)


@dataclass
class RestartRecord:
    instance_id: str
    agent_id: str
    attempt: int
    reason: str
    at: str = field(default_factory=iso_now)
