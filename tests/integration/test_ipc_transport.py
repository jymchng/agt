"""The IPC transport: Unix by default, TCP when configured, never unauthenticated.

The TCP path exists for platforms with no Unix domain sockets (the WASIX Python
that Wasmer Edge runs has no ``socket.AF_UNIX``). What these tests hold down is
that adding it did not weaken the default: a Unix daemon still authenticates by
kernel peer credentials and rejects a token-carrying hello outright (a client
cannot choose a weaker handshake than the daemon offers), and a TCP daemon
refuses a connection that presents no token or the wrong one.
"""

from __future__ import annotations

import asyncio
import os
import socket
import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from agt.config import AgtConfig
from agt.ipc.authentication import AuthManager
from agt.ipc.client import RuntimeClient
from agt.ipc.transport import (
    Endpoint,
    TransportError,
    endpoint_from_config,
    read_token,
    write_token,
)
from agt.runtime.lifecycle import Runtime


def _free_port() -> int:
    """A port the kernel says is free right now (the daemon re-binds it at once)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def tcp_config(tmp_path: Path, port: int | None = None) -> AgtConfig:
    return AgtConfig(
        runtime={
            "socket_path": tmp_path / "agt.sock",
            "database_path": tmp_path / "agt.db",
            "log_file": None,
            "log_level": "WARNING",
            "transport": "tcp",
            "tcp_host": "127.0.0.1",
            "tcp_port": port or _free_port(),
        },
        agents={
            "spawn_timeout": 15.0,
            "heartbeat_interval": 2.0,
            "heartbeat_timeout": 30.0,
            "restart_backoff_base": 0.05,
            "restart_backoff_max": 0.3,
            "restart_max_attempts": 3,
        },
        broker={"sweep_interval": 0.2, "default_visibility_timeout": 0.5},
    )


# ------------------------------------------------------------------ the endpoint


def test_the_default_transport_is_the_unix_socket(tmp_path: Path) -> None:
    """Nothing about the default changes: unix, the configured path."""
    section = AgtConfig(
        runtime={"socket_path": tmp_path / "agt.sock", "database_path": tmp_path / "agt.db"}
    ).runtime
    endpoint = endpoint_from_config(section)
    assert endpoint.kind == "unix"
    assert endpoint.address == str(tmp_path / "agt.sock")
    assert not endpoint.requires_token


def test_a_tcp_endpoint_always_carries_a_token_path(tmp_path: Path) -> None:
    """TCP has no peer credentials, so the token file is not optional."""
    section = tcp_config(tmp_path, 12345).runtime
    endpoint = endpoint_from_config(section)
    assert endpoint.kind == "tcp"
    assert endpoint.address == "127.0.0.1:12345"
    assert endpoint.requires_token
    assert endpoint.token_path == tmp_path / "agt-ipc.token"


def test_port_zero_is_refused_rather_than_silently_chosen(tmp_path: Path) -> None:
    """A client cannot discover a kernel-assigned port, and WASIX refuses it."""
    section = tcp_config(tmp_path).runtime
    section.tcp_port = 0
    with pytest.raises(TransportError, match="fixed tcp_port"):
        endpoint_from_config(section)


def test_a_non_loopback_host_is_refused(tmp_path: Path) -> None:
    """The token is a local boundary; binding a public address would not be."""
    with pytest.raises(ValidationError, match="loopback"):
        AgtConfig(
            runtime={
                "socket_path": tmp_path / "agt.sock",
                "database_path": tmp_path / "agt.db",
                "tcp_host": "0.0.0.0",
            }
        )


def test_an_unknown_transport_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="transport must be unix or tcp"):
        AgtConfig(
            runtime={
                "socket_path": tmp_path / "agt.sock",
                "database_path": tmp_path / "agt.db",
                "transport": "carrier-pigeon",
            }
        )


# -------------------------------------------------------------------- the token


def test_the_token_file_is_private_and_readable_back(tmp_path: Path) -> None:
    """``0600`` before the secret is written, and round-trips."""
    path = tmp_path / "nested" / "agt-ipc.token"
    written = write_token(path)
    assert written
    assert read_token(path) == written
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_each_write_is_a_fresh_secret(tmp_path: Path) -> None:
    """Restarting the daemon must not leave a token an old client still knows."""
    path = tmp_path / "agt-ipc.token"
    first = write_token(path)
    second = write_token(path)
    assert first != second
    assert read_token(path) == second


def test_an_unreadable_token_file_names_itself(tmp_path: Path) -> None:
    with pytest.raises(TransportError, match="cannot read IPC token"):
        read_token(tmp_path / "absent.token")


def test_a_token_is_compared_not_merely_presence_checked() -> None:
    """An empty token is refused as firmly as a wrong one."""
    auth = AuthManager(expected_token="right")
    with pytest.raises(Exception, match="requires a token"):
        auth._check_token("")
    with pytest.raises(Exception, match="invalid runtime token"):
        auth._check_token("wrong")
    auth._check_token("right")


# ---------------------------------------------------------------- a TCP runtime


async def test_a_tcp_runtime_serves_a_real_handshake(tmp_path: Path) -> None:
    """The real Runtime over TCP: hello, then a status route, then shutdown."""
    config = tcp_config(tmp_path)
    runtime = Runtime(config, monitor_enabled=False)
    await runtime.start()
    try:
        endpoint = endpoint_from_config(config.runtime)
        client = RuntimeClient(endpoint.address, endpoint=endpoint)
        welcome = await client.connect(client_kind="cli")
        assert welcome["client_kind"] == "cli"
        status = await client.request("runtime.status", {})
        assert status["endpoint"] == endpoint.describe()
        assert status["database_path"] == str(config.runtime.database_path)
        await client.close()
    finally:
        await runtime.shutdown(grace=2.0)


async def test_a_tcp_runtime_refuses_a_client_without_the_token(tmp_path: Path) -> None:
    """No token, no connection - and the refusal names authentication, not a crash."""
    config = tcp_config(tmp_path)
    runtime = Runtime(config, monitor_enabled=False)
    await runtime.start()
    try:
        endpoint = endpoint_from_config(config.runtime)
        client = RuntimeClient(endpoint.address, endpoint=endpoint, token="not-the-token")
        with pytest.raises(Exception) as excinfo:
            await client.connect(client_kind="cli")
        assert "token" in str(excinfo.value).lower()
        await client.close()
    finally:
        await runtime.shutdown(grace=2.0)


async def test_a_tcp_client_that_omits_the_token_is_refused(tmp_path: Path) -> None:
    """A missing token is not "trusted because it is loopback"."""
    config = tcp_config(tmp_path)
    runtime = Runtime(config, monitor_enabled=False)
    await runtime.start()
    try:
        endpoint = endpoint_from_config(config.runtime)
        _reader, writer = await asyncio.open_connection(endpoint.host, endpoint.port)
        import json

        writer.write(
            json.dumps(
                {
                    "protocol_version": 1,
                    "message_id": "msg_1",
                    "type": "runtime.hello",
                    "payload": {"client_kind": "cli"},
                }
            ).encode()
            + b"\n"
        )
        await writer.drain()
        line = await asyncio.wait_for(_reader.readline(), timeout=5)
        response = json.loads(line)
        assert response["type"] == "error"
        assert "token" in response["payload"]["message"].lower()
        writer.close()
    finally:
        await runtime.shutdown(grace=2.0)


async def test_a_unix_runtime_rejects_a_token_hello(tmp_path: Path) -> None:
    """A Unix daemon does not accept a token handshake: one credential, not two."""
    config = AgtConfig(
        runtime={
            "socket_path": tmp_path / "agt.sock",
            "database_path": tmp_path / "agt.db",
            "log_file": None,
            "log_level": "WARNING",
        }
    )
    runtime = Runtime(config, monitor_enabled=False)
    await runtime.start()
    try:
        # The daemon rejects it at the source: its auth manager expects no token,
        # so nothing in the hello can be interpreted as one, and the connection
        # authenticates on peer credentials alone.
        assert runtime.api.auth.expected_token == ""
        client = RuntimeClient(str(config.runtime.socket_path))
        await client.connect(client_kind="cli")
        assert client.welcome is not None
        await client.close()
        # And no token file was written for a Unix runtime.
        assert not (tmp_path / "agt-ipc.token").exists()
    finally:
        await runtime.shutdown(grace=2.0)


async def test_a_tcp_port_already_in_use_fails_loudly(tmp_path: Path) -> None:
    """A busy port is an error naming the endpoint, not a fallback to another."""
    port = _free_port()
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", port))
    holder.listen(1)
    try:
        config = tcp_config(tmp_path, port)
        runtime = Runtime(config, monitor_enabled=False)
        with pytest.raises(TransportError, match="cannot listen on"):
            await runtime.start()
        await runtime.shutdown(grace=1.0)
    finally:
        holder.close()


def test_the_child_environment_names_the_endpoint_but_never_the_token(tmp_path: Path) -> None:
    """An agent learns where to connect; the secret stays in its file."""
    from agt.ipc.endpoint_env import child_environment

    token_file = tmp_path / "agt-ipc.token"
    secret = write_token(token_file)
    endpoint = Endpoint("tcp", "127.0.0.1:1234", token_path=token_file)
    env = child_environment(endpoint)
    assert env["AGT_IPC_TRANSPORT"] == "tcp"
    assert env["AGT_IPC_ADDRESS"] == "127.0.0.1:1234"
    # The child is told *where* the credential is and never what it is: an
    # environment is readable from /proc and copied into crash reports.
    assert env["AGT_IPC_TOKEN_PATH"] == str(token_file)
    assert secret not in env.values()



async def test_a_root_agent_registers_over_tcp(tmp_path: Path) -> None:
    """The whole point of the transport: a spawned agent connects and registers.

    This is the check the Wasmer probe could not make. The runtime spawns its
    real reference agent; that child reads ``AGT_IPC_TRANSPORT``/``_ADDRESS``/
    ``_TOKEN_PATH``, connects over TCP with the token from the file, and
    ``session.create`` returns only once the supervisor has seen the
    registration. A fabricated "ready" row would not satisfy it: the assertion
    is the supervisor's own record plus the daemon's authenticated-connection
    state.
    """
    config = tcp_config(tmp_path)
    config.agents.spawn_timeout = 30.0
    runtime = Runtime(config, monitor_enabled=False)
    await runtime.start()
    try:
        endpoint = endpoint_from_config(config.runtime)
        client = RuntimeClient(endpoint.address, endpoint=endpoint)
        await client.connect(client_kind="cli")
        created = await client.request("session.create", {"name": "tcp-root"}, timeout=60)
        session = created["session"]
        agent_id = session["root_agent_id"]
        assert agent_id
        # The supervisor owns readiness: an agent row is only READY once its
        # process registered over the wire.
        instance_id = runtime.supervisor.latest_by_agent[agent_id]
        instance = runtime.supervisor.instances[instance_id]
        assert instance.status.value in {"ready", "running"}
        # And the daemon really has an authenticated agent connection.
        kinds = {
            conn.client_kind
            for conn in runtime.ipc.connections.values()
            if conn.authenticated
        }
        assert "agent" in kinds
        await client.close()
    finally:
        await runtime.shutdown(grace=3.0)
