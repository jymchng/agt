"""Path resolution helpers shared by the config models and the loader."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from agt.plugins.points import points
from agt.utils import expand_path

PATH = points.declare(
    "config.path", "filter", "Where agt keeps something (context: name: config_file | data_dir | runtime_dir)."
)


def home_or_none() -> Path | None:
    """The user's home directory, or ``None`` where the notion does not exist.

    ``Path.home()`` does not fall back on WASIX — it raises ``RuntimeError:
    Could not determine home directory``, because there is no ``HOME`` and no
    passwd entry. A caller looking for ``~/.claude/skills`` or a user-level
    instructions file has nothing to read on such a host, and that is a *normal*
    state, not a failure: the session still works, it simply has no user-level
    files. So the raise is turned into ``None`` once, and every caller can say
    "there is no user directory here" instead of failing a whole turn over it.
    """
    try:
        return Path.home()
    except (RuntimeError, KeyError):
        return None


def expand_home(path: str | Path) -> Path:
    """``~``-expansion that survives a host with no home directory.

    ``Path.expanduser`` raises the same ``RuntimeError``. When there is no home,
    a leading ``~`` has no meaning, so it is left in place rather than invented:
    the resulting path simply does not exist, which is what a caller checking
    for optional user files expects.
    """
    text = str(path)
    home = home_or_none()
    if home is None:
        return Path(text)
    return Path(text).expanduser()


def _home() -> Path | None:
    """The user's home directory, or ``None`` where the notion does not exist.

    ``Path.home()`` is read in three places below, and on WASIX it does not
    return a fallback: it raises ``RuntimeError: Could not determine home
    directory``, because there is no ``HOME`` and no passwd entry. That is not
    an edge case to tolerate — Wasmer Edge is a supported target — so the call
    is wrapped once here and callers pick a platform default instead.
    """
    return home_or_none()


def data_dir_guard() -> Path:
    """The data directory, for a caller that must write somewhere.

    Same as :func:`data_dir`, named for the read differently: reading optional
    user files can be skipped when there is no home, but a *write* needs a
    location, and this is the one the platform provides.
    """
    return data_dir()


def _xdg(env: str, fallback: str) -> Path:
    """An XDG directory: the environment variable, else under home, else a temp default.

    *fallback* is the XDG default **relative to the home directory**, so the two
    callers spell their platforms' layouts literally (``.config`` and
    ``.local/share``). Passing just the last component instead would silently
    relocate a user's data — ``~/.local/share/agt`` becoming ``~/share/agt``,
    where the credential written yesterday is not found.

    The temp branch is what makes the daemon startable on WASIX: an app instance
    has no home, but it does have a writable temp directory, and a credential or
    database under it is reachable for the life of that instance. Deployments
    that need to survive a restart set ``XDG_DATA_HOME`` to a mounted volume —
    which is the documented way to make it persist, not a guess about ``HOME``.
    """
    value = os.environ.get(env)
    if value:
        return Path(value)
    home = _home()
    if home is not None:
        return home / fallback
    return Path(tempfile.gettempdir()) / "agt-home" / fallback


def config_file_path() -> Path:
    """Default configuration file path (``$XDG_CONFIG_HOME/agt/config.toml``).

    Claude Code honours ``XDG_CONFIG_HOME`` for its config directory, so a user
    who has relocated their XDG tree gets one agt config in the same place as
    everything else rather than a stray ``~/.config`` (LAUNCH-22). ``~/.config``
    is the fallback when the variable is unset, which is the XDG default.
    """
    return points.apply(PATH, _xdg("XDG_CONFIG_HOME", ".config") / "agt" / "config.toml", name="config_file")


def data_dir() -> Path:
    """Runtime data directory (``~/.local/share/agt``)."""
    return points.apply(PATH, _xdg("XDG_DATA_HOME", ".local/share") / "agt", name="data_dir")


def runtime_dir() -> Path:
    """Sockets directory, honouring ``XDG_RUNTIME_DIR`` with a documented fallback."""
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    chosen = Path(xdg_runtime) / "agt" if xdg_runtime else data_dir() / "runtime"
    return points.apply(PATH, chosen, name="runtime_dir")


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
    "data_dir_guard",
    "expand_home",
    "expand_path",
    "home_or_none",
    "resolve_socket_path",
    "runtime_dir",
    "socket_candidates",
]
