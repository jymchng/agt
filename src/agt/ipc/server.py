"""Unix domain socket server accepting and supervising IPC connections."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from agt.exceptions import AuthenticationError, ProtocolError
from agt.ipc.connection import Connection
from agt.ipc.messages import error_frame, response_frame
from agt.ipc.protocol import (
    ERR_FORBIDDEN,
    ERR_INTERNAL,
    ERR_INVALID_MESSAGE,
    Frame,
)
from agt.ipc.sockets import ensure_socket_directory, fallback_socket_path
from agt.plugins import PluginVeto, build, points, registry
from agt.utils import new_id

logger = logging.getLogger(__name__)

ANONYMOUS_GRACE_SECONDS = 30.0
LIMITS = registry(
    "ipc.limits",
    {},
    "Seconds: anonymous_grace (a client that never says hello), connect_timeout, request_timeout (client default).",
)

REQUEST = points.declare(
    "ipc.request",
    "around",
    "Any frame a client sends, ping and hello included: (connection, frame) -> payload; raise to refuse.",
)


class IPCServer:
    """Accepts connections, enforces authentication and dispatches frames.

    The server itself is transport-only: request handling is delegated to a
    ``dispatcher`` callable ``(conn, frame) -> dict | None`` provided by the
    runtime API layer. Push frames (events, broker deliveries) are sent by
    other components directly through :meth:`Connection.send` /
    :meth:`Connection.send_event`.
    """

    def __init__(
        self,
        socket_path: str | Path,
        dispatcher,
        *,
        max_frame_size: int = 1_048_576,
        control_buffer: int = 512,
        event_buffer: int = 2048,
        on_disconnect=None,
        auth_manager=None,
        endpoint=None,
    ) -> None:
        self.socket_path = Path(socket_path)
        #: The transport the daemon actually binds. ``None`` keeps the historic
        #: Unix-socket behaviour, including its directory vetting and the
        #: per-uid fallback; an :class:`agt.ipc.transport.Endpoint` says where to
        #: listen instead (TCP, for platforms without ``AF_UNIX``).
        self.endpoint = endpoint
        self.dispatcher = dispatcher
        self.max_frame_size = max_frame_size
        self.control_buffer = control_buffer
        self.event_buffer = event_buffer
        self.on_disconnect = on_disconnect
        self.auth_manager = auth_manager
        self._server: asyncio.Server | None = None
        self.connections: dict[str, Connection] = {}
        self.runtime_id = new_id("rt")
        self._grace_tasks: set[asyncio.Task] = set()
        self._frame_tasks: set[asyncio.Task] = set()
        #: What the directory vet said, when it had to fall back ("" otherwise).
        self.socket_warning: str = ""

    async def start(self) -> None:
        """Bind the socket with restrictive permissions and start serving.

        The directory is vetted first, exactly as Claude Code vets its socket
        directories (``runtime-dirs.md`` §2.3): a world-writable or
        foreign-owned directory lets another user replace the socket and speak
        to the daemon as us. A refused primary directory falls back to the
        per-uid one (``/tmp/agt-socks-<uid>``) with a warning, and only when
        that is refused too does startup fail - never silently (ARCH-13).

        Any other endpoint skips the directory rules entirely: there is no socket
        file to protect, so the credential in :mod:`agt.ipc.authentication` is
        the boundary instead, and it is *required* there.
        """
        if self.endpoint is not None and self.endpoint.kind != "unix":
            await self._start_stream()
            return
        verdict = ensure_socket_directory(self.socket_path.parent)
        self.socket_warning = verdict.describe() if verdict.refusal else ""
        if verdict.path is None:
            raise RuntimeError(verdict.describe())
        if verdict.fell_back:
            logger.warning("%s", verdict.describe())
            # The fallback directory is per *uid*, so the file name carries a
            # hash of the requested directory: two agt configurations that both
            # fall back must not collide on one socket (Claude Code does the
            # same with its daemon directory, runtime-dirs.md §2.2).
            self.socket_path = fallback_socket_path(self.socket_path)
        else:
            self.socket_path = verdict.path / self.socket_path.name
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            # A previous runtime crashed without cleaning up; verify it is dead.
            try:
                _reader, _writer = await asyncio.wait_for(
                    asyncio.open_unix_connection(str(self.socket_path)), timeout=0.5
                )
                _writer.close()
                raise RuntimeError(
                    f"another runtime appears to be listening on {self.socket_path}"
                )
            except (TimeoutError, ConnectionError, FileNotFoundError, OSError):
                self.socket_path.unlink(missing_ok=True)
        self._server = await asyncio.start_unix_server(
            self._handle_client,
            path=str(self.socket_path),
            limit=self.max_frame_size + 4096,
        )
        os.chmod(self.socket_path, 0o600)
        logger.info("ipc server listening on %s", self.socket_path)

    async def _start_stream(self) -> None:
        """Listen where the endpoint says (a loopback port); the token is the boundary.

        A port already in use is a real error rather than a fallback: the client
        was told the port, so binding a different one would leave it knocking on
        the wrong door. The message names the endpoint it tried.
        """
        from agt.ipc.transport import start_server

        assert self.endpoint is not None
        self._server = await start_server(
            self.endpoint,
            self._handle_client,
            limit=self.max_frame_size + 4096,
        )
        logger.info("ipc server listening on %s", self.endpoint.describe())

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=5.0)
            except TimeoutError:
                logger.warning("server wait_closed timed out; continuing shutdown")
            self._server = None
        for task in list(self._frame_tasks):
            task.cancel()
        for conn in list(self.connections.values()):
            await conn.close("server stopping")
        for task in list(self._grace_tasks):
            task.cancel()
        if (self.endpoint is None or self.endpoint.kind == "unix") and self.socket_path.exists():
            self.socket_path.unlink(missing_ok=True)
        logger.info("ipc server stopped")

    def broadcast_event(self, frame: Frame) -> None:
        """Send a runtime event frame to every authenticated connection."""
        for conn in list(self.connections.values()):
            if conn.authenticated:
                conn.send_event(frame)

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        conn = build(
            "ipc.connection",
            Connection,
            reader,
            writer,
            max_frame_size=self.max_frame_size,
            control_buffer=self.control_buffer,
            event_buffer=self.event_buffer,
            connection_id=new_id("conn"),
        )
        self.connections[conn.connection_id] = conn
        conn.start_writer()
        grace = asyncio.get_running_loop().create_task(self._anonymous_grace(conn))
        self._grace_tasks.add(grace)
        logger.info("client connected: %s (pid=%s)", conn.connection_id, conn.peer_pid)
        try:
            while not conn.closed:
                try:
                    frame = await conn.read_frame()
                except ProtocolError as exc:
                    conn.send(error_frame(None, ERR_INVALID_MESSAGE, str(exc)))
                    await conn.close("protocol error")
                    break
                # Handlers run concurrently per connection so a slow handler
                # (e.g. backpressure wait) cannot starve the same client.
                task = asyncio.get_running_loop().create_task(self._process_frame(conn, frame))
                self._frame_tasks.add(task)
                task.add_done_callback(self._frame_tasks.discard)
        except (ConnectionError, BrokenPipeError):
            logger.info("client %s disconnected", conn.connection_id)
        except asyncio.CancelledError:
            raise
        finally:
            grace.cancel()
            self._grace_tasks.discard(grace)
            self.connections.pop(conn.connection_id, None)
            await conn.close("disconnected")
            if self.on_disconnect is not None:
                try:
                    self.on_disconnect(conn)
                except Exception:
                    logger.exception("disconnect handler failed for %s", conn.connection_id)

    async def _anonymous_grace(self, conn: Connection) -> None:
        await asyncio.sleep(LIMITS.get("anonymous_grace", ANONYMOUS_GRACE_SECONDS))
        if not conn.authenticated and not conn.closed:
            logger.info("closing unauthenticated connection %s", conn.connection_id)
            await conn.close("authentication timeout")

    async def _process_frame(self, conn: Connection, frame: Frame) -> None:
        try:
            result = await points.call(REQUEST, self._answer, conn, frame)
        except Exception as exc:
            code = ERR_FORBIDDEN if isinstance(exc, PluginVeto) else getattr(exc, "code", ERR_INTERNAL)
            logger.warning(
                "request %s (%s) failed: %s", frame.type, frame.message_id, exc
            )
            conn.send(
                error_frame(frame, code, str(exc), details=getattr(exc, "details", None))
            )
            return
        if result is not None:
            conn.send(response_frame(frame, result))

    async def _answer(self, conn: Connection, frame: Frame) -> dict | None:
        if frame.type == "ping":
            return {"server_time": frame.timestamp, "runtime_id": self.runtime_id}
        if not conn.authenticated and frame.type != "runtime.hello":
            raise AuthenticationError("send runtime.hello before any other request")
        return await self.dispatcher(conn, frame)
