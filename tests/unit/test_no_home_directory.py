"""Where a host has no home directory, user-level discovery must still work.

WASIX — the Wasmer Edge runtime — has no ``HOME`` and no passwd entry, so
``Path.home()`` raises ``RuntimeError: Could not determine home directory``
instead of returning a fallback. Three separate call sites hit it on a real turn
on 2026-12-06 (instruction files, skill directories, agent definitions), each
one taking the whole turn down over a *dear-absent* user directory: the user has
no user-level skills, and that is not an error.

These tests make "no home directory" an ordinary condition, and pin the
behaviour for each discovery path so a new one cannot reintroduce the crash.
"""

from __future__ import annotations

import pathlib

import pytest

from agt.config import paths


@pytest.fixture
def no_home(monkeypatch):
    """Make ``Path.home()`` raise exactly as it does on WASIX."""

    def refuse(self=None):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: refuse()))
    monkeypatch.setattr(pathlib.Path, "expanduser", lambda self: refuse())
    yield


def test_home_is_none_rather_than_an_exception(no_home):
    assert paths.home_or_none() is None


def test_expanding_a_tilde_without_a_home_leaves_it_alone(no_home):
    assert str(paths.expand_home("~/skills")) == "~/skills"


def test_expanding_an_absolute_path_without_a_home_is_unchanged(no_home):
    assert str(paths.expand_home("/app/skills")) == "/app/skills"


def test_data_dir_still_resolves_without_a_home(no_home, monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    resolved = paths.data_dir()
    assert resolved.name == "agt"
    assert str(resolved) != "~/.local/share/agt"


def test_data_dir_prefers_xdg_even_with_no_home(no_home, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", "/app/data")
    assert paths.data_dir() == pathlib.Path("/app/data/agt")


def test_config_file_path_still_resolves_without_a_home(no_home, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert str(paths.config_file_path()).endswith("config.toml")


def test_skill_discovery_skips_user_dirs_without_a_home(no_home):
    from agt.skills.discovery import _expand

    assert _expand("~/.claude/skills", None) is None


def test_agent_definition_discovery_skips_user_dirs_without_a_home(no_home):
    from agt.agents.definitions import _expand

    assert _expand("~/.claude/agents", None) is None


def test_a_project_skill_directory_still_works_without_a_home(no_home, tmp_path):
    from agt.skills.discovery import _expand

    assert _expand(".claude/skills", str(tmp_path)) == tmp_path / ".claude/skills"


def test_instruction_discovery_does_not_fail_without_a_home(no_home, tmp_path):
    """The whole discovery pass must complete, not just the user-file branch."""
    from agt.instructions import InstructionLoader

    loader = InstructionLoader()
    files = loader.discover(workspace=str(tmp_path))
    assert isinstance(files, list)


def test_a_workspace_instruction_file_is_still_found_without_a_home(no_home, tmp_path):
    from agt.instructions import InstructionLoader

    (tmp_path / "AGENTS.md").write_text("Be brief.\n", encoding="utf-8")
    loader = InstructionLoader()
    found = loader.discover(workspace=str(tmp_path))
    assert any("Be brief." in item.content for item in found)


def test_data_dir_keeps_the_xdg_default_layout_with_a_home(monkeypatch, tmp_path):
    """With a home and no XDG variables, the paths are the XDG defaults.

    The no-home branch made this easy to get wrong: passing only ``share`` to
    the shared helper resolved to ``~/share/agt`` instead of
    ``~/.local/share/agt``, which *silently relocated a user's data* — the
    credential `agt login` had written was not found, and `agt auth` said "not
    signed in" while the file sat in the old place. Measured on the host, not
    reasoned about, so it is pinned here.
    """
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert paths.data_dir() == tmp_path / ".local" / "share" / "agt"
    assert paths.config_file_path() == tmp_path / ".config" / "agt" / "config.toml"


def test_data_dir_honours_xdg_data_home_with_a_home(monkeypatch, tmp_path):
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    assert paths.data_dir() == tmp_path / "xdg-data" / "agt"


def test_the_credential_is_looked_for_where_login_wrote_it(monkeypatch, tmp_path):
    """`agt auth` and `agt login` must agree on one path, with a home present."""
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("AGT_CHATGPT_SESSION", raising=False)
    from agt.auth.credentials import session_path

    assert session_path() == tmp_path / ".local" / "share" / "agt" / "chatgpt.json"
