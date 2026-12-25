"""Small shared utilities: IDs, timestamps and logging.

The runtime deliberately depends only on the standard library here so that
the runtime layer stays independent of Textual and Rich.
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
import struct
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from agt.plugins.points import points

NOW = points.declare("clock.now", "filter", "The current time agt stamps things with (an aware UTC datetime).")
NEW_ID = points.declare("ids.new", "around", "A new identifier is made: (prefix) -> str.")
LOGGING = points.declare(
    "logging.setup", "around", "agt configures its logging: (level, log_file). Add handlers after call_next."
)

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return points.apply(NOW, datetime.now(UTC))


def iso_now() -> str:
    """Return the current time as an ISO-8601 UTC string with ``Z`` suffix."""
    return utc_now().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def iso(dt: datetime) -> str:
    """Format an aware datetime as ISO-8601 UTC with ``Z`` suffix."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def _ulid_suffix() -> str:
    """Generate a 26-character, time-sortable, Crockford-base32 suffix."""
    millis = time.time_ns() // 1_000_000
    entropy = secrets.randbits(80)
    value = (millis & 0xFFFFFFFFFFFF) << 80 | entropy
    chars: list[str] = []
    for shift in range(125, -5, -5):
        chars.append(_B32[(value >> shift) & 0x1F])
    return "".join(chars)


def new_id(prefix: str) -> str:
    """Return a fresh ``<prefix>_<ulid>`` identifier."""
    return points.call(NEW_ID, _new_id, prefix)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{_ulid_suffix()}"


def setup_logging(
    level: str = "INFO",
    log_file: str | Path | None = None,
) -> None:
    """Configure structured stdlib logging for the runtime.

    Sensitive data must never be logged; callers are responsible for the
    content they pass, this function only configures formatting.
    """
    points.call(LOGGING, _setup_logging, level, log_file)


def _setup_logging(level: str, log_file: str | Path | None) -> None:
    root = logging.getLogger("agt")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.handlers.clear()
    formatter = logging.Formatter(_LOG_FORMAT)
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    root.addHandler(stream)
    if log_file:
        path = Path(log_file).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(path)
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    root.propagate = False


class _SupportsGetsockopt(Protocol):
    """What peer credentials need from a socket: one raw ``getsockopt`` call.

    Both :class:`socket.socket` and asyncio's transport socket wrapper have it;
    the value also arrives as ``None`` when there is no socket at all.
    """

    def getsockopt(self, level: int, optname: int, buflen: int) -> bytes: ...


def peer_credentials(sock: _SupportsGetsockopt | None) -> tuple[int, int, int] | None:
    """Return ``(uid, pid, gid)`` for a local Unix socket peer, if available."""
    if sock is None:
        return None
    try:
        # A TCP socket answers too, with pid 0. WASIX has no AF_UNIX to compare with.
        if getattr(sock, "family", socket.AF_UNIX) != socket.AF_UNIX:
            return None
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)  # Linux only
        pid, uid, gid = struct.unpack("3i", raw)
        return uid, pid, gid
    except (OSError, AttributeError, ValueError):
        return None


def expand_path(value: str | Path) -> Path:
    """Expand ``~`` and environment variables in a path value.

    ``~`` is left unexpanded on a host with no home directory (WASIX) instead of
    raising: the caller's path then simply does not exist, which is what an
    optional user-level file is expected to do.
    """
    text = os.path.expandvars(str(value))
    try:
        return Path(text).expanduser()
    except (RuntimeError, KeyError):
        return Path(text)


def truncate(text: str, limit: int = 2000) -> str:
    """Truncate text for logging or bounded display purposes."""
    if len(text) <= limit:
        return text
    return text[:limit] + f"... [+{len(text) - limit} chars]"
