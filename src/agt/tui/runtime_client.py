"""TUI-side runtime client: connects, subscribes to events, auto-reconnects."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from agt.ipc.client import RuntimeClient
from agt.ipc.protocol import PUSH_EVENT
from agt.plugins import points

logger = logging.getLogger(__name__)

REQUEST = points.declare(
    "tui.request", "around", "One request to the daemon: async (call_next, method, payload, *, timeout) -> reply."
)

EventCallback = Callable[[dict], Awaitable[None]]
ConnectionCallback = Callable[[bool], None]


class TuiRuntimeClient:
    """Thin wrapper around :class:`RuntimeClient` with event subscription and reconnect."""

    def __init__(
        self,
        socket_path: str,
        *,
        on_event: EventCallback,
        on_connection_change: ConnectionCallback | None = None,
        reconnect: bool = True,
        endpoint=None,
    ) -> None:
        self.socket_path = socket_path
        #: ``None`` means the Unix socket at *socket_path*; a
        #: :class:`agt.ipc.transport.Endpoint` selects TCP and carries the token
        #: file the client reads to authenticate.
        self.endpoint = endpoint
        self.on_event = on_event
        self.on_connection_change = on_connection_change
        self.reconnect = reconnect
        self.client: RuntimeClient | None = None
        #: The daemon's own report of what it supports, from
        #: ``runtime.capabilities``. ``None`` until asked, ``set()`` for a daemon
        #: too old to answer — which is exactly the case worth warning about.
        self.methods: set[str] | None = None
        self._stopping = asyncio.Event()
        self._monitor_task: asyncio.Task | None = None

    @property
    def connected(self) -> bool:
        return self.client is not None and self.client.connected

    async def start(self) -> bool:
        self._stopping.clear()
        connected = await self._connect_once()
        self._monitor_task = asyncio.get_running_loop().create_task(self._monitor())
        return connected

    async def _connect_once(self) -> bool:
        client = RuntimeClient(self.socket_path, endpoint=self.endpoint)
        try:
            await client.connect(client_kind="tui", capabilities={"tool": "tui"})
        except Exception as exc:
            logger.info("initial TUI connection failed: %s", exc)
            return False
        client.on_push(PUSH_EVENT, self._handle_event)
        self.client = client
        self.methods = await self._read_capabilities(client)
        await client.subscribe_events(["*"])
        if self.on_connection_change:
            self.on_connection_change(True)
        return True

    @property
    def daemon_plugins(self) -> dict | None:
        """``{enabled, active}`` as the daemon said on connecting; ``None`` from an older one."""
        welcome = getattr(self.client, "welcome", None)
        return welcome.get("plugins") if isinstance(welcome, dict) else None

    async def _read_capabilities(self, client: RuntimeClient) -> set[str] | None:
        """Ask the daemon which request types it serves.

        ``None`` means the question failed, and a pre-parity daemon answers with
        :class:`AgtError` because the route does not exist; both are reported by
        the caller as ``set()``, i.e. "this daemon predates the capability
        report", which is the condition the TUI warns about.
        """
        try:
            reply = await client.request("runtime.capabilities", {})
        except Exception as exc:
            logger.info("daemon does not report capabilities (%s)", exc)
            return set()
        return set(reply.get("methods") or ())

    def missing_methods(self, methods: tuple[str, ...]) -> list[str]:
        """The *methods* this daemon does not serve, in the order given.

        Empty when the daemon did not report, so a client never warns on a
        guess.
        """
        if self.methods is None:
            return []
        return [method for method in methods if method not in self.methods]

    def supports(self, method: str) -> bool:
        """Whether the daemon serves *method* (``True`` when it did not say)."""
        if self.methods is None:
            return True
        return method in self.methods

    async def _handle_event(self, frame) -> None:
        envelope = frame.payload
        result = self.on_event(envelope)
        if asyncio.iscoroutine(result):
            await result

    async def _monitor(self) -> None:
        """Reconnect loop: keeps the TUI alive across daemon restarts."""
        while not self._stopping.is_set():
            await asyncio.sleep(1.0)
            if self.client is not None and self.client.connected:
                continue
            if not self.reconnect:
                continue
            try:
                await self._connect_once()
            except Exception:
                logger.debug("reconnect attempt failed", exc_info=True)

    async def request(self, request_type: str, payload: dict | None = None, timeout: float = 30.0) -> dict:
        return await points.call(REQUEST, self._request, request_type, payload, timeout=timeout)

    async def _request(self, request_type: str, payload: dict | None = None, *, timeout: float = 30.0) -> dict:
        if self.client is None or not self.client.connected:
            raise ConnectionError("runtime client is not connected")
        return await self.client.request(request_type, payload, timeout=timeout)

    async def close(self) -> None:
        self._stopping.set()
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
            self._monitor_task = None
        if self.client is not None:
            await self.client.close()
            self.client = None
