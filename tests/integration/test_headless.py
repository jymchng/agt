"""Headless runs (``-p``): text, json and stream-json output for real.

Each test drives a live daemon over the real IPC socket with a scripted
provider, so the headless path is exercised exactly as a caller's script would.
"""

from __future__ import annotations

import io
import json

import pytest

from agt.headless import OutputFormat, format_result, run_headless
from agt.ipc.client import RuntimeClient
from agt.providers.fake import ScriptStep, scripted_provider


def _client_for(runtime) -> RuntimeClient:
    return RuntimeClient(str(runtime.config.runtime.socket_path))


async def _connected(runtime):
    client = _client_for(runtime)
    await client.connect(client_kind="cli")
    return client


def _text_provider(text="the answer"):
    return scripted_provider([[ScriptStep("text", text=text)]])


async def test_headless_text_prints_only_the_answer(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("forty two")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        result = await run_headless(
            client, "what is the answer?", output_format=OutputFormat.TEXT, out=out
        )
    finally:
        await client.close()
    assert out.getvalue().strip() == "forty two"
    assert result["type"] == "result"
    assert result["subtype"] == "success"
    assert result["is_error"] is False
    assert result["result"] == "forty two"
    assert result["session_id"].startswith("session_")
    assert result["num_turns"] == 1


async def test_headless_reuses_an_existing_session(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("continued")
    source = await runtime.sessions.create("existing-session")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        result = await run_headless(
            client, "continue this", session_id=source["id"], out=out
        )
    finally:
        await client.close()
    assert result["session_id"] == source["id"]
    assert (await runtime.sessions.get(source["id"]))["name"] == "existing-session"
    assert out.getvalue().strip() == "continued"


async def test_headless_json_is_a_single_object(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("json answer")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        await run_headless(client, "hello", output_format=OutputFormat.JSON, out=out)
    finally:
        await client.close()
    payload = json.loads(out.getvalue())
    for key in (
        "type",
        "subtype",
        "is_error",
        "result",
        "session_id",
        "duration_ms",
        "num_turns",
        "total_cost_usd",
        "usage",
        "model_usage",
    ):
        assert key in payload, f"missing {key}"
    assert payload["result"] == "json answer"
    # No price configured: the cost is null, never a made-up zero.
    assert payload["total_cost_usd"] is None


async def test_headless_stream_json_emits_one_object_per_line(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("streamed")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        await run_headless(
            client, "hello", output_format=OutputFormat.STREAM_JSON, out=out
        )
    finally:
        await client.close()
    lines = [line for line in out.getvalue().splitlines() if line.strip()]
    assert lines, "stream-json produced no output"
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["type"] == "system"
    assert parsed[0]["subtype"] == "init"
    assert parsed[-1]["type"] == "result"
    assert all("session_id" in item for item in parsed)


async def test_cli_fork_session_creates_branch_for_prompt(runtime):
    from agt.cli import _fork_session

    source = await runtime.sessions.create("cli-fork-source")
    await runtime.conversations.append(
        session_id=source["id"],
        agent_id=source["root_agent_id"],
        role="user",
        content="prior context",
    )
    client = await _connected(runtime)
    try:
        forked_id = await _fork_session(client, source["id"])
    finally:
        await client.close()

    assert forked_id != source["id"]
    fork = await runtime.sessions.get(forked_id)
    assert fork["name"] == "cli-fork-source (fork)"
    assert [row["content"] for row in await runtime.conversations.list_messages(forked_id)] == [
        "prior context"
    ]
    assert [row["content"] for row in await runtime.conversations.list_messages(source["id"])] == [
        "prior context"
    ]


async def test_a_fork_keeps_the_model_and_effort_of_its_session(runtime):
    runtime.config.model.available = ["model-one", "model-two"]
    source = await runtime.sessions.create("model-source")
    plain = await runtime.sessions.fork(source["id"])
    assert (plain["model"], plain["effort"]) == (None, None)
    await runtime.models.set(source["id"], model="model-one", effort="high")
    fork = await runtime.sessions.fork(source["id"])
    current = await runtime.models.resolve(fork["id"])
    assert (current["model"], current["effort"]) == ("model-one", "high")
    # From here on each has its own.
    await runtime.models.set(fork["id"], model="model-two")
    assert (await runtime.models.resolve(source["id"]))["model"] == "model-one"


async def test_cli_fork_session_handles_malformed_result(capsys):
    from agt.cli import _fork_session

    class Client:
        async def request(self, *_args, **_kwargs):
            return {"unexpected": True}

    result = await _fork_session(Client(), "session_123")
    assert result == 1
    assert "session.fork returned an invalid response" in capsys.readouterr().err


async def test_cli_fork_session_preserves_workspace(capsys, runtime, tmp_path):
    from agt.cli import _fork_session

    workspace = await runtime.workspaces.register(tmp_path)
    await runtime.trust.trust(str(tmp_path))
    source = await runtime.sessions.create(
        "workspace-source", workspace_id=workspace["id"], execution_config={"backend": "sdk"}
    )
    client = await _connected(runtime)
    try:
        forked_id = await _fork_session(client, source["id"])
    finally:
        await client.close()
    fork = await runtime.sessions.get(forked_id)
    assert fork["workspace_id"] == workspace["id"]
    assert fork["execution_config"] == '{"backend": "sdk"}'


async def test_cli_fork_session_requires_a_resumed_session(capsys, runtime):
    from agt.cli import _fork_session

    client = await _connected(runtime)
    try:
        result = await _fork_session(client, None)
    finally:
        await client.close()

    assert result == 2
    assert "requires --continue or --resume" in capsys.readouterr().err


async def test_headless_fork_session_branches_before_prompt(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("branched answer")
    source = await runtime.sessions.create("source")
    await runtime.conversations.append(
        session_id=source["id"],
        agent_id=source["root_agent_id"],
        role="user",
        content="prior context",
    )
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        forked = await client.request("session.fork", {"session_id": source["id"]})
        result = await run_headless(
            client, "new branch prompt", session_id=forked["session"]["id"], out=out
        )
    finally:
        await client.close()
    assert result["session_id"] != source["id"]
    messages = await runtime.conversations.list_messages(result["session_id"])
    assert [row["content"] for row in messages] == ["prior context"]
    assert [row["content"] for row in await runtime.conversations.list_messages(source["id"])] == ["prior context"]
    assert len(await runtime.turn_store.list(result["session_id"])) == 1
    assert await runtime.turn_store.list(source["id"]) == []


async def test_headless_applies_permission_mode(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("planned")
    client = await _connected(runtime)
    session = await runtime.sessions.create("mode-run")
    out = io.StringIO()
    try:
        result = await run_headless(
            client,
            "think about it",
            session_id=session["id"],
            permission_mode="plan",
            out=out,
        )
    finally:
        await client.close()
    assert await runtime.modes.get(session["id"]) == "plan"
    assert result["is_error"] is False


async def test_headless_reports_a_failed_turn(runtime):
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider(
        [[ScriptStep("error", text="model exploded")]]
    )
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        result = await run_headless(
            client, "break", output_format=OutputFormat.JSON, out=out
        )
    finally:
        await client.close()
    assert result["is_error"] is True
    assert result["subtype"] == "failed"


async def test_headless_rejects_an_unknown_format(runtime):
    client = await _connected(runtime)
    try:
        with pytest.raises(ValueError):
            await run_headless(client, "x", output_format="yaml")
    finally:
        await client.close()


def test_format_result_falls_back_to_text():
    result = {"result": "hello", "type": "result"}
    assert format_result(result, OutputFormat.TEXT) == "hello"
    assert json.loads(format_result(result, OutputFormat.JSON))["result"] == "hello"


# ── the CLI surface ──────────────────────────────────────────────────────────
def test_cli_accepts_p_and_output_format():
    from agt.cli import build_parser

    args = build_parser().parse_args(["-p", "hello", "--output-format", "json"])
    assert args.prompt == "hello"
    assert args.output_format == "json"


def test_cli_accepts_fork_session_with_resume():
    from agt.cli import build_parser

    args = build_parser().parse_args(["-p", "continue here", "--resume", "session_123", "--fork-session"])
    assert args.fork_session is True
    assert args.resume_session == "session_123"

def test_cli_p_without_a_prompt_reads_stdin():
    from agt.cli import build_parser

    args = build_parser().parse_args(["-p"])
    assert args.prompt == "-"


def test_cli_default_output_format_is_text():
    from agt.cli import build_parser

    assert build_parser().parse_args([]).output_format == "text"


def test_cli_fork_session_without_resume_fails_before_runtime(monkeypatch, capsys):
    import agt.cli as cli

    def unexpected(*_args, **_kwargs):
        pytest.fail("must validate --fork-session before runtime startup")

    monkeypatch.setattr(cli, "load_config", unexpected)
    monkeypatch.setattr(cli, "_runtime_alive", unexpected)
    monkeypatch.setattr(cli, "_spawn_daemon", unexpected)
    assert cli.main(["-p", "hello", "--fork-session", "--no-start"]) == 2
    assert "requires --continue or --resume" in capsys.readouterr().err


def test_cli_no_start_without_runtime_does_not_spawn(monkeypatch, capsys):
    import agt.cli as cli

    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: False)
    monkeypatch.setattr(cli, "_spawn_daemon", lambda *_args: pytest.fail("spawned daemon"))
    assert cli.main(["-p", "hello", "--no-start"]) == 1
    assert "--no-start was given" in capsys.readouterr().err


def test_cli_ordinary_prompt_invocation_uses_normal_headless_path(monkeypatch):
    import agt.cli as cli

    called = {}

    def fake_prompt(args):
        called["prompt"] = args.prompt
        called["no_start"] = args.no_start
        return 0

    monkeypatch.setattr(cli, "cmd_prompt", fake_prompt)
    assert cli.main(["hello", "world"]) == 0
    assert called == {"prompt": "hello world", "no_start": False}


async def test_cli_fork_session_rejects_malformed_result(capsys):
    from agt.cli import _fork_session

    class Client:
        async def request(self, method, _payload):
            assert method == "session.fork"
            return {"session": {"id": None}}

    assert await _fork_session(Client(), "session_source") == 1
    assert "invalid response" in capsys.readouterr().err


@pytest.mark.parametrize("selector", [["--resume", "missing"], ["--continue"]])
def test_cli_fork_selector_without_runtime_fails_before_daemon_spawn(monkeypatch, capsys, selector):
    from types import SimpleNamespace

    import agt.cli as cli

    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: False)
    monkeypatch.setattr(cli, "_spawn_daemon", lambda *_args: pytest.fail("spawned daemon"))
    monkeypatch.setattr(
        cli, "load_config",
        lambda *_args: SimpleNamespace(runtime=SimpleNamespace(socket_path="/tmp/agt.sock")),
    )
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    assert cli.main(["-p", "hello", *selector, "--fork-session"]) == 1
    assert "cannot resume without an existing session" in capsys.readouterr().err


def test_cli_bare_resume_fork_without_runtime_fails_before_daemon_spawn(monkeypatch, capsys):
    import agt.cli as cli

    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: False)
    monkeypatch.setattr(cli, "_spawn_daemon", lambda *_args: pytest.fail("spawned daemon"))
    # Use a minimal config object so the test never reads the user's config.
    from types import SimpleNamespace

    monkeypatch.setattr(
        cli,
        "load_config",
        lambda *_args: SimpleNamespace(runtime=SimpleNamespace(socket_path="/tmp/agt.sock")),
    )
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    assert cli.main(["-p", "hello", "--resume", "", "--fork-session"]) == 1
    assert "cannot resume without an existing session" in capsys.readouterr().err


@pytest.mark.parametrize("reply", [None, [], {"sessions": "not-a-list"}, {"sessions": [None]}])
async def test_resume_rejects_malformed_session_list_response(reply, capsys):
    from argparse import Namespace

    from agt.cli import _resume_target

    class Client:
        async def request(self, method, _payload):
            assert method == "session.list"
            return reply

    args = Namespace(continue_session=False, resume_session="", workspace=None)
    assert await _resume_target(Client(), args) == 1
    assert "session.list returned an invalid response" in capsys.readouterr().err


async def test_resume_reports_session_list_ipc_failure(capsys):
    from argparse import Namespace

    from agt.cli import _resume_target

    class Client:
        async def request(self, method, _payload):
            assert method == "session.list"
            raise RuntimeError("session IPC failed")

    args = Namespace(continue_session=False, resume_session="", workspace=None)
    assert await _resume_target(Client(), args) == 1
    assert "session.list failed: session IPC failed" in capsys.readouterr().err


async def test_resume_without_argument_selects_newest_session():
    from argparse import Namespace

    from agt.cli import _resume_target

    class Client:
        async def request(self, method, _payload):
            assert method == "session.list"
            return {"sessions": [{"id": "newest"}, {"id": "older"}]}

    args = Namespace(continue_session=False, resume_session="", workspace=None)
    assert await _resume_target(Client(), args) == "newest"


async def test_bare_resume_selects_most_recent_session(runtime):
    from agt.cli import _resume_target, build_parser

    await runtime.sessions.create("older")
    newer = await runtime.sessions.create("newer")
    client = await _connected(runtime)
    try:
        args = build_parser().parse_args(["-p", "continue", "--resume"])
        assert await _resume_target(client, args) == newer["id"]
    finally:
        await client.close()


def test_cli_resume_without_source_does_not_spawn_daemon(monkeypatch, capsys, tmp_path):
    from types import SimpleNamespace

    import agt.cli as cli

    monkeypatch.setattr(cli, "load_config", lambda *_: SimpleNamespace(runtime=SimpleNamespace(socket_path=str(tmp_path / "sock"))))
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: True)
    monkeypatch.setattr(cli, "_client", lambda *_args: _NoSessionClient())
    monkeypatch.setattr(cli, "_spawn_daemon", lambda *_args: pytest.fail("spawned daemon"))
    assert cli.main(["-p", "hello", "--resume", "missing"]) == 1
    assert "no sessions to resume" in capsys.readouterr().err


class _NoSessionClient:
    async def connect(self, **_kwargs):
        pass

    async def request(self, method, _payload):
        assert method == "session.list"
        return {"sessions": []}

    async def close(self):
        pass


def test_cli_empty_prompt_validates_before_resume_preflight(monkeypatch, capsys):
    import agt.cli as cli

    monkeypatch.setattr(cli, "load_config", lambda *_: pytest.fail("runtime preflight ran"))
    assert cli.main(["-p", "", "--resume", "missing"]) == 2
    assert "needs a prompt" in capsys.readouterr().err


def test_cli_no_start_resume_diagnostic_names_no_start(monkeypatch, capsys, tmp_path):
    from types import SimpleNamespace

    import agt.cli as cli

    monkeypatch.setattr(cli, "load_config", lambda *_: SimpleNamespace(runtime=SimpleNamespace(socket_path=str(tmp_path / "sock"))))
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: False)
    monkeypatch.setattr(cli, "_spawn_daemon", lambda *_args: pytest.fail("spawned daemon"))
    assert cli.main(["-p", "hello", "--resume", "missing", "--no-start"]) == 1
    error = capsys.readouterr().err
    assert "no runtime" in error
    assert "--no-start was given" in error
    assert "cannot resume" in error


def test_cli_resume_preflight_reports_unexpected_error(monkeypatch, capsys, tmp_path):
    from types import SimpleNamespace

    import agt.cli as cli

    monkeypatch.setattr(cli, "load_config", lambda *_: SimpleNamespace(runtime=SimpleNamespace(socket_path=str(tmp_path / "sock"))))
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: True)

    async def fail_preflight(_config_path, _handler):
        raise RuntimeError("session listing failed")

    monkeypatch.setattr(cli, "_with_client", fail_preflight)
    assert cli.main(["-p", "hello", "--resume", "session"]) == 1
    assert "error: session listing failed" in capsys.readouterr().err


def test_cli_resume_preflight_preserves_socket_diagnostics(monkeypatch, capsys, tmp_path):
    from types import SimpleNamespace

    import agt.cli as cli

    monkeypatch.setattr(cli, "load_config", lambda *_: SimpleNamespace(runtime=SimpleNamespace(socket_path=str(tmp_path / "sock"))))
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: True)
    monkeypatch.setattr(cli, "_client", lambda *_args: _NoSessionClient())
    monkeypatch.setattr(_NoSessionClient, "connect", lambda self, **_kwargs: _raise_socket_error())
    assert cli.main(["-p", "hello", "--resume", "missing"]) == 1
    output = capsys.readouterr().err
    assert "socket preflight failed" in output
    assert "tried:" in output
    assert "hint: start the runtime" in output


def _raise_socket_error():
    raise OSError("socket preflight failed")



def test_cli_headless_reports_unexpected_handler_error(monkeypatch, capsys, tmp_path):
    from types import SimpleNamespace

    import agt.cli as cli

    monkeypatch.setattr(cli, "load_config", lambda *_: SimpleNamespace(runtime=SimpleNamespace(socket_path=str(tmp_path / "sock"))))
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: True)

    async def fail_handler(_config_path, _handler):
        raise RuntimeError("fork request failed")

    monkeypatch.setattr(cli, "_with_client", fail_handler)
    assert cli.main(["-p", "hello"]) == 1
    assert "error: fork request failed" in capsys.readouterr().err


def test_cli_resume_fork_trust_refusal_is_actionable(monkeypatch, capsys, tmp_path):
    from types import SimpleNamespace

    import agt.cli as cli
    from agt.exceptions import WorkspaceTrustRequiredError

    workspace = str(tmp_path / "revoked")
    monkeypatch.setattr(cli, "load_config", lambda *_: SimpleNamespace(runtime=SimpleNamespace(socket_path=str(tmp_path / "sock"))))
    monkeypatch.setattr(cli, "_endpoint", lambda _config: None)
    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: True)

    async def reject_fork(_config_path, handler):
        class Client:
            async def request(self, method, _payload):
                if method == "session.list":
                    return {"sessions": [{"id": "session"}]}
                if method == "workspace.list":
                    return {"workspaces": []}
                if method == "session.fork":
                    raise WorkspaceTrustRequiredError(
                        f"workspace requires trust: {workspace}",
                        details={"workspace_path": workspace},
                    )
                raise AssertionError(f"unexpected request {method}")

        return await handler(Client())

    monkeypatch.setattr(cli, "_with_client", reject_fork)
    assert cli.main(["-p", "hello", "--resume", "session", "--fork-session"]) == 1
    message = capsys.readouterr().err
    assert "WORKSPACE_TRUST_REQUIRED" in message
    assert f"workspace: {workspace}" in message
    assert "accept the trust prompt" in message


def test_cli_headless_trust_refusal_is_actionable_and_does_not_trust(
    monkeypatch, capsys, tmp_path
):
    import agt.cli as cli
    from agt.exceptions import WorkspaceTrustRequiredError

    workspace = str(tmp_path / "untrusted-headless")
    (tmp_path / "untrusted-headless").mkdir()
    monkeypatch.setattr(cli, "_runtime_alive", lambda *_args: True)
    def reject_trust(*_args):
        raise WorkspaceTrustRequiredError(
            f"workspace requires trust: {workspace}",
            details={"workspace_path": workspace},
        )

    monkeypatch.setattr(cli, "_with_client", reject_trust)
    assert cli.main(["-p", "hello", "--workspace", workspace]) == 1
    message = capsys.readouterr().err
    assert "WORKSPACE_TRUST_REQUIRED" in message
    assert f"workspace: {workspace}" in message
    assert "accept the trust prompt" in message


async def _run_handler(runtime, handler):
    client = await _connected(runtime)
    try:
        return await handler(client)
    finally:
        await client.close()


@pytest.mark.parametrize(
    "reply",
    [
        None,
        [],
        {"workspaces": "not-a-list"},
        {"workspaces": [None]},
        {"workspaces": [{"id": "w", "path": "   "}]},
        {"workspaces": [{"path": "/missing-id"}]},
        {"workspaces": [{"id": " w ", "path": "/one"}]},
        {"workspaces": [{"id": "w", "path": "/one"}, {"id": "w", "path": "/two"}]},
    ],
)
async def test_resume_rejects_malformed_workspace_list_response(reply, capsys):
    from argparse import Namespace

    from agt.cli import _resume_target

    class Client:
        async def request(self, method, _payload):
            if method == "session.list":
                return {"sessions": [{"id": "session"}]}
            assert method == "workspace.list"
            return reply

    args = Namespace(continue_session=True, resume_session=None, workspace=None)
    assert await _resume_target(Client(), args) == 1
    assert "workspace.list returned an invalid response" in capsys.readouterr().err


async def test_resume_surfaces_workspace_list_ipc_failure(capsys):
    from argparse import Namespace

    from agt.cli import _resume_target

    class Client:
        async def request(self, method, _payload):
            if method == "session.list":
                return {"sessions": [{"id": "session"}]}
            assert method == "workspace.list"
            raise RuntimeError("workspace IPC failed")

    args = Namespace(continue_session=True, resume_session=None, workspace=None)
    assert await _resume_target(Client(), args) == 1
    assert "workspace.list failed: workspace IPC failed" in capsys.readouterr().err


async def test_resume_reports_workspace_list_request_error(capsys):
    from argparse import Namespace

    from agt.cli import _resume_target

    class Client:
        async def request(self, method, _payload):
            if method == "session.list":
                return {"sessions": [{"id": "s"}]}
            raise RuntimeError("workspace lookup failed")

    args = Namespace(continue_session=True, resume_session=None, workspace=None)
    assert await _resume_target(Client(), args) == 1
    assert "workspace lookup failed" in capsys.readouterr().err
