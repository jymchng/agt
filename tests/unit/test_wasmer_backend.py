"""The wasmer backend: the command it builds, and what it refuses to build.

These are unit tests — no Wasmer CLI, no sandbox. They pin the three things that
were measured to go wrong on a real sandboxed child (2026-12-07), because each
one produces a child that starts and then misbehaves rather than one that fails
loudly:

* the guest's entry point *is* CPython, so a leading ``python3`` in argv made it
  open a file called ``python3``;
* the environment reaches the guest only through ``--env`` (``-e`` is broken and
  an inherited environment does not cross), so a setting that is not in the list
  is silently absent;
* a guest has no ``AF_UNIX``, so a Unix-socket endpoint can never work and must
  be refused rather than spawned.
"""

from __future__ import annotations

import pytest

from agt.processes import sandbox


def _cmd(**kwargs) -> list[str]:
    kwargs.setdefault("binary", "/usr/local/bin/wasmer")
    kwargs.setdefault("target", "python/python")
    return sandbox.sandbox_command(
        ["/usr/bin/python3", "-m", "agt.examples.echo_agent"], **kwargs
    )


def test_the_guest_interpreter_is_not_repeated_in_argv():
    """``wasmer run python/python -- python3 -c …`` fails with ``can't open python3``.

    The image's entry point is CPython; passing the host's ``sys.executable``
    through made the guest treat it as the script to run.
    """
    command = _cmd()
    assert command[-2:] == ["-m", "agt.examples.echo_agent"]
    assert "python3" not in command


def test_a_non_python_argv_is_passed_through_whole():
    command = sandbox.sandbox_command(["/bin/echo", "hello"], binary="w", target="t")
    assert command[-2:] == ["/bin/echo", "hello"]


@pytest.mark.parametrize("executable", ["python", "python3", "python3.13", "/usr/bin/python3.13"])
def test_every_python_spelling_is_stripped(executable):
    command = sandbox.sandbox_command([executable, "-c", "print(1)"], binary="w", target="t")
    assert command[-2:] == ["-c", "print(1)"]


def test_only_the_transport_and_model_keys_cross_into_the_sandbox():
    """A guest gets ``--env`` for a named few, not the whole host environment."""
    env = {
        "AGT_IPC_TRANSPORT": "tcp",
        "AGT_IPC_ADDRESS": "127.0.0.1:18978",
        "AGT_IPC_TOKEN_PATH": "/tmp/agt-ipc.token",
        "AGT_AGENT_ID": "agent_1",
        "PYTHONPATH": "/workspace:/workspace/src",
        "SECRET_TOKEN": "must-not-cross",
        "AWS_SECRET_ACCESS_KEY": "must-not-cross",
    }
    guest = sandbox.guest_environment(env)
    assert guest["AGT_IPC_ADDRESS"] == "127.0.0.1:18978"
    assert guest["PYTHONPATH"] == "/workspace:/workspace/src"
    assert "SECRET_TOKEN" not in guest
    assert "AWS_SECRET_ACCESS_KEY" not in guest


def test_the_command_passes_the_guest_environment_with_plain_env_flags():
    """``-e`` is broken in Wasmer 7.5.0; ``--env`` works."""
    command = _cmd(env={"AGT_IPC_TRANSPORT": "tcp", "AGT_IPC_ADDRESS": "127.0.0.1:1"})
    assert "--env" in command
    assert "-e" not in command
    pairs = [command[index + 1] for index, item in enumerate(command) if item == "--env"]
    assert "AGT_IPC_ADDRESS=127.0.0.1:1" in pairs


def test_the_workspace_is_mounted_at_the_guest_path(tmp_path):
    command = _cmd(mounts=[(str(tmp_path), "/workspace")])
    assert "--volume" in command
    volume = command[command.index("--volume") + 1]
    assert volume.endswith(":/workspace")


def test_an_extra_volume_is_mounted_at_its_own_path(tmp_path):
    """The IPC token is read by the same absolute path inside the guest."""
    token_dir = tmp_path / "data"
    token_dir.mkdir()
    (token_dir / "agt-ipc.token").write_text("secret")
    command = _cmd(mounts=[(str(token_dir), str(token_dir))])
    volumes = [command[index + 1] for index, item in enumerate(command) if item == "--volume"]
    assert f"{token_dir}:{token_dir}" in volumes


def test_a_missing_mount_is_skipped_rather_than_failing_the_spawn(tmp_path):
    command = _cmd(mounts=[(str(tmp_path / "absent"), str(tmp_path / "absent"))])
    volumes = [command[index + 1] for index, item in enumerate(command) if item == "--volume"]
    assert not any("absent" in volume for volume in volumes)


def test_the_backend_is_announced_before_the_target():
    command = _cmd()
    assert command[0] == "/usr/local/bin/wasmer"
    assert command[1] == "run"
    assert command[-4] == "python/python"


def test_a_sandboxed_agent_without_a_tcp_endpoint_is_refused():
    """WASIX has no ``AF_UNIX``; spawning a child that cannot connect is worse."""
    with pytest.raises(ValueError, match="AF_UNIX"):
        sandbox.sandbox_environment({"AGT_SOCKET_PATH": "/run/agt.sock"})


def test_a_sandboxed_agent_with_a_tcp_endpoint_is_accepted():
    env = sandbox.sandbox_environment({"AGT_IPC_ADDRESS": "127.0.0.1:18978"})
    assert env["AGT_PROCESS_BACKEND"] == "wasmer"
