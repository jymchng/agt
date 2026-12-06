"""Unit tests: configuration loading, validation and path resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from agt.config import ensure_directories, load_config
from agt.config.defaults import DEFAULT_CONFIG_TOML, default_config
from agt.config.models import AgtConfig, RestartPolicy
from agt.exceptions import ConfigurationError


def test_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    config = default_config()
    assert config.runtime.socket_path == tmp_path / "agt" / "agt.sock"
    assert config.broker.max_message_size == 1_048_576
    assert config.agents.max_hierarchy_depth == 10
    assert config.agents.default_restart_policy is RestartPolicy.ON_FAILURE
    assert config.workspaces.default_isolated_worktrees is True
    assert config.ui.theme == "dark"
    assert config.notifications.agent_completed is True


def test_explicit_paths_are_absolute(tmp_path):
    config = AgtConfig(
        runtime={"socket_path": tmp_path / "s.sock", "database_path": tmp_path / "d.db"}
    )
    assert config.runtime.socket_path == tmp_path / "s.sock"
    assert config.runtime.database_path == tmp_path / "d.db"


def test_load_missing_default_file_yields_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    config = load_config(None)
    assert isinstance(config, AgtConfig)


def test_load_explicit_missing_file_raises(tmp_path):
    with pytest.raises(ConfigurationError):
        load_config(tmp_path / "nope.toml")


def test_load_invalid_toml(tmp_path):
    bad = tmp_path / "config.toml"
    bad.write_text("this is [ not toml")
    with pytest.raises(ConfigurationError, match="invalid TOML"):
        load_config(bad)


def test_load_invalid_value(tmp_path):
    bad = tmp_path / "config.toml"
    bad.write_text("[runtime]\nheartbeat_interval = 0\n")
    with pytest.raises(ConfigurationError, match="invalid configuration"):
        load_config(bad)


def test_load_valid_toml_resolves_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    good = tmp_path / "config.toml"
    good.write_text(DEFAULT_CONFIG_TOML)
    config = load_config(good)
    assert config.runtime.socket_path == tmp_path / "agt" / "agt.sock"
    assert str(config.runtime.database_path).startswith(str(Path.home()))


def test_load_log_level_validated(tmp_path):
    bad = tmp_path / "config.toml"
    bad.write_text('[runtime]\nlog_level = "chatty"\n')
    with pytest.raises(ConfigurationError):
        load_config(bad)


def test_ensure_directories(tmp_path):
    config = AgtConfig(
        runtime={"socket_path": tmp_path / "a" / "b.sock", "database_path": tmp_path / "c" / "d.db"}
    )
    ensure_directories(config)
    assert (tmp_path / "a").is_dir()
    assert (tmp_path / "c").is_dir()


def test_a_fake_base_url_is_accepted_for_the_scripted_provider():
    """``fake://<script>`` is how a real daemon is pointed at a fake model.

    It is not a URL, so the ``http(s)`` rule used to reject it — which made the
    documented way of scripting a pty or tmux run impossible to configure.
    """
    config = AgtConfig(model={"base_url": "fake:///tmp/script.json", "protocol": "fake"})
    assert config.model.base_url == "fake:///tmp/script.json"


def test_an_ordinary_base_url_must_still_be_http():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AgtConfig(model={"base_url": "localhost:4000"})
