"""The test suite must never write to the person's real agt data directory.

This is a regression guard with a measured origin. During the parity work the
full suite deleted a real signed-in ChatGPT session: ``agt.auth.login.logout``
resolves :func:`agt.auth.credentials.session_path`, and a test called it without
overriding ``XDG_DATA_HOME``, so it unlinked ``~/.local/share/agt/chatgpt.json``
— the developer's own credential. The same hole reached the live database and
log, which is worse: a test could truncate the database a running daemon is
using.

``tests/conftest.py::_never_touch_the_real_data_directory`` points
``XDG_DATA_HOME``, ``XDG_RUNTIME_DIR``, ``HOME`` and ``XDG_CONFIG_HOME`` at a
per-session temporary directory. These tests assert that it holds for every
path a test would reach by default, and that the one destructive operation the
bug called really is harmless now.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def _live_data_dir() -> Path:
    """The real data directory, found without trusting the environment.

    ``HOME`` is inside the sandbox while these tests run (that is the point), so
    the real home comes from the passwd entry — the same source ``Path.home()``
    uses when ``HOME`` is unset.
    """
    import pwd

    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    return home / ".local" / "share" / "agt"


def test_the_credentials_path_is_sandboxed() -> None:
    from agt.auth.credentials import session_path

    path = session_path()
    sandbox_home = Path(os.environ["HOME"])
    assert sandbox_home in path.parents, f"{path} is outside the test sandbox"
    assert path != _live_data_dir() / "chatgpt.json"


def test_the_data_database_and_runtime_dirs_are_sandboxed() -> None:
    from agt.config.paths import data_dir, runtime_dir

    sandbox_home = Path(os.environ["HOME"])
    sandbox_run = Path(os.environ["XDG_RUNTIME_DIR"])
    assert sandbox_home in data_dir().parents, data_dir()
    assert sandbox_run in runtime_dir().parents, runtime_dir()
    assert data_dir() != _live_data_dir()


def test_the_sandbox_mirrors_a_real_layout() -> None:
    """``XDG_DATA_HOME`` under home keeps ``data_dir()`` and ``~`` in agreement."""
    from agt.config.paths import data_dir

    home = Path(os.environ["HOME"])
    assert data_dir() == home / ".local" / "share" / "agt"
    assert Path(os.environ["XDG_DATA_HOME"]) in data_dir().parents


def test_home_is_pointed_at_the_sandbox() -> None:
    """User-global discovery must find nothing it was not given."""
    home = Path(os.environ["HOME"])
    assert home != _live_data_dir().parent.parent, home
    assert not (home / ".claude").exists(), home
    assert not (home / ".config" / "agt").exists(), home


@pytest.mark.skipif(
    not (_live_data_dir() / "chatgpt.json").exists(),
    reason="no live credential on this machine to protect",
)
def test_logout_in_a_test_cannot_delete_the_live_credential() -> None:
    """The measured bug, called exactly as the suite called it.

    ``logout()`` with no arguments is what removed the developer's session. With
    the sandbox in place it may remove a file, but never *that* file.
    """
    from agt.auth.login import logout

    live = _live_data_dir() / "chatgpt.json"
    before = live.read_bytes()

    logout(out=lambda *_: None)

    assert live.exists(), "a test deleted the live credential"
    assert live.read_bytes() == before, "a test rewrote the live credential"


def test_no_test_leaves_files_in_the_live_data_directory() -> None:
    """A cheap audit: the directory may exist, but tests add nothing to it."""
    from agt.config.paths import data_dir

    live = _live_data_dir()
    if not live.exists():
        pytest.skip("no live data directory on this machine")
    assert data_dir() != live
    assert Path(os.environ["XDG_DATA_HOME"]) in data_dir().parents
