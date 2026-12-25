"""Process supervision: spawning, monitoring, restarts and graceful shutdown.

An agent's logical identity is independent of its process instance: a
restarted process receives a new ``instance_id`` while keeping its
``agent_id`` (PRD section 4.5). Readiness requires an explicit IPC
registration — an existing OS process alone is NOT sufficient (PRD 5.5).
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

from agt.config.models import AgentsSection, RestartPolicy
from agt.events.models import (
    PROCESS_EXITED,
    PROCESS_RESTARTED,
    PROCESS_STARTED,
)
from agt.exceptions import AgentIdentityError, NotFoundError, ProcessError
from agt.persistence.repositories.processes import ProcessRepository
from agt.plugins import PluginVeto, build, points, registry
from agt.processes.backend import child_environment, get_backend, spawn
from agt.processes.models import (
    ProcessExitKind,
    ProcessInstance,
    ProcessKind,
    ProcessSpec,
    ProcessStatus,
    RestartRecord,
)
from agt.processes.policies import RestartCalculator
from agt.utils import iso_now

logger = logging.getLogger(__name__)

OUTPUT_BUFFER_LINES = 200

LIMITS = registry(
    "processes.limits",
    {"liveness_interval": 5.0, "stuck_grace": 5.0, "output_drain": 0.5},
    "Seconds between liveness checks (at most) and to stop a silent process, to read what is left of an exited one's output; output_lines kept per process.",
)

SPAWN = points.declare(
    "process.spawn", "around", "A supervised process is spawned: (spec, *, parent_instance_id) -> ProcessInstance."
)
SPEC = points.declare("process.spec", "filter", "The ProcessSpec about to be spawned (context: parent_instance_id).")
ENVIRONMENT = points.declare(
    "process.environment", "filter", "The full environment of a supervised process (context: spec, instance)."
)
OUTPUT = points.declare(
    "process.output", "filter", "One captured output line; PluginVeto discards it (context: instance, stream)."
)
RESTART = points.declare(
    "process.restart",
    "filter",
    "Seconds until an exited process restarts; NONE for never (context: instance, kind, attempt).",
)
TERMINATE = points.declare(
    "process.terminate", "around", "A process is stopped: (instance_id, *, grace, explicit)."
)


def _output_lines() -> int:
    return LIMITS.get("output_lines", OUTPUT_BUFFER_LINES)


def _descends(pid: int, ancestor: int) -> bool:
    """Whether *pid* is *ancestor* or was started by it, directly or not.

    ``agents.default_agent_command`` may be a wrapper (``uv run my-agent``), and
    then it is a child that registers. A process whose parent has exited belongs
    to nobody here, and where there is no ``/proc`` only the same pid counts.
    """
    while pid > 1 and pid != ancestor:
        try:
            # The command name, in parentheses, may hold spaces and parentheses.
            fields = Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()
            pid = int(fields[1])
        except (OSError, ValueError, IndexError):
            return False
    return pid == ancestor


def _signal_group(pid: int | None, sig: int) -> bool:
    """SIGTERM/SIGKILL the child's process group; False when it has none.

    A child started in its own session is a group leader, so ``killpg`` on its
    pid reaches everything it started. A child started *without* that (the
    thread backend, which WASIX requires) shares the **daemon's** group - and
    there ``killpg`` would kill the daemon itself. So the group path is used
    only when the backend actually created one.
    """
    if pid is None or not get_backend().has_process_groups:
        return False
    killpg = getattr(os, "killpg", None)
    if killpg is None:
        return False
    try:
        group = os.getpgid(pid)
        # The backend named above is the daemon's *default*; a child can have been
        # spawned on another one for itself alone (``spawn(backend="thread")``),
        # which leaves it in the daemon's own group. Whatever the configured
        # backend claims, never signal the group this process belongs to: that
        # kills the daemon (and, under a test run, the test runner with it).
        if group == os.getpgrp():
            return False
        killpg(group, sig)
        return True
    except (ProcessLookupError, PermissionError, AttributeError, OSError):
        return False


class ProcessSupervisor:
    """Spawns and supervises agent processes using asyncio subprocess APIs.

    All operations are non-blocking; output pumps run as incremental reader
    tasks with bounded in-memory buffers.
    """

    def __init__(
        self,
        settings: AgentsSection,
        repo: ProcessRepository,
        *,
        emitter: Callable[..., Awaitable[None]] | None = None,
        monitor_enabled: bool = True,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.emitter = emitter
        #: Awaited with the id of a process instance that has ended, before a restart.
        self.on_exit: Callable[[str], Awaitable[None]] | None = None
        self.restart_calc = build(
            "processes.restart_calculator",
            RestartCalculator,
            max_attempts=settings.restart_max_attempts,
            backoff_base=settings.restart_backoff_base,
            backoff_max=settings.restart_backoff_max,
        )
        self.instances: dict[str, ProcessInstance] = {}
        self.latest_by_agent: dict[str, str] = {}
        #: Whatever backend started the child (an asyncio process, or a thread-
        #: backed one); both expose pid/returncode/wait/terminate/kill.
        self._processes: dict = {}
        self._pump_tasks: dict[str, list[asyncio.Task]] = {}
        self._exit_watchers: dict[str, asyncio.Task] = {}
        #: Every exit watcher ever started for this supervisor, including ones
        #: already removed from :attr:`_exit_watchers` by ``_cleanup_tasks``
        #: while they were still running ``handle_exit``. :meth:`drain` needs
        #: those: they are the writes that were in flight at shutdown.
        self._watcher_tasks: set[asyncio.Task] = set()

        self._restart_tasks: dict[str, asyncio.Task] = {}
        self._registration_waiters: dict[str, asyncio.Future] = {}
        self._completed_agents: set[str] = set()
        self._stopping = False
        #: Fire-and-forget status writes (see :meth:`_sync_status`), kept so
        #: shutdown can wait for them instead of closing the database under a
        #: write that was already in flight.
        self._persist_tasks: set[asyncio.Task] = set()
        #: Warned once about a backend with no process groups.
        self._warned_no_groups = False
        self._monitor_enabled = monitor_enabled
        self._monitor_task: asyncio.Task | None = None
        self.restart_history: list[RestartRecord] = []

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self._monitor_enabled:
            self._monitor_task = asyncio.get_running_loop().create_task(self._monitor_loop())

    async def stop(self) -> None:
        self._stopping = True
        for task in self._restart_tasks.values():
            task.cancel()
        self._restart_tasks.clear()
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
        for instance_id in list(self.instances.keys()):
            await self.terminate_instance(instance_id, grace=self.settings.spawn_timeout, explicit=False)

    # ------------------------------------------------------------ spawning
    async def spawn(self, spec: ProcessSpec, *, parent_instance_id: str | None = None) -> ProcessInstance:
        """Spawn a process asynchronously; does not block the event loop."""
        spec = replace(spec, requested=replace(spec, argv=list(spec.argv), env=dict(spec.env), requested=None))
        return await points.call(SPAWN, self._spawn, spec, parent_instance_id=parent_instance_id)

    async def _spawn(self, spec: ProcessSpec, *, parent_instance_id: str | None = None) -> ProcessInstance:
        spec = await points.apply_async(SPEC, spec, parent_instance_id=parent_instance_id)
        instance = ProcessInstance(
            agent_id=spec.agent_id,
            session_id=spec.session_id,
            parent_instance_id=parent_instance_id,
            status=ProcessStatus.SPAWNING,
            argv=list(spec.argv),
            restart_policy=spec.restart_policy,
            # A background shell or a monitor script is not an agent: it will
            # never register or heartbeat, so the liveness monitor must not
            # mistake it for a stuck start (BG-01).
            kind=spec.kind,
            spec=spec.requested or spec,
        )
        self.instances[instance.instance_id] = instance
        self.latest_by_agent[spec.agent_id] = instance.instance_id
        await self.repo.insert(
            instance_id=instance.instance_id,
            agent_id=spec.agent_id,
            session_id=spec.session_id,
            parent_instance_id=parent_instance_id,
            status=instance.status.value,
            argv=instance.argv,
            restart_count=instance.restart_count,
        )
        env = dict(os.environ)
        env.update(child_environment())
        # ``spec.env`` wins over both: on a host, ``child_environment`` supplies
        # the import path a bare child would lack, but a *sandboxed* child has
        # been given a PYTHONPATH naming the mount, and overwriting it there sent
        # the guest the daemon's own host paths (`No module named 'agt'`).
        env.update(spec.env)
        env.setdefault("PYTHONUNBUFFERED", "1")
        env["AGT_PROCESS_INSTANCE_ID"] = instance.instance_id
        env = await points.apply_async(ENVIRONMENT, env, spec=spec, instance=instance)
        try:
            # The mechanism is a backend, not a direct asyncio call: WASIX has
            # no ``start_new_session`` and no asyncio pipe transports, so a
            # host there needs a different way to start the same child
            # (agt.processes.backend).
            process = await spawn(
                list(spec.argv),
                cwd=spec.cwd,
                env=env,
                new_session=True,
                backend=spec.backend or None,
            )
        except (OSError, ValueError) as exc:
            instance.status = ProcessStatus.FAILED
            instance.exit_code = -1
            instance.exit_kind = ProcessExitKind.FAILURE
            instance.exit_at = iso_now()
            await self.repo.update_fields(
                instance.instance_id, status="failed", exit_code=-1, exit_at=instance.exit_at
            )
            logger.error("failed to spawn agent %s: %s", spec.agent_id, exc)
            raise ProcessError(f"cannot spawn agent process: {exc}") from exc

        # A backend without process groups cannot reap a child's descendants on
        # kill; say so once, rather than pretending ``killpg`` worked.
        if not get_backend().has_process_groups and not self._warned_no_groups:
            self._warned_no_groups = True
            logger.warning(
                "process backend %r has no process groups: termination signals the"
                " direct child only, so a killed command's own children may survive",
                get_backend().name,
            )
        instance.os_pid = process.pid
        instance.status = ProcessStatus.STARTING
        await self.repo.update_fields(instance.instance_id, os_pid=process.pid, status="starting")
        self._processes[instance.instance_id] = process
        self._pump_tasks[instance.instance_id] = [
            asyncio.get_running_loop().create_task(self._pump(process.stdout, instance, "stdout")),
            asyncio.get_running_loop().create_task(self._pump(process.stderr, instance, "stderr")),
        ]
        watcher = asyncio.get_running_loop().create_task(
            self._exit_watcher(process, instance)
        )
        self._exit_watchers[instance.instance_id] = watcher
        self._watcher_tasks.add(watcher)
        watcher.add_done_callback(self._watcher_tasks.discard)
        await self._emit(
            PROCESS_STARTED,
            session_id=spec.session_id,
            agent_id=spec.agent_id,
            instance_id=instance.instance_id,
            os_pid=process.pid,
        )
        logger.info(
            "spawned process %s for agent %s (pid=%s)",
            instance.instance_id,
            spec.agent_id,
            process.pid,
        )
        return instance

    async def _pump(self, stream: asyncio.StreamReader | None, instance: ProcessInstance, name: str) -> None:
        """Incrementally capture output without unbounded memory use."""
        if stream is None:
            return
        while True:
            try:
                line = await stream.readline()
            except (ConnectionError, ValueError):
                break
            if not line:
                break
            text = line.decode(errors="replace").rstrip()
            try:
                text = points.apply(OUTPUT, text, instance=instance, stream=name)
            except PluginVeto:
                continue
            instance.output_buffer.append(f"[{name}] {text}")
            del instance.output_buffer[: -_output_lines()]
            logger.debug("agent %s %s: %s", instance.agent_id, name, text[:500])

    # ------------------------------------------------------------ registration
    def validate_registration(
        self, agent_id: str, process_instance_id: str, peer_pid: int | None
    ) -> dict:
        """Validate an agent's IPC registration against supervisor records.

        Raises :class:`AgentIdentityError` on any mismatch, which prevents
        impersonation of managed agents by unrelated local processes.
        """
        instance_id = self.latest_by_agent.get(agent_id)
        if instance_id is None:
            raise AgentIdentityError(f"agent {agent_id!r} was not spawned by this runtime")
        instance = self.instances.get(instance_id)
        if instance is None or instance.instance_id != process_instance_id:
            raise AgentIdentityError(
                f"process instance {process_instance_id!r} does not match expected"
                f" {instance_id!r} for agent {agent_id!r}"
            )
        if peer_pid is not None and instance.os_pid is not None and not _descends(peer_pid, instance.os_pid):
            raise AgentIdentityError(
                f"peer pid {peer_pid} is not spawned pid {instance.os_pid} or a child of it"
                f" for agent {agent_id!r}"
            )
        if instance.status not in (ProcessStatus.STARTING, ProcessStatus.READY, ProcessStatus.RUNNING):
            raise AgentIdentityError(
                f"agent {agent_id!r} process is not accepting registrations"
                f" (status={instance.status.value})"
            )
        was_starting = instance.status is ProcessStatus.STARTING
        instance.status = ProcessStatus.READY
        instance.last_heartbeat = iso_now()
        self._sync_status(instance)
        waiter = self._registration_waiters.pop(agent_id, None)
        if waiter is not None and not waiter.done():
            waiter.set_result(instance)
        if was_starting:
            logger.info("agent %s registered and ready (instance=%s)", agent_id, instance.instance_id)
        return {"agent_id": agent_id, "session_id": instance.session_id or ""}

    async def wait_ready(self, agent_id: str, timeout: float) -> ProcessInstance:
        """Await IPC registration of the agent's current process instance."""
        waiter: asyncio.Future = asyncio.get_running_loop().create_future()
        existing = self._registration_waiters.get(agent_id)
        if existing is not None and not existing.done():
            waiter = existing
        else:
            self._registration_waiters[agent_id] = waiter
            instance = self.get_by_agent(agent_id)
            if instance is not None and instance.status is ProcessStatus.READY:
                waiter.set_result(instance)
        try:
            return await asyncio.wait_for(waiter, timeout=timeout)
        except TimeoutError:
            self._registration_waiters.pop(agent_id, None)
            raise ProcessError(
                f"agent {agent_id!r} did not register within {timeout}s"
            ) from None

    async def heartbeat(self, agent_id: str, process_instance_id: str | None = None) -> None:
        instance = self.get_by_agent(agent_id)
        if instance is None:
            return
        if process_instance_id and process_instance_id != instance.instance_id:
            raise AgentIdentityError("heartbeat from stale process instance")
        instance.last_heartbeat = iso_now()
        if instance.status is ProcessStatus.READY:
            instance.status = ProcessStatus.RUNNING
            self._sync_status(instance)

    # ------------------------------------------------------------ exit/restart
    async def _exit_watcher(self, process, instance: ProcessInstance) -> None:
        """Await process termination and feed the result into the supervisor."""
        returncode = await process.wait()
        signal_name: str | None = None
        if returncode is not None and returncode < 0:
            try:
                signal_name = signal.Signals(-returncode).name
            except ValueError:
                signal_name = f"signal {-returncode}"
        await self._drain_output(instance.instance_id)
        await self.monitor_exit(instance.instance_id, returncode if returncode is not None else None, signal_name)

    async def _drain_output(self, instance_id: str) -> None:
        """Let the output pumps finish: the last lines may arrive after the exit.

        Bounded, because a grandchild that inherited the pipe keeps it open for
        as long as it lives, and the exit must not wait for that.
        """
        pumps = [task for task in self._pump_tasks.get(instance_id, ()) if not task.done()]
        if pumps:
            await asyncio.wait(pumps, timeout=LIMITS["output_drain"])

    async def monitor_exit(self, instance_id: str, exit_code: int | None, signal_name: str | None) -> None:
        """Called when an OS process exits (from an exit watcher task)."""
        instance = self.instances.get(instance_id)
        if instance is None or instance.status in (ProcessStatus.EXITED, ProcessStatus.FAILED, ProcessStatus.STOPPED):
            return
        explicitly = self._stopping or instance.exit_kind is ProcessExitKind.EXPLICIT
        if explicitly:
            # The supervisor asked this process to stop, so that is what happened
            # however it died: an agent that traps SIGTERM exits 0, while one that
            # does not returns -SIGTERM. Classifying the second case as SIGNAL
            # would record an explicit stop as a failure.
            kind = ProcessExitKind.EXPLICIT
        elif exit_code == 0 and signal_name is None:
            kind = ProcessExitKind.NORMAL
        elif exit_code is None:
            kind = ProcessExitKind.DISCONNECT
        else:
            kind = ProcessExitKind.SIGNAL if signal_name else ProcessExitKind.FAILURE
        await self.handle_exit(instance, exit_code, signal_name, kind)

    async def handle_exit(
        self,
        instance: ProcessInstance,
        exit_code: int | None,
        signal_name: str | None,
        kind: ProcessExitKind,
    ) -> None:
        instance.exit_code = exit_code
        instance.exit_signal = signal_name
        instance.exit_kind = kind
        instance.exit_at = iso_now()
        instance.status = (
            ProcessStatus.STOPPED
            if kind is ProcessExitKind.EXPLICIT
            else (ProcessStatus.FAILED if kind is not ProcessExitKind.NORMAL else ProcessStatus.EXITED)
        )
        self._sync_status(instance)
        # This coroutine runs inside the exit watcher; popping it is enough —
        # cancelling it here would abort handle_exit itself.
        self._cleanup_tasks(instance.instance_id, cancel_watcher=False)
        waiter = self._registration_waiters.pop(instance.agent_id, None)
        if waiter is not None and not waiter.done():
            waiter.set_exception(ProcessError(f"agent {instance.agent_id!r} process exited before registering"))
        if self.on_exit is not None:
            try:
                await self.on_exit(instance.instance_id)
            except Exception:
                logger.exception("exit handler failed for %s", instance.instance_id)
        await self._emit(
            PROCESS_EXITED,
            session_id=instance.session_id,
            agent_id=instance.agent_id,
            instance_id=instance.instance_id,
            exit_code=exit_code,
            signal=signal_name,
            kind=kind.value,
        )
        logger.info(
            "process %s (agent=%s) exited: code=%s signal=%s kind=%s",
            instance.instance_id,
            instance.agent_id,
            exit_code,
            signal_name,
            kind.value,
        )
        await self._maybe_restart(instance, kind)

    async def _maybe_restart(self, instance: ProcessInstance, kind: ProcessExitKind) -> None:
        if self._stopping:
            return
        attempts = instance.restart_count
        delay = points.apply(
            RESTART, self._restart_delay(instance, kind), instance=instance, kind=kind, attempt=attempts + 1
        )
        if delay is None:
            return
        instance.status = ProcessStatus.RESTARTING
        self._sync_status(instance)
        record = RestartRecord(
            instance_id=instance.instance_id,
            agent_id=instance.agent_id,
            attempt=attempts + 1,
            reason=f"exit kind={kind.value} code={instance.exit_code}",
        )
        self.restart_history.append(record)
        logger.info(
            "scheduling restart #%d for agent %s in %.2fs",
            attempts + 1,
            instance.agent_id,
            delay,
        )
        task = asyncio.get_running_loop().create_task(self._restart_later(instance, delay))
        self._restart_tasks[instance.agent_id] = task

    def _restart_delay(self, instance: ProcessInstance, kind: ProcessExitKind) -> float | None:
        """Seconds until *instance* restarts, or ``None`` when it does not."""
        if not instance.heartbeats:
            # A background shell or a monitor script is not restarted: it ran
            # once, it finished, and its exit code is its answer (BG-01).
            return None
        attempts = instance.restart_count
        if not self.restart_calc.should_restart(
            RestartPolicy(self._policy_for(instance.agent_id, instance)),
            exit_kind=kind,
            exit_code=instance.exit_code,
            explicitly_stopped=kind is ProcessExitKind.EXPLICIT,
            completed_ok=instance.agent_id in self._completed_agents,
            attempts=attempts,
        ):
            return None
        return self.restart_calc.backoff_delay(attempts + 1)

    async def _restart_later(self, instance: ProcessInstance, delay: float) -> None:
        await asyncio.sleep(delay)
        self._restart_tasks.pop(instance.agent_id, None)
        if self._stopping:
            return
        requested = instance.spec or ProcessSpec(
            agent_id=instance.agent_id,
            session_id=instance.session_id or "",
            argv=instance.argv,
            kind=instance.kind,
        )
        spec = replace(
            requested,
            argv=list(requested.argv),
            env=dict(requested.env),
            restart_policy=self._policy_for(instance.agent_id, instance),
        )
        try:
            new_instance = await self.spawn(spec, parent_instance_id=instance.instance_id)
        except ProcessError:
            # Its directory may be gone, for one. ``spawn`` has logged why.
            instance.status = ProcessStatus.FAILED
            self._sync_status(instance)
            return
        new_instance.restart_count = instance.restart_count + 1
        await self.repo.update_fields(
            new_instance.instance_id, restart_count=new_instance.restart_count
        )
        await self._emit(
            PROCESS_RESTARTED,
            session_id=instance.session_id,
            agent_id=instance.agent_id,
            old_instance_id=instance.instance_id,
            instance_id=new_instance.instance_id,
            attempt=new_instance.restart_count,
        )
        logger.info(
            "agent %s restarted as instance %s (attempt %d)",
            instance.agent_id,
            new_instance.instance_id,
            new_instance.restart_count,
        )

    def _policy_for(self, agent_id: str, instance: ProcessInstance) -> str:
        """Per-agent policy recorded at spawn time, falling back to the default."""
        if instance.restart_policy:
            return instance.restart_policy
        return self.settings.default_restart_policy.value

    def mark_completed(self, agent_id: str) -> None:
        """Suppress restarts for agents that finished their work gracefully."""
        self._completed_agents.add(agent_id)

    # ------------------------------------------------------------ termination
    async def terminate_instance(self, instance_id: str, *, grace: float = 10.0, explicit: bool = True) -> None:
        await points.call(TERMINATE, self._terminate, instance_id, grace=grace, explicit=explicit)

    async def _terminate(self, instance_id: str, *, grace: float, explicit: bool) -> None:
        instance = self.instances.get(instance_id)
        if instance is None:
            raise NotFoundError(f"process instance {instance_id!r} not found")
        if explicit:
            instance.exit_kind = ProcessExitKind.EXPLICIT
        process = self._processes.get(instance_id)
        if process is None or process.returncode is not None:
            return
        instance.status = ProcessStatus.STOPPING
        self._sync_status(instance)
        restart_task = self._restart_tasks.pop(instance.agent_id, None)
        if restart_task is not None:
            restart_task.cancel()
        if not _signal_group(process.pid, signal.SIGTERM):
            try:
                process.terminate()
            except ProcessLookupError:
                return
        try:
            await asyncio.wait_for(process.wait(), timeout=grace)
        except TimeoutError:
            logger.warning("agent %s ignored SIGTERM; sending SIGKILL", instance.agent_id)
            if not _signal_group(process.pid, signal.SIGKILL):
                process.kill()
            await process.wait()
        # The OS process has exited, but its terminal status is written by the
        # exit watcher, which wakes from the same ``process.wait()`` and may not
        # have run yet. A caller that gets control back here is entitled to see
        # the process stopped (tests and the restart policy both read it), so
        # wait for that write instead of racing it. ``asyncio.wait`` never
        # cancels the watcher and never raises its exception.
        watcher = self._exit_watchers.get(instance_id)
        if watcher is not None and watcher is not asyncio.current_task():
            await asyncio.wait({watcher}, timeout=grace)

    async def terminate_agent(self, agent_id: str, *, grace: float = 10.0) -> None:
        instance_id = self.latest_by_agent.get(agent_id)
        if instance_id is None:
            raise NotFoundError(f"agent {agent_id!r} has no process instance")
        await self.terminate_instance(instance_id, grace=grace, explicit=True)

    async def stop_all(self, grace: float = 10.0) -> None:
        self._stopping = True
        for task in self._restart_tasks.values():
            task.cancel()
        self._restart_tasks.clear()
        for instance_id in list(self._processes.keys()):
            try:
                await self.terminate_instance(instance_id, grace=grace, explicit=False)
            except NotFoundError:
                continue

    # ------------------------------------------------------------ monitoring
    async def _monitor_loop(self) -> None:
        """Detect missed heartbeats and startup that never registers."""
        while True:
            await asyncio.sleep(min(self.settings.heartbeat_interval, LIMITS["liveness_interval"]))
            await self.check_heartbeats()

    async def check_heartbeats(self) -> None:
        now = iso_now()
        for instance in list(self.instances.values()):
            if not instance.heartbeats:
                # A background shell (BG-01) or a monitor's script registers
                # nothing and heartbeats nothing; its silence is not a fault.
                continue
            if instance.status not in (ProcessStatus.READY, ProcessStatus.RUNNING, ProcessStatus.STARTING):
                continue
            stale_for = _seconds_since(instance.created_at)
            if instance.status is ProcessStatus.STARTING:
                if stale_for > self.settings.spawn_timeout:
                    await self._fail_stuck_start(instance)
                continue
            stale_for = _seconds_since(instance.last_heartbeat)
            if stale_for > self.settings.heartbeat_timeout:
                logger.warning(
                    "agent %s missed heartbeats (%.1fs); treating as disconnected",
                    instance.agent_id,
                    stale_for,
                )
                await self.terminate_instance(instance.instance_id, grace=LIMITS["stuck_grace"], explicit=False)
                await self.handle_exit(
                    instance, None, None, ProcessExitKind.DISCONNECT
                )
        _ = now

    async def _fail_stuck_start(self, instance: ProcessInstance) -> None:
        logger.warning("agent %s never registered; terminating stuck process", instance.agent_id)
        await self.terminate_instance(instance.instance_id, grace=LIMITS["stuck_grace"], explicit=False)
        instance.status = ProcessStatus.FAILED
        self._sync_status(instance)
        await self.handle_exit(instance, None, None, ProcessExitKind.DISCONNECT)

    # ------------------------------------------------------------ queries
    def get_by_agent(self, agent_id: str) -> ProcessInstance | None:
        instance_id = self.latest_by_agent.get(agent_id)
        return self.instances.get(instance_id) if instance_id else None

    def get_instance(self, instance_id: str) -> ProcessInstance:
        instance = self.instances.get(instance_id)
        if instance is None:
            raise NotFoundError(f"process instance {instance_id!r} not found")
        return instance

    def list_by_session(self, session_id: str) -> list[ProcessInstance]:
        return [i for i in self.instances.values() if i.session_id == session_id]

    def output_tail(self, agent_id: str, limit: int = 50) -> list[str]:
        instance = self.get_by_agent(agent_id)
        return list(instance.output_buffer[-limit:]) if instance else []

    def read_logs(self, instance_id: str, *, offset: int = 0, limit: int | None = None) -> dict:
        """Read captured output after a per-instance line cursor."""
        instance = self.instances.get(instance_id)
        if instance is None:
            return {"lines": [], "next_offset": offset, "status": "missing"}
        start = max(0, offset)
        limit = _output_lines() if limit is None else limit
        lines = instance.output_buffer[start : start + max(0, limit)]
        next_offset = start + len(lines)
        status = "running" if instance.status not in (
            ProcessStatus.EXITED, ProcessStatus.FAILED, ProcessStatus.STOPPED
        ) else "exited"
        return {"lines": lines, "next_offset": next_offset, "status": status}

    def background_shells(self, session_id: str | None = None) -> list[ProcessInstance]:
        """The live background shells (BG-01), optionally for one session.

        This is the daemon's own count — the footer's ``1 shell`` pill and the
        turn summary's ``· 1 shell still running`` both come from here, so the
        number the user reads is the number of supervised processes that are
        actually alive. An agent's process is *not* a shell: it is counted by
        the agent segment instead, which is why the kind is checked.
        """
        return [
            instance
            for instance in self.instances.values()
            if instance.kind == ProcessKind.BACKGROUND_SHELL
            and (session_id is None or instance.session_id == session_id)
            and instance.status
            in (
                ProcessStatus.STARTING,
                ProcessStatus.READY,
                ProcessStatus.RUNNING,
                ProcessStatus.RESTARTING,
            )
        ]

    def snapshot(self, instance: ProcessInstance) -> dict:
        return {
            "instance_id": instance.instance_id,
            "agent_id": instance.agent_id,
            "session_id": instance.session_id,
            "os_pid": instance.os_pid,
            "parent_instance_id": instance.parent_instance_id,
            "status": instance.status.value,
            "restart_count": instance.restart_count,
            "created_at": instance.created_at,
            "last_heartbeat": instance.last_heartbeat,
            "exit_code": instance.exit_code,
            "exit_signal": instance.exit_signal,
            "exit_kind": instance.exit_kind.value if instance.exit_kind else None,
            "exit_at": instance.exit_at,
        }

    def alive_pids(self) -> set[int]:
        return {
            i.os_pid
            for i in self.instances.values()
            if i.os_pid and i.status in (ProcessStatus.STARTING, ProcessStatus.READY, ProcessStatus.RUNNING)
        }

    def _cleanup_tasks(self, instance_id: str, *, cancel_watcher: bool = True) -> None:
        self._processes.pop(instance_id, None)
        watcher = self._exit_watchers.pop(instance_id, None)
        if watcher is not None and cancel_watcher:
            watcher.cancel()
        for task in self._pump_tasks.pop(instance_id, []):
            task.cancel()

    def _sync_status(self, instance: ProcessInstance) -> None:
        async def _persist() -> None:
            await self.repo.update_fields(instance.instance_id, status=instance.status.value)

        try:
            task = asyncio.get_running_loop().create_task(_persist())
        except RuntimeError:
            # No loop (a unit test driving the instance directly): the status
            # lives on the object, which is all such a caller reads.
            return
        # Tracked, not dropped: this write reaches the database, and a shutdown
        # that closed it while the write was queued turned a clean stop into
        # ``PersistenceError: Cannot operate on a closed database`` (measured on
        # WASIX). :meth:`drain` awaits these.
        self._persist_tasks.add(task)
        task.add_done_callback(self._persist_tasks.discard)

    async def drain(self, *, timeout: float = 5.0) -> None:
        """Wait for the status writes and exit watchers already in flight.

        Shutdown terminates processes, which *starts* work rather than finishing
        it: an exit watcher wakes, records the final status and emits the exit
        event through the database. Closing the database first used to fail both
        writes. Bounded, because a wedged watcher must not hold a shutdown open.
        """
        pending: list[asyncio.Task] = [
            task for task in self._watcher_tasks if not task.done()
        ]
        pending.extend(task for task in self._persist_tasks if not task.done())
        if not pending:
            return
        results = await asyncio.wait(pending, timeout=timeout)
        for task in results[1]:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def _emit(self, event_type: str, **payload) -> None:
        if self.emitter is None:
            return
        try:
            await self.emitter(event_type, **payload)
        except Exception:
            logger.exception("event emission failed for %s", event_type)


def _seconds_since(timestamp: str | None) -> float:
    if not timestamp:
        return 1e9
    from datetime import UTC, datetime

    try:
        dt = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    except ValueError:
        return 1e9
    return max(0.0, (datetime.now(UTC) - dt).total_seconds())
