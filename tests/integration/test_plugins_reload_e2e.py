"""One plugin edited while agt runs, with the real ``agt`` in processes of its own.

Everything here goes through what a user has: the plugin directory, the command
line and the socket. The conftest already points HOME and XDG at a throwaway tree.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import agt as agt_package
from agt.config.paths import config_file_path
from agt.exceptions import AgtError
from agt.ipc.client import RuntimeClient
from tests.conftest import wait_for

#: For one step on a machine that is busy with something else.
PATIENCE = 120.0

PLUGIN = '''
"""Greets everywhere."""
from pathlib import Path

GREETING = "one"

def activate(api):
    with Path(api.config["seen"]).open("a") as seen:
        seen.write(api.process + "\\n")

    async def greet(router, conn, frame):
        return {"greeting": GREETING, "process": api.process}

    async def handler(args, ctx):
        from agt.turns.tools import ToolResult
        return ToolResult(content=f"tool says {GREETING}")

    def command(args):
        print(f"{api.process} says {GREETING}")
        return 0

    api.registry("ipc.methods").add("greet", greet)
    if api.process == "daemon":
        from agt.turns.tools import ToolSpecEntry
        api.registry("tools").add("Greet", ToolSpecEntry(
            name="Greet", description="Greets.", input_schema={"type": "object", "properties": {}},
            category=None, mutating=False, handler=handler))
    if api.process == "cli":
        from agt.cli import Command
        api.registry("cli.commands").add("greet", Command(command, "says hello"))
'''

#: A model that calls the tool, then repeats what it was told. It stands in for
#: agt's scripted one, whose name is the only one a daemon without plugins knows.
MODEL = '''
import re

class Model:
    name = "fake"

    def __init__(self, config):
        self.config = config

    async def stream(self, request):
        from agt.providers.base import StreamEvent
        told = re.search(r"tool says \\w+", str(request.messages[-1]))
        if told:
            yield StreamEvent(kind="text", text=told[0])
        else:
            yield StreamEvent(kind="tool_use", id="call_1", name="Greet")
        yield StreamEvent(kind="done", stop_reason="end_turn" if told else "tool_use")

def activate(api):
    api.registry("providers").add("fake", Model)
'''


class Agt:
    """The ``agt`` command, and at most one daemon."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.socket = directory / "agt.sock"
        self.daemon: subprocess.Popen | None = None
        self.said = ""

    @staticmethod
    def _argv(*argv: str) -> list[str]:
        return [sys.executable, "-m", "agt", *argv]

    async def run(self, *argv: str) -> tuple[int, str]:
        """Its exit code and what it printed; what it logs goes to stderr."""
        done = await asyncio.to_thread(
            subprocess.run,
            self._argv(*argv),
            cwd=self.directory / "project",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=PATIENCE,
        )
        self.said = done.stderr
        print(*argv, "->", done.returncode, done.stdout, done.stderr)  # shown if the test fails
        return done.returncode, done.stdout

    async def start(self, *flags: str) -> RuntimeClient:
        log = self.directory / "daemon.log"
        with log.open("ab") as out:
            self.daemon = subprocess.Popen(self._argv(*flags, "daemon"), cwd=self.directory, stdout=out, stderr=out)
        daemon, connected = self.daemon, []

        async def up() -> bool:
            assert daemon.poll() is None, log.read_text()
            client = RuntimeClient(str(self.socket))
            try:
                await client.connect(client_kind="cli")
            except (OSError, AgtError):
                await client.close()
                return False
            connected.append(client)
            return True

        await wait_for(up, timeout=PATIENCE)
        return connected[0]

    async def stop(self) -> None:
        if self.daemon is not None:
            self.daemon.terminate()
            try:
                await asyncio.to_thread(self.daemon.wait, PATIENCE / 4)
            except subprocess.TimeoutExpired:
                self.daemon.kill()
                self.daemon.wait()
            self.daemon = None


@pytest.fixture
async def agt(monkeypatch):
    # The daemon runs elsewhere, where a relative PYTHONPATH finds nothing.
    monkeypatch.setenv("PYTHONPATH", str(Path(agt_package.__file__).parents[1]))
    # A socket path has to be short, and pytest's directories are not.
    directory = Path(tempfile.mkdtemp(prefix="agt-e2e-"))
    (directory / "project").mkdir()
    config = config_file_path()
    (config.parent / "plugins").mkdir(parents=True)
    config.write_text(
        f'[runtime]\nsocket_path = "{directory}/agt.sock"\ndatabase_path = "{directory}/agt.db"\n'
        f'[model]\nprotocol = "fake"\nbase_url = "fake://none"\nname = "fake"\n'
        f'[plugins.settings.greeter]\nseen = "{directory}/seen"\n'
    )
    running = Agt(directory)
    try:
        yield running
    finally:
        await running.stop()
        shutil.rmtree(directory, ignore_errors=True)


async def test_an_edited_plugin_reaches_every_process(agt):
    plugins = config_file_path().parent / "plugins"
    (plugins / "greeter.py").write_text(PLUGIN)
    (plugins / "model.py").write_text(MODEL)
    client = await agt.start()
    try:
        await client.request("trust.set", {"workspace_path": str(agt.directory / "project")})
        assert await client.request("greet") == {"greeting": "one", "process": "daemon"}
        assert await agt.run("greet") == (0, "cli says one\n")
        assert await agt.run("-p", "hi") == (0, "tool says one\n")

        def seen() -> set[str]:
            return set((agt.directory / "seen").read_text().split())

        # The session's agent is a process as well.
        await wait_for(lambda: {"daemon", "cli", "agent"} <= seen(), timeout=PATIENCE)

        (plugins / "greeter.py").write_text(PLUGIN.replace('"one"', '"two"'))
        assert (await client.request("greet"))["greeting"] == "one"
        code, said = await agt.run("plugins", "reload")
        assert code == 0 and "daemon: 2 plugin(s) active" in said and "restart" not in said, said
        assert (await client.request("greet"))["greeting"] == "two"
        assert await agt.run("greet") == (0, "cli says two\n")
        assert await agt.run("-p", "hi") == (0, "tool says two\n")

        code, _status = await agt.run("--no-plugins", "status")
        assert code == 0 and "not in effect in the running daemon (2 plugin(s) active)" in agt.said

        # A file that is not Python fails alone.
        (plugins / "broken.py").write_text("def activate(api:\n")
        code, said = await agt.run("plugins", "reload")
        assert code == 1 and "1 failed: broken" in said and said.count("error: broken: SyntaxError") == 1, said
        assert (await client.request("greet"))["greeting"] == "two"
        code, said = await agt.run("plugins", "list", "--json")
        states = {row["name"]: row["state"] for row in json.loads(said)["plugins"]}
        assert code == 0 and states == {"greeter": "active", "model": "active", "broken": "failed"}
    finally:
        await client.close()
        await agt.stop()

    before = (agt.directory / "seen").read_text()
    client = await agt.start("--no-plugins")
    try:
        with pytest.raises(AgtError, match="unknown request type"):
            await client.request("greet")
        points = await client.request("plugins.points")
        keys = {table["name"]: {entry["key"] for entry in table["entries"]} for table in points["registries"]}
        assert "Bash" in keys["tools"] and "Greet" not in keys["tools"]
        code, said = await agt.run("--no-plugins", "--help")
        assert code == 0 and "says hello" not in said
        code, said = await agt.run("--no-plugins", "plugins", "reload")
        assert code == 1 and "plugins are off in this daemon" in said, said
        assert (agt.directory / "seen").read_text() == before
        # Another agt, with plugins, finds that daemon still running.
        code, _status = await agt.run("status")
        assert code == 0 and agt.said.count("plugins are off in the running daemon") == 1
    finally:
        await client.close()
