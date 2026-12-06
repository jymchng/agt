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


# ── MSG-21: message send, message list, peers ───────────────────────────────


async def test_cli_peers_and_message_flow(runtime, capsys):
    """The three CLI commands a script needs to talk to an agent (MSG-21).

    ``peers`` lists what can be addressed, ``message send`` delivers through the
    same route the TUI uses, and ``message list`` reads the result back out of
    the session — so this asserts the round trip, not three independent
    handlers.
    """
    config = _write_config(runtime)
    session = await runtime.sessions.create("cli-msg")
    session_id = session["id"]
    root = (await runtime.sessions.summary(session_id))["root_agent_id"]
    await wait_for(lambda: _agent_ready(runtime, root), timeout=25)

    code = await asyncio.to_thread(main, ["--config", config, "peers"])
    assert code == 0
    out = capsys.readouterr().out
    assert "name" in out and "status" in out
    assert root in out, "peers must name the root agent's id, not only its name"

    code = await asyncio.to_thread(
        main, ["--config", config, "message", "send", root, "hello from a script"]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "sent to" in out

    code = await asyncio.to_thread(
        main, ["--config", config, "message", "list", session_id]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "hello from a script" in out


async def test_message_send_by_name_uses_the_name_a_user_sees(runtime, capsys):
    """A name is what ``peers`` and the TUI show, so it must be addressable."""
    config = _write_config(runtime)
    session = await runtime.sessions.create("cli-msg-name")
    root = (await runtime.sessions.summary(session["id"]))["root_agent_id"]
    await wait_for(lambda: _agent_ready(runtime, root), timeout=25)
    name = (await runtime.agents.get(root))["name"]

    code = await asyncio.to_thread(
        main, ["--config", config, "message", "send", name, "by name"]
    )
    assert code == 0
    out = capsys.readouterr().out
    # The confirmation names the agent and the message it created; the body is
    # read back through ``message list`` rather than echoed, so the assertion
    # that the message really landed belongs there.
    assert f"sent to {name}" in out
    assert root in out

    code = await asyncio.to_thread(
        main, ["--config", config, "message", "list", session["id"]]
    )
    assert code == 0
    assert "by name" in capsys.readouterr().out


async def test_an_unknown_agent_is_refused_with_the_list_of_real_ones(runtime, capsys):
    """A refusal has to say what to type instead, or it is a dead end."""
    config = _write_config(runtime)
    await runtime.sessions.create("cli-msg-unknown")
    code = await asyncio.to_thread(
        main, ["--config", config, "message", "send", "definitely-not-an-agent", "hi"]
    )
    assert code == 1
    err = capsys.readouterr().err
    assert "NOT_FOUND" in err
    assert "no agent named" in err
    # The details line: without it a user has no way to find a valid name.
    assert "known agents:" in err


async def test_an_unknown_session_is_refused_rather_than_shown_empty(runtime, capsys):
    """``(no rows)`` for a session that does not exist is a lie about it."""
    config = _write_config(runtime)
    code = await asyncio.to_thread(
        main, ["--config", config, "message", "list", "session_does_not_exist"]
    )
    assert code == 1
    err = capsys.readouterr().err
    assert "NOT_FOUND" in err


async def test_an_empty_session_says_so_by_name(runtime, capsys):
    config = _write_config(runtime)
    session = await runtime.sessions.create("cli-msg-empty")
    code = await asyncio.to_thread(
        main, ["--config", config, "message", "list", session["id"]]
    )
    assert code == 0
    assert "cli-msg-empty has no messages" in capsys.readouterr().out


async def test_the_ambiguous_name_is_refused_rather_than_guessed(runtime, capsys):
    """Every session's root is called ``main``; guessing sends to the wrong one."""
    config = _write_config(runtime)
    for name in ("cli-msg-a", "cli-msg-b"):
        await runtime.sessions.create(name)
    code = await asyncio.to_thread(
        main, ["--config", config, "message", "send", "main", "hi"]
    )
    assert code == 1
    err = capsys.readouterr().err
    assert "are named 'main'" in err
    assert "pass an id instead" in err


def test_a_long_message_is_flattened_to_one_table_row():
    """A multi-line body must not break the table it is printed in."""
    from agt.cli import _one_line

    assert _one_line("one\ntwo\n  three", 40) == "one two three"
    ellipsised = _one_line("x" * 100, 10)
    assert len(ellipsised) == 10
    assert ellipsised.endswith("…")
