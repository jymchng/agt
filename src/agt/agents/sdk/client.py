"""Agent SDK client: build agents in Python against the language-neutral protocol."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from collections.abc import Awaitable, Callable
from pathlib import Path

from agt.ipc.client import RuntimeClient
from agt.ipc.protocol import KIND_AGENT, PUSH_DELIVER
from agt.plugins import bootstrap, build
from agt.seams import limit, operation

logger = logging.getLogger(__name__)

MessageHandler = Callable[[dict], Awaitable[None]]


def _endpoint_from_env():
    """The IPC endpoint the spawning runtime named, or ``None`` for a socket.

    ``None`` is the important case: an agent started by hand against a Unix
    socket has no transport keys in its environment, and must keep working
    exactly as it did.
    """
    from agt.ipc.endpoint_env import ENDPOINT_KIND_KEY, ENDPOINT_VALUE_KEY, TOKEN_PATH_KEY
    from agt.ipc.transport import Endpoint

    kind = os.environ.get(ENDPOINT_KIND_KEY, "").strip().lower()
    if not kind or kind == "unix":
        return None
    address = os.environ.get(ENDPOINT_VALUE_KEY, "").strip()
    if not address:
        raise RuntimeError(f"{ENDPOINT_KIND_KEY}={kind} but {ENDPOINT_VALUE_KEY} is empty")
    token_path = os.environ.get(TOKEN_PATH_KEY, "").strip()
    return Endpoint(kind, address, token_path=Path(token_path) if token_path else None)


class AgentContext(dict):
    """Execution context delivered by the runtime at registration time."""

    def __getattr__(self, name: str):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    @property
    def session_id(self) -> str | None:
        return self.get("session_id")

    @property
    def agent_id(self) -> str | None:
        return self.get("agent_id")

    @property
    def parent_id(self) -> str | None:
        return self.get("parent_id")

    @property
    def worktree_path(self) -> str | None:
        return self.get("worktree_path")

    @property
    def prompt(self) -> str | None:
        return self.get("prompt")


class AgentClient:
    """SDK entry point for independently executable agent processes.

    Handles registration, heartbeats, inbox consumption, progress reporting,
    tool execution, child spawning and graceful shutdown over the public
    wire protocol.
    """

    def __init__(
        self,
        *,
        socket_path: str | None = None,
        agent_id: str | None = None,
        process_instance_id: str | None = None,
        capabilities: dict | None = None,
        heartbeat_interval: float = 5.0,
        name: str = "sdk-agent",
    ) -> None:
        # An agent is an agt process like any other, so the user's plugins run in
        # it too (``agt --no-plugins`` arrives through the environment). In a
        # process that has loaded them already this does nothing.
        bootstrap(os.environ.get("AGT_CONFIG") or None, process="agent")
        self.socket_path = socket_path or os.environ.get("AGT_SOCKET_PATH") or ""
        self.agent_id = agent_id or os.environ.get("AGT_AGENT_ID") or ""
        self.process_instance_id = process_instance_id or os.environ.get("AGT_PROCESS_INSTANCE_ID") or ""
        self.capabilities = capabilities or {}
        self.heartbeat_interval = heartbeat_interval
        self.name = name
        # The endpoint comes from the environment the runtime spawned us with:
        # a Unix path normally, or a TCP address plus a token file on a platform
        # with no ``AF_UNIX`` (WASIX). Absent keys keep the socket path.
        self.client = build("agent.sdk.client", RuntimeClient, self.socket_path, endpoint=_endpoint_from_env())
        self.context = AgentContext()
        self._handlers: dict[str, list[MessageHandler]] = {}
        self._heartbeat_task: asyncio.Task | None = None
        self._stopping = asyncio.Event()
        self._registered = False

    # ------------------------------------------------------------ lifecycle
    @operation("agent.sdk.start", "An agent process registers: (client) -> AgentContext.")
    async def start(self) -> AgentContext:
        """Connect, register, receive context and start consuming the inbox."""
        # Either transport is enough. A child on WASIX has no ``AF_UNIX`` and is
        # given ``AGT_IPC_TRANSPORT=tcp`` with no socket path at all, so
        # requiring ``AGT_SOCKET_PATH`` refused to start exactly the process the
        # runtime had just spawned.
        if not self.socket_path and self.client.endpoint is None:
            raise RuntimeError(
                "no IPC endpoint; agents must be spawned by the runtime"
                " (AGT_SOCKET_PATH or AGT_IPC_TRANSPORT/AGT_IPC_ADDRESS)"
            )
        welcome = await self.client.connect(
            client_kind=KIND_AGENT,
            agent_id=self.agent_id,
            process_instance_id=self.process_instance_id,
            capabilities=self.capabilities,
        )
        self.context = AgentContext(welcome.get("context") or {})
        self.client.on_push(PUSH_DELIVER, self._on_delivery)
        self._registered = True
        self._heartbeat_task = asyncio.get_running_loop().create_task(self._heartbeat_loop())
        logger.info(
            "agent %s started (session=%s)", self.context.agent_id, self.context.session_id
        )
        return self.context

    async def run_forever(self) -> None:
        """Block until stop() or SIGTERM/SIGINT."""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._handle_signal, sig)
            except (NotImplementedError, RuntimeError):
                pass
        await self._stopping.wait()
        await self.stop()

    def _handle_signal(self, sig: int) -> None:
        logger.info("agent %s received signal %s; shutting down", self.agent_id, sig)
        self._stopping.set()

    async def stop(self) -> None:
        """Graceful shutdown: cancel heartbeats and disconnect."""
        self._stopping.set()
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
            self._heartbeat_task = None
        await self.client.close()

    async def _heartbeat_loop(self) -> None:
        while not self._stopping.is_set():
            await asyncio.sleep(limit("agent.heartbeat_interval", self.heartbeat_interval))
            if not self.client.connected:
                return
            try:
                await self.client.request("agent.heartbeat", {}, timeout=5.0)
            except Exception:
                logger.warning("heartbeat failed; continuing")

    # ------------------------------------------------------------ messaging
    def on_message(self, kind: str, handler: MessageHandler) -> None:
        """Register a handler for inbox payloads of the given ``kind``."""
        self._handlers.setdefault(kind, []).append(handler)

    async def _on_delivery(self, frame) -> None:
        message = frame.payload.get("message") or {}
        kind = message.get("payload", {}).get("kind", "")
        payload = message.get("payload", {})
        payload.setdefault("message_id", message.get("message_id"))
        handlers = self._handlers.get(kind, [])
        for handler in handlers:
            try:
                await self._handle(kind, payload, handler)
            except Exception:
                logger.exception("message handler for kind %s failed", kind)
            finally:
                await self._safe_ack(frame.payload.get("delivery_id"))

    @operation("agent.sdk.message", "An agent process handles one inbox message: (client, kind, payload, handler).")
    async def _handle(self, kind: str, payload: dict, handler: MessageHandler) -> None:
        result = handler(payload)
        if asyncio.iscoroutine(result):
            await result

    async def _safe_ack(self, delivery_id: str | None) -> None:
        if delivery_id:
            try:
                await self.client.request("broker.ack", {"delivery_id": delivery_id})
            except Exception:
                logger.warning("could not ack delivery %s", delivery_id)

    # ------------------------------------------------------------ reporting
    async def progress(self, message: str, *, progress: float | None = None) -> None:
        await self.client.request(
            "agent.progress",
            {"agent_id": self.agent_id, "message": message, "progress": progress},
        )

    @operation("agent.sdk.complete", "An agent process reports its result: (client, result).")
    async def complete(self, result: str) -> None:
        """Report successful completion; the runtime marks the agent COMPLETED."""
        await self.client.request(
            "agent.complete",
            {"agent_id": self.agent_id, "result": result},
        )

    async def fail(self, reason: str) -> None:
        await self.client.request(
            "agent.fail",
            {"agent_id": self.agent_id, "reason": reason},
        )

    # ------------------------------------------------------------ tools
    @operation("agent.sdk.tool", "An agent process calls a runtime tool: (client, tool, args, timeout) -> result.")
    async def run_tool(self, tool: str, args: dict, timeout: float = 60.0) -> dict:
        """Execute a runtime tool with permission enforcement."""
        return await self.client.request(
            "tool.execute",
            {"tool": tool, "args": args},
            timeout=timeout,
        )

    # ------------------------------------------------------------ agents
    async def send_to_agent(self, target_agent_id: str, content: str) -> dict:
        return await self.client.request(
            "agent.message",
            {"target_agent_id": target_agent_id, "content": content},
        )

    async def send_to_parent(self, content: str) -> dict | None:
        parent_id = self.context.parent_id
        if not parent_id:
            return None
        return await self.send_to_agent(parent_id, content)

    async def spawn_child(self, name: str, *, role: str | None = None) -> dict:
        return await self.client.request(
            "agent.spawn",
            {"parent_id": self.agent_id, "name": name, "role": role},
        )

    # ------------------------------------------------------------ tasks
    async def complete_task(self, task_id: str, result: str | None = None) -> dict:
        return await self.client.request(
            "task.complete", {"task_id": task_id, "result": result}
        )
