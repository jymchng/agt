"""Runtime lifecycle: assembly, startup, recovery, shutdown.

The runtime is fully independent of the TUI: it runs headless and serves
every client over the same versioned IPC protocol.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol, cast

from agt import __version__
from agt.agents.delegation import DelegationService
from agt.agents.hierarchy import Hierarchy
from agt.agents.manager import AgentManager
from agt.agents.orchestrator import AgentOrchestrator
from agt.broker.broker import Broker
from agt.config.models import AgtConfig
from agt.events.bus import EventBus
from agt.events.dispatcher import EventDispatcher
from agt.events.models import RUNTIME_STARTED, RUNTIME_STOPPED
from agt.events.store import EventStore
from agt.goals.service import GoalService
from agt.hooks import HookRegistry
from agt.instructions import InstructionLoader
from agt.ipc.messages import event_frame
from agt.ipc.server import IPCServer
from agt.monitors.manager import MonitorManager
from agt.permissions.manager import PermissionManager
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.plugin_data import PluginStore
from agt.persistence.repositories.agents import AgentRepository
from agt.persistence.repositories.broker import BrokerRepository
from agt.persistence.repositories.conversations import ConversationRepository
from agt.persistence.repositories.events import EventRepository
from agt.persistence.repositories.permissions import PermissionRepository
from agt.persistence.repositories.processes import ProcessRepository
from agt.persistence.repositories.sessions import SessionRepository
from agt.persistence.repositories.tasks import TaskRepository
from agt.persistence.repositories.workspaces import WorkspaceRepository
from agt.plugins import PluginVeto, build, points, registry
from agt.processes.supervisor import ProcessSupervisor
from agt.runtime.api import ApiRouter
from agt.runtime.authorization import may_see
from agt.runtime.services import ServiceRunner
from agt.runtime.tools import ToolExecutor
from agt.runtime.usage import runtime_usage
from agt.schedules.service import ScheduleService
from agt.sessions.autocompact import AutocompactService
from agt.sessions.manager import SessionManager
from agt.sessions.model_service import ModelService
from agt.sessions.parity import (
    CheckpointService,
    GrantService,
    ModeService,
    QuestionService,
    TodoService,
    TrustService,
)
from agt.skills.registry import SkillRegistry
from agt.tasks.manager import TaskManager
from agt.tasks.scheduler import TaskScheduler
from agt.turns.engine import TurnEngine
from agt.turns.items import ItemStore
from agt.turns.store import TurnStore
from agt.turns.usage import model_in_use
from agt.workspaces.manager import WorkspaceManager

logger = logging.getLogger(__name__)

#: Seconds, read when the part that uses them is built.
LIMITS = registry(
    "runtime.limits",
    {"scheduler_interval": 2.0, "tool_timeout": 30.0, "service_grace": 5.0},
    "Seconds the runtime waits: task scheduler sweep, tool default timeout, service cancellation.",
)

START = points.declare("runtime.start", "around", "The daemon assembles and starts every subsystem: (runtime).")
SHUTDOWN = points.declare("runtime.shutdown", "around", "The daemon stops every subsystem: (runtime, grace).")
ASSEMBLED = points.declare(
    "runtime.assembled", "event", "Every subsystem exists, none has started (context: runtime)."
)
READY = points.declare("runtime.ready", "event", "The runtime serves clients (context: runtime).")
STOPPING = points.declare("runtime.stopping", "event", "Shutdown begins; everything still works (context: runtime).")
STATUS = points.declare("runtime.status", "filter", "The answer to ``runtime.status`` (context: runtime).")
CLIENT_EVENT = points.declare(
    "ipc.event",
    "filter",
    "An event frame for one client; PluginVeto keeps it from that client (context: event, connection).",
)
SCHEDULE_TICK = points.declare("runtime.schedule_tick", "around", "One minute's scheduled prompts are fired: ().")
VALIDATE_PATH = points.declare(
    "runtime.validate_tool_path", "around", "Is a tool's path inside its sandbox: (sandbox_root, candidate)."
)


class _WorkspaceResolverSink(Protocol):
    """The callback seam :class:`WorkspaceManager` reads back with ``getattr``."""

    session_workspace_resolver: Callable[[str], Awaitable[str | None]]


class Runtime:
    """The runtime daemon: owns every subsystem and its lifecycle."""

    def __init__(
        self,
        config: AgtConfig,
        *,
        monitor_enabled: bool = True,
        config_path: str | None = None,
    ) -> None:
        self.config = config
        self.monitor_enabled = monitor_enabled
        self.db: Database | None = None
        self.ipc: IPCServer | None = None
        self.api: ApiRouter | None = None
        self.broker: Broker | None = None
        self.supervisor: ProcessSupervisor | None = None
        self.bus: EventBus | None = None
        self.events_store: EventStore | None = None
        self.dispatcher: EventDispatcher | None = None
        self.sessions: SessionManager | None = None
        self.agents: AgentManager | None = None
        self.agents_repo: AgentRepository | None = None
        self.orchestrator: AgentOrchestrator | None = None
        self.tasks: TaskManager | None = None
        self.permissions: PermissionManager | None = None
        self.tools: ToolExecutor | None = None
        self.workspaces: WorkspaceManager | None = None
        self.conversations: ConversationRepository | None = None
        self.scheduler: TaskScheduler | None = None
        # ── Claude Code parity services (see AGENTS.md) ──────────────────────
        self.turn_store: TurnStore | None = None
        self.items: ItemStore | None = None
        self.modes: ModeService | None = None
        self.autocompact: AutocompactService | None = None
        self.models: ModelService | None = None
        self.grants: GrantService | None = None
        self.todos: TodoService | None = None
        self.questions: QuestionService | None = None
        self.trust: TrustService | None = None
        self.checkpoints: CheckpointService | None = None
        self.instructions: InstructionLoader | None = None
        #: The skill packages discovered on disk (CMD-37); ``skills.list`` and
        #: ``skills.reload`` read and refresh it, so a scan happens once per
        #: workspace until something asks for a re-read.
        self.skills: SkillRegistry | None = None
        self.monitors: MonitorManager | None = None
        self.goals: GoalService | None = None
        self.schedules: ScheduleService | None = None
        self.turn_engine: TurnEngine | None = None
        self.delegation: DelegationService | None = None
        self._schedule_tick: asyncio.Task | None = None
        self._event_pump: asyncio.Task | None = None
        self.services: ServiceRunner = build("runtime.services", ServiceRunner, self)
        self._running = False
        #: Set while a shutdown is in progress; it is done when that has finished.
        self._stopped: asyncio.Event | None = None
        self._started_at = time.monotonic()
        self._shutdown_requested = asyncio.Event()
        #: The file the configuration was read from, when the daemon was given
        #: one. ``None`` means every value came from defaults or from code, in
        #: which case ``/reload`` has nothing to re-read and says so.
        self.config_path: str | None = config_path

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self._running:
            return
        await points.call(START, type(self)._start, self)

    async def _start(self) -> None:
        cfg = self.config
        self.db = build("runtime.db", Database, cfg.runtime.database_path)
        await build("runtime.migrator", Migrator, self.db).migrate()

        events_repo = build("runtime.events_repo", EventRepository, self.db)
        self.bus = build("runtime.bus", EventBus, max_queue_size=cfg.broker.event_buffer)
        self.events_store = build("runtime.events_store", EventStore, events_repo)
        self.dispatcher = build("runtime.dispatcher", EventDispatcher, self.events_store, self.bus)

        self.agents_repo = build("runtime.agents_repo", AgentRepository, self.db)
        sessions_repo = build("runtime.sessions_repo", SessionRepository, self.db)
        tasks_repo = build("runtime.tasks_repo", TaskRepository, self.db)
        processes_repo = build("runtime.processes_repo", ProcessRepository, self.db)
        self.processes_repo = processes_repo
        permissions_repo = build("runtime.permissions_repo", PermissionRepository, self.db)
        workspaces_repo = build("runtime.workspaces_repo", WorkspaceRepository, self.db)
        broker_repo = build("runtime.broker_repo", BrokerRepository, self.db)
        self.conversations = build("runtime.conversations", ConversationRepository, self.db)

        self.broker = build(
            "runtime.broker",
            Broker,
            cfg.broker,
            broker_repo,
            connection_provider=self._connection_provider,
            event_emitter=self._emit_event,
        )
        self.supervisor = build(
            "runtime.supervisor",
            ProcessSupervisor,
            cfg.agents,
            processes_repo,
            emitter=self._emit_event,
            monitor_enabled=self.monitor_enabled,
        )
        self.agents = build("runtime.agents", AgentManager, self.agents_repo, self._emit_event)
        hierarchy = build("runtime.hierarchy", Hierarchy, self.agents_repo, cfg.agents)
        # Where this daemon listens. Decided before the orchestrator so every
        # spawned agent is told the right transport (a WASIX host has no Unix
        # socket, and a child told only AGT_SOCKET_PATH cannot connect).
        from agt.ipc.transport import endpoint_from_config, write_token

        self.endpoint = endpoint_from_config(cfg.runtime)
        self.orchestrator = build(
            "runtime.orchestrator",
            AgentOrchestrator,
            cfg,
            self.supervisor,
            self.agents,
            hierarchy,
            self.agents_repo,
            self._emit_event,
            broker=self.broker,
            conversations=self.conversations,
            sessions=None,  # wired below (cycle)
            socket_path=str(cfg.runtime.socket_path),
            endpoint=self.endpoint,
        )
        self.sessions = build("runtime.sessions", SessionManager, sessions_repo, self.agents_repo, tasks_repo, self._emit_event)
        self.sessions.orchestrator = self.orchestrator
        self.sessions.conversations = self.conversations
        self.orchestrator.sessions = self.sessions
        self.tasks = build("runtime.tasks", TaskManager, tasks_repo, self._emit_event)
        self.tasks.orchestrator = self.orchestrator
        self.tasks.agents = self.agents
        self.orchestrator.tasks = self.tasks
        self.permissions = build(
            "runtime.permissions",
            PermissionManager,
            permissions_repo, self._emit_event,
            policy_overrides=cfg.permissions.model_dump(),
        )
        self.workspaces = build("runtime.workspaces", WorkspaceManager, workspaces_repo, cfg.workspaces, self._emit_event)
        # The workspace manager resolves a session to its ``workspace_id`` row;
        # everything else needs the *path*. Two contracts, two methods.
        # The callback is injected through the seam agt.workspaces.manager
        # reads back with ``getattr``; the cast names that seam's contract.
        cast(_WorkspaceResolverSink, self.workspaces).session_workspace_resolver = (
            self._resolve_session_workspace_id
        )
        self.orchestrator.workspaces = self.workspaces
        self.tools = build(
            "runtime.tools",
            ToolExecutor,
            self.permissions,
            self._emit_event,
            worktree_validator=self._validate_tool_path,
            default_timeout=LIMITS["tool_timeout"],
        )
        self.scheduler = build(
            "runtime.scheduler", TaskScheduler, self.tasks, self.agents, interval=LIMITS["scheduler_interval"]
        )

        # ── Claude Code parity services ─────────────────────────────────────
        self.turn_store = build("runtime.turn_store", TurnStore, self.db)
        self.items = build("runtime.items", ItemStore, self.db)
        self.modes = build("runtime.modes", ModeService, self.db, self._emit_event)
        # The auto-compaction threshold is per session and read on demand, so
        # ``/autocompact`` lands on what ``/context`` reports from the same
        # stored row (CMD-12); the trigger itself is SESS-10.
        self.autocompact = build(
            "runtime.autocompact",
            AutocompactService,
            self.db, lambda: self.config.model, self._emit_event,
            model_in_use=lambda session_id: model_in_use(self, session_id),
        )
        # The model/effort choice is read per request by the turn engine, so
        # ``/model`` lands on the next request rather than the next daemon run.
        self.models = build(
            "runtime.models",
            ModelService,
            self.db, self._emit_event, config_model=lambda: self.config.model
        )
        self.grants = build("runtime.grants", GrantService, self.db, self._emit_event)
        self.todos = build("runtime.todos", TodoService, self.db, self._emit_event)
        self.questions = build("runtime.questions", QuestionService, self.db, self._emit_event)
        self.trust = build("runtime.trust", TrustService, self.db, self._emit_event)
        self.checkpoints = build("runtime.checkpoints", CheckpointService, self.db, self._emit_event)
        self.instructions = build(
            "runtime.instructions",
            InstructionLoader,
            user_config_dir=Path(cfg.runtime.database_path).expanduser().parent,
            runtime=self,
        )
        # Skills are files, so the registry only caches a scan: ``/reload-skills``
        # re-reads the same directories and the next ``/skills`` shows the change
        # without a daemon restart (EXT-05).
        self.skills = build("runtime.skills", SkillRegistry, self)
        # Lifecycle hooks (EXT-01): ``config.toml``'s ``[hooks]`` plus the
        # workspace's ``.agt/hooks.json``. Built per call rather than cached,
        # because the workspace is per session and an edit to either file must
        # take effect on the next event, not the next daemon restart.
        self._hook_section = dict(getattr(cfg, "hooks", {}) or {})
        self.monitors = build("runtime.monitors", MonitorManager, self)
        self.goals = build("runtime.goals", GoalService, self)
        self.schedules = build("runtime.schedules", ScheduleService, self)
        self.turn_engine = build("runtime.turn_engine", TurnEngine, self, self._provider_for)
        self.delegation = build("runtime.delegation", DelegationService, self)

        self.api = build("runtime.api", ApiRouter, self)
        # The endpoint decides *where* the daemon listens; the transport module
        # creates the stream. ``unix`` (the default) keeps the historic socket
        # path and its vetting; ``tcp`` exists for platforms without
        # ``AF_UNIX`` (WASIX) and then requires a credential, because TCP
        # offers no kernel peer credentials.
        if self.endpoint.requires_token:
            assert self.endpoint.token_path is not None
            self.api.auth.expected_token = write_token(self.endpoint.token_path)
            # The daemon log must not carry the secret; the path is safe.
            logger.info("ipc token written to %s", self.endpoint.token_path)
        self.ipc = build(
            "runtime.ipc",
            IPCServer,
            cfg.runtime.socket_path,
            self.api.handle_frame,
            max_frame_size=cfg.broker.max_message_size,
            control_buffer=cfg.broker.outbound_buffer,
            event_buffer=cfg.broker.event_buffer,
            on_disconnect=self.api.on_disconnect,
            endpoint=self.endpoint,
        )
        self.supervisor.on_exit = self.api.on_process_exit

        await points.emit_async(ASSEMBLED, runtime=self)

        await self.agents.record_tool_limits()

        # Start subsystems: broker first (restores durable queues), then IPC.
        await self.broker.start()
        await self.supervisor.start()
        await self.ipc.start()
        # The socket the daemon *actually* bound, which is not always the one
        # configured: a refused directory relocates it to the per-uid fallback
        # under a hashed name (`agt.ipc.sockets`). A child told only the
        # configured path would knock on a door that does not exist and die
        # before registering, so the orchestrator (which builds every agent's
        # environment) is handed the live path, not the requested one.
        if self.orchestrator is not None:
            self.orchestrator.socket_path = str(self.ipc.socket_path)
        self._event_pump = asyncio.get_running_loop().create_task(self._pump_events_to_clients())
        self.scheduler.start()

        await self.orchestrator.recover()
        await self.monitors.recover()
        self._schedule_tick = asyncio.get_running_loop().create_task(self._schedule_loop())
        self._running = True
        self._started_at = time.monotonic()
        await self.dispatcher.emit(
            RUNTIME_STARTED,
            version=__version__,
            socket_path=str(cfg.runtime.socket_path),
            endpoint=(endpoint.describe() if (endpoint := getattr(self, "endpoint", None)) else ""),
            database_path=str(cfg.runtime.database_path),
        )
        logger.info(
            "runtime started: socket=%s db=%s",
            cfg.runtime.socket_path,
            cfg.runtime.database_path,
        )
        self.services.start()
        await points.emit_async(READY, runtime=self)

    async def shutdown(self, grace: float = 10.0) -> None:
        """Graceful shutdown: agents may checkpoint before termination."""
        if self._stopped is not None:
            # The daemon exits when this returns, so a second caller waits for
            # the shutdown in progress instead of cutting it short.
            await self._stopped.wait()
            return
        if not self._running:
            return
        self._stopped = asyncio.Event()
        try:
            await points.call(SHUTDOWN, type(self)._shutdown, self, grace)
        except Exception:
            # Skipping this would orphan every child process, so a plugin that
            # fails around a shutdown does not get to prevent it.
            if not self._running:
                raise
            logger.exception("a plugin failed around the shutdown; shutting down without it")
            await self._shutdown(grace)
        finally:
            self._stopped.set()
            self._stopped = None

    async def _shutdown(self, grace: float) -> None:
        if not self._running:
            return
        try:
            await points.emit_async(STOPPING, runtime=self)
        except PluginVeto as exc:
            logger.warning("a shutdown cannot be refused from %s: %s", STOPPING, exc)
        # Plugin services first: whatever they use is still there.
        await self.services.stop(LIMITS["service_grace"])
        self._running = False
        logger.info("runtime shutdown initiated (grace=%.1fs)", grace)
        try:
            if self.dispatcher is not None:
                await self.dispatcher.emit(RUNTIME_STOPPED, grace_seconds=grace)
        except Exception:
            logger.exception("failed to emit runtime.stopped")
        if self.scheduler is not None:
            await self.scheduler.stop()
        if self._schedule_tick is not None:
            self._schedule_tick.cancel()
            try:
                await self._schedule_tick
            except asyncio.CancelledError:
                pass
            self._schedule_tick = None
        if self.monitors is not None:
            for row in await self.monitors.list(running_only=True):
                await self.monitors.stop(row["id"], reason="daemon shutdown")
        # Stop accepting clients first so disconnect redeliveries run while
        # the broker and database are still alive.
        if self.ipc is not None:
            await self.ipc.stop()
        if self.broker is not None:
            await self.broker.stop()
        if self.supervisor is not None:
            await self.supervisor.stop_all(grace=grace)
            # Stopping processes *starts* work: each exit watcher wakes, records
            # the final status and emits the exit event, all through the
            # database. Closing it before those writes landed raised
            # ``PersistenceError: Cannot operate on a closed database`` and left
            # "Task exception was never retrieved" in the log (measured on a
            # real WASIX run), so they are drained first.
            await self.supervisor.drain()
        if self._event_pump is not None:
            self._event_pump.cancel()
            try:
                await self._event_pump
            except asyncio.CancelledError:
                pass
            self._event_pump = None
        # Let any queued cleanup tasks (disconnect redeliveries) settle.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        if self.db is not None:
            await self.db.close()
        logger.info("runtime stopped")

    def request_shutdown(self) -> asyncio.Task:
        """Schedule graceful shutdown from any context."""
        return asyncio.get_running_loop().create_task(self.shutdown(self.config.runtime.shutdown_grace_seconds))

    # ------------------------------------------------------------ helpers
    def store(self, plugin: str) -> PluginStore:
        """The key/value store of *plugin*, kept in agt's database."""
        return build("runtime.plugin_store", PluginStore, self.db, plugin)

    async def emit(
        self,
        event_type: str,
        *,
        session_id: str | None = None,
        agent_id: str | None = None,
        **payload: object,
    ) -> None:
        """Emit a runtime event of any type, a plugin's own included.

        It is stored and reaches every subscribed client, like agt's events.
        """
        await self._emit_event(event_type, session_id=session_id, agent_id=agent_id, **payload)

    async def _emit_event(
        self,
        event_type: str,
        *,
        session_id: str | None = None,
        agent_id: str | None = None,
        **payload: object,
    ) -> None:
        """The dispatcher's ``emit`` narrowed to the ``Awaitable[None]`` subsystems expect.

        Every subsystem that takes an emitter awaits it and ignores the result;
        the dispatcher returns the persisted envelope. Discarding it in one
        adapter keeps each subsystem's emitter contract honest instead of
        widening it to ``object`` everywhere.
        """
        dispatcher = self.dispatcher
        assert dispatcher is not None
        await dispatcher.emit(
            event_type, session_id=session_id, agent_id=agent_id, **payload
        )

    def _connection_provider(self, connection_id: str):
        if self.ipc is None:
            return None
        return self.ipc.connections.get(connection_id)

    async def start_monitor(
        self,
        *,
        session_id: str,
        agent_id: str | None,
        description: str,
        command: str | None = None,
        process_id: str | None = None,
        deadline: float | None = None,
        source: str = "process",
        pattern: str | None = None,
        pattern_is_regex: bool = False,
    ) -> dict:
        """Start a monitor for the model's ``Monitor`` tool (REND-16, MON-01).

        The tool calls this through ``ToolContext.start_monitor``; before this
        method existed the context field resolved to ``None`` and the handler
        refused with "Monitor is unavailable without a process supervisor", so
        the tool was declared and unusable.

        A thin method rather than a direct ``self.monitors.start`` at the call
        site: the manager is optional (a runtime built without monitoring has
        ``monitors = None``), and a caller should get one clear refusal instead
        of an ``AttributeError`` on ``None``.
        """
        if self.monitors is None:
            raise RuntimeError("monitoring is disabled in this runtime")
        return await self.monitors.start(
            session_id=session_id,
            agent_id=agent_id,
            description=description,
            command=command,
            process_id=process_id,
            deadline=deadline,
            source=source,
            pattern=pattern,
            pattern_is_regex=pattern_is_regex,
        )

    def hooks_for(self, workspace: str | None = None) -> HookRegistry:
        """The hooks that apply to *workspace*: user config plus its own file."""
        from agt.hooks import load_registry

        return load_registry(workspace, self._hook_section)

    async def _resolve_session_workspace_id(self, session_id: str) -> str | None:
        """The ``workspace_id`` row a session belongs to (what the repos key on)."""
        if self.sessions is None:
            return None
        try:
            row = await self.sessions.get(session_id)
        except Exception:
            return None
        return row.get("workspace_id")

    async def _resolve_session_workspace(self, session_id: str) -> str | None:
        """The filesystem root of the workspace *session_id* belongs to.

        Not the ``workspace_id``: callers use this as a **path** — it is the
        sandbox root for tool calls, the directory instructions are discovered
        from and the tree agent definitions are read out of. Returning the row
        id (``ws_…``) made all three silently resolve to nothing, so a session's
        ``.agt/agents`` and ``CLAUDE.md`` were never found.
        """
        if self.sessions is None or self.workspaces is None:
            return None
        try:
            row = await self.sessions.get(session_id)
            workspace_id = row.get("workspace_id")
            if not workspace_id:
                return None
            return await self.workspaces.workspace_path(workspace_id)
        except Exception:
            return None

    def _validate_tool_path(self, sandbox_root: str, candidate: str):
        from agt.workspaces.worktrees import WorktreeManager

        return points.call(
            VALIDATE_PATH, WorktreeManager.validate_within_workspace, sandbox_root, candidate
        )

    def _provider_for(self, config):
        """Build the provider named by *config* (overridable in tests)."""
        from agt.providers.registry import provider_for

        return provider_for(config)

    #: ``/context`` counts the tools the model is offered; the daemon owns that
    #: list, so the report asks the runtime rather than importing the registry
    #: itself (ARCH-01/02: one source of truth).
    def tool_specs(self):
        from agt.turns.tools import tool_specs as _tool_specs

        return _tool_specs()

    async def _schedule_loop(self) -> None:
        """Tick scheduled prompts once a minute, aligned to the minute."""
        while True:
            try:
                await asyncio.sleep(60 - (time.time() % 60))
                if self.schedules is not None:
                    await points.call(SCHEDULE_TICK, self.schedules.tick)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("schedule tick failed")

    async def _pump_events_to_clients(self) -> None:
        """Forward persisted runtime events to subscribed IPC clients."""
        assert self.bus is not None
        sub = await self.bus.subscribe(["*"], subscriber_id="ipc-pump")
        while True:
            event = await sub.queue.get()
            if self.ipc is None:
                continue
            assert self.api is not None
            for conn in list(self.ipc.connections.values()):
                if (
                    conn.authenticated
                    and may_see(conn, event)
                    and self.api.registry.matches(conn.connection_id, event.event_type)
                ):
                    try:
                        frame = await points.apply_async(
                            CLIENT_EVENT, event_frame(event), event=event, connection=conn
                        )
                    except PluginVeto:
                        continue
                    conn.send_event(frame)

    async def status(self) -> dict:
        assert self.sessions is not None and self.agents is not None and self.broker is not None
        assert self.permissions is not None and self.db is not None
        session_rows = await self.sessions.list()
        agent_rows = await self.agents.list()
        active_agents = [a for a in agent_rows if self.agents.is_active_status(a["status"])]
        # Agents that are *at work*, as opposed to merely live: ``ACTIVE_STATUSES``
        # includes ``idle`` (an agent that exists and can take a turn), so
        # counting it as "working" made the footer offer ``esc to interrupt``
        # for the life of the session and the spinner never retired. The chrome
        # needs the narrow signal, and it is the daemon's to define.
        working_agents = [
            a
            for a in agent_rows
            if str(a["status"]) in {"running", "waiting", "blocked"}
        ]
        pending_permissions = await self.permissions.list_pending()
        # The chrome's token meter needs a number on every poll; it is an
        # estimate, and ``usage_status`` says so (see agt.runtime.usage).
        usage = await runtime_usage(self)
        # Background work for the footer's pills: running background shells
        # (BG-01 — the supervised processes the Bash tool started with
        # ``run_in_background``) and running monitors. The shell count is the
        # supervisor's own list, because a *shell* is a kind of process: a plain
        # ``processes`` scan would also count agent processes, so the footer
        # would claim ``1 shell`` while an agent merely ran.
        shells = self.supervisor.background_shells() if self.supervisor is not None else []
        monitors = await self.db.fetch_one(
            "SELECT COUNT(*) AS n FROM monitors WHERE state = 'running'"
        )
        endpoint = getattr(self, "endpoint", None)
        report = {
            "version": __version__,
            "protocol_version": 1,
            "pid": None,
            "uptime_seconds": round(time.monotonic() - self._started_at, 2),
            "running": self._running,
            "sessions": {
                "total": len(session_rows),
                "active": sum(1 for s in session_rows if s["status"] == "active"),
            },
            "agents": {
                "total": len(agent_rows),
                "active": len(active_agents),
                # The count the chrome's "a turn is running" signal reads: an
                # idle agent is live but not working, and saying otherwise
                # makes the footer offer a stop key that would stop nothing.
                "working": len(working_agents),
            },
            # The welcome header names the model the next turn will use, with its
            # effort and protocol; the footer shows the model name alone.
            "model": self.config.model.name,
            "effort": self.config.model.effort,
            "provider": self.config.model.protocol,
            "broker": self.broker.status(),
            "pending_permissions": len(pending_permissions),
            "background": {
                "shells": len(shells),
                "monitors": int((monitors or {}).get("n") or 0),
            },
            # The socket the daemon really listens on. A refused directory
            # relocates it to the per-uid fallback (`agt.ipc.sockets`), so the
            # configured path alone would send a client to a door that does not
            # exist; the bound path is what a status reader must see.
            "socket_path": str(getattr(self.ipc, "socket_path", "") or self.config.runtime.socket_path),
            # The endpoint the daemon really listens on: a TCP runtime has no
            # socket file, and a client that only knew ``socket_path`` would look
            # for one that does not exist.
            "endpoint": endpoint.describe() if endpoint is not None else "",
            "database_path": str(self.config.runtime.database_path),
            **usage,
        }
        return await points.apply_async(STATUS, report, runtime=self)
