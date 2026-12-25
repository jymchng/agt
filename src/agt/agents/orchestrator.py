"""Agent orchestration: spawning, delegation, hierarchy limits and recovery."""

from __future__ import annotations

import asyncio
import logging
import os
import shlex
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from agt.agents.definitions import load_definitions
from agt.agents.hierarchy import Hierarchy
from agt.agents.manager import AgentManager
from agt.agents.models import AgentStatus
from agt.agents.tool_limits import child_limits
from agt.config.models import AgtConfig
from agt.events.models import AGENT_MESSAGE, AGENT_SPAWNED
from agt.exceptions import (
    AuthorizationError,
    LimitExceededError,
    NotFoundError,
    ProcessError,
)
from agt.persistence.repositories.agents import AgentRepository
from agt.plugins import NO_PLUGINS_ENV, host, points
from agt.processes.models import ProcessSpec
from agt.processes.supervisor import ProcessSupervisor
from agt.seams import limit, operation, wording
from agt.tasks.models import OPEN_STATUSES

if TYPE_CHECKING:
    from agt.broker import Broker
    from agt.sessions.manager import SessionManager

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]

ROOT = 0

#: Tells a child which configuration file to read its ``[plugins]`` from.
CONFIG_ENV = "AGT_CONFIG"

PROCESS_SPEC = points.declare(
    "agent.process",
    "filter",
    "The ProcessSpec an agent is about to be started with (context: agent). Its env holds the API key: never log it.",
)
CONTEXT = points.declare(
    "agent.context", "filter", "What a registering agent is told about itself (context: agent)."
)


def inbox_queue(agent_id: str) -> str:
    """Durable inbox queue name for an agent."""
    return f"agent:{agent_id}"


class AgentOrchestrator:
    """Coordinates autonomous execution: root agents, subagents, messaging, recovery."""

    def __init__(
        self,
        config: AgtConfig,
        supervisor: ProcessSupervisor,
        agent_manager: AgentManager,
        hierarchy: Hierarchy,
        agents_repo: AgentRepository,
        emitter: Emitter,
        *,
        broker: Broker | None = None,          # agt.broker.Broker (injected)
        workspaces=None,      # agt.workspaces.manager.WorkspaceManager (injected)
        conversations=None,   # ConversationRepository (injected)
        tasks=None,           # TaskManager (injected)
        sessions: SessionManager | None = None,
        socket_path: str | None = None,
        endpoint=None,
    ) -> None:
        self.config = config
        self.settings = config.agents
        self.model_settings = config.model
        self.supervisor = supervisor
        self.agents = agent_manager
        self.hierarchy = hierarchy
        self.agents_repo = agents_repo
        self.emitter = emitter
        self.broker = broker
        self.workspaces = workspaces
        self.conversations = conversations
        self.tasks = tasks
        self.sessions = sessions
        self.socket_path = socket_path
        #: The transport the runtime listens on, when it is not the historic Unix
        #: socket. It is forwarded to each child as the few environment keys in
        #: :mod:`agt.ipc.endpoint_env`; ``None`` means "unix at socket_path".
        self.endpoint = endpoint

    # ------------------------------------------------------------ spawning
    @property
    def default_model(self) -> str:
        """The model a new root agent uses: the ``[model]`` name, else the agents default."""
        return self.model_settings.name or self.settings.default_model

    @operation(
        "agent.spawn_root", "Start the main agent of a session: (orchestrator, session_row, model=, run_as=) -> agent row."
    )
    async def spawn_root(
        self, session_row: dict, *, model: str | None = None, run_as: dict | None = None
    ) -> dict:
        """*run_as* has the ``definition`` and ``tools`` of the agent, as in an agent's row.

        The agent of a fork or of a resumed session gets those of the one it
        follows, and a subagent's session what its parent and its definition leave.
        """
        agent = await self.agents.create(
            session_id=session_row["id"],
            name="main",
            role="root",
            model=model or self.default_model,
            workspace_path=None,
            **{key: run_as.get(key) for key in ("definition", "tools")} if run_as else {},
        )
        await self._start_agent_process(agent)
        await self.emitter(
            AGENT_SPAWNED,
            session_id=agent["session_id"],
            agent_id=agent["id"],
            name=agent["name"],
            role="root",
            parent_id=None,
        )
        return agent

    @operation(
        "agent.spawn", "Start a child agent: (orchestrator, parent_id, name, role=, model=, definition=) -> agent row."
    )
    async def spawn_subagent(
        self,
        parent_id: str,
        name: str,
        *,
        role: str | None = None,
        model: str | None = None,
        definition: str | None = None,
    ) -> dict:
        """Spawn a child of *parent_id*, optionally from an agent definition.

        A *definition* names a file under ``.agt/agents`` (see
        :mod:`agt.agents.definitions`). Its ``model`` fills in when the caller
        did not choose one, its ``tools``/``disallowedTools`` narrow what the
        agent may call (:mod:`agt.agents.tool_limits`; read now, once), and its
        body becomes the agent's prompt when the turn engine builds the system
        message. An unknown name is refused rather
        than silently spawning a blank agent under a name nobody defined.
        """
        parent = await self.agents.get(parent_id)
        await self.hierarchy.validate_spawn_depth(parent_id)
        await self.check_capacity(parent_id)
        workspace_path = await self._workspace_path_for(parent)
        spec = None
        definitions = load_definitions(workspace_path) if definition or role else None
        # A role that is a definition's name gets its prompt, so its limits too.
        limits = definitions.get(definition or role or "") if definitions is not None else None
        if definition:
            spec = limits
            if spec is None:
                raise NotFoundError(
                    f"no agent definition {definition!r} under .agt/agents in this workspace"
                )
            model = model or spec.model or None
            role = role or spec.name
        agent = await self.agents.create(
            session_id=parent["session_id"],
            name=name,
            role=role,
            parent_id=parent_id,
            model=model or parent.get("model") or self.default_model,
            workspace_path=workspace_path,
            definition=spec.name if spec is not None else None,
            tools=child_limits(parent, limits),
        )
        await self._start_agent_process(agent)
        await self.emitter(
            AGENT_SPAWNED,
            session_id=agent["session_id"],
            agent_id=agent["id"],
            name=name,
            role=role,
            parent_id=parent_id,
        )
        logger.info(
            "subagent %s (%s) spawned by %s in session %s",
            agent["id"],
            name,
            parent_id,
            parent["session_id"],
        )
        return agent

    @operation("agent.check_capacity", "Allow one more agent: (orchestrator, parent_id), or raise LimitExceededError.")
    async def check_capacity(self, parent_id: str) -> None:
        active = await self.agents.count_active_global()
        if active >= self.settings.max_concurrent_agents:
            raise LimitExceededError(
                f"concurrent agent limit {self.settings.max_concurrent_agents} reached"
            )

    async def _workspace_path_for(self, agent_row: dict) -> str | None:
        if self.workspaces is None:
            return None
        session = self.sessions and await self.sessions.get(agent_row["session_id"])
        workspace_id = session.get("workspace_id") if session else None
        if not workspace_id:
            return None
        return await self.workspaces.workspace_path(workspace_id)

    async def _start_agent_process(self, agent_row: dict) -> dict:
        """Ensure the inbox queue exists and launch the supervised process."""
        agent_id = agent_row["id"]
        if self.broker is not None:
            await self.broker.queues.ensure(inbox_queue(agent_id), durable=True)
        worktree_path = None
        if self.workspaces is not None:
            worktree = await self.workspaces.ensure_agent_worktree(agent_row)
            if worktree is not None:
                worktree_path = worktree["path"]
                await self.agents_repo.update_fields(agent_id, worktree_id=worktree["id"])
        workspace_path = await self._workspace_path_for(agent_row)
        await self.agents_repo.update_fields(agent_id, workspace_path=workspace_path)
        agent_row["workspace_path"] = workspace_path
        await self.agents.transition(agent_id, AgentStatus.STARTING)
        spec = self._build_spec(agent_row, worktree_path)
        await self._apply_session_isolation(agent_row, spec)
        spec = await points.apply_async(PROCESS_SPEC, spec, agent=agent_row)
        instance = await self.supervisor.spawn(spec)
        try:
            await self.supervisor.wait_ready(agent_id, timeout=self.settings.spawn_timeout)
        except ProcessError:
            await self.agents.transition(agent_id, AgentStatus.FAILED, reason="registration timeout")
            raise
        await self.agents.transition(agent_id, AgentStatus.IDLE)
        _ = instance
        return agent_row

    async def _apply_session_isolation(self, agent_row: dict, spec: ProcessSpec) -> None:
        """Run this agent in the sandbox its session asked for, if any.

        The request lives on the *session* (``execution_config``) and is copied
        down to the agent's own spec here, at spawn time. A child session created
        by ``Task`` therefore inherits nothing by default — it is a new session
        and starts on the host — which is what a caller wants unless it asked
        otherwise. Asking for a sandboxed subagent means
        ``execution_config={"backend": "wasmer"}``, which the delegation path
        accepts as ``DelegationService.run(..., backend="wasmer")``.

        Nothing here is Wasmer-specific: the environment, mounts and cwd a
        sandboxed child needs are computed by :mod:`agt.processes.sandbox`, and
        this method only asks whether the backend is one of those and, if so,
        hands the spec over to be rewritten. ``sandbox_available()`` is checked
        rather than assumed, because a host without the ``wasmer`` CLI cannot run
        one and a silent fallback to the host is the failure worth preventing.
        """
        config = await self._execution_config_for(agent_row.get("session_id"))
        name = str(config.get("backend") or "").strip().lower()
        if not name:
            return
        from agt.processes import sandbox
        from agt.processes.backend import _BACKENDS

        if name not in _BACKENDS:
            logger.warning(
                "session %s asked for execution backend %r, which does not exist;"
                " running it with the default backend instead",
                agent_row.get("session_id"),
                name,
            )
            return
        if name == "wasmer":
            if not sandbox.sandbox_available():
                logger.warning(
                    "session %s asked for a Wasmer sandbox but the %r CLI is not"
                    " available; running it on the host instead",
                    agent_row.get("session_id"),
                    "wasmer",
                )
                return
            if not sandbox.prepare(spec, checkout=_package_checkout()):
                return
        spec.backend = name

    async def _execution_config_for(self, session_id: str | None) -> dict:
        if not session_id or self.sessions is None:
            return {}
        row = await self.sessions.repo.get(session_id)
        if row is None or not row.get("execution_config"):
            return {}
        import json

        try:
            parsed = json.loads(row["execution_config"])
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _build_spec(self, agent_row: dict, worktree_path: str | None) -> ProcessSpec:
        env = {
            "AGT_SOCKET_PATH": self.socket_path or "",
            "AGT_AGENT_ID": agent_row["id"],
            "AGT_SESSION_ID": agent_row["session_id"],
            "AGT_AGENT_NAME": agent_row["name"],
            "AGT_PARENT_AGENT_ID": agent_row.get("parent_id") or "",
            "AGT_MODEL": agent_row.get("model") or "",
            "AGT_MODEL_BASE_URL": self.model_settings.base_url,
            "AGT_MODEL_TIMEOUT": str(self.model_settings.timeout),
            "AGT_MODEL_TEMPERATURE": str(self.model_settings.temperature),
        }
        # An agent built on the SDK loads the same plugins the daemon did.
        if not host.enabled:
            env[NO_PLUGINS_ENV] = "1"
        elif host._config_path:
            env[CONFIG_ENV] = os.path.abspath(os.path.expanduser(host._config_path))
        if self.model_settings.api_key:
            env["AGT_MODEL_API_KEY"] = self.model_settings.api_key
        if worktree_path:
            env["AGT_WORKTREE_PATH"] = worktree_path
        if workspace_path := agent_row.get("workspace_path"):
            env["AGT_WORKSPACE_PATH"] = str(workspace_path)
        if self.endpoint is not None and self.endpoint.kind != "unix":
            # A child that only received AGT_SOCKET_PATH would try a Unix socket
            # that the runtime never bound (it does not exist on WASIX).
            from agt.ipc.endpoint_env import child_environment

            env.update(child_environment(self.endpoint))
        return ProcessSpec(
            agent_id=agent_row["id"],
            session_id=agent_row["session_id"],
            argv=list(self.settings.default_agent_command),
            cwd=worktree_path or (workspace_path or None),
            env=env,
            restart_policy=self.settings.default_restart_policy.value,
        )

    # ------------------------------------------------------------ messaging
    @operation(
        "agent.send", "Put a message in an agent inbox: (orchestrator, target_id, content, sender_agent_id=, kind=)."
    )
    async def send_to_agent(
        self,
        target_agent_id: str,
        content: str,
        *,
        sender_agent_id: str | None = None,
        kind: str = "user_message",
    ) -> dict:
        """Deliver a message to an agent's durable inbox through the broker."""
        target = await self.agents.get(target_agent_id)
        if sender_agent_id:
            sender = await self.agents.get(sender_agent_id)
            if sender["session_id"] != target["session_id"]:
                raise AuthorizationError("cross-session agent messaging is not permitted")
        if self.conversations is not None:
            await self.conversations.append(
                session_id=target["session_id"],
                agent_id=target_agent_id,
                role="agent" if sender_agent_id else "user",
                content=content,
            )
        assert self.broker is not None  # wired by the runtime
        result = await self.broker.publish(
            queue=inbox_queue(target_agent_id),
            payload={
                "kind": kind,
                "content": content,
                "sender_agent_id": sender_agent_id,
                "session_id": target["session_id"],
            },
            durable=True,
            sender_agent_id=sender_agent_id,
        )
        await self.emitter(
            AGENT_MESSAGE,
            session_id=target["session_id"],
            agent_id=target_agent_id,
            sender_agent_id=sender_agent_id,
            kind=kind,
            message_id=result["message_id"],
        )
        target_row = await self.agents.get(target_agent_id)
        if target_row["status"] == AgentStatus.IDLE.value:
            await self.agents.transition(target_agent_id, AgentStatus.RUNNING)
        return result

    async def deliver_prompt(self, root_agent_id: str, prompt: str) -> dict:
        return await self.send_to_agent(root_agent_id, prompt, kind="prompt")

    # ------------------------------------------------------------ lifecycle events
    @operation("agent.completed", "An agent reported its result: (orchestrator, agent_id, result) -> row.")
    async def handle_agent_completed(self, agent_id: str, result: str | None) -> dict:
        row = await self.agents.transition(
            agent_id, AgentStatus.COMPLETED, reason="agent reported completion"
        )
        self.supervisor.mark_completed(agent_id)
        if self.conversations is not None and result:
            await self.conversations.append(
                session_id=row["session_id"], agent_id=agent_id, role="assistant", content=result
            )
        if row.get("parent_id"):
            await self.send_to_agent(
                row["parent_id"],
                result or "",
                sender_agent_id=agent_id,
                kind="child_result",
            )
        asyncio.get_running_loop().create_task(self._reap_later(agent_id))
        await self._maybe_complete_session(row["session_id"])
        return row

    @operation("agent.failed", "An agent reported failure: (orchestrator, agent_id, reason) -> row.")
    async def handle_agent_failed(self, agent_id: str, reason: str) -> dict:
        row = await self.agents.transition(
            agent_id, AgentStatus.FAILED, reason=reason or "agent reported failure"
        )
        if row.get("parent_id"):
            await self.send_to_agent(
                row["parent_id"],
                wording("agent.child_failed", "agent {agent_id} failed: {reason}", agent_id=agent_id, reason=reason),
                sender_agent_id=agent_id,
                kind="child_failed",
            )
        asyncio.get_running_loop().create_task(self._reap_later(agent_id))
        await self._maybe_complete_session(row["session_id"])
        return row

    async def _reap_later(self, agent_id: str, grace: float | None = None) -> None:
        """Give the process a moment to exit on its own, then terminate it."""
        await asyncio.sleep(limit("agent.reap_grace", 5.0) if grace is None else grace)
        instance = self.supervisor.get_by_agent(agent_id)
        if instance is not None and instance.status.value in ("starting", "ready", "running"):
            try:
                await self.supervisor.terminate_agent(agent_id, grace=5.0)
            except (NotFoundError, ProcessError):
                pass

    async def _maybe_complete_session(self, session_id: str) -> None:
        if self.sessions is None:
            return
        session = await self.sessions.get(session_id)
        if session["status"] != AgentStatus.IDLE.value and session["status"] != "active":
            return
        agents = await self.agents.list(session_id=session_id)
        if any(self.agents.is_active_status(agent["status"]) for agent in agents):
            return
        if self.tasks is not None:
            open_tasks = [
                t
                for t in await self.tasks.list_all(session_id=session_id)
                if t["status"] in OPEN_STATUSES
            ]
            if open_tasks:
                return
        await self.sessions.mark_completed(session_id)

    # ------------------------------------------------------------ control
    @operation("agent.interrupt", "(orchestrator, agent_id) -> row.")
    async def interrupt_agent(self, agent_id: str) -> dict:
        row = await self.agents.get(agent_id)
        assert self.broker is not None  # wired by the runtime
        await self.broker.publish(
            queue=inbox_queue(agent_id),
            payload={"kind": "control", "command": "interrupt"},
            durable=False,
        )
        if row["status"] == AgentStatus.RUNNING.value:
            return await self.agents.transition(agent_id, AgentStatus.WAITING, reason="interrupted")
        return row

    @operation("agent.resume", "(orchestrator, agent_id) -> row.")
    async def resume_agent(self, agent_id: str) -> dict:
        row = await self.agents.get(agent_id)
        assert self.broker is not None  # wired by the runtime
        await self.broker.publish(
            queue=inbox_queue(agent_id),
            payload={"kind": "control", "command": "resume"},
            durable=False,
        )
        if row["status"] in (AgentStatus.WAITING.value, AgentStatus.BLOCKED.value):
            return await self.agents.transition(agent_id, AgentStatus.RUNNING, reason="resumed")
        return row

    @operation("agent.terminate", "(orchestrator, agent_id) -> row.")
    async def terminate_agent(self, agent_id: str) -> dict:
        row = await self.agents.get(agent_id)
        try:
            await self.supervisor.terminate_agent(agent_id, grace=5.0)
        except (NotFoundError, ProcessError):
            logger.info("no live process for agent %s during terminate", agent_id)
        if self.agents.is_active_status(row["status"]):
            return await self.agents.transition(agent_id, AgentStatus.TERMINATED, reason="terminated")
        return row

    async def terminate_session(self, session_id: str) -> None:
        agents = await self.agents.list(session_id=session_id)
        for agent in agents:
            if self.agents.is_active_status(agent["status"]):
                await self.terminate_agent(agent["id"])
            if self.workspaces is not None:
                await self.workspaces.release_agent_worktree(agent["id"], cleanup_git=True)

    async def resume_session(self, session_id: str) -> None:
        """Respawn a root agent for a resumed session if none is active."""
        agents = await self.agents.list(session_id=session_id)
        if any(self.agents.is_active_status(agent["status"]) for agent in agents):
            return
        assert self.sessions is not None  # wired by the runtime
        session = await self.sessions.get(session_id)
        roots = [a for a in agents if a["parent_id"] is None]
        model = (roots[-1].get("model") if roots else None) or self.default_model
        await self.spawn_root(session, model=model, run_as=roots[-1] if roots else None)

    # ------------------------------------------------------------ recovery
    @operation("agent.recover", "Restart the agents a stopped daemon left behind: (orchestrator) -> ids.")
    async def recover(self) -> list[str]:
        """Respawn agents that were mid-flight when the daemon stopped."""
        recovered: list[str] = []
        active_sessions = set(await self.sessions.active_session_ids()) if self.sessions else set()
        for row in await self.agents_repo.list_all():
            if not self.agents.is_active_status(row["status"]):
                continue
            if row["session_id"] not in active_sessions:
                await self.agents.transition(row["id"], AgentStatus.INTERRUPTED, reason="session inactive")
                continue
            try:
                if row["status"] != AgentStatus.CREATED.value:
                    await self.agents.transition(row["id"], AgentStatus.INTERRUPTED, reason="runtime restart")
                await self.agents.transition(row["id"], AgentStatus.STARTING)
                await self._start_agent_process_from_row(row)
                recovered.append(row["id"])
            except Exception as exc:
                logger.warning("could not recover agent %s: %s", row["id"], exc)
                try:
                    await self.agents.transition(row["id"], AgentStatus.FAILED, reason=str(exc))
                except Exception:
                    pass
        if recovered:
            logger.info("recovered %d agents after restart", len(recovered))
        return recovered

    async def _start_agent_process_from_row(self, row: dict) -> None:
        worktree_path = None
        if row.get("worktree_id") and self.workspaces is not None:
            worktree = await self.workspaces.worktree_by_id(row["worktree_id"])
            if worktree is not None:
                worktree_path = worktree["path"]
        if self.broker is not None:
            await self.broker.queues.ensure(inbox_queue(row["id"]), durable=True)
        spec = await points.apply_async(PROCESS_SPEC, self._build_spec(row, worktree_path), agent=row)
        await self.supervisor.spawn(spec)
        await self.supervisor.wait_ready(row["id"], timeout=self.settings.spawn_timeout)
        await self.agents.transition(row["id"], AgentStatus.IDLE)

    # ------------------------------------------------------------ inspection
    async def describe_command(self) -> str:
        return shlex.join(self.settings.default_agent_command)

    async def context_for(self, agent_id: str) -> dict:
        """Execution context delivered to an agent at registration time."""
        row = await self.agents.get(agent_id)
        session = (
            await self.sessions.get(row["session_id"]) if self.sessions is not None else {}
        )
        worktree_path = None
        if row.get("worktree_id") and self.workspaces is not None:
            worktree = await self.workspaces.worktree_by_id(row["worktree_id"])
            worktree_path = worktree["path"] if worktree else None
        context = {
            "agent_id": agent_id,
            "session_id": row["session_id"],
            "parent_id": row.get("parent_id"),
            "name": row["name"],
            "role": row.get("role"),
            "model": row.get("model"),
            "workspace_path": row.get("workspace_path"),
            "worktree_path": worktree_path,
            "prompt": session.get("prompt"),
            "inbox_queue": inbox_queue(agent_id),
        }
        return await points.apply_async(CONTEXT, context, agent=row)


def _package_checkout() -> str | None:
    """The source directory agt is importable from, for a sandboxed child.

    A Wasmer guest starts with its own empty filesystem, so it cannot import the
    daemon's ``agt`` the way a host child does through an inherited
    ``PYTHONPATH``. Mounting the checkout this daemon is running from is what
    makes the sandboxed copy importable; a pip-installed agt has no checkout to
    mount and gets ``None`` rather than a wrong path.

    Two layouts count, and the order matters: a ``src`` layout (this repository)
    is found by the ``agt`` package sitting under ``<root>/src``, while an
    installed package sits in ``site-packages`` and has no checkout above it.
    """
    import agt

    package = os.path.dirname(os.path.abspath(agt.__file__))
    root = os.path.dirname(package)
    if os.path.basename(root) == "src" and os.path.isfile(
        os.path.join(root, "agt", "__init__.py")
    ):
        return os.path.dirname(root)
    if os.path.isfile(os.path.join(root, "agt", "__init__.py")):
        return root
    return None
