"""Framed NDJSON connections with bounded outbound buffering.

Every connection has one reader task and a single serialized writer fed by
two bounded queues:

* ``control`` — request/response and broker deliveries. Overflow means the
  peer cannot keep up with protocol traffic, so the connection is closed.
* ``events``  — runtime event stream. Overflow drops the *oldest* event so a
  slow client never blocks unrelated clients nor protocol traffic.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque

from agt.exceptions import ProtocolError
from agt.ipc.messages import error_frame
from agt.ipc.protocol import ERR_LIMIT_EXCEEDED, Frame
from agt.utils import peer_credentials

logger = logging.getLogger(__name__)

STREAM_LIMIT_SLACK = 4096


class OutboundOverflowError(Exception):
    """Raised when the control outbound buffer is exhausted."""


def _encode(frame: Frame) -> bytes:
    """*frame* as JSON.

    JSON input can hold half of a surrogate pair (``"\\ud800"``), which has no
    UTF-8. The text of one client is in the events of all the others, so it must
    not end their connections.
    """
    try:
        return frame.model_dump_json().encode()
    except ValueError:
        return json.dumps(frame.model_dump(), default=str, ensure_ascii=False).encode(errors="replace")


class Connection:
    """A framed Unix-socket connection (server or client side)."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        max_frame_size: int,
        control_buffer: int = 512,
        event_buffer: int = 2048,
        connection_id: str | None = None,
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.max_frame_size = max_frame_size
        self.connection_id = connection_id or f"conn_{id(self):x}"
        self._control: asyncio.Queue[Frame] = asyncio.Queue(maxsize=control_buffer)
        self._events: deque[Frame] = deque(maxlen=event_buffer)
        self._writer_task: asyncio.Task | None = None
        self.closed = False
        self.close_reason: str | None = None
        self._close_lock = asyncio.Lock()
        self._drain_event = asyncio.Event()
        self._drain_event.set()
        # Identity state (filled by authentication)
        self.authenticated = False
        self.client_kind: str | None = None
        self.agent_id: str | None = None
        self.process_instance_id: str | None = None
        #: The session of the agent this connection is bound to.
        self.session_id: str | None = None
        self.capabilities: dict = {}
        creds = peer_credentials(writer.get_extra_info("socket"))
        self.peer_uid: int | None = None
        self.peer_pid: int | None = None
        if creds:
            self.peer_uid, self.peer_pid, _ = creds
        self.dropped_events = 0

    # ------------------------------------------------------------- sending
    def send(self, frame: Frame) -> bool:
        """Queue a protocol frame (control path). False when the peer is too slow."""
        if self.closed:
            return False
        try:
            self._control.put_nowait(frame)
            self._drain_event.set()
            return True
        except asyncio.QueueFull:
            logger.warning("connection %s outbound control overflow; closing", self.connection_id)
            self.mark_broken("control overflow")
            return False

    def send_event(self, frame: Frame) -> bool:
        """Queue a runtime event (drop-oldest path for slow consumers)."""
        if self.closed:
            return False
        if len(self._events) == self._events.maxlen:
            self._events.popleft()
            self.dropped_events += 1
        self._events.append(frame)
        self._drain_event.set()
        return True

    def _line(self, frame: Frame) -> bytes:
        """*frame* as the peer reads it; one that is too long for the peer is made to fit.

        A client closes its connection on a line over the limit, and what is in
        an event or an answer was often written by another client.
        """
        line = _encode(frame) + b"\n"
        if len(line) <= self.max_frame_size + STREAM_LIMIT_SLACK:
            return line
        if frame.type == "event":
            short = frame.model_copy(update={"payload": {**frame.payload, "payload": {"too_large": len(line)}}})
        elif frame.type in ("response", "error"):
            text = f"the answer is {len(line)} bytes, over the frame limit of {self.max_frame_size}; ask for less"
            short = error_frame(frame, ERR_LIMIT_EXCEEDED, text)
        elif frame.correlation_id is None:
            logger.warning("dropped a %s of %d bytes for connection %s", frame.type, len(line), self.connection_id)
            return b""
        else:
            return line  # a client's request: the daemon says what is wrong with it
        return _encode(short) + b"\n"

    async def _write_frames(self, frames: list[Frame]) -> None:
        payload = b"".join(self._line(frame) for frame in frames)
        self.writer.write(payload)
        await self.writer.drain()

    async def _writer_loop(self) -> None:
        try:
            while not self.closed:
                await self._drain_event.wait()
                batch: list[Frame] = []
                while True:
                    try:
                        batch.append(self._control.get_nowait())
                    except asyncio.QueueEmpty:
                        break
                while self._events and len(batch) < 64:
                    batch.append(self._events.popleft())
                if batch:
                    await self._write_frames(batch)
                if not self._has_pending():
                    self._drain_event.clear()
        except (ConnectionError, BrokenPipeError, RuntimeError) as exc:
            logger.debug("connection %s writer stopped: %s", self.connection_id, exc)
            await self.close("writer error")
        except asyncio.CancelledError:
            raise

    def _has_pending(self) -> bool:
        return bool(self._control.qsize()) or bool(self._events)

    def start_writer(self) -> None:
        if self._writer_task is None:
            self._writer_task = asyncio.get_running_loop().create_task(self._writer_loop())

    # ------------------------------------------------------------- reading
    async def read_frame(self) -> Frame:
        """Read one frame; raises ProtocolError on malformed input."""
        line = await self.reader.readline()
        if not line:
            raise ConnectionError("peer closed connection")
        if len(line) > self.max_frame_size + STREAM_LIMIT_SLACK:
            raise ProtocolError(f"frame exceeds maximum size of {self.max_frame_size} bytes")
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ProtocolError(f"malformed JSON frame: {exc}") from exc
        if not isinstance(data, dict):
            raise ProtocolError("frame must be a JSON object")
        try:
            return Frame.model_validate(data)
        except Exception as exc:
            raise ProtocolError(f"invalid frame: {exc}") from exc

    # ------------------------------------------------------------- closing
    def mark_broken(self, reason: str) -> None:
        """Mark the connection unusable without awaiting close()."""
        self.closed = True
        self.close_reason = reason
        self._drain_event.set()

    async def close(self, reason: str = "closed") -> None:
        async with self._close_lock:
            if self.closed:
                return
            self.closed = True
            self.close_reason = reason
            self._drain_event.set()
            # Flush queued control frames (e.g. a final error response) so
            # the peer receives them before the socket goes away.
            pending: list[Frame] = []
            while True:
                try:
                    pending.append(self._control.get_nowait())
                except asyncio.QueueEmpty:
                    break
            if pending:
                try:
                    payload = b"".join(self._line(frame) for frame in pending)
                    self.writer.write(payload)
                    await asyncio.wait_for(self.writer.drain(), timeout=0.5)
                except Exception:
                    pass
            try:
                # Unblock our own reader loop: without EOF the handler task
                # would stay parked in readline() and the server's
                # wait_closed() would never return.
                self.reader.feed_eof()
            except Exception:
                pass
            try:
                self.writer.close()
            except Exception:
                pass
        if self._writer_task is not None:
            self._writer_task.cancel()

    async def wait_closed(self) -> None:
        if self._writer_task is not None:
            try:
                await self._writer_task
            except asyncio.CancelledError:
                pass
        try:
            await self.writer.wait_closed()
        except Exception:
            pass
