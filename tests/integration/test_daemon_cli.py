"""Daemon and CLI tests: process-level lifecycle and parser behaviour."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from agt.cli import build_parser, cmd_version


def test_cli_parser_commands():
    parser = build_parser()
    args = parser.parse_args(["version"])
    assert args.func is cmd_version
    args = parser.parse_args(["sessions", "create", "--name", "x", "--prompt", "p"])
    assert args.name == "x"
    args = parser.parse_args(["agents", "list"])
    assert args.func is not None
    args = parser.parse_args(["broker", "queues"])
    assert args.func is not None


def test_cli_version_command(capsys):
    from agt import __version__

    assert cmd_version(None) == 0
    out = capsys.readouterr().out
    assert __version__ in out


def test_cli_help_lists_commands(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--help"])
    out = capsys.readouterr().out
    for command in ("daemon", "attach", "stop", "status", "sessions", "agents", "broker", "config", "version"):
        assert command in out


async def test_daemon_subprocess_lifecycle(tmp_path):
    """Spawn `python -m agt daemon`, wait for the socket, stop it via SIGTERM."""
    os.environ["XDG_RUNTIME_DIR"] = str(tmp_path)
    socket_path = tmp_path / "agt.sock"
    database_path = tmp_path / "agt.db"
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        "[runtime]\n"
        f'socket_path = "{socket_path}"\n'
        f'database_path = "{database_path}"\n'
        'log_level = "WARNING"\n'
    )
    env = {**os.environ}
    process = subprocess.Popen(
        [sys.executable, "-m", "agt", "daemon", "--config", str(config_file)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(Path(__file__).resolve().parents[2]),
    )
    try:
        from agt.ipc.client import RuntimeClient

        client = RuntimeClient(str(socket_path))
        connected = False
        for _ in range(80):
            try:
                await client.connect(client_kind="cli")
                connected = True
                break
            except Exception:
                await asyncio.sleep(0.15)
        assert connected, "daemon did not come up"
        status = await client.request("runtime.status", {})
        assert status["running"] is True
        await client.close()
        process.send_signal(signal.SIGTERM)
        await asyncio.wait_for(asyncio.to_thread(process.wait), timeout=20)
        assert process.returncode == 0
    finally:
        if process.poll() is None:
            process.kill()
            await asyncio.to_thread(process.wait)


def test_cli_main_reports_missing_runtime(monkeypatch, tmp_path):
    """CLI commands against a dead runtime produce a clean error message."""
    from agt.cli import main

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    exit_code = main(["status"])
    assert exit_code == 1


def test_cli_main_version():
    from agt.cli import main

    assert main(["version"]) == 0
