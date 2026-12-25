"""Runtime API: routes every IPC request type to domain managers.

The TUI, the CLI and agent processes all speak this exact API — there is no
backdoor into runtime business logic or the database.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path

from agt import PROTOCOL_VERSION, __version__
from agt.agents.definitions import load_definitions
from agt.agents.orchestrator import inbox_queue
from agt.exceptions import (
    AgtError,
    AuthorizationError,
    NotFoundError,
    ProtocolError,
    WorkspaceTrustRequiredError,
)
from agt.ipc.authentication import AuthManager
from agt.ipc.connection import Connection
from agt.ipc.protocol import KIND_AGENT, Frame
from agt.plugins import build, points, registry
from agt.runtime.authorization import authorize
from agt.runtime.plugin_admin import list_plugins, plugin_points, plugin_summary, reload_plugins
from agt.runtime.registry import ClientRegistry
from agt.runtime.reload import reload_config, set_config_value
from agt.runtime.usage import stats_report, usage_report
from agt.seams import limit
from agt.sessions.overview import SessionOverview
from agt.sessions.parity import PERMISSION_MODES
from agt.sessions.plans import plan_path_if_exists, write_plan_file
from agt.turns.plan_flow import apply_plan_decision
from agt.turns.recap import RECAP_NOTE, compose_recap, recap_from_items
from agt.turns.usage import context_report, session_usage_report
from agt.utils import iso_now
from agt.workspaces.listing import MAX_ENTRIES as MAX_LISTING_ENTRIES
from agt.workspaces.listing import collect
from agt.workspaces.references import parse_references

logger = logging.getLogger(__name__)

CAPABILITIES = points.declare(
    "ipc.capabilities", "filter", "What the daemon says it supports (context: runtime, connection)."
)
DISCONNECT = points.declare("ipc.disconnected", "event", "A client went away (context: runtime, connection).")

class ApiRouter:
    """Maps frame types to handler coroutines and enforces identity rules."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self.auth = build("ipc.auth", AuthManager, runtime.supervisor)
        self.registry = build("ipc.clients", ClientRegistry)
        # The resume picker (SESS-03) and the sessions page read one enriched
        # list: branch, last activity/outcome, model, goal phase and live state
        # are joined here, in batch, rather than by each client.
        self.session_overview = build(
            "runtime.session_overview",
            SessionOverview,
            runtime.db,
            turn_engine=getattr(runtime, "turn_engine", None),
            registry=self.registry,
        )
        self.started_at = time.monotonic()
        #: Permission requests of agent processes, by the connection that waits.
        self._asked: dict[str, set[str]] = {}
        self._withdrawing: set[asyncio.Task] = set()

    # ------------------------------------------------------------- dispatch
    async def handle_frame(self, conn: Connection, frame: Frame) -> dict | None:
        handler = METHODS.get(frame.type)
        if handler is None:
            raise ProtocolError(f"unknown request type {frame.type!r}")
        await authorize(self, conn, frame)
        return await handler(self, conn, frame)

    def on_disconnect(self, conn: Connection) -> None:
        self.registry.remove(conn.connection_id)
        self.runtime.broker.on_connection_closed(conn.connection_id)
        for request_id in self._asked.pop(conn.connection_id, ()):
            task = asyncio.get_running_loop().create_task(self._withdraw(request_id))
            self._withdrawing.add(task)
            task.add_done_callback(self._withdrawing.discard)
        points.emit(DISCONNECT, runtime=self.runtime, connection=conn)
        logger.info("cleaned up connection %s", conn.connection_id)

    async def _withdraw(self, request_id: str) -> None:
        """Take back a question that nobody waits for an answer to any more."""
        try:
            await self.runtime.permissions.respond(
                request_id, False, note="the agent that asked has gone", by="agt"
            )
        except AgtError as exc:  # answered already, or the daemon is stopping
            logger.debug("did not withdraw %s: %s", request_id, exc)

    async def on_process_exit(self, instance_id: str) -> None:
        """An agent's identity ends with its process.

        Another process can hold a connection made with it, a child that was
        left behind for one. It would go on acting for an agent the user
        stopped, and take messages from the inbox of the one restarted.
        """
        if self.runtime.ipc is None:
            return
        for conn in list(self.runtime.ipc.connections.values()):
            if conn.process_instance_id == instance_id:
                await conn.close("agent process exited")

    # ------------------------------------------------------------- runtime
    async def _hello(self, conn: Connection, frame: Frame) -> dict:
        welcome = await self.auth.authenticate(conn, frame.payload)
        record = self.registry.get(conn.connection_id) or self.registry.register(conn.connection_id)
        record.client_kind = conn.client_kind
        record.agent_id = conn.agent_id
        if conn.client_kind == KIND_AGENT:
            # authenticate() binds an agent identity only when the hello carried
            # one, so a KIND_AGENT connection always has it by now.
            agent_id = conn.agent_id
            assert agent_id is not None
            try:
                context = await self.runtime.orchestrator.context_for(conn.agent_id)
            except Exception:
                context = welcome["context"]
            await self.runtime.broker.subscribe_queue(conn, inbox_queue(agent_id))
            await self.runtime.supervisor.heartbeat(conn.agent_id, conn.process_instance_id)
            enriched = dict(welcome["context"])
            enriched.update(context)
            enriched["inbox_queue"] = inbox_queue(agent_id)
            welcome["context"] = enriched
            logger.info(
                "agent %s context delivered (session=%s)",
                conn.agent_id,
                context.get("session_id"),
            )
        return {
            "runtime_id": self.runtime.ipc.runtime_id if self.runtime.ipc else "",
            "version": __version__,
            "protocol_version": PROTOCOL_VERSION,
            "plugins": plugin_summary(),
            **welcome,
        }

    async def _status(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return await self.runtime.status()

    async def _capabilities(self, conn: Connection, frame: Frame) -> dict:
        """What this daemon can do, by request type and feature name.

        A client that attaches to a daemon older than itself cannot tell a
        refused feature from a missing one, and silently degrades: a TUI whose
        footer asks a pre-parity daemon for ``session.mode`` gets "unknown
        request type" and shows no mode pill, which reads as a TUI bug rather
        than a stale daemon. Reporting the route table lets a client say
        "restart the daemon" instead.
        """
        _ = frame
        report = {
            "version": __version__,
            "protocol_version": PROTOCOL_VERSION,
            "methods": sorted(METHODS),
            "pid": None,
        }
        return await points.apply_async(CAPABILITIES, report, runtime=self.runtime, connection=conn)

    async def _shutdown(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        # request_shutdown schedules the graceful-shutdown task itself.
        self.runtime.request_shutdown()
        return {"shutting_down": True}

    # ------------------------------------------------------------- events
    async def _events_subscribe(self, conn: Connection, frame: Frame) -> dict:
        patterns = self.registry.set_patterns(
            conn.connection_id, frame.payload.get("patterns") or ["*"]
        )
        return {"subscribed": True, "patterns": patterns}

    async def _events_history(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return await self.runtime.events_store.query(
            session_id=payload.get("session_id"),
            agent_id=payload.get("agent_id"),
            event_type=payload.get("event_type"),
            after_seq=payload.get("after_seq", 0),
            limit=min(int(payload.get("limit", 200)), 1000),
            ascending=payload.get("ascending", True),
            page=int(payload.get("page", 1)),
        )

    # ------------------------------------------------------------- sessions
    async def _session_create(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        name = payload.get("name") or "session"
        workspace_id = None
        if payload.get("workspace_path"):
            from pathlib import Path

            workspace_path = str(Path(payload["workspace_path"]).expanduser().resolve())
            if not await self.runtime.trust.is_trusted(workspace_path):
                raise WorkspaceTrustRequiredError(
                    f"workspace requires trust: {workspace_path}",
                    details={"workspace_path": workspace_path},
                )
            workspace = await self.runtime.workspaces.register(workspace_path)
            workspace_id = workspace["id"]
        elif payload.get("workspace_id"):
            workspace = await self.runtime.workspaces.repo.get(payload["workspace_id"])
            if workspace is None:
                raise NotFoundError(f"workspace {payload['workspace_id']!r} not found")
            if not await self.runtime.trust.is_trusted(workspace["path"]):
                raise WorkspaceTrustRequiredError(
                    f"workspace requires trust: {workspace['path']}",
                    details={"workspace_path": workspace["path"]},
                )
            workspace_id = workspace["id"]
        row = await self.runtime.sessions.create(
            name,
            prompt=payload.get("prompt"),
            workspace_id=workspace_id,
            model=payload.get("model"),
            execution_config=payload.get("execution_config"),
        )
        return {"session": row}

    async def _session_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        sessions = await self.runtime.sessions.list(frame.payload.get("statuses"))
        return {"sessions": await self.session_overview.enrich(sessions)}

    async def _session_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        summary = await self.runtime.sessions.summary(session_id)
        agents = await self.runtime.agents_repo.list_by_session(session_id)
        tasks = await self.runtime.tasks.list_all(session_id=session_id)
        return {
            "session": summary,
            "agents": agents,
            "tasks": tasks,
            "model": await self._model_in_use(session_id),
        }

    async def _model_in_use(self, session_id: str) -> dict:
        """The model and effort the session's next request will use; empty when unknown."""
        try:
            current = await self.runtime.models.resolve(session_id)
        except Exception:  # a label must not cost the page it is on
            logger.debug("no model for session %s", session_id, exc_info=True)
            return {}
        return {"model": current["model"], "effort": current["effort"]}

    async def _session_messages(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        messages = await self.runtime.conversations.list_messages(
            session_id,
            agent_id=frame.payload.get("agent_id"),
            limit=min(int(frame.payload.get("limit", 200)), 1000),
        )
        return {"messages": messages}

    async def _session_undo(self, conn: Connection, frame: Frame) -> dict:
        """Delete the newest message of a session (``/undo``).

        With no ``message_id`` the most recent message is removed — the
        conversation the user just saw. A specific ``message_id`` is honoured
        so the TUI can undo repeatedly by walking back from what it last read.
        """
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        message_id = frame.payload.get("message_id")
        if message_id:
            deleted = await self.runtime.conversations.delete_in_session(
                session_id, str(message_id)
            )
            return {"deleted": deleted, "message_id": message_id if deleted else None}
        last = await self.runtime.conversations.last_message(
            session_id, role=frame.payload.get("role")
        )
        if last is None:
            return {"deleted": False, "message_id": None}
        deleted = await self.runtime.conversations.delete_in_session(session_id, last["id"])
        return {
            "deleted": deleted,
            "message_id": last["id"] if deleted else None,
            "content": last.get("content"),
            "role": last.get("role"),
        }

    async def _session_rename(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        row = await self.runtime.sessions.rename(session_id, self._require(frame.payload, "name"))
        return {"session": row}

    async def _session_fork(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        session_id = self._require(payload, "session_id")
        source = await self.runtime.sessions.get(session_id)
        workspace_id = source.get("workspace_id")
        if workspace_id:
            workspace = await self.runtime.workspaces.get(workspace_id)
            if not await self.runtime.trust.is_trusted(workspace["path"]):
                raise WorkspaceTrustRequiredError(
                    f"workspace requires trust: {workspace['path']}",
                    details={"workspace_path": workspace["path"]},
                )
        elif source.get("workspace_path"):
            workspace_path = str(source["workspace_path"])
            if not await self.runtime.trust.is_trusted(workspace_path):
                raise WorkspaceTrustRequiredError(
                    f"workspace requires trust: {workspace_path}",
                    details={"workspace_path": workspace_path},
                )
        row = await self.runtime.sessions.fork(session_id, payload.get("name"))
        return {"session": row}

    async def _session_compact(self, conn: Connection, frame: Frame) -> dict:
        """Preview or truncate a session's transcript (``/compact``).

        ``dry_run`` defaults to **true**: the route deletes rows that cannot be
        restored, so the caller has to ask for the deletion explicitly. The TUI
        does that only when the user typed a count.
        """
        _ = conn
        payload = frame.payload
        return await self.runtime.sessions.compact(
            self._require(payload, "session_id"),
            keep=int(payload.get("keep", 20)),
            dry_run=bool(payload.get("dry_run", True)),
        )

    async def _session_archive(self, conn: Connection, frame: Frame) -> dict:
        return {"session": await self.runtime.sessions.archive(self._require(frame.payload, "session_id"))}

    async def _session_resume(self, conn: Connection, frame: Frame) -> dict:
        return {"session": await self.runtime.sessions.resume(self._require(frame.payload, "session_id"))}

    async def _session_suspend(self, conn: Connection, frame: Frame) -> dict:
        return {"session": await self.runtime.sessions.suspend(self._require(frame.payload, "session_id"))}

    async def _session_terminate(self, conn: Connection, frame: Frame) -> dict:
        return {"session": await self.runtime.sessions.terminate(self._require(frame.payload, "session_id"))}

    async def _session_delete(self, conn: Connection, frame: Frame) -> dict:
        session_id = self._require(frame.payload, "session_id")
        return await self.runtime.sessions.delete(session_id, confirm=bool(frame.payload.get("confirm")))

    # ------------------------------------------------------------- agents
    async def _agent_spawn(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        parent_id = payload.get("parent_id")
        if parent_id:
            agent = await self.runtime.orchestrator.spawn_subagent(
                parent_id,
                self._require(payload, "name"),
                role=payload.get("role"),
                model=payload.get("model"),
                definition=payload.get("definition"),
            )
        else:
            session_id = self._require(payload, "session_id")
            session = await self.runtime.sessions.get(session_id)
            agent = await self.runtime.orchestrator.spawn_root(
                session, model=payload.get("model")
            )
        return {"agent": agent}

    async def _commands_list(self, conn: Connection, frame: Frame) -> dict:
        """The project's custom slash commands, for the menu.

        The files live in the *workspace*, not in the TUI, so the daemon reads
        them and every client sees the same set — including a client whose cwd
        is somewhere else entirely.
        """
        _ = conn
        from agt.tui.templates import load_templates

        workspace = None
        session_id = frame.payload.get("session_id")
        if session_id:
            workspace = await self.runtime._resolve_session_workspace(str(session_id))
        if workspace is None:
            workspace = frame.payload.get("workspace")
        found = load_templates(workspace)
        return {"commands": found.rows(), "diagnostics": list(found.diagnostics)}

    async def _session_peers(self, conn: Connection, frame: Frame) -> dict:
        """Who ``SendMessage`` can address in a session, and what is queued for them.

        This is what the TUI's ``ListAgents``-equivalent view and the model tool
        both read, so an agent and the person watching it agree on the names.
        """
        _ = conn
        from agt.agents.messaging import Messenger

        session_id = self._require(frame.payload, "session_id")
        me = str(frame.payload.get("agent_id") or "")
        messenger = Messenger(self.runtime)
        rows = await messenger.list_agents(session_id, me=me)
        for row in rows:
            row["waiting"] = await messenger.waiting_messages(row["id"])
        return {"peers": rows}

    async def _agents_definitions(self, conn: Connection, frame: Frame) -> dict:
        """Every ``.agt/agents/*.md`` definition for a session's workspace.

        Definitions are file-based and belong to a *workspace*, not a session,
        so this resolves the workspace from the session when one is given. The
        diagnostics ride along: a definition that failed validation is named
        rather than silently missing from the list.
        """
        _ = conn
        session_id = frame.payload.get("session_id")
        workspace = frame.payload.get("workspace")
        if workspace is None and session_id:
            workspace = await self.runtime._resolve_session_workspace(session_id)
        found = load_definitions(workspace)
        return {
            "definitions": found.rows(),
            "diagnostics": list(found.diagnostics),
            "workspace": workspace or "",
        }

    async def _agent_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        agents = await self.runtime.agents.list(
            session_id=frame.payload.get("session_id"),
            statuses=frame.payload.get("statuses"),
        )
        return {"agents": agents}

    async def _agent_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        agent_id = self._require(frame.payload, "agent_id")
        row = await self.runtime.agents.get(agent_id)
        process = self.runtime.supervisor.get_by_agent(agent_id)
        children = await self.runtime.agents_repo.children(agent_id)
        context = await self.runtime.orchestrator.context_for(agent_id)
        return {
            "agent": row,
            "children": children,
            "process": self.runtime.supervisor.snapshot(process) if process else None,
            "context": context,
            "model": await self._model_in_use(row["session_id"]),
        }

    async def _agent_message(self, conn: Connection, frame: Frame) -> dict:
        payload = frame.payload
        target_agent_id = self._require(payload, "target_agent_id")
        sender = conn.agent_id
        result = await self.runtime.orchestrator.send_to_agent(
            target_agent_id,
            self._require(payload, "content"),
            sender_agent_id=sender,
            kind=payload.get("kind", "user_message" if sender is None else "agent_message"),
        )
        return {"message_id": result["message_id"]}

    async def _agent_interrupt(self, conn: Connection, frame: Frame) -> dict:
        return {"agent": await self.runtime.orchestrator.interrupt_agent(self._require(frame.payload, "agent_id"))}

    async def _agent_resume(self, conn: Connection, frame: Frame) -> dict:
        return {"agent": await self.runtime.orchestrator.resume_agent(self._require(frame.payload, "agent_id"))}

    async def _agent_terminate(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"agent": await self.runtime.orchestrator.terminate_agent(self._require(frame.payload, "agent_id"))}

    async def _agent_complete(self, conn: Connection, frame: Frame) -> dict:
        agent_id = self._require(frame.payload, "agent_id")
        return {
            "agent": await self.runtime.orchestrator.handle_agent_completed(
                agent_id, frame.payload.get("result")
            )
        }

    async def _agent_fail(self, conn: Connection, frame: Frame) -> dict:
        agent_id = self._require(frame.payload, "agent_id")
        return {
            "agent": await self.runtime.orchestrator.handle_agent_failed(
                agent_id, frame.payload.get("reason", "unspecified")
            )
        }

    async def _agent_progress(self, conn: Connection, frame: Frame) -> dict:
        agent_id = self._require(frame.payload, "agent_id")
        await self.runtime.agents.report_progress(
            agent_id,
            frame.payload.get("message", ""),
            progress=frame.payload.get("progress"),
        )
        return {"ok": True}

    async def _agent_heartbeat(self, conn: Connection, frame: Frame) -> dict:
        _ = frame
        await self.runtime.supervisor.heartbeat(conn.agent_id, conn.process_instance_id)
        return {"ok": True}

    async def _agent_output(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        agent_id = self._require(frame.payload, "agent_id")
        await self.runtime.agents.get(agent_id)
        return {"output": self.runtime.supervisor.output_tail(agent_id, limit=int(frame.payload.get("limit", 50)))}

    # ------------------------------------------------------------- tasks
    async def _task_create(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        task = await self.runtime.tasks.create(
            session_id=self._require(payload, "session_id"),
            title=self._require(payload, "title"),
            description=payload.get("description"),
            agent_id=payload.get("agent_id"),
            parent_task_id=payload.get("parent_task_id"),
            depends_on=payload.get("depends_on"),
        )
        return {"task": task}

    async def _task_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        tasks = await self.runtime.tasks.list_all(
            session_id=frame.payload.get("session_id"),
            agent_id=frame.payload.get("agent_id"),
            status=frame.payload.get("status"),
        )
        return {"tasks": tasks}

    async def _task_get(self, conn: Connection, frame: Frame) -> dict:
        return {"task": await self.runtime.tasks.get(self._require(frame.payload, "task_id"))}

    async def _task_assign(self, conn: Connection, frame: Frame) -> dict:
        payload = frame.payload
        return {
            "task": await self.runtime.tasks.assign(
                self._require(payload, "task_id"), self._require(payload, "agent_id")
            )
        }

    async def _task_progress(self, conn: Connection, frame: Frame) -> dict:
        payload = frame.payload
        return {
            "task": await self.runtime.tasks.update_progress(
                self._require(payload, "task_id"),
                float(payload.get("progress", 0)),
                message=payload.get("message"),
            )
        }

    async def _task_complete(self, conn: Connection, frame: Frame) -> dict:
        payload = frame.payload
        return {
            "task": await self.runtime.tasks.complete(
                self._require(payload, "task_id"), payload.get("result")
            )
        }

    async def _task_fail(self, conn: Connection, frame: Frame) -> dict:
        payload = frame.payload
        return {
            "task": await self.runtime.tasks.fail(
                self._require(payload, "task_id"), payload.get("reason", "unspecified")
            )
        }

    async def _task_cancel(self, conn: Connection, frame: Frame) -> dict:
        return {"task": await self.runtime.tasks.cancel(self._require(frame.payload, "task_id"))}

    # ------------------------------------------------------------- tools
    async def _tool_execute(self, conn: Connection, frame: Frame) -> dict:
        payload = frame.payload
        agent_row = await self.runtime.agents.get(conn.agent_id)
        sandbox = await self._sandbox_root(agent_row, payload.get("sandbox_root"))
        waiting: list[str] = []

        async def asked(request_id: str) -> None:
            waiting.append(request_id)
            if conn.closed:
                await self._withdraw(request_id)
            else:
                self._asked.setdefault(conn.connection_id, set()).add(request_id)

        try:
            return await self.runtime.tools.execute(
                agent_row=agent_row,
                tool=self._require(payload, "tool"),
                args=payload.get("args") or {},
                sandbox_root=sandbox,
                still_wanted=lambda: not conn.closed,
                on_requested=asked,
            )
        finally:
            self._asked.get(conn.connection_id, set()).difference_update(waiting)

    async def _sandbox_root(self, agent_row: dict, wanted: object) -> str | None:
        """Where a tool call is confined. The agent may narrow its directory, never leave it."""
        own = agent_row.get("workspace_path")
        if not wanted:
            return own
        roots = [own]
        if agent_row.get("worktree_id"):
            worktree = await self.runtime.workspaces.worktree_by_id(agent_row["worktree_id"])
            roots.append(worktree["path"] if worktree else None)
        chosen = Path(str(wanted)).resolve()
        if not any(root and chosen.is_relative_to(Path(root).resolve()) for root in roots):
            raise AuthorizationError(f"sandbox_root {str(wanted)!r} is outside the agent's workspace")
        return str(chosen)

    # ------------------------------------------------------------- permissions
    async def _permission_pending(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"requests": await self.runtime.permissions.list_pending()}

    async def _permission_respond(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        request = await self.runtime.permissions.respond(
            self._require(payload, "request_id"),
            bool(payload.get("approve")),
            note=payload.get("note"),
            by=conn.client_kind or "user",
        )
        return {"request": request}

    # ------------------------------------------------------------- workspace
    async def _workspace_files(self, conn: Connection, frame: Frame) -> dict:
        """List a session's workspace files and directories (``@`` mentions).

        The popup's data source (COMP-17). It is a *session* route, not a path
        route: the workspace root comes from the session, so a client cannot ask
        the daemon to enumerate ``/`` by guessing a path, and the answer is the
        tree the agent will actually read. The listing is bounded (entry count
        and depth) and honours ``.gitignore`` — see
        :mod:`agt.workspaces.listing` for why both matter.

        ``query`` is an optional case-insensitive substring pre-filter for very
        large trees; the *ranking* belongs to the client
        (:mod:`agt.tui.file_mentions`), because it is the popup's business and
        the daemon should not ship a scoring function to answer a keystroke.
        """
        _ = conn
        payload = frame.payload
        session_id = self._require(payload, "session_id")
        workspace = await self.runtime._resolve_session_workspace(session_id)
        if not workspace:
            # A session with no registered workspace has no tree to list. An
            # empty answer with a named reason beats an error the popup would
            # have to swallow: "no files" is a true, renderable fact.
            return {
                "root": "",
                "entries": [],
                "truncated": False,
                "source": "none",
                "ignored": True,
                "reason": "this session has no registered workspace",
            }
        most = limit("workspace.listing_entries", MAX_LISTING_ENTRIES)
        return collect(
            workspace,
            honour_gitignore=bool(payload.get("honour_gitignore", True)),
            include_dirs=bool(payload.get("include_dirs", True)),
            max_entries=min(int(payload.get("limit") or most), most),
            query=str(payload.get("query") or ""),
        )

    async def _workspace_register(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        workspace = await self.runtime.workspaces.register(
            self._require(frame.payload, "path"), name=frame.payload.get("name")
        )
        return {"workspace": workspace}

    async def _workspace_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return {"workspaces": await self.runtime.workspaces.list()}

    async def _workspace_worktrees(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        workspace_id = self._require(frame.payload, "workspace_id")
        await self.runtime.workspaces.get(workspace_id)
        return {"worktrees": await self.runtime.workspaces.list_worktrees(workspace_id)}

    async def _workspace_status(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        path = frame.payload.get("path")
        if not path:
            worktree = await self.runtime.workspaces.worktree_for_agent(frame.payload.get("agent_id", ""))
            path = worktree["path"] if worktree else None
        if not path:
            raise ProtocolError("workspace.status requires path or agent_id")
        return {"status": await self.runtime.workspaces.status(path)}

    async def _workspace_diff(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        result = await self.runtime.workspaces.diff(
            self._require(frame.payload, "path"),
            staged=bool(frame.payload.get("staged")),
        )
        return result.to_dict()

    async def _workspace_review(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return await self.runtime.workspaces.review(
            self._require(frame.payload, "path"),
            str(frame.payload.get("mode") or "uncommitted"),
        )

    async def _workspace_log(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {
            "log": await self.runtime.workspaces.commit_history(
                self._require(frame.payload, "path"),
                limit=int(frame.payload.get("limit", 20)),
            )
        }

    async def _workspace_commit(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return await self.runtime.workspaces.commit_worktree(
            self._require(payload, "path"),
            self._require(payload, "message"),
            author=payload.get("author"),
        )

    async def _workspace_merge(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return await self.runtime.workspaces.merge_worktree_branch(
            self._require(frame.payload, "worktree_id")
        )

    async def _workspace_cleanup(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return await self.runtime.workspaces.cleanup_worktree(
            self._require(frame.payload, "worktree_id")
        )

    # ------------------------------------------------------------- broker
    async def _broker_publish(self, conn: Connection, frame: Frame) -> dict:
        payload = frame.payload
        self.runtime.broker.require_running()
        return await self.runtime.broker.publish(
            queue=payload.get("queue"),
            topic=payload.get("topic"),
            payload=payload.get("payload") or {},
            durable=bool(payload.get("durable", True)),
            message_id=payload.get("message_id"),
            expire_seconds=payload.get("expire_seconds"),
            correlation_id=payload.get("correlation_id"),
            sender_agent_id=conn.agent_id,
            backpressure=payload.get("backpressure", "reject"),
            wait_timeout=float(payload.get("wait_timeout", 10.0)),
        )

    async def _broker_create_queue(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        self.runtime.broker.require_running()
        queue = await self.runtime.broker.queues.create(
            self._require(payload, "queue"),
            durable=bool(payload.get("durable", True)),
            capacity=payload.get("capacity"),
            visibility_timeout=payload.get("visibility_timeout"),
            max_retries=payload.get("max_retries"),
        )
        return {"queue": queue.name, "capacity": queue.capacity, "durable": queue.durable}

    async def _broker_subscribe_queue(self, conn: Connection, frame: Frame) -> dict:
        self.runtime.broker.require_running()
        tag = frame.payload.get("consumer_tag")
        return await self.runtime.broker.subscribe_queue(
            conn, self._require(frame.payload, "queue"), None if tag is None else str(tag)
        )

    async def _broker_unsubscribe_queue(self, conn: Connection, frame: Frame) -> dict:
        return await self.runtime.broker.unsubscribe_queue(self._require(frame.payload, "consumer_tag"))

    async def _broker_subscribe_topic(self, conn: Connection, frame: Frame) -> dict:
        self.runtime.broker.require_running()
        return self.runtime.broker.subscribe_topic(conn, self._require(frame.payload, "pattern"))

    async def _broker_unsubscribe_topic(self, conn: Connection, frame: Frame) -> dict:
        return self.runtime.broker.unsubscribe_topic(self._require(frame.payload, "subscription_id"))

    async def _broker_ack(self, conn: Connection, frame: Frame) -> dict:
        return await self.runtime.broker.ack(self._require(frame.payload, "delivery_id"))

    async def _broker_nack(self, conn: Connection, frame: Frame) -> dict:
        return await self.runtime.broker.nack(
            self._require(frame.payload, "delivery_id"),
            requeue=bool(frame.payload.get("requeue", True)),
        )

    async def _broker_reject(self, conn: Connection, frame: Frame) -> dict:
        return await self.runtime.broker.reject(
            self._require(frame.payload, "delivery_id"),
            frame.payload.get("reason", ""),
        )

    async def _broker_status(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return self.runtime.broker.status()

    async def _broker_queues(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return {"queues": self.runtime.broker.list_queues()}

    async def _broker_inspect(self, conn: Connection, frame: Frame) -> dict:
        return self.runtime.broker.queue_inspect(self._require(frame.payload, "queue"))

    async def _broker_drain(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        removed = await self.runtime.broker.queues.drain(self._require(frame.payload, "queue"))
        return {"drained": removed}

    # ------------------------------------------------------------- config
    async def _config_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return {"config": self.runtime.config.report()}

    async def _config_set(self, conn: Connection, frame: Frame) -> dict:
        """Set one ``table.name`` setting from the settings screen (CMD-02).

        The value is validated against the section's own model and written
        through the text-preserving editor before the daemon re-reads the file,
        so a typo is refused instead of saved and a change takes effect without a
        restart. A key outside the display/model tables is refused: the socket
        and the database cannot move under a live daemon.
        """
        _ = conn
        payload = frame.payload
        key = str(self._require(payload, "key"))
        if "value" not in payload:
            raise ProtocolError("config.set needs a value")
        try:
            result = await set_config_value(self.runtime, key, payload["value"])
        except ValueError as exc:
            raise ProtocolError(str(exc)) from None
        await self.runtime.dispatcher.emit(
            "config.changed",
            key=result["key"],
            value=result["value"],
            path=result["path"],
        )
        return result

    async def _config_reload(self, conn: Connection, frame: Frame) -> dict:
        """Re-read config.toml and report which values changed.

        Only the *reloadable* sections are applied: UI preferences and the model
        endpoint are read per use, so re-reading them is safe. Runtime paths,
        the socket and the database cannot move under a live daemon, and agents
        already running keep the environment they were spawned with — the reply
        names what changed and what needs a restart instead of implying more.
        """
        _ = conn, frame
        return await reload_config(self.runtime)

    # ------------------------------------------------------------- plugins
    async def _plugins_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return list_plugins()

    async def _plugins_reload(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return await reload_plugins(self.runtime)

    async def _plugins_points(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return await plugin_points()

    # ------------------------------------------------------------- usage
    async def _runtime_usage(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return await usage_report(self.runtime, frame.payload.get("session_id"))

    async def _runtime_stats(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return await stats_report(self.runtime)

    # ------------------------------------------------------------ turns
    async def _turn_submit(self, conn: Connection, frame: Frame) -> dict:
        """Accept a prompt for a session (``turn.submit``).

        ``queue`` false still queues when the session is busy; ``steer`` true
        delivers the prompt into the running turn at its next tool boundary.
        """
        _ = conn
        payload = frame.payload
        engine = self.runtime.turn_engine
        if engine is None:  # pragma: no cover - wired in lifecycle.start
            raise ProtocolError("the turn engine is not available")
        session_id = self._require(payload, "session_id")
        turn_payload, references = await self._turn_payload(session_id, payload)
        turn = await engine.submit(
            session_id,
            self._require(payload, "prompt"),
            source=payload.get("source") or "user",
            agent_id=payload.get("agent_id"),
            queue=bool(payload.get("queue", False)),
            model=payload.get("model"),
            effort=payload.get("effort"),
            payload=turn_payload,
            idempotency_key=payload.get("idempotency_key"),
        )
        return {"turn": turn, "references": references}

    async def _turn_payload(
        self, session_id: str, payload: dict
    ) -> tuple[dict | None, list[dict]]:
        """Validate a turn's ``files`` into the payload the engine stores (COMP-17).

        The composer sends the paths the user picked from the ``@`` menu as a
        structured list. They are re-validated here against the *session's*
        workspace root — the client is not trusted to stay inside it — and the
        canonical root-relative paths replace what was sent, so the model and the
        transcript agree on the spelling. No workspace, no references: a session
        without a root has nothing to mention.
        """
        turn_payload = payload.get("payload")
        turn_payload = dict(turn_payload) if isinstance(turn_payload, dict) else {}
        raw = payload.get("files") or payload.get("references")
        if not raw:
            return (turn_payload or None), []
        if not isinstance(raw, list):
            raise ProtocolError("files must be a list of workspace paths")
        workspace = await self.runtime._resolve_session_workspace(session_id)
        if not workspace:
            raise ProtocolError(
                "this session has no workspace, so it has no files to reference"
            )
        references = parse_references(workspace, raw)
        turn_payload["references"] = [
            reference.to_dict() for reference in references
        ]
        return turn_payload, list(turn_payload["references"])

    async def _turn_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {
            "turns": await self.runtime.turn_store.list(
                self._require(frame.payload, "session_id"),
                status=frame.payload.get("status"),
                limit=min(int(frame.payload.get("limit", 100)), 1000),
            )
        }

    async def _turn_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        row = await self.runtime.turn_store.get(self._require(frame.payload, "turn_id"))
        if row is None:
            raise NotFoundError(f"turn {frame.payload['turn_id']!r} not found")
        return {"turn": row}

    async def _turn_cancel(self, conn: Connection, frame: Frame) -> dict:
        """Interrupt the running turn (Esc), or one specific turn."""
        _ = conn
        payload = frame.payload
        session_id = self._require(payload, "session_id")
        reason = payload.get("reason", "interrupted by user")
        if payload.get("turn_id"):
            removed = await self.runtime.turn_store.remove(str(payload["turn_id"]))
            if removed is not None:
                return {"cancelled": True, "removed": True, "turn_id": payload["turn_id"]}
        cancelled = await self.runtime.turn_engine.cancel(session_id, reason=reason)
        return {"cancelled": cancelled}

    async def _turn_take_back(self, conn: Connection, frame: Frame) -> dict:
        """Remove a queued user prompt and give it back to the caller.

        Only ``source='user'`` rows are the user's to take back (COMP-28); the
        optional ``turn_id`` takes a specific one (the selection of COMP-36).
        """
        _ = conn
        removed = await self.runtime.turn_engine.take_back(
            self._require(frame.payload, "session_id"),
            turn_id=frame.payload.get("turn_id"),
        )
        return {"turn": removed, "prompt": (removed or {}).get("prompt")}

    async def _turn_queue(self, conn: Connection, frame: Frame) -> dict:
        session_id = self._require(frame.payload, "session_id")
        queued = await self.runtime.turn_store.queued(session_id, source="user")
        running = await self.runtime.turn_store.running(session_id)
        return {
            # Only the user's own prompts: the queue also holds steered input
            # and daemon notices, which are never listed or counted here
            # (COMP-28). Each row is what the queued block draws.
            "queued": [
                {
                    "id": row["id"],
                    "prompt": row["prompt"],
                    "source": row["source"],
                    "queued_at": row["queued_at"],
                }
                for row in queued
            ],
            "queued_count": len(queued),
            "running": running,
            # The turn a queued prompt belongs to: the one in flight, reported
            # by the engine rather than inferred from the row's status.
            "busy": self.runtime.turn_engine.is_running(session_id),
        }

    async def _turn_send_now(self, conn: Connection, frame: Frame) -> dict:
        """``ctrl+x ctrl+s``: deliver every queued user prompt to the running turn."""
        _ = conn
        sent = await self.runtime.turn_engine.send_now(
            self._require(frame.payload, "session_id")
        )
        return {"sent": sent}

    # ------------------------------------------------------------ items
    async def _items_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return {
            "items": await self.runtime.items.list(
                self._require(payload, "session_id"),
                after_seq=int(payload.get("after_seq", 0)),
                limit=min(int(payload.get("limit", 500)), 2000),
                include_hidden=bool(payload.get("include_hidden", False)),
            )
        }

    async def _items_hide(self, conn: Connection, frame: Frame) -> dict:
        """Hide transcript items from *after_seq* onwards (rewind)."""
        _ = conn
        payload = frame.payload
        hidden = await self.runtime.items.hide_after(
            self._require(payload, "session_id"), int(payload.get("after_seq", 0))
        )
        return {"hidden": hidden}

    # ------------------------------------------------------------ modes
    async def _session_mode_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        return {
            "mode": await self.runtime.modes.get(session_id),
            "modes": list(PERMISSION_MODES),
        }

    async def _session_mode_set(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        mode = await self.runtime.modes.set(
            self._require(frame.payload, "session_id"),
            self._require(frame.payload, "mode"),
        )
        return {"mode": mode}

    async def _session_mode_cycle(self, conn: Connection, frame: Frame) -> dict:
        """Shift+Tab: advance to the next mode and report the new one."""
        _ = conn
        mode = await self.runtime.modes.cycle(
            self._require(frame.payload, "session_id"),
            allow_bypass=bool(frame.payload.get("allow_bypass", True)),
        )
        return {"mode": mode}

    # ----------------------------------------------------- auto-compaction
    async def _session_autocompact(self, conn: Connection, frame: Frame) -> dict:
        """Read or set the session's auto-compaction threshold (CMD-12).

        One route for both, because the value is the same thing seen twice: a
        client that can display the window should be able to set it, and two
        routes would let the read path and the write path drift apart. No
        ``value`` (or an explicit ``null``) reads; ``"auto"`` or a positive
        token count sets. The reply is identical either way, so the caller can
        render the new state without a second round trip::

            {"autocompact": {"value": "auto"|150000, "tokens": 180000,
                             "floor": 1, "ceiling": 200000,
                             "source": "model"|"session"},
             "previous": {...}}   # only on a set

        ``value`` is what is *recorded*; ``tokens`` is what it resolves to, which
        is the number a window meter needs (``auto`` = the window × ``[model]
        autocompact_threshold``). A count above the window is refused rather
        than clamped: a threshold the user did not ask for is a setting that
        lies about itself.
        """
        _ = conn
        payload = frame.payload
        session_id = self._require(payload, "session_id")
        service = self.runtime.autocompact
        if service is None:  # pragma: no cover - wired in lifecycle.start
            raise ProtocolError("auto-compaction settings are not available")
        if payload.get("value") is None:
            return {"autocompact": await service.get(session_id)}
        result = await service.set(session_id, payload["value"], by=payload.get("by") or "user")
        return {"autocompact": result["setting"], "previous": result["previous"]}

    # ------------------------------------------------------ model + effort
    async def _model_get(self, conn: Connection, frame: Frame) -> dict:
        """What the next model request will use, and the catalogue behind it.

        CMD-06's picker draws this: the models the daemon knows (provider,
        context window and prices **when known**), the current one and the level
        it would run at, the saved default for new sessions, and what a change
        would cost this conversation.
        """
        _ = conn
        return await self.runtime.models.describe(frame.payload.get("session_id"))

    async def _model_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"models": await self.runtime.models.catalogue()}

    async def _model_set(self, conn: Connection, frame: Frame) -> dict:
        """``/model <name> [effort]`` and the picker's Enter / ``s``.

        ``scope`` is ``session`` (this session only, the picker's ``s``) or
        ``user`` (saved as the default for new sessions, the picker's Enter).
        The daemon writes both; the client edits no settings file.
        """
        _ = conn
        payload = frame.payload
        return await self.runtime.models.set(
            payload.get("session_id"),
            model=payload.get("model"),
            effort=payload.get("effort"),
            scope=payload.get("scope") or "session",
            by=payload.get("by") or "user",
        )

    async def _effort_set(self, conn: Connection, frame: Frame) -> dict:
        """``/effort <level>`` — the level, at ``session`` or ``user`` scope."""
        _ = conn
        payload = frame.payload
        return await self.runtime.models.set(
            payload.get("session_id"),
            effort=self._require(payload, "effort").strip(),
            scope=payload.get("scope") or "session",
            by=payload.get("by") or "user",
        )

    # ------------------------------------------------------------ plan
    async def _session_plan_get(self, conn: Connection, frame: Frame) -> dict:
        """The plan's text, whether it was approved, and *where its file is*.

        ``path`` is the file's absolute path **only when that file exists**
        (PLAN-02: the header above the composer reads ``Planning: <plan path>``
        and a path that is not there would be a lie, so the field is ``null``
        rather than a guess). Plan files are written by
        :meth:`_session_plan_set`, so a session written before this route grew
        the field reports ``path: null`` until its plan is stored again.
        """
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        row = await self.runtime.db.fetch_one(
            "SELECT plan_state FROM sessions WHERE id = ?", (session_id,)
        )
        if row is None:
            raise NotFoundError(f"session {session_id!r} not found")
        state = json.loads(row["plan_state"]) if row["plan_state"] else None
        path = None
        if isinstance(state, dict):
            if not state:
                # `plan_state` defaults to `'{}'`: an empty record is "no plan".
                state = None
            else:
                path = plan_path_if_exists(self.runtime.config, session_id)
                state = {**state, "path": path}
        return {"plan": state, "mode": await self.runtime.modes.get(session_id)}

    async def _session_plan_set(self, conn: Connection, frame: Frame) -> dict:
        """Record the plan the model wrote, and whether the user approved it.

        The plan is daemon-owned *and* on disk (design D21: ``<data
        dir>/plans/<session-id>.md``), because two surfaces name the file — the
        planning header (PLAN-02) and the approval dialog's ``ctrl+g`` row
        (PLAN-04/03). The database row stays the record; the file is the copy
        ``$EDITOR`` opens. A failed write does not fail the route: the plan is
        still recorded, and ``path`` then honestly says ``null``.
        """
        _ = conn
        payload = frame.payload
        session_id = self._require(payload, "session_id")
        content = payload.get("content") or ""
        path = None
        if content:
            try:
                path = str(write_plan_file(self.runtime.config, session_id, content))
            except OSError:
                logger.warning("could not write the plan file for %s", session_id, exc_info=True)
                path = None
        else:
            path = plan_path_if_exists(self.runtime.config, session_id)
        stored = json.dumps(
            {
                "content": content,
                "approved": bool(payload.get("approved", False)),
                "updated_at": iso_now(),
            }
        )
        await self.runtime.db.execute(
            "UPDATE sessions SET plan_state = ?, updated_at = ? WHERE id = ?",
            (stored, iso_now(), session_id),
        )
        await self.runtime.dispatcher.emit(
            "session.plan_updated",
            session_id=session_id,
            approved=bool(payload.get("approved", False)),
            path=path,
        )
        return {"plan": {**json.loads(stored), "path": path}}

    async def _session_plan_decide(self, conn: Connection, frame: Frame) -> dict:
        """Answer the plan approval dialog (PLAN-04) — one call, whole decision.

        The approval is a daemon permission request (``category="plan"``,
        ``operation="ExitPlanMode"``) that *any* client may decide, and agent
        connections may not (:mod:`agt.runtime.authorization` — a model must never
        approve its own plan). This route wraps the request decision and the
        two effects Claude Code's dialog has: approving switches the mode
        (``acceptEdits`` for option 1, ``default`` for option 2) and names an
        untitled session from the plan's first line; rejecting keeps plan mode
        and files any feedback text as the next user turn so the model revises.

        *choice* is the option key (``accept_edits``, ``accept_manual``,
        ``feedback``, ``clear_context``); a bare ``approve: bool`` is accepted
        too, for a client that only has a yes/no.
        """
        payload = frame.payload
        session_id = self._require(payload, "session_id")
        choice = str(payload.get("choice") or "")
        approve = bool(payload.get("approve", choice in {"accept_edits", "accept_manual", "clear_context"}))
        if not choice:
            choice = "approve" if approve else "reject"

        request_id = payload.get("request_id")
        decided = None
        if request_id:
            decided = await self.runtime.permissions.respond(
                str(request_id), approve, note=payload.get("feedback") or None, by="user"
            )
        result = await apply_plan_decision(
            self.runtime, session_id, approve=approve, choice=choice, by="user"
        )

        follow_up_turn = None
        feedback = str(payload.get("feedback") or "").strip()
        if not approve and feedback and payload.get("submit_feedback", True):
            follow_up_turn = await self.runtime.turn_engine.submit(session_id, feedback)

        return {**result, "request": decided, "turn": follow_up_turn}

    # ------------------------------------------------------------ grants
    async def _grant_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"grants": await self.runtime.grants.list(frame.payload.get("session_id"))}

    async def _grant_add(self, conn: Connection, frame: Frame) -> dict:
        """Remember a "don't ask again" decision."""
        _ = conn
        payload = frame.payload
        record = await self.runtime.grants.add(
            session_id=payload.get("session_id"),
            scope=payload.get("scope") or "session",
            kind=self._require(payload, "kind"),
            pattern=self._require(payload, "pattern"),
            decision=payload.get("decision") or "allow",
            expires_at=payload.get("expires_at"),
        )
        return {"grant": record}

    async def _grant_remove(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        removed = await self.runtime.grants.clear(
            session_id=payload.get("session_id"), scope=payload.get("scope")
        )
        return {"removed": removed}

    # ------------------------------------------------------------ todos
    async def _todos_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"todos": await self.runtime.todos.list(self._require(frame.payload, "session_id"))}

    async def _todos_replace(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        rows = await self.runtime.todos.replace(
            self._require(payload, "session_id"), payload.get("todos") or []
        )
        return {"todos": rows}

    async def _todos_update(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return {
            "todo": await self.runtime.todos.update_status(
                self._require(payload, "item_id"), self._require(payload, "status")
            )
        }

    # ------------------------------------------------------------ questions
    async def _questions_pending(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {
            "questions": await self.runtime.questions.pending(frame.payload.get("session_id"))
        }

    async def _questions_answer(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        answered = await self.runtime.questions.answer(
            self._require(payload, "question_id"),
            payload.get("answers") or [],
            by=payload.get("by") or "user",
        )
        return {"question": answered}

    # ------------------------------------------------------------ monitors
    async def _monitor_start(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        monitor = await self.runtime.monitors.start(
            session_id=self._require(payload, "session_id"),
            agent_id=payload.get("agent_id"),
            description=self._require(payload, "description"),
            process_id=payload.get("process_id"),
            command=payload.get("command"),
            deadline=(float(payload["deadline"]) if payload.get("deadline") else None),
            source=payload.get("source") or "process",
            max_events=payload.get("max_events"),
        )
        return {"monitor": monitor}

    async def _monitor_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {
            "monitors": await self.runtime.monitors.list(
                frame.payload.get("session_id"),
                running_only=bool(frame.payload.get("running_only", False)),
            )
        }

    async def _monitor_stop(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return {
            "monitor": await self.runtime.monitors.stop(
                self._require(payload, "monitor_id"), reason=payload.get("reason") or "stopped by user"
            )
        }

    # ------------------------------------------------------------ goals
    async def _goal_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        goal = await self.runtime.goals.get(self._require(frame.payload, "session_id"))
        return {
            "goal": goal,
            "stats": await self.runtime.goals.stats(goal) if goal is not None else None,
            "reason": await self.runtime.goals.reason(goal),
        }

    async def _goal_set(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return {
            "goal": await self.runtime.goals.set(
                self._require(payload, "session_id"), self._require(payload, "condition")
            )
        }

    async def _goal_clear(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"cleared": await self.runtime.goals.clear(self._require(frame.payload, "session_id"))}

    # ------------------------------------------------------------ schedules
    async def _schedule_create(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return {
            "schedule": await self.runtime.schedules.create(
                self._require(payload, "session_id"),
                self._require(payload, "prompt"),
                cron=payload.get("cron"),
                every=payload.get("every"),
                at=payload.get("at"),
                expires_at=payload.get("expires_at"),
            )
        }

    async def _schedule_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"schedules": await self.runtime.schedules.list(frame.payload.get("session_id"))}

    async def _schedule_delete(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {"deleted": await self.runtime.schedules.delete(self._require(frame.payload, "schedule_id"))}

    async def _schedule_pause(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        return {
            "schedule": await self.runtime.schedules.set_paused(
                self._require(payload, "schedule_id"), bool(payload.get("paused", True))
            )
        }

    # ------------------------------------------------------------ trust
    async def _trust_status(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        from agt.sessions.parity import normalize_workspace_path

        path = normalize_workspace_path(self._require(frame.payload, "workspace_path"))
        return {
            "workspace_path": path,
            "trusted": await self.runtime.trust.is_trusted(path),
            "pending": await self.runtime.trust.pending_records(),
        }

    async def _trust_set(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        payload = frame.payload
        from agt.sessions.parity import normalize_workspace_path

        path = normalize_workspace_path(self._require(payload, "workspace_path"))
        if payload.get("trusted", True):
            return await self.runtime.trust.trust(path, by=payload.get("by") or "user")
        await self.runtime.trust.revoke(path)
        return {"workspace_path": path, "trusted": False}

    # ------------------------------------------------------------ rewind
    async def _session_rewind(self, conn: Connection, frame: Frame) -> dict:
        """Restore files from a checkpoint and hide the newer transcript.

        ``dry_run`` defaults to **true**: restoring overwrites the user's files,
        so the caller has to ask for it explicitly. ``skipped`` names the files
        that are (or would be) left alone, with the reason.
        """
        _ = conn
        payload = frame.payload
        session_id = self._require(payload, "session_id")
        checkpoint_id = self._require(payload, "checkpoint_id")
        checkpoint = await self.runtime.db.fetch_one(
            "SELECT * FROM checkpoints WHERE id = ? AND session_id = ?",
            (checkpoint_id, session_id),
        )
        if checkpoint is None:
            raise NotFoundError(f"checkpoint {checkpoint_id!r} not found in this session")
        if bool(payload.get("dry_run", True)):
            return {"dry_run": True, **await self.runtime.checkpoints.preview(checkpoint_id), "restored": 0}
        result = await self.runtime.checkpoints.restore(checkpoint_id)
        hidden = await self.runtime.items.hide_after(
            session_id, int(payload.get("after_seq", 0))
        ) if payload.get("after_seq") is not None else 0
        await self.runtime.dispatcher.emit(
            "session.rewound",
            session_id=session_id,
            checkpoint_id=checkpoint_id,
            files_restored=result["files_restored"],
            files_skipped=len(result.get("skipped") or []),
        )
        return {**result, "dry_run": False, "hidden": hidden}

    async def _session_checkpoints(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return {
            "checkpoints": await self.runtime.checkpoints.list(
                self._require(frame.payload, "session_id")
            )
        }

    # ------------------------------------------------------------ instructions
    async def _instructions_list(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        session_id = frame.payload.get("session_id")
        workspace = frame.payload.get("workspace")
        if workspace is None and session_id:
            workspace = await self.runtime._resolve_session_workspace(session_id)
        files, memories = await self.runtime.instructions.load(workspace, self.runtime)
        self.runtime.instructions.loaded = files
        self.runtime.instructions.memory = memories
        diagnostics = list(self.runtime.instructions.diagnostics)
        return {
            "instructions": self.runtime.instructions.listing(),
            "system_prompt": await self.runtime.instructions.system_prompt(
                session_id=session_id,
                workspace=workspace,
                runtime=self.runtime,
            ),
            "diagnostics": diagnostics,
        }

    async def _external_target(self, frame: Frame) -> str:
        """The project a request is about, by ``workspace_path`` or ``session_id``."""
        path = frame.payload.get("workspace_path")
        if not path:
            path = await self.runtime._resolve_session_workspace(self._require(frame.payload, "session_id"))
        if not path:
            raise NotFoundError("the session has no workspace")
        return str(path)

    async def _instructions_external(self, conn: Connection, frame: Frame) -> dict:
        """What a project's instruction and memory files lead to outside it, and the user's answer."""
        _ = conn
        path = await self._external_target(frame)
        await self.runtime.instructions.load(path, self.runtime)
        files = [asdict(item) for item in self.runtime.instructions.external]
        return {
            "workspace_path": path,
            "decision": await self.runtime.trust.external_imports(path),
            "files": files,
        }

    async def _instructions_external_decide(self, conn: Connection, frame: Frame) -> dict:
        approve = frame.payload.get("approve")
        if not isinstance(approve, bool):
            raise ProtocolError("approve must be true or false")
        report = await self._instructions_external(conn, frame)
        report["decision"] = await self.runtime.trust.decide_external_imports(
            report["workspace_path"], approve=approve, files=report["files"]
        )
        return report

    # ------------------------------------------------------------ skills
    async def _skills_list(self, conn: Connection, frame: Frame) -> dict:
        """The ``SKILL.md`` packages a session's workspace can see (CMD-37).

        Skills live in *directories*, so the answer depends on which workspace is
        asked about: the route resolves it from ``session_id``, and accepts an
        explicit ``workspace`` for a client that has a cwd but no session yet —
        the same pair ``agents.definitions`` takes, for the same reason. The
        directories that were searched ride along because the empty case has to
        be able to say *where* it looked.

        ``reloaded`` is what makes ``/reload-skills`` observable: it is ``true``
        only on the caching path's explicit re-scan, and ``scans`` counts them, so
        a test (or a suspicious user) can tell a fresh read from a cached one.
        """
        _ = conn
        return await self._skill_scan(frame.payload, reload=False)

    async def _skills_reload(self, conn: Connection, frame: Frame) -> dict:
        """Re-read the skill directories, discarding the cached scan (EXT-05).

        Separate from ``skills.list`` rather than a flag on it, because the two
        are different promises: a list may be a cache, a reload never is, and a
        client that reloads deserves to know the read actually happened.
        """
        _ = conn
        return await self._skill_scan(frame.payload, reload=True)

    async def _skill_scan(self, payload: dict, *, reload: bool) -> dict:
        """One scan of the skill directories for the workspace *payload* names."""
        workspace = payload.get("workspace")
        session_id = payload.get("session_id")
        if workspace is None and session_id:
            workspace = await self.runtime._resolve_session_workspace(str(session_id))
        registry = self.runtime.skills
        if registry is None:  # pragma: no cover - wired in lifecycle.start
            raise ProtocolError("the skill registry is not available")
        found = registry.reload(workspace) if reload else registry.cached(workspace)
        return {
            "skills": found.rows(),
            "diagnostics": list(found.diagnostics),
            "directories": list(found.directories),
            "workspace": workspace or "",
            "reloaded": reload,
            "scans": registry.scans,
        }

    # ------------------------------------------------------------ usage
    async def _session_usage(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        return {
            "usage": await session_usage_report(self.runtime, session_id),
            "context": await context_report(self.runtime, session_id),
        }

    async def _session_recap(self, conn: Connection, frame: Frame) -> dict:
        """One line describing what this session has been about (SESS-19).

        Composed in the daemon because the item log is daemon state: a client
        that read the log itself would need the whole transcript to say one
        line, and two clients could disagree about the same session. The answer
        says it is a *description* of the record rather than a model's summary,
        so nobody reads it as one.
        """
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        session = await self.runtime.sessions.get(session_id)
        items = await self.runtime.items.list(session_id, limit=5000)
        line = recap_from_items(items, session_name=str(session.get("name") or ""))
        return {"recap": line, "line": compose_recap(line), "note": RECAP_NOTE}

    # ------------------------------------------------------- user shell mode
    async def _session_shell(self, conn: Connection, frame: Frame) -> dict:
        """Run a command the *user* typed with ``!`` (COMP-19).

        Claude Code's shell mode is not a model tool: the prompt starts with
        ``!``, the command runs in the session's workspace, the output appears
        in the transcript as a shell item, and the model is not involved at all.
        It still asks, though — a mutating command gets the same approval card
        the model's ``Bash`` would get, because a human typing ``rm -rf`` is
        exactly as consequential. A read-only command (``git status``, ``ls``)
        runs without a card, which is what makes ``!`` usable at all.

        The runner is :func:`agt.turns.tools.run_shell`, the same one ``Bash``
        uses, so the result shapes (``Error: Exit code N``, ``(no output)``, the
        timeout message) are identical and a user's command cannot behave in a
        way the model's cannot.
        """
        from agt.exceptions import PermissionDeniedError
        from agt.turns.tools import is_read_only_command, run_shell

        session_id = self._require(frame.payload, "session_id")
        command = self._require(frame.payload, "command")
        session = await self.runtime.sessions.summary(session_id)
        workspace = await self._session_workspace_path(session)
        agent_id = str(frame.payload.get("agent_id") or "")
        mode = str(session.get("permission_mode") or "default")

        # The same rule the engine applies to a tool: a mutating command asks,
        # a read-only one does not, and a session that bypasses permissions does
        # not either. Asking is what keeps ``!`` from being a hole in the mode
        # the user chose. A mode's own ``decide`` comes first, as it does there.
        verdict = await self.runtime.turn_engine.judge_user_command(session_id, command, mode, agent_id)
        if verdict == "ask" or (
            verdict is None
            and not is_read_only_command(command)
            and not self.runtime.modes.bypasses(mode)
        ):
            decision = await self.runtime.permissions.request(
                agent_id=agent_id or None,
                session_id=session_id,
                category="shell",
                operation="Shell",
                args={"command": command},
                reason="command typed with ! by the user",
                always_ask=verdict == "ask",
            )
            if decision.get("status") not in {"approved", "auto_approved"}:
                note = decision.get("note")
                raise PermissionDeniedError(
                    f"Not run · rejected{': ' + str(note) if note else ''}"
                )

        result = await run_shell(command, cwd=workspace)
        payload: dict = {
            "command": command,
            "ok": not result.is_error,
            "output": result.content,
            "exit_code": (result.data or {}).get("exit_code"),
            "duration_ms": self._shell_duration_ms(frame),
        }
        # The transcript row is worth keeping: a command the user ran is part of
        # what happened in the session, and Claude Code records it.
        try:
            await self.runtime.items.append(
                session_id,
                "shell",
                content=command,
                agent_id=agent_id or None,
                payload=payload,
            )
        except Exception:  # a transcript item must not lose the output
            logger.debug("could not record the shell item for %s", session_id, exc_info=True)
        return {"shell": payload}

    async def _session_workspace_path(self, session: dict) -> str | None:
        """The directory a session's commands run in, or ``None``.

        The session row carries a ``workspace_id``, not a path: resolving it is
        the daemon's job (the TUI never reads the database, ARCH-01), and a
        session with no workspace runs in the daemon's own directory rather than
        in a path invented here.
        """
        workspace_id = str(session.get("workspace_id") or "")
        if not workspace_id:
            return None
        try:
            workspace = await self.runtime.workspaces.get(workspace_id)
        except Exception:  # a missing workspace must not break !command
            logger.debug("workspace %s not found for a shell command", workspace_id)
            return None
        return str(workspace.get("path") or "") or None

    @staticmethod
    def _shell_duration_ms(frame: Frame) -> float | None:
        """How long the command took, when the caller timed it."""
        try:
            elapsed = float((frame.payload or {}).get("elapsed_ms") or 0)
        except (TypeError, ValueError):
            return None
        return elapsed or None

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _require(payload: dict, key: str) -> str:
        value = payload.get(key)
        if not value:
            raise ProtocolError(f"missing required field {key!r}")
        return str(value)


def _method(name: str) -> Callable[[ApiRouter, Connection, Frame], Awaitable[dict]]:
    """agt's own handler for a route, looked up when called so a subclass counts."""

    def handler(api: ApiRouter, conn: Connection, frame: Frame) -> Awaitable[dict]:
        return getattr(api, name)(conn, frame)

    handler.__name__ = name
    return handler


#: Read on every request, so a plugin's method is served as soon as it loads.
METHODS = registry(
    "ipc.methods",
    {
        "runtime.hello": _method("_hello"),
        "runtime.status": _method("_status"),
        "runtime.capabilities": _method("_capabilities"),
        "runtime.shutdown": _method("_shutdown"),
        "events.subscribe": _method("_events_subscribe"),
        "events.history": _method("_events_history"),
        "session.create": _method("_session_create"),
        "session.list": _method("_session_list"),
        "session.get": _method("_session_get"),
        "session.messages": _method("_session_messages"),
        "session.undo": _method("_session_undo"),
        "session.rename": _method("_session_rename"),
        "session.fork": _method("_session_fork"),
        "session.compact": _method("_session_compact"),
        "session.archive": _method("_session_archive"),
        "session.resume": _method("_session_resume"),
        "session.suspend": _method("_session_suspend"),
        "session.terminate": _method("_session_terminate"),
        "session.delete": _method("_session_delete"),
        "agent.spawn": _method("_agent_spawn"),
        "agent.list": _method("_agent_list"),
        "agents.definitions": _method("_agents_definitions"),
        "session.peers": _method("_session_peers"),
        "commands.list": _method("_commands_list"),
        "agent.get": _method("_agent_get"),
        "agent.message": _method("_agent_message"),
        "agent.interrupt": _method("_agent_interrupt"),
        "agent.resume": _method("_agent_resume"),
        "agent.terminate": _method("_agent_terminate"),
        "agent.complete": _method("_agent_complete"),
        "agent.fail": _method("_agent_fail"),
        "agent.progress": _method("_agent_progress"),
        "agent.heartbeat": _method("_agent_heartbeat"),
        "agent.output": _method("_agent_output"),
        "task.create": _method("_task_create"),
        "task.list": _method("_task_list"),
        "task.get": _method("_task_get"),
        "task.assign": _method("_task_assign"),
        "task.progress": _method("_task_progress"),
        "task.complete": _method("_task_complete"),
        "task.fail": _method("_task_fail"),
        "task.cancel": _method("_task_cancel"),
        "tool.execute": _method("_tool_execute"),
        "permission.pending": _method("_permission_pending"),
        "permission.respond": _method("_permission_respond"),
        "workspace.files": _method("_workspace_files"),
        "workspace.register": _method("_workspace_register"),
        "workspace.list": _method("_workspace_list"),
        "workspace.worktrees": _method("_workspace_worktrees"),
        "workspace.status": _method("_workspace_status"),
        "workspace.review": _method("_workspace_review"),
        "workspace.diff": _method("_workspace_diff"),
        "workspace.log": _method("_workspace_log"),
        "workspace.commit": _method("_workspace_commit"),
        "workspace.merge": _method("_workspace_merge"),
        "workspace.cleanup": _method("_workspace_cleanup"),
        "broker.publish": _method("_broker_publish"),
        "broker.create_queue": _method("_broker_create_queue"),
        "broker.subscribe_queue": _method("_broker_subscribe_queue"),
        "broker.unsubscribe_queue": _method("_broker_unsubscribe_queue"),
        "broker.subscribe_topic": _method("_broker_subscribe_topic"),
        "broker.unsubscribe_topic": _method("_broker_unsubscribe_topic"),
        "broker.ack": _method("_broker_ack"),
        "broker.nack": _method("_broker_nack"),
        "broker.reject": _method("_broker_reject"),
        "broker.status": _method("_broker_status"),
        "broker.queues": _method("_broker_queues"),
        "broker.inspect": _method("_broker_inspect"),
        "broker.drain": _method("_broker_drain"),
        "config.get": _method("_config_get"),
        "config.reload": _method("_config_reload"),
        "config.set": _method("_config_set"),
        "plugins.list": _method("_plugins_list"),
        "plugins.reload": _method("_plugins_reload"),
        "plugins.points": _method("_plugins_points"),
        "runtime.usage": _method("_runtime_usage"),
        "runtime.stats": _method("_runtime_stats"),
        # ── Claude Code parity (see AGENTS.md) ───────────────────────────
        "turn.submit": _method("_turn_submit"),
        "turn.list": _method("_turn_list"),
        "turn.get": _method("_turn_get"),
        "turn.cancel": _method("_turn_cancel"),
        "turn.take_back": _method("_turn_take_back"),
        "turn.queue": _method("_turn_queue"),
        "turn.send_now": _method("_turn_send_now"),
        "items.list": _method("_items_list"),
        "items.hide": _method("_items_hide"),
        "session.mode": _method("_session_mode_get"),
        "session.mode.set": _method("_session_mode_set"),
        "session.mode.cycle": _method("_session_mode_cycle"),
        "session.autocompact": _method("_session_autocompact"),
        "model.list": _method("_model_list"),
        "model.get": _method("_model_get"),
        "model.set": _method("_model_set"),
        "effort.set": _method("_effort_set"),
        "session.plan": _method("_session_plan_get"),
        "session.plan.set": _method("_session_plan_set"),
        "session.plan.decide": _method("_session_plan_decide"),
        "session.rewind": _method("_session_rewind"),
        "session.checkpoints": _method("_session_checkpoints"),
        "session.usage": _method("_session_usage"),
        "session.recap": _method("_session_recap"),
        "session.shell": _method("_session_shell"),
        "grant.list": _method("_grant_list"),
        "grant.add": _method("_grant_add"),
        "grant.remove": _method("_grant_remove"),
        "todos.get": _method("_todos_get"),
        "todos.replace": _method("_todos_replace"),
        "todos.update": _method("_todos_update"),
        "question.pending": _method("_questions_pending"),
        "question.answer": _method("_questions_answer"),
        "monitor.start": _method("_monitor_start"),
        "monitor.list": _method("_monitor_list"),
        "monitor.stop": _method("_monitor_stop"),
        "goal.get": _method("_goal_get"),
        "goal.set": _method("_goal_set"),
        "goal.clear": _method("_goal_clear"),
        "schedule.create": _method("_schedule_create"),
        "schedule.list": _method("_schedule_list"),
        "schedule.delete": _method("_schedule_delete"),
        "schedule.pause": _method("_schedule_pause"),
        "trust.status": _method("_trust_status"),
        "trust.set": _method("_trust_set"),
        "instructions.list": _method("_instructions_list"),
        "instructions.external": _method("_instructions_external"),
        "instructions.external.decide": _method("_instructions_external_decide"),
        "skills.list": _method("_skills_list"),
        "skills.reload": _method("_skills_reload"),
    },
    "IPC methods: request type -> ``async def handler(api, conn, frame) -> dict`` (``api.runtime``).",
)
