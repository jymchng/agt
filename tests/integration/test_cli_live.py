"""CLI command handlers exercised against a live runtime (PRD 25.4)."""

from __future__ import annotations

import asyncio

from agt.cli import main
from tests.fixtures.conftest import wait_for


def run_cli(*argv: str) -> tuple[int, str]:
    """Run CLI main in a worker thread (it owns its own event loop)."""
    exit_code = asyncio.run(_run(argv))
    return exit_code, ""


async def _run(argv: tuple[str, ...]) -> int:
    return await asyncio.to_thread(main, list(argv))


async def test_cli_status_and_version(client, runtime, capsys):
    code = await asyncio.to_thread(main, ["--config", _write_config(runtime), "status"])
    assert code == 0
    out = capsys.readouterr().out
    assert '"running": true' in out
    code = await asyncio.to_thread(main, ["version"])
    assert code == 0


def _write_config(runtime) -> str:
    import tempfile
    from pathlib import Path

    path = Path(tempfile.mkdtemp()) / "config.toml"
    path.write_text(
        "[runtime]\n"
        f'socket_path = "{runtime.config.runtime.socket_path}"\n'
        f'database_path = "{runtime.config.runtime.database_path}"\n'
        'log_level = "WARNING"\n'
    )
    return str(path)


async def test_cli_sessions_flow(client, runtime, capsys):
    config = _write_config(runtime)
    code = await asyncio.to_thread(
        main, ["--config", config, "sessions", "create", "--name", "cli-made", "--prompt", "hi"]
    )
    assert code == 0
    code = await asyncio.to_thread(main, ["--config", config, "sessions", "list"])
    assert code == 0
    out = capsys.readouterr().out
    assert "cli-made" in out

    listing = await client.request("session.list", {})
    session_id = listing["sessions"][0]["id"]
    code = await asyncio.to_thread(main, ["--config", config, "sessions", "inspect", session_id])
    assert code == 0
    code = await asyncio.to_thread(main, ["--config", config, "sessions", "terminate", session_id])
    assert code == 0
    row = await client.request("session.get", {"session_id": session_id})
    assert row["session"]["status"] == "terminated"


async def test_cli_agents_flow(runtime, capsys):
    config = _write_config(runtime)
    s = await runtime.sessions.create("agent-cli-session")
    session_id = s["id"]
    detail = await runtime.sessions.summary(session_id)
    root = detail["root_agent_id"]
    await wait_for(lambda: _agent_ready(runtime, root), timeout=25)

    code = await asyncio.to_thread(main, ["--config", config, "agents", "list"])
    assert code == 0
    out = capsys.readouterr().out
    assert root in out
    code = await asyncio.to_thread(main, ["--config", config, "agents", "inspect", root])
    assert code == 0


async def _agent_ready(runtime, agent_id) -> bool:
    row = await runtime.agents.get(agent_id)
    return row["status"] in ("idle", "running")


async def test_cli_broker_and_config(runtime, capsys):
    config = _write_config(runtime)
    code = await asyncio.to_thread(main, ["--config", config, "broker", "status"])
    assert code == 0
    code = await asyncio.to_thread(main, ["--config", config, "broker", "queues"])
    assert code == 0
    code = await asyncio.to_thread(main, ["--config", config, "config"])
    assert code == 0
    out = capsys.readouterr().out
    assert "[runtime]" in out


async def test_cli_stop_with_yes(runtime, capsys):
    config = _write_config(runtime)
    code = await asyncio.to_thread(main, ["--config", config, "stop", "--yes"])
    assert code == 0
    out = capsys.readouterr().out
    assert "shutdown requested" in out
    # The runtime stops gracefully; teardown tolerates an already-stopped runtime.
    await wait_for(lambda: runtime._running is False, timeout=15)
