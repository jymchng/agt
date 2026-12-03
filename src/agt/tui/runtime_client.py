"""TUI-side runtime client: connects, subscribes to events, auto-reconnects."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from agt.ipc.client import RuntimeClient
from agt.ipc.protocol import PUSH_EVENT

logger = logging.getLogger(__name__)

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
    ) -> None:
        self.socket_path = socket_path
        self.on_event = on_event
        self.on_connection_change = on_connection_change
        self.reconnect = reconnect
        self.client: RuntimeClient | None = None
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
        client = RuntimeClient(self.socket_path)
        try:
            await client.connect(client_kind="tui", capabilities={"tool": "tui"})
        except Exception as exc:
            logger.info("initial TUI connection failed: %s", exc)
            return False
        client.on_push(PUSH_EVENT, self._handle_event)
        self.client = client
        await client.subscribe_events(["*"])
        if self.on_connection_change:
            self.on_connection_change(True)
        return True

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
