"""Coverage for the Wasmer sandbox decisions (``processes.sandbox``)."""

from __future__ import annotations

import os

import pytest

from agt.processes import sandbox
from agt.processes.models import ProcessSpec


def test_wasix_detection_follows_sys_platform(monkeypatch):
    monkeypatch.setattr(sandbox.sys, "platform", "wasi")
    assert sandbox.is_wasix() is True
    assert sandbox.in_sandbox() is True
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    assert sandbox.is_wasix() is False
    assert sandbox.in_sandbox() is False


def test_wasmer_binary_prefers_a_configured_file(monkeypatch, tmp_path):
    binary = tmp_path / "wasmer"
    binary.write_text("#!/bin/sh\n")
    monkeypatch.setenv(sandbox.BINARY_ENV, str(binary))
    assert sandbox.wasmer_binary() == str(binary)
    assert sandbox.sandbox_available() is True
    monkeypatch.setenv(sandbox.BINARY_ENV, str(tmp_path / "missing"))
    assert sandbox.wasmer_binary() is None
    assert sandbox.sandbox_available() is False


def test_wasmer_binary_falls_back_to_path(monkeypatch):
    monkeypatch.delenv(sandbox.BINARY_ENV, raising=False)
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "/usr/bin/wasmer" if name == "wasmer" else None)
    assert sandbox.wasmer_binary() == "/usr/bin/wasmer"


def test_target_and_workspace_come_from_the_environment(monkeypatch):
    monkeypatch.delenv(sandbox.TARGET_ENV, raising=False)
    monkeypatch.delenv(sandbox.WORKSPACE_ENV, raising=False)
    assert sandbox.sandbox_target() == sandbox.DEFAULT_TARGET
    assert sandbox.sandbox_workspace() == sandbox.DEFAULT_WORKSPACE
    monkeypatch.setenv(sandbox.TARGET_ENV, "  custom/image ")
    monkeypatch.setenv(sandbox.WORKSPACE_ENV, "   ")
    assert sandbox.sandbox_target() == "custom/image"
    assert sandbox.sandbox_workspace() == sandbox.DEFAULT_WORKSPACE


def test_guest_environment_keeps_only_transport_and_model_keys():
    env = {
        "AGT_SOCKET_PATH": "/run/agt.sock",
        "AGT_MODEL": "m1",
        "HOME": "/home/user",
        "IGNORED": "secret",
        "AGT_AGENT_ID": "",
        "AGT_IPC_ADDRESS": None,
    }
    assert sandbox.guest_environment(env) == {
        "AGT_SOCKET_PATH": "/run/agt.sock",
        "AGT_MODEL": "m1",
        "HOME": "/home/user",
    }
    assert sandbox.guest_environment(None) == {}


def test_token_mounts_need_an_existing_parent_directory(tmp_path):
    assert sandbox.token_mounts(None) == []
    assert sandbox.token_mounts({"AGT_IPC_TOKEN_PATH": ""}) == []
    token = tmp_path / "run" / "token"
    token.parent.mkdir()
    token.write_text("t")
    assert sandbox.token_mounts({"AGT_IPC_TOKEN_PATH": str(token)}) == [
        (str(token.parent), str(token.parent))
    ]
    assert sandbox.token_mounts({"AGT_IPC_TOKEN_PATH": str(tmp_path / "nope" / "token")}) == []


def test_sandbox_mounts_include_workspace_and_token_dir(tmp_path):
    workspace = tmp_path / "checkout"
    workspace.mkdir()
    token = tmp_path / "run" / "token"
    token.parent.mkdir()
    token.write_text("t")
    env = {
        sandbox.WORKSPACE_HOST_ENV: str(workspace),
        "AGT_IPC_TOKEN_PATH": str(token),
    }
    assert sandbox.sandbox_mounts(env) == [
        (str(workspace), sandbox.sandbox_workspace()),
        (str(token.parent), str(token.parent)),
    ]
    assert sandbox.sandbox_mounts({sandbox.WORKSPACE_HOST_ENV: str(tmp_path / "missing")}) == []


def test_sandbox_environment_requires_a_reachable_transport():
    with pytest.raises(ValueError, match="AF_UNIX"):
        sandbox.sandbox_environment()
    with pytest.raises(ValueError, match="AF_UNIX"):
        sandbox.sandbox_environment({"AGT_IPC_ADDRESS": ""})
    kept = sandbox.sandbox_environment({"AGT_IPC_ADDRESS": "tcp://127.0.0.1:9", "AGT_PROCESS_BACKEND": "custom"})
    assert kept["AGT_PROCESS_BACKEND"] == "custom"
    assert kept["AGT_IPC_ADDRESS"] == "tcp://127.0.0.1:9"


def test_guest_pythonpath_ignores_host_entries():
    result = sandbox.guest_pythonpath("/workspace", ["/host/site-packages"])
    assert result == os.pathsep.join(
        ["/workspace", "/workspace/src", "/workspace/.wasix/site"]
    )
    assert "/host/site-packages" not in result


def _spec(tmp_path, *, cwd=None, env=None):
    return ProcessSpec(
        agent_id="agent",
        session_id="session",
        argv=["python3", "-m", "agt.examples.echo_agent"],
        cwd=str(cwd) if cwd else None,
        env=env if env is not None else {},
    )


def test_prepare_without_a_checkout_refuses(tmp_path):
    spec = _spec(tmp_path, env={"AGT_IPC_ADDRESS": "tcp://127.0.0.1:9"})
    assert sandbox.prepare(spec) is False
    assert sandbox.WORKSPACE_HOST_ENV not in spec.env


def test_prepare_rewrites_the_spec_for_the_guest(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    spec = _spec(
        tmp_path,
        cwd=checkout,
        env={
            "AGT_IPC_ADDRESS": "tcp://127.0.0.1:9",
            "XDG_DATA_HOME": "/host/data",
            "XDG_CONFIG_HOME": "/host/config",
            "XDG_RUNTIME_DIR": "/host/run",
            "HOME": "/host/home",
        },
    )
    assert sandbox.prepare(spec) is True
    assert spec.cwd == sandbox.sandbox_workspace()
    assert spec.env[sandbox.WORKSPACE_HOST_ENV] == str(checkout)
    assert spec.env["PYTHONPATH"] == sandbox.guest_pythonpath(sandbox.sandbox_workspace())
    assert spec.env["HOME"] == "/tmp"
    assert "XDG_DATA_HOME" not in spec.env
    assert "XDG_CONFIG_HOME" not in spec.env
    assert "XDG_RUNTIME_DIR" not in spec.env
    assert spec.env["AGT_PROCESS_BACKEND"] == "wasmer"


def test_prepare_prefers_an_explicit_checkout(tmp_path):
    checkout = tmp_path / "explicit"
    checkout.mkdir()
    spec = _spec(tmp_path, env={"AGT_IPC_ADDRESS": "tcp://127.0.0.1:9"})
    assert sandbox.prepare(spec, checkout=str(checkout)) is True
    assert spec.env[sandbox.WORKSPACE_HOST_ENV] == str(checkout)


def test_prepare_rejects_a_sandbox_without_a_tcp_address(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    with pytest.raises(ValueError, match="AF_UNIX"):
        sandbox.prepare(_spec(tmp_path, cwd=checkout))


def test_host_environment_carries_a_writable_cache(monkeypatch):
    monkeypatch.delenv("WASMER_CACHE_DIR", raising=False)
    monkeypatch.delenv(sandbox.CACHE_DIR_ENV, raising=False)
    assert "WASMER_CACHE_DIR" not in sandbox.host_environment()
    monkeypatch.setenv(sandbox.CACHE_DIR_ENV, "/tmp/wasmer-cache")
    assert sandbox.host_environment()["WASMER_CACHE_DIR"] == "/tmp/wasmer-cache"
    monkeypatch.setenv("WASMER_CACHE_DIR", "/already/set")
    assert sandbox.host_environment()["WASMER_CACHE_DIR"] == "/already/set"


def test_sandbox_command_builds_the_wasmer_launch(tmp_path):
    workspace = tmp_path / "checkout"
    workspace.mkdir()
    command = sandbox.sandbox_command(
        ["python3", "-m", "agt.examples.echo_agent"],
        env={"AGT_MODEL": "m1"},
        mounts=[(str(workspace), "/workspace"), (str(tmp_path / "missing"), "/gone")],
        binary="/bin/wasmer",
        target="python/python",
    )
    assert command[:2] == ["/bin/wasmer", "run"]
    assert "--volume" in command
    volume = command[command.index("--volume") + 1]
    assert volume == f"{workspace}:/workspace"
    assert "/gone" not in " ".join(command)
    assert command[command.index("--net")] == "--net"
    env_index = command.index("--env")
    assert command[env_index + 1] == "AGT_MODEL=m1"
    assert command[-6:] == [
        "--env",
        "AGT_MODEL=m1",
        "python/python",
        "--",
        "-m",
        "agt.examples.echo_agent",
    ]


def test_guest_argv_strips_only_a_leading_interpreter():
    assert sandbox.guest_argv(["python3", "script.py"]) == ["script.py"]
    assert sandbox.guest_argv(["/usr/bin/python", "script.py"]) == ["script.py"]
    assert sandbox.guest_argv(["bash", "-c", "echo"]) == ["bash", "-c", "echo"]
    assert sandbox.guest_argv([]) == []


#: ``_is_python`` checks ``name[7:].isdigit()`` for versioned interpreters, but
#: at index 7 a name like ``python3.13`` still has its dot (``.13``), so a
#: versioned interpreter is never stripped. Reported as a bug; this pins the
#: documented intent so the fix cannot go unnoticed.
@pytest.mark.xfail(reason="bug: _is_python slices at 7 instead of 8 for python3.N")
def test_guest_argv_strips_a_versioned_interpreter():
    assert sandbox.guest_argv(["python3.13", "script.py"]) == ["script.py"]
