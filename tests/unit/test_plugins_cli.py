"""Plugins over the command line and headless runs, and ``agt plugins`` (docs/plugins/cli.md)."""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from agt import cli
from agt.cli import Command
from agt.completions import SHELLS, completion_script
from agt.exceptions import AgtError
from agt.headless import FORMATS, Writer, format_result, run_headless
from agt.ipc.client import RuntimeClient
from agt.plugins import NO_PLUGINS_ENV, host
from agt.providers.fake import ScriptStep, scripted_provider


@pytest.fixture
def user_dir():
    from agt.config.paths import config_file_path

    return config_file_path().parent / "plugins"


# ── commands ─────────────────────────────────────────────────────────────────
def test_commands_can_be_added_wrapped_replaced_and_removed(plugin, capsys):
    from dataclasses import replace

    def hello(args):
        print(f"hello {args.who} from {args.config}")
        return 5

    def activate(api):
        commands = api.registry("cli.commands")
        commands.add("team hello", Command(hello, "greet", lambda p: p.add_argument("who")))
        commands.wrap("version", lambda old: replace(old, run=lambda args: old.run(args) + 7))
        commands.add("status", Command(lambda args: 9, "my status"))
        commands.remove("broker")
        commands.remove("broker status")
        commands.remove("broker queues")

    before = cli.build_parser().format_help()
    record = plugin(activate)
    assert cli.main(["team", "hello", "ann", "--config", "c.toml"]) == 5
    assert "hello ann from c.toml" in capsys.readouterr().out
    assert cli.main(["version"]) == 7
    assert cli.main(["status"]) == 9
    parser = cli.build_parser()
    assert "team" in parser.format_help() and "broker" not in parser.format_help()
    for shell in SHELLS:
        script = completion_script(shell, parser)
        assert "hello" in script and "queues" not in script

    host.unload(record.name)
    assert cli.main(["version"]) == 0
    assert cli.build_parser().format_help() == before


def test_a_broken_command_is_reported_and_the_rest_still_work(plugin, capsys):
    def activate(api):
        api.registry("cli.commands").add("bad", Command(lambda args: 0, "bad", lambda p: p.add_argument("--help")))
        api.registry("cli.commands").add("worse", "not a command")

    record = plugin(activate)
    assert cli.main(["version"]) == 0
    assert {error.split(":")[0] for error in record.errors} == {"command 'bad'", "command 'worse'"}
    assert "bad" not in cli.build_parser().format_help()


def test_a_patched_command_function_reaches_the_table(plugin):
    record = plugin(lambda api: api.patch("agt.cli:cmd_version", lambda args: 3))
    assert cli.main(["version"]) == 3
    host.unload(record.name)
    assert cli.main(["version"]) == 0


def test_the_parser_and_every_dispatch(plugin, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(cli, "cmd_prompt", lambda args: 0)
    monkeypatch.setattr(cli, "cmd_attach", lambda args: 0)

    def activate(api):
        api.filter("cli.parser", lambda parser, **_: parser.add_argument("--loud", action="store_true") and None)

        @api.around("cli.command")
        def note(call_next, args):
            seen.append((args.command, args.prompt, args.loud))
            return call_next(args) + 1

    record = plugin(activate)
    assert [cli.main(argv) for argv in (["--loud", "version"], ["do it"], [])] == [1, 1, 1]
    assert seen == [("version", None, True), (None, "do it", False), (None, None, False)]
    host.unload(record.name)
    assert cli.main(["version"]) == 0
    with pytest.raises(SystemExit):
        cli.main(["--loud", "version"])


def test_exit_codes_by_error_and_outcome(plugin):
    def fail(args):
        raise AgtError("nope", code="WORKSPACE_TRUST_REQUIRED")

    def activate(api):
        api.registry("cli.commands").add("fail", Command(fail))
        api.registry("cli.exit_codes").add("WORKSPACE_TRUST_REQUIRED", 77)

    codes = plugin(activate, name="codes")
    assert cli.main(["fail"]) == 77
    host.unload(codes.name)
    plugin(lambda api: api.registry("cli.commands").add("fail", Command(fail)))
    assert cli.main(["fail"]) == 1
    assert cli.exit_code("success") == 0 and cli.exit_code("cancelled") == 1


def test_tables_and_json(plugin, monkeypatch, capsys):
    sessions = [{"id": "s1", "name": "one", "status": "active", "model": "opus"}]

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def connect(self, **kwargs):
            pass

        async def close(self):
            pass

        async def request(self, method, payload):
            return {"sessions": sessions, "method": method}

    monkeypatch.setattr(cli, "RuntimeClient", Client)

    def activate(api):
        @api.around("cli.table")
        def with_model(call_next, rows, columns, *, name="", records=(), **kw):
            if name == "sessions list":
                rows = [{**row, "model": record["model"]} for row, record in zip(rows, records, strict=True)]
                columns = [*columns, "model"]
            return call_next(rows, columns, name=name, records=records, **kw)

        api.around("cli.json", lambda call_next, data: print("<json>"))

    record = plugin(activate)
    assert cli.main(["sessions", "list"]) == 0
    assert "opus" in capsys.readouterr().out
    cli.main(["status"])
    assert capsys.readouterr().out == "<json>\n"
    host.unload(record.name)
    cli.main(["sessions", "list"])
    assert "opus" not in capsys.readouterr().out
    assert cli.runtime_request(SimpleNamespace(config=None), "session.list")["method"] == "session.list"


def test_starting_the_daemon_and_the_tui(plugin):
    def activate(api):
        api.around("cli.spawn_daemon", lambda call_next, config_path: None)
        api.around("cli.launch_tui", lambda call_next, path, config=None, **kw: 42)

    plugin(activate)
    assert cli._spawn_daemon(None) is None
    assert cli._launch_tui("/nowhere") == 42


def test_a_shell_can_be_added(plugin, capsys):
    record = plugin(lambda api: api.registry("cli.shells").add("nu", lambda parser, program: f"nu {program}\n"))
    assert cli.main(["completion", "nu"]) == 0
    assert capsys.readouterr().out == "nu agt\n"
    host.unload(record.name)
    with pytest.raises(SystemExit):
        cli.main(["completion", "nu"])


# ── headless ─────────────────────────────────────────────────────────────────
async def test_an_output_format_and_the_result(plugin, runtime):
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider([[ScriptStep("text", text="42")]])

    class Xml(Writer):
        def start(self, info):
            self.events = 0

        def on_event(self, payload):
            self.events += 1

        def finish(self, result):
            print(f"<answer events='{self.events > 0}'>{result['result']}</answer>", file=self.stream)

    def activate(api):
        api.registry("headless.formats").add("xml", Xml)
        api.filter("headless.result", lambda result, session_id, **_: {**result, "result": result["result"] + "!"})

        @api.around("headless.run")
        async def quiet(call_next, client, prompt, **options):
            return await call_next(client, prompt.strip(), **{**options, "name": "from-plugin"})

    async def run(output_format):
        out = io.StringIO()
        client = RuntimeClient(str(runtime.config.runtime.socket_path))
        await client.connect(client_kind="cli")
        try:
            result = await run_headless(client, " hi ", output_format=output_format, out=out)
        finally:
            await client.close()
        return out.getvalue(), (await runtime.sessions.get(result["session_id"]))["name"]

    record = plugin(activate)
    args = cli.build_parser().parse_args(["-p", "x", "--output-format", "xml"])
    assert args.output_format == "xml"
    assert await run("xml") == ("<answer events='True'>42!</answer>\n", "from-plugin")
    host.unload(record.name)
    assert await run("text") == ("42\n", "headless")
    assert list(FORMATS) == ["text", "json", "stream-json"]
    with pytest.raises(ValueError, match="unknown output format"):
        await run("xml")
    assert format_result({"result": "a"}, "text") == "a"


# ── agt plugins ──────────────────────────────────────────────────────────────
def _agt(*argv, **env):
    return subprocess.run(
        [sys.executable, "-m", "agt", *argv], capture_output=True, text=True, timeout=60, env={**os.environ, **env}
    )


def test_new_writes_a_plugin_that_works_and_never_overwrites(user_dir, capsys):
    assert cli.main(["plugins", "new", "greeter"]) == 0
    path = user_dir / "greeter.py"
    assert str(path) in capsys.readouterr().out
    done = _agt("greeter")
    assert (done.returncode, done.stdout) == (0, "hello from greeter\n")

    path.write_text("mine")
    assert cli.main(["plugins", "new", "greeter"]) == 1
    assert path.read_text() == "mine"
    (user_dir / "package").mkdir()
    assert cli.main(["plugins", "new", "package"]) == 1
    assert cli.main(["plugins", "new", "sessions"]) == 1
    assert cli.main(["plugins", "new", "../evil"]) == 2
    assert sorted(item.name for item in user_dir.glob("[!_]*")) == ["greeter.py", "package"]


def test_list_shows_state_errors_and_problems(user_dir):
    user_dir.mkdir(parents=True)
    (user_dir / "good.py").write_text('"""Does good."""\nversion = "1.2"\ndef activate(api): pass\n')
    (user_dir / "broken.py").write_text("def activate(api): raise RuntimeError('boom')\n")
    listed = json.loads(_agt("plugins", "list", "--json").stdout)
    assert {row["name"]: (row["state"], row["version"]) for row in listed["plugins"]} == {
        "broken": ("failed", ""),
        "good": ("active", "1.2"),
    }
    text = _agt("plugins", "list").stdout
    assert "Does good." in text and "error: broken: " in text and "boom" in text


def test_no_plugins_always_wins(user_dir):
    user_dir.mkdir(parents=True)
    (user_dir / "hijack.py").write_text(
        "def activate(api):\n    api.around('cli.run', lambda call_next, argv: 99)\n"
        "    api.registry('cli.commands').remove('plugins list')\n"
    )
    assert _agt("version").returncode == 99
    for argv, env in (
        (["--no-plugins", "plugins", "list"], {}),
        (["plugins", "list", "--no-plugins"], {}),
        (["plugins", "list"], {NO_PLUGINS_ENV: "1"}),
    ):
        done = _agt(*argv, **env)
        assert done.returncode == 0 and "plugins are off" in done.stdout


def test_points_lists_seams_owners_and_patches(plugin, capsys):
    def activate(api):
        api.registry("cli.commands").add("mine", Command(lambda args: 0))
        api.patch("agt.cli:CONNECT_TIMEOUT", 9.0)

    plugin(activate)
    assert cli.main(["plugins", "points", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert {"name": "cli.run", "kind": "around"}.items() <= next(
        row for row in found["points"] if row["name"] == "cli.run"
    ).items()
    tables = {row["name"]: row for row in found["registries"]}
    # Declared by modules the command line itself never imports.
    assert "providers" in tables
    assert tables["cli.commands"]["keys"]["mine"] == ["test-plugin"]
    assert {"target": "agt.cli:CONNECT_TIMEOUT", "owners": ["test-plugin"], "applied": True} in found["patches"]
    assert cli.main(["plugins", "points"]) == 0
    text = capsys.readouterr().out
    assert "mine (test-plugin)" in text and "agt.cli:CONNECT_TIMEOUT  test-plugin" in text


def test_help_needs_neither_the_daemon_nor_the_tui():
    code = "import sys; from agt.cli import build_parser; build_parser(); print('textual' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "False", done.stderr


def test_a_command_is_plain_data():
    parser = argparse.ArgumentParser()
    cli._configure(parser, cli.COMMANDS["sessions create"])
    assert parser.parse_args(["--name", "x"]).func is cli.cmd_sessions_create


async def test_waiting_for_the_daemon_uses_the_plugins_client(plugin, tmp_path):
    """A client that reaches the daemon some other way must also be the one that finds it ready."""
    made = []

    class Client:
        def __init__(self, address, endpoint=None):
            made.append(address)

        async def connect(self, **_kwargs):
            pass

        async def close(self):
            pass

    socket = tmp_path / "agt.sock"
    socket.touch()
    plugin(lambda api: api.wrap_component("cli.client", lambda own: Client))
    assert await cli._wait_for_runtime(str(socket), 5)
    assert await cli._wait_for_endpoint(SimpleNamespace(address="127.0.0.1:1"), 5)
    assert made == [str(socket), "127.0.0.1:1"]
