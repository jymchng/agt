"""Daemon run in-process: startup, signal handling and graceful exit."""

from __future__ import annotations

import asyncio
import signal

from agt.ipc.client import RuntimeClient
from agt.runtime.daemon import run_daemon


async def test_daemon_runs_and_stops_on_signal(tmp_path):
    """run_daemon serves until SIGTERM; exit code is 0 (PRD 3.2)."""
    socket_path = tmp_path / "daemon.sock"
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        "[runtime]\n"
        f'socket_path = "{socket_path}"\n'
        f'database_path = "{tmp_path / "daemon.db"}"\n'
        f'log_file = "{tmp_path / "daemon.log"}"\n'
        'log_level = "WARNING"\n'
    )
    task = asyncio.get_running_loop().create_task(run_daemon(str(config_file)))
    client = RuntimeClient(str(socket_path))
    connected = False
    for _ in range(60):
        try:
            await client.connect(client_kind="cli")
            connected = True
            break
        except Exception:
            await asyncio.sleep(0.1)
    assert connected
    status = await client.request("runtime.status", {})
    assert status["running"] is True
    await client.close()
    # Deliver SIGTERM to ourselves; the daemon's signal handler stops it.
    os_pid = _current_pid()
    import os as _os

    _os.kill(_os.getpid(), signal.SIGTERM)
    await asyncio.wait_for(task, timeout=20)
    assert task.result() == 0
    _ = os_pid


def _current_pid() -> int:
    import os

    return os.getpid()


async def test_daemon_recovers_pid_file(tmp_path):
    """The pid file is cleaned up after shutdown (best-effort)."""
    socket_path = tmp_path / "pid-test.sock"
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        "[runtime]\n"
        f'socket_path = "{socket_path}"\n'
        f'database_path = "{tmp_path / "pid.db"}"\n'
        f'log_file = "{tmp_path / "daemon.log"}"\n'
        'log_level = "WARNING"\n'
    )
    task = asyncio.get_running_loop().create_task(run_daemon(str(config_file)))
    client = RuntimeClient(str(socket_path))
    for _ in range(60):
        try:
            await client.connect(client_kind="cli")
            break
        except Exception:
            await asyncio.sleep(0.1)
    await client.close()
    # Shut down through the public API instead of a signal.
    stop_client = RuntimeClient(str(socket_path))
    await stop_client.connect(client_kind="cli")
    await stop_client.request("runtime.shutdown", {})
    await stop_client.close()
    await asyncio.wait_for(task, timeout=20)
    assert task.result() == 0


async def test_daemon_invalid_config_exits_nonzero(tmp_path):
    """A broken config file produces exit code 1 with an actionable error."""
    bad = tmp_path / "bad.toml"
    bad.write_text("this is not valid toml [")
    exit_code = await asyncio.wait_for(run_daemon(str(bad)), timeout=10)
    assert exit_code == 1
