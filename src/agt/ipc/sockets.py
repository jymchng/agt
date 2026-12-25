"""Vetting the socket directory, and falling back when it is not ours.

Claude Code refuses to bind a socket in a directory it cannot trust, and says
why rather than failing silently (``runtime-dirs.md`` §2.3, §2.4). The rules,
in its order:

* the leaf must not be a symlink;
* the leaf must be a directory;
* the leaf must be owned by the current uid;
* every ancestor must be a directory owned by us or root, not group- or
  world-writable unless sticky;
* a missing level is created ``0700``; a level that appears meanwhile and is
  not ours is a race, not ours to use;
* a directory we own with a wider mode is *tightened* to ``0700``, not refused.

On refusal it falls back to the per-uid directory (``<tmp>/agt-socks-<uid>``),
and if that is refused too the feature is off with a message naming the path,
its owner and its mode — the session still runs.

agt needs only the first route: one socket for the daemon. What it keeps from
Claude Code is the *checking*, because a world-writable directory lets another
user replace the socket and speak to the daemon.
"""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from agt.plugins import points

__all__ = [
    "PRIVATE_DIR_MODE",
    "SocketDirectory",
    "ensure_socket_directory",
    "fallback_dir",
    "fallback_socket_name",
    "fallback_socket_path",
    "vet_directory",
]

DIRECTORY = points.declare(
    "ipc.socket_directory", "around", "The socket's directory is vetted: (requested) -> SocketDirectory."
)

#: 0700 — the only mode a socket directory may have.
PRIVATE_DIR_MODE = 0o700
#: How many symlinked levels are followed before the walk gives up.
MAX_SYMLINK_DEPTH = 16


@dataclass(frozen=True)
class SocketDirectory:
    """The verdict on a socket directory: where to bind, and why not the first choice."""

    path: Path | None
    #: ``""`` when *path* itself was fine, else the reason it was refused.
    refusal: str = ""
    #: The directory that was asked for first (differs from *path* after a fallback).
    requested: Path | None = None
    #: The socket path to bind: *path*/``<name>``, where a fallback hashes the name.
    socket_path: Path | None = None

    @property
    def ok(self) -> bool:
        """Whether there is a usable directory at all."""
        return self.path is not None

    @property
    def fell_back(self) -> bool:
        """Whether the requested directory was refused and another is in use."""
        return bool(self.refusal) and self.path is not None

    def describe(self) -> str:
        """One line for the log and the footer warning."""
        if not self.refusal:
            return str(self.path or "")
        if self.path is None:
            return f"socket directory {self.requested} refused: {self.refusal}"
        return f"socket directory {self.requested} refused: {self.refusal}; using {self.path}"


def _owner_mode(path: Path) -> tuple[int, int] | None:
    """``(uid, mode)`` for *path*, following no symlink, or ``None`` if gone."""
    try:
        info = path.lstat()
    except OSError:
        return None
    return info.st_uid, stat.S_IMODE(info.st_mode)


def _refusal_for_leaf(path: Path) -> str:
    """Why *path* itself cannot be a socket directory (``""`` when it can)."""
    if path.is_symlink():
        return "the sockets directory is a symlink"
    if not path.exists():
        return ""
    if not path.is_dir():
        return "the sockets directory exists but is not a directory"
    owner = _owner_mode(path)
    if owner is None:
        return ""
    uid, _mode = owner
    if uid != os.getuid():
        return f"the sockets directory is owned by another user (owner {uid}:{os.getgid()})"
    return ""


def _refusal_for_ancestor(path: Path) -> str:
    """Why one ancestor level cannot be traversed (``""`` when it can)."""
    try:
        info = path.lstat()
    except OSError:
        return ""
    if stat.S_ISLNK(info.st_mode):
        # A symlinked level is fine when we or root own it: ``/tmp`` on macOS
        # is exactly this, and refusing it would break every workspace.
        if info.st_uid not in (os.getuid(), 0):
            return f"{path} is a symlink owned by another user"
        try:
            info = path.stat()
        except OSError:
            return f"{path} is a dangling symlink"
    if not stat.S_ISDIR(info.st_mode):
        return f"{path} is not a directory"
    if info.st_uid not in (os.getuid(), 0):
        return f"{path} is owned by another user (owner {info.st_uid})"
    mode = stat.S_IMODE(info.st_mode)
    if mode & stat.S_IWOTH and not mode & stat.S_ISVTX:
        return f"{path} is world-writable without the sticky bit (mode {mode:o})"
    if mode & stat.S_IWGRP and not mode & stat.S_ISVTX:
        return f"{path} is group-writable without the sticky bit (mode {mode:o})"
    return ""


def vet_directory(path: Path) -> str:
    """Check *path* and every ancestor; return the refusal or ``""``.

    The check never creates anything and never raises: a directory that has
    gone missing between two steps simply passes, because the creation step
    will make it.
    """
    requested = Path(path).expanduser()
    if len(requested.parents) > MAX_SYMLINK_DEPTH:
        return "the sockets directory path is too deep"
    refusal = _refusal_for_leaf(requested)
    if refusal:
        return refusal
    for ancestor in list(requested.parents)[::-1]:
        refusal = _refusal_for_ancestor(ancestor)
        if refusal:
            return refusal
    return ""


def _create_private(path: Path) -> str:
    """Create *path* ``0700``, or tighten it; return a refusal (``""`` on success)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"{path} could not be created: {exc.strerror or exc}"
    owner = _owner_mode(path)
    if owner is None:
        return f"{path} disappeared while being created"
    uid, mode = owner
    if uid != os.getuid():
        return f"{path} appeared while being created and is owned by uid {uid}"
    if mode & 0o077:
        # Our own directory with a wider mode is tightened, never refused: the
        # fix is a chmod, not a new location.
        try:
            path.chmod(PRIVATE_DIR_MODE)
        except OSError as exc:
            return f"{path} could not be made private: {exc.strerror or exc}"
    return ""


def fallback_dir(uid: int | None = None) -> Path:
    """The per-uid directory used when the requested one is refused."""
    actual = os.getuid() if uid is None else uid
    return Path(tempfile.gettempdir()) / f"agt-socks-{actual}"


def fallback_socket_name(requested: Path | str) -> str:
    """The file name to use in the fallback directory for *requested*.

    Claude Code names its daemon socket directory after a hash of the config
    directory, so two configurations of one user never share a control socket
    (``runtime-dirs.md`` §2.2). The fallback directory is per *uid*, not per
    configuration, so the hash has to go in the file name instead: two agt
    configurations that both fall back must not collide on ``agt.sock``, or one
    daemon answers the other's clients.
    """
    digest = hashlib.sha256(str(Path(requested).expanduser()).encode()).hexdigest()
    return f"agt-{digest[:8]}.sock"


def fallback_socket_path(requested: Path | str, uid: int | None = None) -> Path:
    """The socket path to use when *requested*'s directory is refused."""
    return fallback_dir(uid) / fallback_socket_name(requested)


def ensure_socket_directory(requested: Path) -> SocketDirectory:
    """Vet *requested*; create it if it is ours to create; else fall back.

    Returns the directory to bind in (``None`` when even the fallback failed),
    the refusal that sent us there, and the path that was asked for first.
    """
    return points.call(DIRECTORY, _ensure_socket_directory, requested)


def _ensure_socket_directory(requested: Path) -> SocketDirectory:
    requested = Path(requested).expanduser()
    refusal = vet_directory(requested)
    if not refusal:
        refusal = _create_private(requested)
    if not refusal:
        return SocketDirectory(
            path=requested, requested=requested, socket_path=None
        )
    alternative = fallback_dir()
    if alternative == requested:
        return SocketDirectory(path=None, refusal=refusal, requested=requested)
    second = vet_directory(alternative)
    if not second:
        second = _create_private(alternative)
    if second:
        return SocketDirectory(
            path=None, refusal=f"{refusal} (the fallback {alternative} was refused too: {second})",
            requested=requested,
        )
    return SocketDirectory(path=alternative, refusal=refusal, requested=requested)
