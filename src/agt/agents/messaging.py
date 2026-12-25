"""Agent-to-agent messaging: handles, addressing and the model's two tools.

The broker is the transport (``send_to_agent`` publishes to a durable inbox
queue). This module is the *addressing layer* on top of it, because a model
cannot be expected to invent an agent id:

* :func:`resolve_handle` turns what a caller actually knows — an id, an exact
  name, a unique prefix of a name, or a ``@name`` as typed in the composer —
  into exactly one agent, and refuses an ambiguous prefix with the candidates
  named. Claude Code's ``sub-agents#subagent-names`` is the same idea: a name
  addresses an agent, and a collision is an error rather than a coin flip.
* :class:`Messenger` is what the ``SendMessage`` and ``ListAgents`` model tools
  call. Both are real tools in :data:`agt.turns.tools.BUILTIN_TOOLS`, so a
  running agent can talk to a peer or a child instead of only reporting back.

``in_reply_to`` rides along: a reply names the message it answers, so a
receiver can tell "answer to my question" from "the user typed something new",
and ``notify_when_idle`` lets a sender ask to be told when the target drains
instead of polling.
"""

from __future__ import annotations

import builtins
from dataclasses import dataclass
from typing import Protocol

from agt.seams import operation

__all__ = ["AmbiguousHandle", "Messenger", "UnknownAgent", "resolve_handle"]


class _AgentDirectory(Protocol):
    """The slice of ``AgentManager`` the messenger reads."""

    async def list(self, session_id: str, /) -> builtins.list[dict]: ...


class _QueueDepths(Protocol):
    """The slice of ``QueueManager`` the messenger reads."""

    def depth(self, name: str) -> dict: ...


class _Broker(Protocol):
    """The slice of the broker the messenger reads."""

    queues: _QueueDepths


class _Orchestrator(Protocol):
    """The slice of ``AgentOrchestrator`` the messenger calls."""

    async def send_to_agent(
        self,
        target_agent_id: str,
        content: str,
        /,
        *,
        sender_agent_id: str | None = None,
        kind: str = "user_message",
    ) -> dict: ...


class _Runtime(Protocol):
    """What ``Messenger`` needs from the runtime it is handed."""

    agents: _AgentDirectory
    broker: _Broker
    orchestrator: _Orchestrator


class UnknownAgent(Exception):
    """No agent in the session answers to the handle."""


class AmbiguousHandle(Exception):
    """More than one agent matches, so choosing one would be a guess."""

    def __init__(self, handle: str, candidates: list[str]) -> None:
        self.handle = handle
        self.candidates = candidates
        super().__init__(
            f"{handle!r} matches {len(candidates)} agents: {', '.join(candidates)}"
        )


def _strip(handle: str) -> str:
    """``@reviewer`` and ``"reviewer"`` are the same handle."""
    text = handle.strip()
    return text[1:] if text.startswith("@") else text


@operation("agent.resolve_handle", "Turn what a sender typed into one agent: (handle, agents) -> agent row.")
def resolve_handle(handle: str, agents: list[dict]) -> dict:
    """The one agent *handle* names, or raise.

    Resolution order is id, then exact name, then unique name prefix — the
    order that makes ``@rev`` work without letting it steal ``reviewer``'s mail
    from a hypothetical ``reviewer-2``. An id always wins because it is
    unambiguous by construction.
    """
    wanted = _strip(handle)
    if not wanted:
        raise UnknownAgent("an empty handle names nobody")
    for agent in agents:
        if str(agent.get("id") or "") == wanted:
            return agent
    exact = [a for a in agents if str(a.get("name") or "") == wanted]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        # The daemon does not enforce unique names within a session, so two
        # children called "reviewer" are possible; naming them by id is the
        # only honest answer.
        raise AmbiguousHandle(wanted, [f"{a['name']} ({a['id']})" for a in exact])
    prefixed = [a for a in agents if str(a.get("name") or "").startswith(wanted)]
    if len(prefixed) == 1:
        return prefixed[0]
    if prefixed:
        raise AmbiguousHandle(wanted, [str(a.get("name")) for a in prefixed])
    raise UnknownAgent(f"no agent named {wanted!r} in this session")


@dataclass
class Messenger:
    """The model-facing messaging surface, backed by the orchestrator/broker."""

    runtime: _Runtime

    @operation("agent.directory", "What ListAgents shows a model: (messenger, session_id, me=) -> rows.")
    async def list_agents(self, session_id: str, *, me: str = "") -> list[dict]:
        """Every agent in the session with who it is and what it can address.

        ``Self`` is marked, because a model that cannot see itself sends work to
        itself: Claude Code's ``list_agents`` reports the caller the same way.
        """
        rows = await self.runtime.agents.list(session_id)
        out: list[dict] = []
        for row in rows:
            name = str(row.get("name") or "")
            out.append(
                {
                    "id": str(row.get("id") or ""),
                    "name": name,
                    "handle": f"@{name}" if name else "",
                    "role": row.get("role") or "",
                    "status": row.get("status") or "",
                    "parent_id": row.get("parent_id") or "",
                    "self": str(row.get("id") or "") == me,
                }
            )
        return out

    async def waiting_messages(self, agent_id: str) -> int:
        """How many messages are queued for *agent_id* but not yet delivered."""
        try:
            from agt.agents.orchestrator import inbox_queue

            info = self.runtime.broker.queues.depth(inbox_queue(agent_id))
        except Exception:
            # No queue yet means nothing has ever been sent to this agent, which
            # is an empty inbox rather than an error worth surfacing.
            return 0
        return int(info.get("pending") or 0)

    @operation(
        "agent.message", "SendMessage from one agent to another: (messenger, sender_agent_id=, session_id=, target=, content=, ...)."
    )
    async def send(
        self,
        *,
        sender_agent_id: str,
        session_id: str,
        target: str,
        content: str,
        summary: str = "",
        in_reply_to: str = "",
        notify_when_idle: bool = False,
    ) -> dict:
        """Resolve *target*, deliver *content*, and say what happened.

        An ambiguous or unknown handle is an error the model can act on (list
        the agents and retry), never a silent delivery to the wrong agent.
        """
        agents = await self.runtime.agents.list(session_id)
        try:
            resolved = resolve_handle(target, agents)
        except (UnknownAgent, AmbiguousHandle) as exc:
            return {"delivered": False, "error": str(exc)}
        result = await self.runtime.orchestrator.send_to_agent(
            str(resolved["id"]),
            content,
            sender_agent_id=sender_agent_id,
            kind="agent_message",
        )
        return {
            "delivered": True,
            "message_id": result.get("message_id"),
            "to": resolved.get("name"),
            "to_id": resolved.get("id"),
            "summary": summary,
            "in_reply_to": in_reply_to,
            "notify_when_idle": bool(notify_when_idle),
        }
