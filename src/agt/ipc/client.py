"""Client-side IPC connection used by the TUI, CLI and the Agent SDK.

The client speaks the exact same versioned protocol as every other runtime
client and can therefore be implemented in any language.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from agt.exceptions import AgtError, OperationTimeoutError, ProtocolError
from agt.ipc.connection import Connection
from agt.ipc.messages import new_frame
from agt.ipc.protocol import Frame
from agt.plugins import PluginVeto, build, points, registry
from agt.utils import new_id

logger = logging.getLogger(__name__)

DEFAULT_REQUEST_TIMEOUT = 30.0

CONNECT = points.declare(
    "ipc.client.connect", "around", "A client connects and says hello: (client, **hello) -> welcome."
)
REQUEST = points.declare(
    "ipc.client.request", "around", "A client asks the daemon: (client, request_type, payload, timeout) -> dict."
)
PUSH = points.declare(
    "ipc.client.push", "filter", "A frame the daemon pushed; PluginVeto drops it (context: client)."
)

PushHandler = Callable[[Frame], "Awaitable[None] | None"]


def error_from_payload(payload: dict) -> AgtError:
    """Convert an error frame payload into a typed AgtError."""
    from agt.exceptions import AgtError as _A

    code = payload.get("code", "INTERNAL")
    message = payload.get("message", "unknown error")
    details = payload.get("details")
    err = _A(message)
    err.code = code
    err.details = details
    return err


class RuntimeClient:
    """Asynchronous request/response client with push-channel support."""

    def __init__(
        self,
        socket_path: str,
        *,
        max_frame_size: int = 1_048_576,
        endpoint=None,
        token: str | None = None,
    ) -> None:
        self.socket_path = str(socket_path)
        self.max_frame_size = max_frame_size
        #: ``None`` means "Unix socket at *socket_path*", which is what every
        #: existing caller gets. An :class:`agt.ipc.transport.Endpoint` selects
        #: the transport explicitly (TCP), and then *token* - or the endpoint's
        #: token file - is what proves the client's identity to the daemon.
        self.endpoint = endpoint
        self.token = token
        self.connection: Connection | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._push_handlers: dict[str, list[PushHandler]] = {}
        self._reader_task: asyncio.Task | None = None
        self._closed_by_user = False
        self.welcome: dict | None = None

    @property
    def connected(self) -> bool:
        return self.connection is not None and not self.connection.closed

    def _credential(self) -> str:
        """The token this client presents, read from the file when not given one."""
        if self.token:
            return self.token
        if self.endpoint is not None and self.endpoint.token_path is not None:
            from agt.ipc.transport import read_token

            return read_token(self.endpoint.token_path)
        return ""

    async def connect(
        self,
        *,
        client_kind: str = "cli",
        agent_id: str | None = None,
        process_instance_id: str | None = None,
        capabilities: dict | None = None,
    ) -> dict:
        """Connect and perform the hello handshake; returns the welcome payload."""
        return await points.call(
            CONNECT,
            type(self)._connect,
            self,
            client_kind=client_kind,
            agent_id=agent_id,
            process_instance_id=process_instance_id,
            capabilities=capabilities,
        )

    async def _connect(
        self,
        *,
        client_kind: str,
        agent_id: str | None = None,
        process_instance_id: str | None = None,
        capabilities: dict | None = None,
    ) -> dict:
        if self.endpoint is None:
            try:
                reader, writer = await asyncio.open_unix_connection(
                    self.socket_path, limit=self.max_frame_size + 4096
                )
            except (FileNotFoundError, ConnectionError, OSError) as exc:
                raise ConnectionError(
                    f"cannot connect to runtime at {self.socket_path}: {exc}"
                ) from exc
        else:
            from agt.ipc.transport import TransportError, connect_stream

            try:
                reader, writer = await connect_stream(
                    self.endpoint, limit=self.max_frame_size + 4096
                )
            except TransportError as exc:
                raise ConnectionError(str(exc)) from exc
        self._closed_by_user = False
        self.connection = build("ipc.connection", Connection, reader, writer, max_frame_size=self.max_frame_size)
        self.connection.start_writer()
        self._reader_task = asyncio.get_running_loop().create_task(self._read_loop())
        payload = {
            "client_kind": client_kind,
            "agent_id": agent_id,
            "process_instance_id": process_instance_id,
            "capabilities": capabilities or {},
        }
        if self.endpoint is not None and self.endpoint.requires_token:
            payload["token"] = self._credential()
        self.welcome = await self.request("runtime.hello", payload)
        return self.welcome

    async def _read_loop(self) -> None:
        conn = self.connection
        assert conn is not None
        try:
            while not conn.closed:
                frame = await conn.read_frame()
                self._route_frame(frame)
        except (ConnectionError, ProtocolError, asyncio.IncompleteReadError) as exc:
            logger.info("runtime client disconnected: %s", exc)
        except asyncio.CancelledError:
            raise
        finally:
            self._fail_pending("runtime connection lost")
            if not self._closed_by_user:
                await conn.close("read loop ended")

    def _route_frame(self, frame: Frame) -> None:
        if frame.correlation_id and frame.correlation_id in self._pending:
            future = self._pending.pop(frame.correlation_id)
            if not future.done():
                if frame.type == "error":
                    future.set_exception(error_from_payload(frame.payload))
                else:
                    future.set_result(frame.payload)
            return
        try:
            frame = points.apply(PUSH, frame, client=self)
        except PluginVeto:
            return
        handlers = self._push_handlers.get(frame.type, [])
        for handler in handlers:
            result = handler(frame)
            if asyncio.iscoroutine(result):
                asyncio.get_running_loop().create_task(result)

    def _fail_pending(self, reason: str) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ConnectionError(reason))
        self._pending.clear()

    def on_push(self, frame_type: str, handler: PushHandler) -> None:
        """Register a handler for a server-push frame type."""
        self._push_handlers.setdefault(frame_type, []).append(handler)

    async def request(
        self, request_type: str, payload: dict | None = None, timeout: float | None = None
    ) -> dict:
        """Send a request and await the correlated response payload."""
        if timeout is None:
            timeout = registry("ipc.limits").get("request_timeout", DEFAULT_REQUEST_TIMEOUT)
        return await points.call(REQUEST, type(self)._request, self, request_type, payload, timeout)

    async def _request(self, request_type: str, payload: dict | None, timeout: float) -> dict:
        if not self.connected or self.connection is None:
            raise ConnectionError("runtime client is not connected")
        correlation_id = new_id("corr")
        frame = new_frame(
            request_type, payload or {}, correlation_id=correlation_id, client_kind=self.connection.client_kind
        )
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending[correlation_id] = future
        sent = self.connection.send(frame)
        if not sent:
            self._pending.pop(correlation_id, None)
            raise ConnectionError("outbound buffer overflow; connection closing")
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError:
            self._pending.pop(correlation_id, None)
            raise OperationTimeoutError(f"{request_type} timed out after {timeout}s") from None

    async def subscribe_events(self, patterns: list[str] | None = None) -> dict:
        """Subscribe to the runtime event stream."""
        return await self.request("events.subscribe", {"patterns": patterns or ["*"]})

    async def ping(self, timeout: float = 5.0) -> dict:
        return await self.request("ping", {}, timeout=timeout)

    async def close(self) -> None:
        self._closed_by_user = True
        self._fail_pending("client closed")
        if self.connection is not None:
            await self.connection.close("client closing")
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
            self._reader_task = None
        self.connection = None
