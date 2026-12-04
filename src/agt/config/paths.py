"""Path resolution helpers shared by the config models and the loader."""

from __future__ import annotations

import os
from pathlib import Path

from agt.utils import expand_path


def config_file_path() -> Path:
    """Default configuration file path (``$XDG_CONFIG_HOME/agt/config.toml``).

    Claude Code honours ``XDG_CONFIG_HOME`` for its config directory, so a user
    who has relocated their XDG tree gets one agt config in the same place as
    everything else rather than a stray ``~/.config`` (LAUNCH-22). ``~/.config``
    is the fallback when the variable is unset, which is the XDG default.
    """
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_config) if xdg_config else Path.home() / ".config"
    return base / "agt" / "config.toml"


def data_dir() -> Path:
    """Runtime data directory (``~/.local/share/agt``)."""
    xdg_data = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base / "agt"


def runtime_dir() -> Path:
    """Sockets directory, honouring ``XDG_RUNTIME_DIR`` with a documented fallback."""
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        return Path(xdg_runtime) / "agt"
    return data_dir() / "runtime"


def socket_candidates(socket_path: Path | str) -> list[Path]:
    """The paths to try for a daemon socket, in order.

    A daemon whose requested directory was refused binds in the per-uid
    fallback instead (``agt.ipc.sockets.fallback_socket_path``), under a name
    hashed from the requested path. A client that only looked at the configured
    path would then report "no runtime" while one is running, so both places
    are tried - the configured one first, because that is where an unrefused
    daemon lives.
    """
    from agt.ipc.sockets import fallback_socket_path

    requested = Path(str(socket_path)).expanduser()
    out = [requested]
    alternative = fallback_socket_path(requested)
    if alternative != requested:
        out.append(alternative)
    return out


def resolve_socket_path(socket_path: Path | str) -> Path:
    """The socket path that actually exists, preferring the configured one.

    Returns the configured path when neither exists, so the error message
    names the place the user asked for rather than the fallback.
    """
    candidates = socket_candidates(socket_path)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


__all__ = [
    "config_file_path",
    "data_dir",
    "expand_path",
    "resolve_socket_path",
    "runtime_dir",
    "socket_candidates",
]
