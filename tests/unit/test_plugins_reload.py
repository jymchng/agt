"""``agt plugins reload``, ``api.process``, and what a reload does not reach."""

from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest

from agt import cli
from agt.exceptions import AgtError
from agt.ipc.client import RuntimeClient
from agt.ipc.protocol import KIND_AGENT
from agt.plugins import bootstrap, build, host
from agt.plugins.components import outdated_components
from tests.conftest import wait_for


@pytest.fixture
def user_dir():
    from agt.config.paths import config_file_path

    directory = config_file_path().parent / "plugins"
    directory.mkdir(parents=True)
    return directory


# ── api.process ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("argv", "process"),
    [
        ([], "tui"),
        (["-c"], "tui"),
        (["-r", "daemon"], "tui"),
        (["--model", "m", "--reduced-motion"], "tui"),
        (["attach", "--no-start"], "tui"),
        (["daemon"], "daemon"),
        (["--config", "/x/config.toml", "daemon"], "daemon"),
        (["--config=/x/config.toml", "daemon"], "daemon"),
        (["-p", "daemon"], "cli"),
        (["-cp", "and now?"], "cli"),
        (["--print"], "cli"),
        (["fix the daemon"], "cli"),
        (["plugins", "list"], "cli"),
        (["--help"], "cli"),
        (["--permission-mode", "plan"], "tui"),
    ],
)
def test_the_process_a_command_line_becomes(argv, process):
    assert cli._process(argv) == process


def test_a_plugin_can_ask_which_process_it_is_in(user_dir, capsys):
    (user_dir / "who.py").write_text(
        "def activate(api):\n"
        "    from agt.cli import Command\n"
        "    api.registry('cli.commands').add('who', Command(lambda args: print(api.process) or 0))\n"
    )
    assert cli.main(["who"]) == 0
    assert capsys.readouterr().out == "cli\n"
    host.reset()
    bootstrap(process="agent")
    assert host.plugins["who"].api.process == "agent"
    host.reload()
    assert host.plugins["who"].api.process == "agent"


# ── reload ───────────────────────────────────────────────────────────────────
def test_an_edit_in_the_same_second_and_of_the_same_size_is_read(user_dir):
    file = user_dir / "p.py"
    for text in ("one", "two", "six"):
        file.write_text(f"version = '{text}'\ndef activate(api): pass\n")
        host.reload()
        assert host.plugins["p"].version == text


def test_the_same_goes_for_every_module_of_a_package(user_dir):
    package = user_dir / "pack"
    (package / "deep" / "er").mkdir(parents=True)
    sources = {
        "__init__.py": "from .side import A\nfrom .deep.er.leaf import B\nversion = A + B\ndef activate(api): pass\n",
        "side.py": "A = '{0}'\n",
        "deep/__init__.py": "",
        "deep/er/leaf.py": "B = '{0}'\n",  # and er is a package without an __init__
    }
    for text in ("one", "two", "six"):
        for name, source in sources.items():
            (package / name).write_text(source.format(text))
            os.utime(package / name, (1_700_000_000, 1_700_000_000))
        host.reload()
        assert host.plugins["pack"].version == text * 2


def test_a_deleted_module_of_a_package_is_gone(user_dir):
    package = user_dir / "pack"
    (package / "deep").mkdir(parents=True)
    (package / "__init__.py").write_text("from .deep import gone\ndef activate(api): pass\n")
    (package / "deep" / "__init__.py").write_text("")
    (package / "deep" / "gone.py").write_text("")
    host.reload()
    assert host.is_active("pack") and "_agt_plugin_pack.deep.gone" in sys.modules
    (package / "deep" / "gone.py").unlink()
    host.reload()
    assert "gone" in host.plugins["pack"].error
    (package / "__init__.py").write_text("def activate(api): pass\n")
    host.reload()
    assert host.is_active("pack")
    assert [name for name in sys.modules if name.startswith("_agt_plugin_pack")] == ["_agt_plugin_pack"]


def test_outdated_components_are_those_built_before_the_change(plugin):
    build("test.part", dict)
    assert "test.part" not in outdated_components()
    record = plugin(lambda api: api.wrap_component("test.part", lambda base: base))
    assert "test.part" in outdated_components()
    build("test.part", dict)
    assert "test.part" not in outdated_components()
    host.unload(record.name)
    assert "test.part" in outdated_components()
    build("test.part", dict)
    assert "test.part" not in outdated_components()


async def test_only_the_parts_a_plugin_changed_need_a_restart(runtime, client, user_dir):
    file = user_dir / "p.py"
    file.write_text(
        "def activate(api):\n"
        "    api.wrap_component('workspace.git', lambda base: base)\n"
        "    api.wrap_component('ipc.connection', lambda base: base)\n"
    )
    assert (await client.request("plugins.list"))["restart_required"] == []
    assert (await client.request("plugins.reload"))["restart_required"] == ["workspace.git"]
    # Never built that way, so there is nothing left to restart for.
    file.write_text("def activate(api): pass\n")
    assert (await client.request("plugins.reload"))["restart_required"] == []


async def _reload(runtime, *flags: str) -> int:
    config = runtime.config.runtime.database_path.parent / "config.toml"
    config.write_text(f'[runtime]\nsocket_path = "{runtime.config.runtime.socket_path}"\n')
    return await asyncio.to_thread(cli.main, ["--config", str(config), "plugins", "reload", *flags])


async def test_the_command_reports_both_sides(runtime, user_dir, capsys, monkeypatch):
    (user_dir / "good.py").write_text(
        "def activate(api): api.wrap_component('runtime.broker', lambda base: base)\n"
    )
    # Loaded by this process first; the daemon, here, is the same one.
    assert await _reload(runtime) == 0
    out = capsys.readouterr().out
    assert "daemon: 1 plugin(s) active\n" in out
    assert "restart it to change: runtime.broker\n" in out

    reply = {
        "reloaded": True, "message": "0 plugin(s) active, 2 failed: a, b", "problems": [], "restart_required": [],
        "plugins": [
            {"name": "a", "state": "failed", "error": "E: both", "errors": []},
            {"name": "b", "state": "failed", "error": "E: there", "errors": []},
        ],
    }  # fmt: skip
    monkeypatch.setattr(cli, "runtime_request", lambda args, method: reply)
    (user_dir / "good.py").unlink()
    (user_dir / "a.py").write_text("class E(Exception): pass\nraise E('both')\n")
    (user_dir / "c.py").write_text("class E(Exception): pass\nraise E('here')\n")
    host.reload()
    assert await _reload(runtime) == 1
    assert capsys.readouterr().out.splitlines()[1:] == [
        "error: a: E: both",
        "error: b: E: there (daemon)",
        "error: c: E: here (command line)",
    ]
    assert await _reload(runtime, "--json") == 1
    found = json.loads(capsys.readouterr().out)
    assert found["daemon"] == reply and [row["name"] for row in found["cli"]["plugins"]] == ["a", "c"]


async def test_an_agent_connection_may_not_reload(runtime, client, user_dir):
    """Over the real socket, as the agent the daemon itself started."""
    session = (await client.request("session.create", {"name": "s"}))["session"]
    agent_id = (await runtime.sessions.summary(session["id"]))["root_agent_id"]
    await wait_for(lambda: runtime.supervisor.get_by_agent(agent_id) is not None)
    instance = runtime.supervisor.get_by_agent(agent_id).instance_id
    agent = RuntimeClient(str(runtime.config.runtime.socket_path))
    (user_dir / "p.py").write_text("def activate(api): pass\n")
    try:
        await agent.connect(client_kind=KIND_AGENT, agent_id=agent_id, process_instance_id=instance)
        with pytest.raises(AgtError, match="reserved for client connections") as refused:
            await agent.request("plugins.reload")
        assert refused.value.code == "FORBIDDEN"
    finally:
        await agent.close()
    assert "p" not in host.plugins
