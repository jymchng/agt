"""``agt plugins reload``, ``api.process``, and what a reload does not reach."""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.metadata
import json
import os
import sys
from pathlib import Path

import pytest

from agt import cli
from agt.exceptions import AgtError
from agt.ipc.client import RuntimeClient
from agt.ipc.protocol import KIND_AGENT
from agt.plugins import bootstrap, build, host, patcher
from agt.plugins.components import outdated_components
from agt.plugins.host import kept_plugins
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


@pytest.mark.parametrize("broken", ["__init__.py", "side.py"])
def test_a_module_that_failed_to_import_is_read_again(user_dir, broken):
    package = user_dir / "pack"
    package.mkdir()
    (package / "side.py").write_text("")
    (package / "__init__.py").write_text("from . import side\ndef activate(api): pass\n")
    good = (package / broken).read_text()
    for line, state in (("1 / 0\n", "failed"), ("1 / 1\n", "active")):
        (package / broken).write_text(line + good)
        os.utime(package / broken, (1_700_000_000, 1_700_000_000))
        host.reload()
        assert host.plugins["pack"].state == state


def _pack(user_dir, body: str) -> Path:
    package = user_dir / "pack"
    package.mkdir()
    (package / "__init__.py").write_text(body)
    return package


def test_a_module_imported_after_activate_is_read_again(user_dir):
    package = _pack(user_dir, "def late():\n    from .late import X\n    return X\ndef activate(api): pass\n")
    for text in ("one", "two", "six"):
        (package / "late.py").write_text(f"X = '{text}'\n")
        os.utime(package / "late.py", (1_700_000_000, 1_700_000_000))
        host.reload()
        assert "_agt_plugin_pack.late" not in sys.modules
        assert host.plugins["pack"].module.late() == text


@pytest.mark.parametrize("patched_first", [False, True])
def test_a_plugin_can_patch_its_own_module_before_importing_it(user_dir, patched_first):
    if patched_first:  # the patcher's import hook is there before the package is
        undo = patcher.patch("test", "agt.utils:iso_now", lambda own: own)
    package = _pack(
        user_dir,
        "def late():\n    from .late import X\n    return X\n"
        "def activate(api): api.patch('_agt_plugin_pack.late:X', api.name + ' patched')\n",
    )
    (package / "late.py").write_text("X = 'own'\n")
    for _ in range(2):
        host.reload()
        assert host.plugins["pack"].module.late() == "pack patched"
        assert host.plugins["pack"].errors == []
    if patched_first:
        undo()


def test_only_the_modules_of_plugins_are_imported_differently(user_dir, tmp_path, monkeypatch):
    before = list(sys.meta_path)
    package = _pack(user_dir, "from . import side\nimport agt_test_neighbour\ndef activate(api): pass\n")
    (package / "side.py").write_text("")
    (user_dir / "single.py").write_text("def activate(api): pass\n")
    (tmp_path / "agt_test_neighbour.py").write_text("")
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    host.reload()
    assert host.is_active("pack") and host.is_active("single")
    neighbour = sys.modules.pop("agt_test_neighbour")
    assert type(neighbour.__spec__.loader) is importlib.machinery.SourceFileLoader
    assert Path(neighbour.__spec__.cached).exists()
    assert not list(user_dir.rglob("__pycache__"))
    # There as long as a package is, and once however many there are.
    assert len(sys.meta_path) == len(before) + 1
    for file in package.iterdir():
        file.unlink()
    package.rmdir()
    host.reload()
    assert host.is_active("single") and sys.meta_path == before


async def test_an_installed_plugin_is_kept_and_both_sides_say_so(runtime, user_dir, tmp_path, monkeypatch, capsys):
    file = tmp_path / "agt_test_installed.py"
    file.write_text("version = 'one'\ndef activate(api): pass\n")
    monkeypatch.syspath_prepend(tmp_path)
    entry = importlib.metadata.EntryPoint("installed", "agt_test_installed", "agt.plugins")
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda **_: [entry])
    try:
        host.reload()
        # Installed since the process began: read now, so it is as it is on disk.
        assert host.is_active("installed") and kept_plugins([host.plugins["installed"].as_dict()]) == ""
        file.write_text("version = 'number two'\ndef activate(api): pass\n")
        assert await _reload(runtime) == 0
        assert "stop and start agt to change it: installed\n" in capsys.readouterr().out
        assert host.is_active("installed") and host.plugins["installed"].version == "one"
    finally:
        sys.modules.pop("agt_test_installed", None)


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
    process = runtime.supervisor.get_by_agent(agent_id)
    instance, process.os_pid = process.instance_id, os.getpid()  # this test stands in for it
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
