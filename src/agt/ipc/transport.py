"""IPC transport endpoints: Unix domain sockets by default, TCP when asked.

agt's IPC has always been a Unix domain socket, which is the right default: the
kernel supplies peer credentials, so a local process is identified without a
secret in the protocol, and the socket file's mode keeps other users out.

Some platforms have no Unix domain sockets at all. The WASIX build of Python
that Wasmer Edge runs is one: ``socket.AF_UNIX`` is absent, so the daemon cannot
bind its usual endpoint. :class:`Endpoint` describes *where* the daemon listens
without deciding *how* its clients prove who they are; the transport module
creates the right stream, and TCP asks for a token because it has no kernel
peer credentials to offer.

The token is a per-runtime secret written to a ``0600`` file next to the
database, readable only by the user who started the daemon. It is never sent to
a browser, put in a URL or written to a log: a client reads the file and sends
the token in its ``runtime.hello`` payload. Loopback is not a security boundary
of its own - another process on the same machine can connect to ``127.0.0.1`` -
which is why the token is required rather than optional.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agt.plugins import points, registry

__all__ = [
    "DEFAULT_TCP_HOST",
    "TRANSPORTS",
    "Endpoint",
    "Transport",
    "TransportError",
    "connect_stream",
    "endpoint_from_config",
    "read_token",
    "start_server",
    "token_path",
    "write_token",
]

ENDPOINT = points.declare(
    "ipc.endpoint", "filter", "Where the daemon listens and its clients connect (context: section, ``[runtime]``)."
)

#: Loopback only: the daemon is not a public service, and the token protects it
#: from other local users rather than from the network.
DEFAULT_TCP_HOST = "127.0.0.1"

#: How long a client waits for the TCP connect itself.
CONNECT_TIMEOUT = 5.0


class TransportError(Exception):
    """A transport could not be created, naming the endpoint it tried."""


@dataclass(frozen=True)
class Endpoint:
    """Where the daemon listens.

    ``kind`` is ``unix`` or ``tcp``. A Unix endpoint's ``address`` is a path; a
    TCP endpoint's is ``host:port``. ``token_path`` is where the client reads
    its credential - set for TCP, ``None`` for Unix, whose peer credentials do
    the same job.
    """

    kind: str
    address: str
    token_path: Path | None = None

    @property
    def requires_token(self) -> bool:
        transport = TRANSPORTS.get(self.kind)
        return transport is None or transport.requires_token

    def describe(self) -> str:
        """How the endpoint reads in an error message or the status route."""
        return f"{self.kind}:{self.address}"

    @property
    def host(self) -> str:
        return self.address.rpartition(":")[0]

    @property
    def port(self) -> int:
        return int(self.address.rpartition(":")[2] or 0)


def endpoint_from_config(runtime_section) -> Endpoint:
    """The endpoint a ``[runtime]`` section describes.

    ``transport = "unix"`` (the default) reads ``socket_path``. ``transport =
    "tcp"`` reads ``tcp_host``/``tcp_port`` and points at the token file beside
    the database, which is the one path the daemon and every local client can
    derive without being told a port.
    """
    return points.apply(ENDPOINT, _endpoint_from_config(runtime_section), section=runtime_section)


def _endpoint_from_config(runtime_section) -> Endpoint:
    kind = str(getattr(runtime_section, "transport", "unix") or "unix").lower()
    transport = TRANSPORTS.get(kind)
    if transport is None:
        raise TransportError(f"unknown IPC transport {kind!r}; expected {' or '.join(TRANSPORTS)}")
    return transport.endpoint(runtime_section)


def _unix_endpoint(runtime_section) -> Endpoint:
    return Endpoint("unix", str(Path(runtime_section.socket_path).expanduser()))


def _tcp_endpoint(runtime_section) -> Endpoint:
    host = str(getattr(runtime_section, "tcp_host", DEFAULT_TCP_HOST) or DEFAULT_TCP_HOST)
    port = int(getattr(runtime_section, "tcp_port", 0) or 0)
    if not port:
        # Port 0 asks the kernel for a free port, which the WASIX runtime
        # refuses and a client cannot discover anyway.
        raise TransportError("tcp transport needs a fixed tcp_port (port 0 is not supported)")
    return Endpoint("tcp", f"{host}:{port}", token_path=token_path(runtime_section))


def token_path(runtime_section) -> Path:
    """The credential file for a TCP runtime, beside its database.

    The database directory is already the daemon's private data directory (the
    database, the log and the socket usually live there), so the token is
    covered by the same permissions without inventing a second location.
    """
    configured = getattr(runtime_section, "auth_token_path", None)
    if configured:
        return Path(configured).expanduser()
    return Path(runtime_section.database_path).expanduser().parent / "agt-ipc.token"


def write_token(path: Path, token: str | None = None) -> str:
    """Write a fresh (or the given) token to *path* with ``0600``; returns it.

    The file is replaced atomically and the mode is set before the content is
    written, so the secret is never readable by another user, not even for the
    moment between create and chmod.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    value = token or secrets.token_urlsafe(32)
    temporary = path.with_name(path.name + ".tmp")
    temporary.unlink(missing_ok=True)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, value.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(temporary, path)
    return value


def read_token(path: Path) -> str:
    """The token in *path*; raises :class:`TransportError` when it is unreadable."""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise TransportError(f"cannot read IPC token at {path}: {exc}") from exc


async def connect_stream(endpoint: Endpoint, *, limit: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Open the stream for *endpoint*, or raise :class:`TransportError`."""
    try:
        return await _transport(endpoint).connect(endpoint, limit)
    except (FileNotFoundError, ConnectionError, OSError, TimeoutError) as exc:
        raise TransportError(f"cannot connect to runtime at {endpoint.describe()}: {exc}") from exc


async def start_server(endpoint: Endpoint, handler, *, limit: int) -> asyncio.Server:
    """Start serving *handler* on *endpoint*, or raise :class:`TransportError`."""
    try:
        return await _transport(endpoint).serve(endpoint, handler, limit)
    except OSError as exc:
        raise TransportError(f"cannot listen on {endpoint.describe()}: {exc}") from exc


def _transport(endpoint: Endpoint) -> Transport:
    transport = TRANSPORTS.get(endpoint.kind)
    if transport is None:
        raise TransportError(f"unknown IPC transport {endpoint.kind!r}")
    return transport


async def _connect_unix(endpoint: Endpoint, limit: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_unix_connection(endpoint.address, limit=limit)


async def _serve_unix(endpoint: Endpoint, handler, limit: int) -> asyncio.Server:
    return await asyncio.start_unix_server(handler, path=endpoint.address, limit=limit)


async def _connect_tcp(endpoint: Endpoint, limit: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.wait_for(
        asyncio.open_connection(endpoint.host, endpoint.port, limit=limit),
        timeout=registry("ipc.limits").get("connect_timeout", CONNECT_TIMEOUT),
    )


async def _serve_tcp(endpoint: Endpoint, handler, limit: int) -> asyncio.Server:
    return await asyncio.start_server(handler, endpoint.host, endpoint.port, limit=limit)


@dataclass(frozen=True)
class Transport:
    """How one endpoint kind is described, connected to and served."""

    #: ``[runtime]`` section -> :class:`Endpoint`.
    endpoint: Callable[[Any], Endpoint]
    connect: Callable[[Endpoint, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]
    serve: Callable[[Endpoint, Any, int], Awaitable[asyncio.Server]]
    #: Whether a client must present the runtime's token. Only a transport whose
    #: kernel names its peer may say no.
    requires_token: bool = True


TRANSPORTS = registry(
    "ipc.transports",
    {
        "unix": Transport(_unix_endpoint, _connect_unix, _serve_unix, requires_token=False),
        "tcp": Transport(_tcp_endpoint, _connect_tcp, _serve_tcp),
    },
    "IPC transports, by the name ``[runtime] transport`` uses: kind -> agt.ipc.transport.Transport.",
)
