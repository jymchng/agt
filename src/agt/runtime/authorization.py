"""Who may call which IPC method.

``ipc.agent_access`` says for each method whether an *agent's* connection may
call it at all. What is not in it, a plugin's method included, is refused to
agents: an agent runs what a model decided, and must not make the decisions that
are the user's (approve a request, change the mode, grant, trust, configure).

``ipc.authorization`` holds the rules for what is left. A rule is
``rule(api, conn, frame)``, plain or ``async``; it raises to refuse the
request. Its key in the table is a method name or a pattern (``session.*``), and
every rule that matches must pass. A rule that fails in any way refuses, so a
broken one closes a method and never opens it.

This binds a connection to what it said it was. A process of the same user can
connect as ``cli`` instead, and no check here can tell (``docs/ipc-protocol.md``).
"""

from __future__ import annotations

import fnmatch
import inspect
from typing import Any

from agt.agents.orchestrator import inbox_queue
from agt.broker.queues import dlq_name
from agt.exceptions import AuthenticationError, AuthorizationError
from agt.ipc.protocol import KIND_AGENT, Frame
from agt.plugins import registry

__all__ = ["AGENT_ACCESS", "RULES", "authorize", "may_see"]

#: Every agent's inbox starts with this.
_INBOX = inbox_queue("")


def _is_agent(conn: Any) -> bool:
    return conn.client_kind == KIND_AGENT or bool(conn.agent_id)


def _bound_source(api: Any, conn: Any, frame: Frame) -> None:
    """A frame may not name another agent than the connection's own."""
    api.auth.assert_authorized_source(conn, frame)


def _own_agent(api: Any, conn: Any, frame: Frame) -> None:
    agent_id = api._require(frame.payload, "agent_id")
    if conn.client_kind != KIND_AGENT or conn.agent_id != agent_id:
        raise AuthenticationError("only the agent's own connection may report completion or failure")


def _agents_only(api: Any, conn: Any, frame: Frame) -> None:
    if conn.client_kind != KIND_AGENT or not conn.agent_id:
        raise AuthorizationError(f"{frame.type} is reserved for agent connections")


def _clients_only(api: Any, conn: Any, frame: Frame) -> None:
    """A model may not make a decision that belongs to the human.

    The plan approval (PLAN-04) is one: an agent connection that answered it
    would be approving its own plan. Reloading plugins is another: it runs
    whatever code is in the plugin directory now, with the user's authority and
    outside every permission check. So is letting a project's instructions pull
    in files from outside it.
    """
    if _is_agent(conn):
        raise AuthorizationError(f"{frame.type} is reserved for client connections")


def _own_session(api: Any, conn: Any, frame: Frame) -> None:
    if _is_agent(conn) and not (conn.session_id and frame.payload.get("session_id") == conn.session_id):
        raise AuthorizationError(f"an agent may call {frame.type} only with the session_id of its own session")


async def _agent_of_own_session(api: Any, conn: Any, frame: Frame) -> None:
    if _is_agent(conn):
        row = await api.runtime.agents.get(api._require(frame.payload, "agent_id"))
        if row["session_id"] != conn.session_id:
            raise AuthorizationError("that agent belongs to another session")


async def _task_of_own_session(api: Any, conn: Any, frame: Frame) -> None:
    if _is_agent(conn):
        row = await api.runtime.tasks.get(api._require(frame.payload, "task_id"))
        if row["session_id"] != conn.session_id:
            raise AuthorizationError("that task belongs to another session")


async def _assigned_task(api: Any, conn: Any, frame: Frame) -> None:
    if _is_agent(conn):
        row = await api.runtime.tasks.get(api._require(frame.payload, "task_id"))
        if row["agent_id"] != conn.agent_id:
            raise AuthorizationError("an agent may report only on a task that is assigned to it")


def _own_child(api: Any, conn: Any, frame: Frame) -> None:
    if _is_agent(conn) and frame.payload.get("parent_id") != conn.agent_id:
        raise AuthorizationError("an agent may spawn only its own children")


def _as_an_agent(api: Any, conn: Any, frame: Frame) -> None:
    """The recipient acts on the kind: a ``user_message`` has the user's authority."""
    if _is_agent(conn) and frame.payload.get("kind", "agent_message") != "agent_message":
        raise AuthorizationError("an agent may send only an agent_message")


def _no_inbox(api: Any, conn: Any, frame: Frame) -> None:
    """Shared queues are for everyone; an inbox is its agent's, and `agent.message` writes to it."""
    queue = frame.payload.get("queue")
    if not _is_agent(conn) or queue is None:
        return
    if frame.type == "broker.subscribe_queue" and queue == inbox_queue(conn.agent_id):
        return
    # A dead-letter queue has the messages of the inbox it belongs to.
    dead = {dlq_name(name) for name in api.runtime.broker.queues.queues if name.startswith(_INBOX)}
    if not isinstance(queue, str) or queue.startswith(_INBOX) or queue in dead:
        raise AuthorizationError(f"queue {queue!r} belongs to an agent's inbox; use agent.message")


def _own_delivery(api: Any, conn: Any, frame: Frame) -> None:
    delivery = api.runtime.broker.acks.inflight.get(str(frame.payload.get("delivery_id")))
    if _is_agent(conn) and delivery is not None and delivery.consumer.connection_id != conn.connection_id:
        raise AuthorizationError("that delivery was made to another connection")


def _own_subscription(api: Any, conn: Any, frame: Frame) -> None:
    if not _is_agent(conn):
        return
    broker = api.runtime.broker
    if frame.type == "broker.unsubscribe_queue":
        wanted = api._require(frame.payload, "consumer_tag")
        own = [item.consumer_tag for item in broker.consumers.consumers_for_connection(conn.connection_id)]
    else:
        wanted = api._require(frame.payload, "subscription_id")
        own = [
            item.subscription_id
            for item in broker.router.all_subscriptions()
            if item.connection_id == conn.connection_id
        ]
    if wanted not in own:
        raise AuthorizationError("that subscription is not of this connection")


#: What the SDK and the reference agent use, what an agent needs to find its
#: peers and follow its session, and the broker's shared queues and topics.
_AGENTS_MAY = (
    "runtime.hello",
    "runtime.capabilities",
    "events.subscribe",
    "events.history",
    "session.peers",
    "agent.spawn",
    "agent.list",
    "agent.get",
    "agent.message",
    "agent.complete",
    "agent.fail",
    "agent.progress",
    "agent.heartbeat",
    "task.list",
    "task.get",
    "task.progress",
    "task.complete",
    "task.fail",
    "tool.execute",
    "broker.publish",
    "broker.create_queue",
    "broker.subscribe_queue",
    "broker.unsubscribe_queue",
    "broker.subscribe_topic",
    "broker.unsubscribe_topic",
    "broker.ack",
    "broker.nack",
    "broker.reject",
)
#: The user's. Reads are here too: another session's text, the configuration and
#: the tool calls waiting for an answer are nothing an agent process needs.
_CLIENTS_ONLY = (
    "runtime.status",
    "runtime.shutdown",
    "session.create",
    "session.list",
    "session.get",
    "session.messages",
    "session.undo",
    "session.rename",
    "session.fork",
    "session.compact",
    "session.archive",
    "session.resume",
    "session.suspend",
    "session.terminate",
    "session.delete",
    "agents.definitions",
    "commands.list",
    "agent.interrupt",
    "agent.resume",
    "agent.terminate",
    "agent.output",
    "task.create",
    "task.assign",
    "task.cancel",
    "permission.pending",
    "permission.respond",
    "workspace.files",
    "workspace.register",
    "workspace.list",
    "workspace.worktrees",
    "workspace.status",
    "workspace.review",
    "workspace.diff",
    "workspace.log",
    "workspace.commit",
    "workspace.merge",
    "workspace.cleanup",
    "broker.status",
    "broker.queues",
    "broker.inspect",
    "broker.drain",
    "config.get",
    "config.reload",
    "config.set",
    "plugins.list",
    "plugins.reload",
    "plugins.points",
    "runtime.usage",
    "runtime.stats",
    "turn.submit",
    "turn.list",
    "turn.get",
    "turn.cancel",
    "turn.take_back",
    "turn.queue",
    "turn.send_now",
    "items.list",
    "items.hide",
    "session.mode",
    "session.mode.set",
    "session.mode.cycle",
    "session.autocompact",
    "model.list",
    "model.get",
    "model.set",
    "effort.set",
    "session.plan",
    "session.plan.set",
    "session.plan.decide",
    "session.rewind",
    "session.checkpoints",
    "session.usage",
    "session.recap",
    "session.shell",
    "grant.list",
    "grant.add",
    "grant.remove",
    "todos.get",
    "todos.replace",
    "todos.update",
    "question.pending",
    "question.answer",
    "monitor.start",
    "monitor.list",
    "monitor.stop",
    "goal.get",
    "goal.set",
    "goal.clear",
    "schedule.create",
    "schedule.list",
    "schedule.delete",
    "schedule.pause",
    "trust.status",
    "trust.set",
    "instructions.list",
    "instructions.external",
    "instructions.external.decide",
    "skills.list",
    "skills.reload",
)

AGENT_ACCESS = registry(
    "ipc.agent_access",
    {**dict.fromkeys(_CLIENTS_ONLY, False), **dict.fromkeys(_AGENTS_MAY, True)},
    "IPC method -> may an agent's connection call it? Only True lets it; a method that is not here is refused.",
)

RULES = registry(
    "ipc.authorization",
    {
        "*": _bound_source,
        "agent.complete": _own_agent,
        "agent.fail": _own_agent,
        "agent.progress": _own_agent,
        "agent.heartbeat": _agents_only,
        "tool.execute": _agents_only,
        "events.history": _own_session,
        "session.peers": _own_session,
        "agent.list": _own_session,
        "task.list": _own_session,
        "agent.get": _agent_of_own_session,
        "agent.spawn": _own_child,
        "agent.message": _as_an_agent,
        "task.get": _task_of_own_session,
        "task.progress": _assigned_task,
        "task.complete": _assigned_task,
        "task.fail": _assigned_task,
        "broker.publish": _no_inbox,
        "broker.create_queue": _no_inbox,
        "broker.subscribe_queue": _no_inbox,
        "broker.unsubscribe_queue": _own_subscription,
        "broker.unsubscribe_topic": _own_subscription,
        "broker.ack": _own_delivery,
        "broker.nack": _own_delivery,
        "broker.reject": _own_delivery,
        "session.plan.decide": _clients_only,
        "plugins.reload": _clients_only,
        "instructions.external.decide": _clients_only,
    },
    "Who may call an IPC method: method or pattern -> rule(api, conn, frame), which raises to refuse.",
)


async def authorize(api: Any, conn: Any, frame: Frame) -> None:
    if _is_agent(conn) and AGENT_ACCESS.get(frame.type) is not True:
        _clients_only(api, conn, frame)
    for pattern, rule in list(RULES.items()):
        if fnmatch.fnmatchcase(frame.type, pattern):
            verdict = rule(api, conn, frame)
            if inspect.isawaitable(verdict):
                await verdict


def may_see(conn: Any, event: Any) -> bool:
    """Whether *event* may be pushed to *conn*: an agent gets those of its own session."""
    return not _is_agent(conn) or bool(conn.session_id and event.session_id == conn.session_id)
