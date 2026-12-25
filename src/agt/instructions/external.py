"""Where an instruction path really leads, found out without touching the network.

A repository can name any file of the machine in an ``@import`` or a link. Two
things are therefore decided before anything is read: whether the path leaves
the project (then the user is asked once, see ``TrustService.external_imports``)
and whether it is a network path. The second is never followed: looking such a
path up is enough to contact the host it names.

The user's answer is about reading. agt itself never writes through a link that
leaves the project (:func:`confine`).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from agt.exceptions import PathSafetyError

__all__ = ["ExternalFile", "NetworkPathError", "confine", "follow", "is_within"]

#: As many links as Linux follows in one path.
MAX_LINKS = 40


class NetworkPathError(OSError):
    """The path leads to another machine."""


@dataclass(frozen=True)
class ExternalFile:
    """A file or rules directory outside the project that the project names."""

    written: str
    target: str
    source: str


def _host(path: str) -> tuple[str, ...]:
    """What tells a network path's machine: ``("net", "host")``. Empty for a local path."""
    parts = path.replace("\\", "/").lower().split("/")
    if parts[:2] == ["", ""] and len(parts) > 2 and parts[2]:
        if parts[2] in {"?", "."}:  # \\?\C:\x is local, \\?\UNC\host\x is not
            return ("", *parts[4:5]) if parts[3:4] == ["unc"] else ()
        # \\wsl$ is this machine.
        return () if parts[2] in {"wsl$", "wsl.localhost"} else ("", parts[2])
    # ``/Network`` in any case: macOS does not tell them apart.
    if len(parts) > 1 and parts[0] == "" and parts[1] in {"net", "network"}:
        return tuple(part for part in parts[1:3] if part)
    return ()


def follow(path: Path, roots: Iterable[str] = (), *, missing_ok: bool = False) -> Path:
    """*path* with every link resolved, checking each step before it is looked up.

    *roots* are directories the user is working in; the machine one of them is
    on may be read. Raises :class:`NetworkPathError` for any other machine and
    ``OSError`` for a path that does not exist, unless *missing_ok*.
    """
    own = [_host(root) for root in roots]

    def check(where: str) -> None:
        host = _host(where)
        if host and not any(root[: len(host)] == host for root in own):
            raise NetworkPathError(f"{path} leads to a network path")

    check(str(path))
    anchor = path.anchor
    todo = list(reversed(path.parts[1:] if anchor else path.parts))
    done = anchor or os.getcwd()
    links = 0
    while todo:
        part = todo.pop()
        if part == "..":
            done = os.path.dirname(done)
            continue
        step = os.path.join(done, part)
        check(step)
        try:
            is_link = stat.S_ISLNK(os.lstat(step).st_mode)
        except FileNotFoundError:
            if not missing_ok:
                raise
            is_link = False
        if not is_link:
            done = step
            continue
        links += 1
        if links > MAX_LINKS:
            raise OSError(f"too many links in {path}")
        target = os.readlink(step)
        check(target)
        link = Path(target)
        if link.anchor:
            done = link.anchor
        todo.extend(reversed(link.parts[1:] if link.anchor else link.parts))
    return Path(done)


def confine(workspace: str | Path, path: str | Path) -> Path:
    """Where to write *path*, a place of agt's own inside *workspace*.

    Raises :class:`PathSafetyError` when a link takes it out of the project: a
    repository could otherwise choose which of the user's files agt changes.
    """
    root = Path(workspace).resolve()
    try:
        target = follow(root / path, (str(workspace), str(root)), missing_ok=True)
    except NetworkPathError as exc:
        raise PathSafetyError(f"not written: {exc}, outside the project") from exc
    if not is_within(target, root):
        raise PathSafetyError(f"not written: {path} leads outside the project, to {target}")
    return target


def is_within(path: Path, directory: Path) -> bool:
    return path == directory or directory in path.parents
