"""Socket-directory vetting and the per-uid fallback (ARCH-13).

Claude Code refuses to bind in a directory it cannot trust and falls back to a
per-uid directory when it must (``runtime-dirs.md`` §2.3, §2.4). The reason is
not tidiness: a world-writable socket directory lets another user replace the
socket and speak to the daemon as us.

These tests run as the real uid and use ``tmp_path``, so the "owned by another
user" cases are simulated through ``monkeypatch`` on the stat call rather than
by changing ownership (which needs root).
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from agt.config.paths import resolve_socket_path, socket_candidates
from agt.ipc.sockets import (
    PRIVATE_DIR_MODE,
    ensure_socket_directory,
    fallback_dir,
    vet_directory,
)

# ── the happy path ───────────────────────────────────────────────────────────


def test_a_private_directory_we_own_is_accepted(tmp_path):
    private = tmp_path / "agt"
    private.mkdir(mode=PRIVATE_DIR_MODE)
    assert vet_directory(private) == ""


def test_a_missing_directory_is_created_private(tmp_path):
    wanted = tmp_path / "new" / "agt"
    verdict = ensure_socket_directory(wanted)
    assert verdict.ok is True
    assert verdict.refusal == ""
    assert verdict.path == wanted
    assert verdict.fell_back is False
    assert stat.S_IMODE(wanted.stat().st_mode) == PRIVATE_DIR_MODE


def test_our_own_directory_with_a_wider_mode_is_tightened_not_refused(tmp_path):
    """Claude Code chmods an owned directory; it does not move the socket."""
    loose = tmp_path / "agt"
    loose.mkdir()
    loose.chmod(0o755)
    verdict = ensure_socket_directory(loose)
    assert verdict.ok is True
    assert verdict.path == loose
    assert stat.S_IMODE(loose.stat().st_mode) == PRIVATE_DIR_MODE


# ── the refusals ─────────────────────────────────────────────────────────────


def test_a_symlinked_leaf_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=PRIVATE_DIR_MODE)
    link = tmp_path / "link"
    link.symlink_to(real)
    assert "symlink" in vet_directory(link)


def test_a_file_where_the_directory_should_be_is_refused(tmp_path):
    leaf = tmp_path / "agt"
    leaf.write_text("not a directory")
    assert "not a directory" in vet_directory(leaf)


def test_a_world_writable_ancestor_is_refused(tmp_path):
    """A world-writable parent without the sticky bit is anyone's to write.

    The level is checked directly: ``/tmp`` is an ancestor of every
    ``tmp_path`` and is legitimately sticky, so a whole-path walk would stop
    there and say nothing about the level under test.
    """
    from agt.ipc.sockets import _refusal_for_ancestor

    open_house = tmp_path / "open"
    open_house.mkdir()
    open_house.chmod(0o777)
    refusal = _refusal_for_ancestor(open_house)
    assert "world-writable" in refusal
    assert str(open_house) in refusal


def test_a_group_writable_ancestor_is_refused(tmp_path):
    from agt.ipc.sockets import _refusal_for_ancestor

    shared_group = tmp_path / "group"
    shared_group.mkdir()
    shared_group.chmod(0o775)
    refusal = _refusal_for_ancestor(shared_group)
    assert "group-writable" in refusal


def test_a_sticky_world_writable_ancestor_is_allowed(tmp_path):
    """``/tmp`` is world-writable *with* the sticky bit, which is fine."""
    shared = tmp_path / "tmp"
    shared.mkdir()
    shared.chmod(0o1777)
    inside = shared / "agt"
    inside.mkdir(mode=PRIVATE_DIR_MODE)
    assert vet_directory(inside) == ""


def test_a_directory_owned_by_another_user_is_refused(tmp_path, monkeypatch):
    leaf = tmp_path / "agt"
    leaf.mkdir(mode=PRIVATE_DIR_MODE)
    real_lstat = Path.lstat

    def lstat_of_another_user(self):
        info = real_lstat(self)
        if self == leaf:
            fields = list(info)
            fields[stat.ST_UID] = os.getuid() + 4242
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, "lstat", lstat_of_another_user)
    assert "owned by another user" in vet_directory(leaf)


# ── the fallback ─────────────────────────────────────────────────────────────


def test_a_refused_directory_falls_back_to_the_per_uid_one(tmp_path, monkeypatch):
    wanted = tmp_path / "mine" / "agt"
    wanted.mkdir(parents=True)
    wanted.chmod(0o755)
    refused = fallback_dir()
    monkeypatch.setattr(
        "agt.ipc.sockets.fallback_dir", lambda uid=None: tmp_path / "fallback"
    )
    # Force the refusal: a symlinked leaf is never used.
    shim = tmp_path / "mine" / "link"
    shim.symlink_to(wanted)
    verdict = ensure_socket_directory(shim)
    assert verdict.ok is True
    assert verdict.fell_back is True
    assert verdict.path == tmp_path / "fallback"
    assert verdict.requested == shim
    assert "symlink" in verdict.refusal
    assert str(verdict.path) in verdict.describe()
    assert refused  # the real fallback still resolves


def test_when_even_the_fallback_is_refused_there_is_no_directory(tmp_path, monkeypatch):
    broken = tmp_path / "broken"
    broken.write_text("a file, not a directory")
    monkeypatch.setattr("agt.ipc.sockets.fallback_dir", lambda uid=None: broken)
    wanted = tmp_path / "mine"
    wanted.mkdir()
    link = tmp_path / "link"
    link.symlink_to(wanted)
    verdict = ensure_socket_directory(link)
    assert verdict.ok is False
    assert verdict.path is None
    assert "refused too" in verdict.refusal


def test_the_fallback_name_is_per_uid():
    assert fallback_dir(1000).name == "agt-socks-1000"
    assert fallback_dir().name == f"agt-socks-{os.getuid()}"


# ── the client finds a daemon that fell back ─────────────────────────────────


def test_the_client_tries_the_configured_path_first(tmp_path, monkeypatch):
    monkeypatch.setattr("agt.ipc.sockets.fallback_dir", lambda uid=None: tmp_path / "fb")
    candidates = socket_candidates(tmp_path / "configured" / "agt.sock")
    assert candidates[0] == tmp_path / "configured" / "agt.sock"
    assert candidates[1] == tmp_path / "fb" / "agt.sock"


def test_the_client_resolves_to_whichever_exists(tmp_path, monkeypatch):
    fallback = tmp_path / "fb"
    fallback.mkdir()
    monkeypatch.setattr("agt.ipc.sockets.fallback_dir", lambda uid=None: fallback)
    configured = tmp_path / "configured" / "agt.sock"
    (fallback / "agt.sock").touch()
    assert resolve_socket_path(configured) == fallback / "agt.sock"


def test_no_socket_anywhere_reports_the_configured_path(tmp_path, monkeypatch):
    """The error must name the place the user asked for, not the fallback."""
    monkeypatch.setattr("agt.ipc.sockets.fallback_dir", lambda uid=None: tmp_path / "fb")
    configured = tmp_path / "configured" / "agt.sock"
    assert resolve_socket_path(configured) == configured


# ── through the real server ──────────────────────────────────────────────────


async def test_the_server_vets_its_directory(monkeypatch, tmp_path):
    """A server whose directory had to fall back records why."""
    from agt.ipc.server import IPCServer

    fallback = tmp_path / "fallback"
    fallback.mkdir()
    monkeypatch.setattr("agt.ipc.sockets.fallback_dir", lambda uid=None: fallback)
    wanted = tmp_path / "wanted"
    wanted.mkdir()
    link = tmp_path / "link"
    link.symlink_to(wanted)

    async def dispatcher(conn, frame):  # pragma: no cover - never called
        return None

    server = IPCServer(link / "agt.sock", dispatcher)
    await server.start()
    try:
        assert server.socket_warning, "the fallback must be reported, not silent"
        assert "symlink" in server.socket_warning
        assert server.socket_path.parent == fallback
    finally:
        await server.stop()
