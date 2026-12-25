"""Every plugin in ``examples/plugins``, loaded from its file by the host and used for real."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agt.plugins import host, points
from agt.plugins.registry import registries
from agt.providers.fake import ScriptStep, scripted_provider
from agt.runtime.lifecycle import Runtime
from tests.conftest import make_git_workspace

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "plugins"


@pytest.fixture
def load():
    """``load("notes", shown=3)``: as if the user had named the file in config.toml."""
    from agt.config.paths import config_file_path

    def loader(name, **settings):
        lines = ["[plugins]", f"paths = [{json.dumps(str(EXAMPLES / f'{name}.py'))}]", "entry_points = false"]
        lines += [f"[plugins.settings.{name}]", *(f"{key} = {json.dumps(value)}" for key, value in settings.items())]
        path = config_file_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines))
        host.boot()
        record = host.plugins[name]
        assert record.state == "active", record.error or host.problems
        return record

    return loader


@contextlib.asynccontextmanager
async def _running(config):
    runtime = Runtime(config, monitor_enabled=False)
    await runtime.start()
    try:
        yield runtime
    finally:
        await runtime.shutdown(grace=3.0)


async def _turn(runtime, session_id, *steps, prompt="go"):
    """One turn in which the model takes *steps*; the requests it was sent."""
    provider = scripted_provider([*([step] for step in steps), [ScriptStep("text", text="done")]])
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, prompt)
    await runtime.turn_engine.wait_idle(session_id)
    return provider.calls


async def _session(runtime, path, mode="bypassPermissions"):
    workspace = await runtime.workspaces.register(path)
    session = await runtime.sessions.create("s", workspace_id=workspace["id"])
    await runtime.modes.set(session["id"], mode)
    return session["id"]


def _results(request):
    """What the model was told its tool calls returned."""
    return json.dumps(request.messages, default=str)


async def test_notes_are_kept_and_shown_to_the_next_session(load, runtime, tmp_path, monkeypatch, capsys):
    from agt import cli

    load("notes")
    project = make_git_workspace(tmp_path)
    first = await _session(runtime, project, mode="default")  # nothing to approve
    await _turn(runtime, first, ScriptStep("tool_use", name="Note", input={"text": "tests need docker"}))
    second = await _session(runtime, project)
    calls = await _turn(runtime, second)
    assert "# Your notes on this project\n- tests need docker" in calls[0].system
    assert "Note" in [tool.name for tool in calls[0].tools]

    # `agt notes`, over the real socket.
    monkeypatch.setattr(cli, "resolve_socket_path", lambda _path: runtime.config.runtime.socket_path)
    assert await asyncio.to_thread(cli.run, ["--workspace", str(project), "notes"]) == 0
    assert capsys.readouterr().out == "- tests need docker\n"

    host.unload("notes")
    calls = await _turn(runtime, second)
    assert "docker" not in calls[0].system and "Note" not in [tool.name for tool in calls[0].tools]


async def test_guardrails_refuse_mask_and_ask(load, runtime, tmp_path):
    from agt.turns.tools import is_read_only_command

    session = await _session(runtime, make_git_workspace(tmp_path))
    token = "ghp_" + "a1" * 18

    def bash(command):
        return ScriptStep("tool_use", name="Bash", input={"command": command})

    assert is_read_only_command("find . -name x")
    load("guardrails", secrets=["corp-[0-9]{4}"])
    calls = await _turn(
        runtime, session, bash("git push origin main --force"), bash(f"echo {token} corp-1234"), bash("echo fine")
    )
    description = next(tool.description for tool in calls[0].tools if tool.name == "Bash")
    assert "force-with-lease" in description
    assert "force-pushing is not allowed here" in _results(calls[1])
    after = json.dumps(calls[2].messages[-1], default=str)
    assert "[secret] [secret]" in after and token not in after
    assert "fine" in _results(calls[3])
    assert not is_read_only_command("find . -name x") and is_read_only_command("ls")

    host.unload("guardrails")
    assert is_read_only_command("find . -name x")
    calls = await _turn(runtime, session, bash("echo corp-1234"))
    assert "corp-1234" in json.dumps(calls[1].messages[-1], default=str)


@pytest.mark.parametrize(
    ("command", "forced"),
    [
        ("git push -f", True),
        ("git -C x push origin main --force", True),
        ("git push --force-with-lease", False),
        ("git push origin feature-f", False),
        ("git push && rm -f x", False),
    ],
)
def test_what_counts_as_a_force_push(load, command, forced):
    assert bool(load("guardrails").module.FORCE_PUSH.search(command)) is forced


async def test_a_command_is_a_model(load, runtime, tmp_path):
    session = await _session(runtime, make_git_workspace(tmp_path))
    real = runtime.turn_engine.provider_factory
    # Another model has used a tool in this session before.
    await _turn(runtime, session, ScriptStep("tool_use", name="Bash", input={"command": "echo earlier"}))
    runtime.turn_engine.provider_factory = real

    program = "import sys; text = sys.stdin.read(); print('heard', 'user: ping' in text, 'earlier' in text)"
    load("command_model", command=[sys.executable, "-c", program], context_window=1234)
    assert "command" in [row["name"] for row in await runtime.models.catalogue()]
    await runtime.models.set(session, model="command")
    await runtime.turn_engine.submit(session, "ping")
    await runtime.turn_engine.wait_idle(session)
    items = await runtime.items.list(session)
    assert [item["content"].strip() for item in items if item["kind"] == "assistant"][-1] == "heard True True"


async def test_a_command_that_fails_fails_the_turn_with_its_own_words(load, runtime):
    load("command_model", command=[sys.executable, "-c", "import sys; sys.exit('no such model')"])
    session = (await runtime.sessions.create("s"))["id"]
    await runtime.models.set(session, model="command")
    turn = await runtime.turn_engine.submit(session, "ping")
    await runtime.turn_engine.wait_idle(session)
    row = await runtime.db.fetch_one("SELECT status, error FROM turns WHERE id = ?", (turn["id"],))
    assert row["status"] == "failed" and "no such model" in row["error"]


async def test_backups_are_made_daily_and_at_the_end(load, runtime_config, tmp_path):
    folder = tmp_path / "copies"
    folder.mkdir()
    (folder / "agt-20000101-000000-000000.db").touch()
    load("backup", directory=str(folder), keep=2)
    async with _running(runtime_config) as runtime:
        await runtime.sessions.create("precious")
        for _ in range(200):
            if len(list(folder.iterdir())) == 2:
                break
            await asyncio.sleep(0.05)
    copies = sorted(folder.iterdir())
    assert len(copies) == 2 and "20000101" not in copies[0].name
    assert copies[-1].stat().st_mode & 0o777 == 0o600
    with contextlib.closing(sqlite3.connect(copies[-1])) as copy:
        assert copy.execute("SELECT name FROM sessions").fetchall() == [("precious",)]


async def test_commits_are_signed_off(load, runtime_config, tmp_path):
    project = make_git_workspace(tmp_path)
    load("signed_commits")
    async with _running(runtime_config) as runtime:
        workspace = await runtime.workspaces.register(project)
        session = await runtime.sessions.create("s", workspace_id=workspace["id"])
        tree = await runtime.workspaces.worktree_for_agent(session["root_agent_id"])
        Path(tree["path"], "new.txt").write_text("x")
        await runtime.workspaces.commit_worktree(tree["path"], "Add new")
    log = subprocess.run(
        ["git", "log", "-1", "--format=%B"], cwd=tree["path"], capture_output=True, text=True, check=True
    )
    assert log.stdout.strip() == "Add new\n\nSigned-off-by: agt test <test@agt.local>"


async def test_tokens_are_estimated_with_another_ratio(load, runtime):
    from agt.runtime.usage import usage_report
    from agt.turns.usage import context_report

    session = await runtime.sessions.create("s")
    sid = session["id"]
    await runtime.conversations.append(session_id=sid, agent_id=session["root_agent_id"], role="user", content="x" * 120)
    own = await context_report(runtime, sid)
    assert (await usage_report(runtime, sid))["tokens_in"] == 30
    load("token_estimate", characters=2)
    assert (await usage_report(runtime, sid))["tokens_in"] == 60
    assert (await context_report(runtime, sid))["used"] > own["used"] * 1.8
    host.unload("token_estimate")
    assert (await usage_report(runtime, sid))["tokens_in"] == 30
    assert (await context_report(runtime, sid))["used"] == own["used"]


def _actions(answers, session_id="s1"):
    """The TUI's command dispatcher on a stand-in app: what was asked, and what was said."""
    from agt.tui.command_actions import CommandActions

    asked, said = [], []

    async def request(method, payload):
        asked.append((method, payload))
        return answers.get(method, {})

    app = SimpleNamespace(
        runtime=SimpleNamespace(request=request),
        screen=SimpleNamespace(session_id=session_id),
        show_notice=lambda severity, message: said.append(message),
        copy_to_clipboard=lambda text: None,
    )
    return CommandActions(app), asked, said


async def test_copy_goes_through_the_command(load, tmp_path):
    from agt.tui.commands import resolve_command

    target = tmp_path / "clipboard"
    actions, _, said = _actions({"session.messages": {"messages": [{"role": "agent", "content": "the answer"}]}})
    load("clipboard_command", command=["tee", str(target)])
    await actions.run(resolve_command("/copy"))
    assert target.read_text() == "the answer" and said == ["copied the last assistant message"]

    host.unload("clipboard_command")
    target.unlink()
    from agt.tui import command_actions

    assert command_actions.copy_to_clipboard.__module__ == "agt.tui.clipboard"


async def test_tickets_are_linked_and_worked_on(load):
    from agt.tui.commands import resolve_command
    from agt.tui.transcript import Transcript

    def styles():
        transcript = Transcript()
        transcript.add_agent("Fixed OPS-12 today.")
        return [str(span.style) for row in transcript.render(60) for span in row.spans]

    before = styles()
    load("tickets", url="https://t.example/{id}")
    assert "underline link https://t.example/OPS-12" in styles()

    actions, asked, said = _actions({})
    await actions.run(resolve_command("/ticket OPS-12 write a test"))
    assert [(method, payload["prompt"]) for method, payload in asked] == [
        ("turn.submit", "Work on ticket OPS-12 (https://t.example/OPS-12). write a test")
    ]
    await actions.run(resolve_command("/ticket nonsense"))
    assert said == ["usage: /ticket OPS-12 [what to do]"]

    host.unload("tickets")
    assert styles() == before
    await actions.run(resolve_command("/ticket OPS-12"))
    assert said[-1] == "Unknown command: /ticket"


# ── the set as a whole ───────────────────────────────────────────────────────
NAMES = sorted(path.stem for path in EXAMPLES.glob("*.py"))
#: What an example cannot load without.
REQUIRED = {"command_model": {"command": ["cat"]}, "clipboard_command": {"command": ["cat"]}}


@pytest.mark.parametrize("name", NAMES)
def test_every_example_loads_and_leaves_nothing_behind(load, name):
    load(name, **REQUIRED.get(name, {}))
    host.unload(name)
    assert not [table.name for table in registries() for key in table if name in table.owners(key)]
    assert not any(handler.owner == name for handlers in points._handlers.values() for handler in handlers)


def test_no_example_brings_the_tui_into_the_daemon():
    code = (
        "import sys, pathlib; from agt.plugins.host import _load_file\n"
        f"for path in sorted(pathlib.Path({str(EXAMPLES)!r}).glob('*.py')): _load_file(path.stem, path)\n"
        "print({'textual', 'rich'} & set(sys.modules))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=False)
    assert done.stdout.strip() == "set()", done.stderr


def test_the_cookbook_names_every_example():
    text = (ROOT / "docs" / "plugins" / "cookbook.md").read_text(encoding="utf-8")
    assert sorted(set(re.findall(r"examples/plugins/(\w+)\.py", text))) == NAMES
