"""Who may call which IPC method.

A rule is ``rule(api, conn, frame)``, plain or ``async``; it raises to refuse the
request. Its key in the table is a method name or a pattern (``session.*``), and
every rule that matches must pass. A rule that fails in any way refuses, so a
broken one closes a method and never opens it.
"""

from __future__ import annotations

import fnmatch
import inspect
from typing import Any

from agt.exceptions import AuthenticationError, AuthorizationError
from agt.ipc.protocol import KIND_AGENT, Frame
from agt.plugins import registry

__all__ = ["RULES", "authorize"]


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
    if conn.client_kind == KIND_AGENT or conn.agent_id:
        raise AuthorizationError(f"{frame.type} is reserved for client connections")


RULES = registry(
    "ipc.authorization",
    {
        "*": _bound_source,
        "agent.complete": _own_agent,
        "agent.fail": _own_agent,
        "agent.progress": _own_agent,
        "agent.heartbeat": _agents_only,
        "tool.execute": _agents_only,
        "session.plan.decide": _clients_only,
        "plugins.reload": _clients_only,
        "instructions.external.decide": _clients_only,
    },
    "Who may call an IPC method: method or pattern -> rule(api, conn, frame), which raises to refuse.",
)


async def authorize(api: Any, conn: Any, frame: Frame) -> None:
    for pattern, rule in list(RULES.items()):
        if fnmatch.fnmatchcase(frame.type, pattern):
            verdict = rule(api, conn, frame)
            if inspect.isawaitable(verdict):
                await verdict
