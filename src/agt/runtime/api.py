"""Runtime API: routes every IPC request type to domain managers.

The TUI, the CLI and agent processes all speak this exact API — there is no
backdoor into runtime business logic or the database.
"""

from __future__ import annotations

import logging
import time

from agt import PROTOCOL_VERSION, __version__
from agt.agents.orchestrator import inbox_queue
from agt.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ProtocolError,
)
from agt.ipc.authentication import AuthManager
from agt.ipc.connection import Connection
from agt.ipc.protocol import KIND_AGENT, Frame
from agt.runtime.registry import ClientRegistry
from agt.runtime.reload import reload_config
from agt.runtime.usage import stats_report, usage_report

logger = logging.getLogger(__name__)


class ApiRouter:
    """Maps frame types to handler coroutines and enforces identity rules."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime
        self.auth = AuthManager(runtime.supervisor)
        self.registry = ClientRegistry()
        self.started_at = time.monotonic()
        self._routes = {
            "runtime.hello": self._hello,
            "runtime.status": self._status,
            "runtime.shutdown": self._shutdown,
            "events.subscribe": self._events_subscribe,
            "events.history": self._events_history,
            "session.create": self._session_create,
            "session.list": self._session_list,
            "session.get": self._session_get,
            "session.messages": self._session_messages,
            "session.undo": self._session_undo,
            "session.rename": self._session_rename,
            "session.fork": self._session_fork,
            "session.compact": self._session_compact,
            "session.archive": self._session_archive,
            "session.resume": self._session_resume,
            "session.suspend": self._session_suspend,
            "session.terminate": self._session_terminate,
            "session.delete": self._session_delete,
            "agent.spawn": self._agent_spawn,
            "agent.list": self._agent_list,
            "agent.get": self._agent_get,
            "agent.message": self._agent_message,
            "agent.interrupt": self._agent_interrupt,
            "agent.resume": self._agent_resume,
            "agent.terminate": self._agent_terminate,
            "agent.complete": self._agent_complete,
            "agent.fail": self._agent_fail,
            "agent.progress": self._agent_progress,
            "agent.heartbeat": self._agent_heartbeat,
            "agent.output": self._agent_output,
            "task.create": self._task_create,
            "task.list": self._task_list,
            "task.get": self._task_get,
            "task.assign": self._task_assign,
            "task.progress": self._task_progress,
            "task.complete": self._task_complete,
            "task.fail": self._task_fail,
            "task.cancel": self._task_cancel,
            "tool.execute": self._tool_execute,
            "permission.pending": self._permission_pending,
            "permission.respond": self._permission_respond,
            "workspace.register": self._workspace_register,
            "workspace.list": self._workspace_list,
            "workspace.worktrees": self._workspace_worktrees,
            "workspace.status": self._workspace_status,
            "workspace.review": self._workspace_review,
            "workspace.diff": self._workspace_diff,
            "workspace.log": self._workspace_log,
            "workspace.commit": self._workspace_commit,
            "workspace.merge": self._workspace_merge,
            "workspace.cleanup": self._workspace_cleanup,
            "broker.publish": self._broker_publish,
            "broker.create_queue": self._broker_create_queue,
            "broker.subscribe_queue": self._broker_subscribe_queue,
            "broker.unsubscribe_queue": self._broker_unsubscribe_queue,
            "broker.subscribe_topic": self._broker_subscribe_topic,
            "broker.unsubscribe_topic": self._broker_unsubscribe_topic,
            "broker.ack": self._broker_ack,
            "broker.nack": self._broker_nack,
            "broker.reject": self._broker_reject,
            "broker.status": self._broker_status,
            "broker.queues": self._broker_queues,
            "broker.inspect": self._broker_inspect,
            "broker.drain": self._broker_drain,
            "config.get": self._config_get,
            "config.reload": self._config_reload,
            "runtime.usage": self._runtime_usage,
            "runtime.stats": self._runtime_stats,
        }

    # ------------------------------------------------------------- dispatch
    async def handle_frame(self, conn: Connection, frame: Frame) -> dict | None:
        handler = self._routes.get(frame.type)
        if handler is None:
            raise ProtocolError(f"unknown request type {frame.type!r}")
        self.auth.assert_authorized_source(conn, frame)
        return await handler(conn, frame)

    def on_disconnect(self, conn: Connection) -> None:
        self.registry.remove(conn.connection_id)
        self.runtime.broker.on_connection_closed(conn.connection_id)
        logger.info("cleaned up connection %s", conn.connection_id)

    # ------------------------------------------------------------- runtime
    async def _hello(self, conn: Connection, frame: Frame) -> dict:
        welcome = await self.auth.authenticate(conn, frame.payload)
        record = self.registry.get(conn.connection_id) or self.registry.register(conn.connection_id)
        record.client_kind = conn.client_kind
        record.agent_id = conn.agent_id
        if conn.client_kind == KIND_AGENT:
            try:
                context = await self.runtime.orchestrator.context_for(conn.agent_id)
            except Exception:
                context = welcome["context"]
            await self.runtime.broker.subscribe_queue(conn, inbox_queue(conn.agent_id))
            await self.runtime.supervisor.heartbeat(conn.agent_id, conn.process_instance_id)
            enriched = dict(welcome["context"])
            enriched.update(context)
            enriched["inbox_queue"] = inbox_queue(conn.agent_id)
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
            **welcome,
        }

    async def _status(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return await self.runtime.status()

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
            workspace = await self.runtime.workspaces.register(payload["workspace_path"])
            workspace_id = workspace["id"]
        elif payload.get("workspace_id"):
            workspace_id = payload["workspace_id"]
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
        return {"sessions": sessions}

    async def _session_get(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        session_id = self._require(frame.payload, "session_id")
        summary = await self.runtime.sessions.summary(session_id)
        agents = await self.runtime.agents_repo.list_by_session(session_id)
        tasks = await self.runtime.tasks.list_all(session_id=session_id)
        return {"session": summary, "agents": agents, "tasks": tasks}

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
        row = await self.runtime.sessions.fork(
            self._require(payload, "session_id"), payload.get("name")
        )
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
            )
        else:
            session_id = self._require(payload, "session_id")
            session = await self.runtime.sessions.get(session_id)
            agent = await self.runtime.orchestrator.spawn_root(
                session, model=payload.get("model")
            )
        return {"agent": agent}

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
        self._require_own_agent(conn, agent_id)
        return {
            "agent": await self.runtime.orchestrator.handle_agent_completed(
                agent_id, frame.payload.get("result")
            )
        }

    async def _agent_fail(self, conn: Connection, frame: Frame) -> dict:
        agent_id = self._require(frame.payload, "agent_id")
        self._require_own_agent(conn, agent_id)
        return {
            "agent": await self.runtime.orchestrator.handle_agent_failed(
                agent_id, frame.payload.get("reason", "unspecified")
            )
        }

    async def _agent_progress(self, conn: Connection, frame: Frame) -> dict:
        agent_id = self._require(frame.payload, "agent_id")
        self._require_own_agent(conn, agent_id)
        await self.runtime.agents.report_progress(
            agent_id,
            frame.payload.get("message", ""),
            progress=frame.payload.get("progress"),
        )
        return {"ok": True}

    async def _agent_heartbeat(self, conn: Connection, frame: Frame) -> dict:
        _ = frame
        if conn.client_kind != KIND_AGENT or not conn.agent_id:
            raise AuthorizationError("agent.heartbeat is reserved for agent connections")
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
        if conn.client_kind != KIND_AGENT or not conn.agent_id:
            raise AuthorizationError("tool.execute is reserved for agent connections")
        payload = frame.payload
        agent_row = await self.runtime.agents.get(conn.agent_id)
        sandbox = payload.get("sandbox_root") or agent_row.get("workspace_path")
        return await self.runtime.tools.execute(
            agent_row=agent_row,
            tool=self._require(payload, "tool"),
            args=payload.get("args") or {},
            sandbox_root=sandbox,
        )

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
        return {
            "diff": await self.runtime.workspaces.diff(
                self._require(frame.payload, "path"),
                staged=bool(frame.payload.get("staged")),
            )
        }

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
        return await self.runtime.broker.subscribe_queue(
            conn,
            self._require(frame.payload, "queue"),
            frame.payload.get("consumer_tag"),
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
        return {"config": self.runtime.config.model_dump(mode="json")}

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

    # ------------------------------------------------------------- usage
    async def _runtime_usage(self, conn: Connection, frame: Frame) -> dict:
        _ = conn
        return await usage_report(self.runtime, frame.payload.get("session_id"))

    async def _runtime_stats(self, conn: Connection, frame: Frame) -> dict:
        _ = conn, frame
        return await stats_report(self.runtime)

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _require(payload: dict, key: str) -> str:
        value = payload.get(key)
        if not value:
            raise ProtocolError(f"missing required field {key!r}")
        return str(value)

    @staticmethod
    def _require_own_agent(conn: Connection, agent_id: str) -> None:
        if conn.client_kind != KIND_AGENT or conn.agent_id != agent_id:
            raise AuthenticationError(
                "only the agent's own connection may report completion or failure"
            )
