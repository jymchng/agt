"""The IPC endpoint, encoded for a child process environment.

An agent process is spawned with its parent's environment, so the few strings
below are how it learns where the runtime listens and how to prove who it is.
Two keys rather than one because a Unix socket and a TCP endpoint are different
things: ``AGT_SOCKET_PATH`` has always been a path, and overloading it with
``host:port`` would make every existing client guess the transport from a
string's shape.

The token is deliberately *not* forwarded here. It is a file the daemon writes
with ``0600``; the child reads the same file, so the secret never appears in a
process environment (visible through ``/proc/<pid>/environ`` to the same user,
and in crash reports).
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["ENDPOINT_KIND_KEY", "ENDPOINT_VALUE_KEY", "TOKEN_PATH_KEY", "child_environment"]

#: ``unix`` or ``tcp``; absent means ``unix``, which is what an older daemon
#: would have implied.
ENDPOINT_KIND_KEY = "AGT_IPC_TRANSPORT"
#: A socket path for ``unix``, ``host:port`` for ``tcp``.
ENDPOINT_VALUE_KEY = "AGT_IPC_ADDRESS"
#: Where the child reads the credential for a TCP endpoint.
TOKEN_PATH_KEY = "AGT_IPC_TOKEN_PATH"


def child_environment(endpoint) -> dict:
    """The transport keys a spawned agent needs, given an :class:`Endpoint`."""
    env = {
        ENDPOINT_KIND_KEY: endpoint.kind,
        ENDPOINT_VALUE_KEY: endpoint.address,
    }
    if endpoint.token_path is not None:
        env[TOKEN_PATH_KEY] = str(Path(endpoint.token_path))
    return env
