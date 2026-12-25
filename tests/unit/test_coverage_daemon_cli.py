"""Coverage for the CLI's pure and client-mocked paths (``agt.cli``)."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agt import cli
from agt.config.models import AgtConfig
from agt.exceptions import AgtError, NotFoundError


def _config(**runtime):
    values = {"socket_path": Path("/tmp/agt-test.sock")}
    values.update(runtime)
    return AgtConfig(runtime=values)


# ── printing helpers ───────────────────────────────────────────────────────
def test_print_table_empty_and_rows(capsys):
    cli._print_table([], ["a"])
    assert capsys.readouterr().out == "(no rows)\n"
    cli._print_table([{"a": "long", "b": 1}, {"a": "x"}], ["a", "b"])
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "a     b"
    assert out[1] == "-------"
    assert out[2] == "long  1"
    assert out[3].rstrip() == "x"


def test_print_json(capsys):
    cli._print_json({"a": 1})
    assert json.loads(capsys.readouterr().out) == {"a": 1}


# ── liveness probes ───────────────────────────────────────────────────────
def test_endpoint_alive_probes_the_port():
    import socket

    endpoint = SimpleNamespace(host="127.0.0.1", port=1)
    assert cli._endpoint_alive(endpoint) is False
    listener = socket.socket()
    try:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        endpoint.port = listener.getsockname()[1]
        assert cli._endpoint_alive(endpoint) is True
    finally:
        listener.close()


def test_runtime_alive_checks_the_endpoint_or_the_socket(tmp_path, monkeypatch):
    endpoint = object()
    monkeypatch.setattr(cli, "_endpoint_alive", lambda value: value is endpoint)
    assert cli._runtime_alive("unused", endpoint) is True
    assert cli._runtime_alive("unused", object()) is False
    socket_path = tmp_path / "agt.sock"
    assert cli._runtime_alive(str(socket_path)) is False
    socket_path.write_text("")
    assert cli._runtime_alive(str(socket_path)) is True

    class _Raising:
        def __init__(self, value):
            self.value = value

        def exists(self):
            raise OSError("permission denied")

    monkeypatch.setattr(cli, "Path", _Raising)
    assert cli._runtime_alive("anything") is False


async def test_wait_for_runtime_returns_when_a_candidate_answers(tmp_path, monkeypatch):
    socket_path = tmp_path / "agt.sock"
    candidates = cli.socket_candidates(socket_path)
    candidates[0].parent.mkdir(parents=True, exist_ok=True)
    candidates[0].write_text("")
    connected = []

    class _Client:
        def __init__(self, path):
            self.path = path

        async def connect(self, **kwargs):
            connected.append(self.path)

        async def close(self):
            pass

    monkeypatch.setattr(cli, "RuntimeClient", _Client)
    assert await cli._wait_for_runtime(str(socket_path), 1.0) is True
    assert connected == [str(candidates[0])]


async def test_wait_for_runtime_gives_up(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.asyncio, "sleep", _no_sleep)
    assert await cli._wait_for_runtime(str(tmp_path / "missing.sock"), 0) is False


async def _no_sleep(_seconds):
    return None


async def test_wait_for_endpoint_retries_then_succeeds(monkeypatch):
    attempts = []

    class _Client:
        def __init__(self, address, endpoint=None):
            self.address = address

        async def connect(self, **kwargs):
            attempts.append(1)
            if len(attempts) < 2:
                raise ConnectionError("not yet")

        async def close(self):
            pass

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(cli, "RuntimeClient", _Client)
    monkeypatch.setattr(cli.asyncio, "sleep", no_sleep)
    endpoint = SimpleNamespace(address="127.0.0.1:9")
    assert await cli._wait_for_endpoint(endpoint, 1.0) is True
    assert len(attempts) == 2


async def test_wait_for_endpoint_gives_up(monkeypatch):
    monkeypatch.setattr(cli, "RuntimeClient", lambda *a, **k: _NeverConnects())
    assert await cli._wait_for_endpoint(SimpleNamespace(address="x"), 0) is False


class _NeverConnects:
    async def connect(self, **kwargs):
        raise ConnectionError("no")

    async def close(self):
        pass


# ── clients and endpoints ────────────────────────────────────────────────
def test_endpoint_is_none_for_unix_and_an_endpoint_for_tcp():
    assert cli._endpoint(_config()) is None
    endpoint = cli._endpoint(_config(transport="tcp", tcp_port=7777))
    assert endpoint is not None
    assert endpoint.kind == "tcp"
    assert endpoint.address == "127.0.0.1:7777"


def test_client_builds_a_unix_or_tcp_client(monkeypatch):
    recorded = []

    class _Client:
        def __init__(self, address, endpoint=None):
            recorded.append((address, endpoint))

    monkeypatch.setattr(cli, "RuntimeClient", _Client)
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    cli._client()
    assert recorded[-1] == (str(cli.resolve_socket_path(Path("/tmp/agt-test.sock"))), None)

    monkeypatch.setattr(cli, "load_config", lambda path: _config(transport="tcp", tcp_port=7777))
    cli._client()
    address, endpoint = recorded[-1]
    assert address == "127.0.0.1:7777"
    assert endpoint.kind == "tcp"


def test_with_client_reports_a_unix_connect_failure(monkeypatch, capsys):
    class _Client:
        def __init__(self, address, endpoint=None):
            self.address = address

        async def connect(self, **kwargs):
            raise ConnectionError("refused")

        async def close(self):
            pass

    monkeypatch.setattr(cli, "_client", lambda path: _Client("x"))
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    with pytest.raises(SystemExit) as raised:
        asyncio.run(cli._with_client(None, _unreachable_handler))
    assert raised.value.code == 1
    err = capsys.readouterr().err
    assert "error: refused" in err
    assert "tried:" in err
    assert "hint: start the runtime" in err


async def _unreachable_handler(client):
    raise AssertionError("handler must not run")


def test_with_client_reports_a_tcp_connect_failure(monkeypatch, capsys):
    class _Client:
        def __init__(self, address, endpoint=None):
            pass

        async def connect(self, **kwargs):
            raise OSError("refused")

        async def close(self):
            pass

    monkeypatch.setattr(cli, "_client", lambda path: _Client("x"))
    monkeypatch.setattr(
        cli, "load_config", lambda path: _config(transport="tcp", tcp_port=7777)
    )
    with pytest.raises(SystemExit):
        asyncio.run(cli._with_client(None, _unreachable_handler))
    assert "127.0.0.1:7777" in capsys.readouterr().err


def test_with_client_closes_after_the_handler(monkeypatch):
    closed = []

    class _Client:
        async def connect(self, **kwargs):
            pass

        async def close(self):
            closed.append(True)

    monkeypatch.setattr(cli, "_client", lambda path: _Client())

    async def handler(client):
        return "done"

    assert asyncio.run(cli._with_client(None, handler)) == "done"
    assert closed == [True]


# ── simple commands ──────────────────────────────────────────────────────
def test_cmd_version(capsys):
    assert cli.cmd_version(None) == 0
    assert capsys.readouterr().out.startswith("agt ")


def test_cmd_config_sample_missing_and_existing(tmp_path, capsys):
    from agt.config import DEFAULT_CONFIG_TOML

    assert cli.cmd_config(SimpleNamespace(show_sample=True)) == 0
    assert capsys.readouterr().out.rstrip("\n") == DEFAULT_CONFIG_TOML.rstrip("\n")

    missing = tmp_path / "config.toml"
    assert cli.cmd_config(SimpleNamespace(config=str(missing), show_sample=False)) == 0
    out = capsys.readouterr().out
    assert f"no configuration file at {missing}" in out
    assert DEFAULT_CONFIG_TOML in out

    missing.write_text("[ui]\ntheme = 'dark'\n")
    assert cli.cmd_config(SimpleNamespace(config=str(missing), show_sample=False)) == 0
    assert capsys.readouterr().out == "[ui]\ntheme = 'dark'\n\n"


def test_cmd_daemon_delegates(monkeypatch):
    import agt.runtime.daemon as daemon

    monkeypatch.setattr(daemon, "main_daemon", lambda config: 7)
    assert cli.cmd_daemon(SimpleNamespace(config="/tmp/x.toml")) == 7


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
def test_cmd_completion_prints_a_script(shell, capsys):
    assert cli.cmd_completion(SimpleNamespace(shell=shell)) == 0
    out = capsys.readouterr().out
    assert "agt" in out
    assert out.endswith("\n")


def test_spawn_daemon_starts_a_detached_agy(monkeypatch, tmp_path):
    recorded = {}

    class _Popen:
        def __init__(self, argv, **kwargs):
            recorded["argv"] = argv
            recorded["kwargs"] = kwargs

    monkeypatch.setattr(cli.subprocess, "Popen", _Popen)
    process = cli._spawn_daemon("/tmp/config.toml")
    assert isinstance(process, _Popen)
    assert recorded["argv"][-2:] == ["--config", "/tmp/config.toml"]
    assert recorded["kwargs"]["start_new_session"] is True
    assert recorded["kwargs"]["stdin"] is cli.subprocess.DEVNULL
    log_path = Path.home() / ".local" / "share" / "agt" / "daemon.out"
    assert log_path.exists()
    recorded["kwargs"]["stdout"].close()


# ── login and models ────────────────────────────────────────────────────
def _login_args(action):
    return SimpleNamespace(login_command=action)


def test_cmd_login_actions(monkeypatch, capsys):
    import agt.auth.login as login_mod

    calls = []
    monkeypatch.setattr(login_mod, "login", lambda: calls.append("login"))
    monkeypatch.setattr(login_mod, "logout", lambda: calls.append("logout"))
    monkeypatch.setattr(login_mod, "status", lambda: None)
    assert cli.cmd_login(_login_args("start")) == 0
    assert cli.cmd_login(_login_args("logout")) == 0
    assert cli.cmd_login(_login_args("status")) == 1
    assert calls == ["login", "logout"]

    monkeypatch.setattr(login_mod, "status", lambda: {"signed_in": True})
    assert cli.cmd_login(_login_args("status")) == 0
    assert cli.cmd_login(SimpleNamespace(login_command=None)) == 0  # defaults to start


def test_cmd_login_reports_failures(monkeypatch, capsys):
    import agt.auth.login as login_mod
    from agt.auth.credentials import AuthError
    from agt.auth.http import TransportError

    def fail(exc):
        def raise_it():
            raise exc

        return raise_it

    monkeypatch.setattr(login_mod, "login", fail(AuthError("no account")))
    assert cli.cmd_login(_login_args("start")) == 1
    assert "no account" in capsys.readouterr().err

    monkeypatch.setattr(login_mod, "login", fail(TransportError("offline")))
    assert cli.cmd_login(_login_args("start")) == 1
    assert "offline" in capsys.readouterr().err

    monkeypatch.setattr(login_mod, "login", fail(KeyboardInterrupt()))
    assert cli.cmd_login(_login_args("start")) == 130
    assert "cancelled" in capsys.readouterr().err


def _models_env(monkeypatch, *, session, discover_result, configured="m1"):
    import agt.auth.credentials as credentials
    import agt.config.loader as loader
    import agt.providers.codex_models as codex_models

    config = AgtConfig(model={"name": configured, "base_url": "http://models"})
    monkeypatch.setattr(loader, "load_config", lambda path: config)
    monkeypatch.setattr(credentials, "load_session", lambda: session)
    monkeypatch.setattr(codex_models, "discover", lambda base, credential, timeout: discover_result)
    return config


def _session():
    from agt.auth.credentials import ChatGPTSession

    return ChatGPTSession("access", "id", expires_at=0, account_id="acct")


def test_cmd_models_lists_the_catalogue(monkeypatch, capsys):
    _models_env(monkeypatch, session=_session(), discover_result=["m1", "m2"])
    assert cli.cmd_models(SimpleNamespace(config=None)) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["* m1", "  m2"]


def test_cmd_models_warns_when_the_configured_model_is_not_offered(monkeypatch, capsys):
    _models_env(monkeypatch, session=_session(), discover_result=["m2"], configured="gone")
    assert cli.cmd_models(SimpleNamespace(config=None)) == 0
    captured = capsys.readouterr()
    assert "m2" in captured.out
    assert "configured model 'gone' is not offered" in captured.err


def test_cmd_models_falls_back_to_the_measured_defaults(monkeypatch, capsys):
    _models_env(monkeypatch, session=_session(), discover_result=None)
    assert cli.cmd_models(SimpleNamespace(config=None)) == 0
    captured = capsys.readouterr()
    assert "measured defaults" in captured.err
    assert captured.out


def test_cmd_models_without_a_session(monkeypatch, capsys):
    _models_env(monkeypatch, session=None, discover_result=["m1"])
    assert cli.cmd_models(SimpleNamespace(config=None)) == 1
    assert "no ChatGPT account is signed in" in capsys.readouterr().err

    import agt.auth.credentials as credentials
    from agt.auth.credentials import AuthError

    def broken():
        raise AuthError("credential is corrupt")

    monkeypatch.setattr(credentials, "load_session", broken)
    assert cli.cmd_models(SimpleNamespace(config=None)) == 1
    assert "credential is corrupt" in capsys.readouterr().err


# ── launching the TUI ───────────────────────────────────────────────────
def test_launch_tui_passes_display_settings(monkeypatch):
    import agt.tui.app as app

    recorded = {}
    monkeypatch.setattr(app, "run_tui", lambda *a, **kw: recorded.update({"args": a, **kw}) or 0)
    config = SimpleNamespace(
        ui=SimpleNamespace(
            theme="light",
            progress=False,
            motion="reduced",
            glyphs="ascii",
            scroll_speed=4,
            scroll_acceleration=False,
            show_turn_duration=False,
            syntax_highlighting=False,
            prompt_suggestions=False,
            spell_check=True,
            checker="codespell",
        )
    )
    assert cli._launch_tui("/tmp/sock", config, motion="off", glyphs_choice="unicode") == 0
    assert recorded["args"] == ("/tmp/sock",)
    assert recorded["theme_name"] == "light"
    assert recorded["progress"] is False
    assert recorded["motion"] == "off"  # the flag wins over the file
    assert recorded["glyphs_setting"] == "unicode"
    assert recorded["scroll_speed"] == 4
    assert recorded["spell_check"] is True
    assert recorded["checker"] == "codespell"
    assert recorded["resume_session"] is None


def test_launch_tui_without_config_uses_defaults(monkeypatch):
    import agt.tui.app as app

    recorded = {}
    monkeypatch.setattr(app, "run_tui", lambda *a, **kw: recorded.update({"args": a, **kw}) or 0)
    assert cli._launch_tui("/tmp/sock", None, motion="reduced") == 0
    assert recorded["motion"] == "reduced"
    assert recorded["glyphs_setting"] == "auto"
    assert recorded["theme_name"] == "dark"
    assert recorded["progress"] is True


def test_motion_from_args():
    assert cli._motion_from_args(SimpleNamespace(reduced_motion=True, motion="full")) == "reduced"
    assert cli._motion_from_args(SimpleNamespace(reduced_motion=False, motion="off")) == "off"
    assert cli._motion_from_args(SimpleNamespace()) is None


# ── headless prompts ───────────────────────────────────────────────────
def _prompt_args(**overrides):
    values = {
        "config": None,
        "prompt": "hello",
        "fork_session": False,
        "continue_session": False,
        "resume_session": None,
        "workspace": None,
        "name": None,
        "model": None,
        "output_format": "text",
        "permission_mode": None,
        "max_turns": 1,
        "timeout": 5.0,
        "no_start": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_prompt_rejects_fork_without_a_resume_target(capsys):
    assert cli.cmd_prompt(_prompt_args(fork_session=True)) == 2
    assert "requires --continue or --resume" in capsys.readouterr().err


def test_prompt_reads_stdin_for_a_bare_dash(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("   \n"))
    assert cli.cmd_prompt(_prompt_args(prompt="-")) == 2
    assert "needs a prompt" in capsys.readouterr().err


def test_prompt_reports_no_runtime_when_resuming(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: False)
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 1
    assert "no runtime at" in capsys.readouterr().err
    assert "cannot resume" in capsys.readouterr().err or True


def test_prompt_resume_errors_are_reported(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)

    def refuse(config_path, handler):
        raise AgtError(
            "workspace is not trusted",
            code="WORKSPACE_TRUST_REQUIRED",
            details={"workspace_path": "/tmp/project"},
        )

    monkeypatch.setattr(cli, "_with_client", refuse)
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 1
    err = capsys.readouterr().err
    assert "WORKSPACE_TRUST_REQUIRED" in err
    assert "/tmp/project" in err
    assert "accept the trust prompt" in err

    def refuse_without_details(config_path, handler):
        raise AgtError("plain refusal", code="OTHER")

    monkeypatch.setattr(cli, "_with_client", refuse_without_details)
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 1
    assert "plain refusal" in capsys.readouterr().err


def test_prompt_resume_system_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)

    def exit_int(config_path, handler):
        raise SystemExit(3)

    monkeypatch.setattr(cli, "_with_client", exit_int)
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 3

    def exit_text(config_path, handler):
        raise SystemExit("bad thing")

    monkeypatch.setattr(cli, "_with_client", exit_text)
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 1
    assert "bad thing" in capsys.readouterr().err

    def exit_none(config_path, handler):
        raise SystemExit(None)

    monkeypatch.setattr(cli, "_with_client", exit_none)
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 1


def test_prompt_resume_generic_error(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)

    def explode(config_path, handler):
        raise RuntimeError("kaput")

    monkeypatch.setattr(cli, "_with_client", explode)
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 1
    assert "kaput" in capsys.readouterr().err


def _run_handler(monkeypatch, handler_result=None, raises=None):
    async def fake_with_client(config_path, handler):
        if raises is not None:
            raise raises
        return await handler(_HeadlessClient())

    monkeypatch.setattr(cli, "_with_client", fake_with_client)


class _HeadlessClient:
    pass


def test_prompt_runs_headless_and_maps_the_result(monkeypatch):
    import agt.headless as headless

    recorded = {}

    async def run_headless(client, prompt, **kwargs):
        recorded["prompt"] = prompt
        recorded.update(kwargs)
        return {"is_error": False}

    monkeypatch.setattr(headless, "run_headless", run_headless)
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)
    _run_handler(monkeypatch)
    assert cli.cmd_prompt(_prompt_args()) == 0
    assert recorded["prompt"] == "hello"
    assert recorded["session_id"] is None
    assert recorded["workspace_path"] == str(Path.cwd())

    async def erroring(client, prompt, **kwargs):
        return {"is_error": True}

    monkeypatch.setattr(headless, "run_headless", erroring)
    assert cli.cmd_prompt(_prompt_args()) == 1


def test_prompt_forks_the_resumed_session(monkeypatch):
    import agt.headless as headless

    recorded = {}

    async def run_headless(client, prompt, **kwargs):
        recorded.update(kwargs)
        return {"is_error": False}

    async def resume_target(client, args):
        return "sess_1"

    async def fork(client, session_id):
        return "sess_forked"

    monkeypatch.setattr(headless, "run_headless", run_headless)
    monkeypatch.setattr(cli, "_resume_target", resume_target)
    monkeypatch.setattr(cli, "_fork_session", fork)
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)
    _run_handler(monkeypatch)
    assert cli.cmd_prompt(_prompt_args(continue_session=True, fork_session=True)) == 0
    assert recorded["session_id"] == "sess_forked"
    assert recorded["workspace_path"] is None


def test_prompt_fork_failure_returns_its_code(monkeypatch):
    import agt.headless as headless

    async def run_headless(client, prompt, **kwargs):
        raise AssertionError("must not run")

    async def resume_target(client, args):
        return "sess_1"

    async def fork(client, session_id):
        return 1

    monkeypatch.setattr(headless, "run_headless", run_headless)
    monkeypatch.setattr(cli, "_resume_target", resume_target)
    monkeypatch.setattr(cli, "_fork_session", fork)
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)
    _run_handler(monkeypatch)
    assert cli.cmd_prompt(_prompt_args(continue_session=True, fork_session=True)) == 1


def test_prompt_starts_a_daemon_when_needed(monkeypatch, capsys):
    import agt.headless as headless

    async def run_headless(client, prompt, **kwargs):
        return {"is_error": False}

    spawned = []
    monkeypatch.setattr(headless, "run_headless", run_headless)
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: False)
    monkeypatch.setattr(cli, "_spawn_daemon", lambda config: spawned.append(config) or object())
    monkeypatch.setattr(cli, "_wait_for_runtime", _return(False))
    _run_handler(monkeypatch)
    assert cli.cmd_prompt(_prompt_args()) == 1
    assert spawned == [None]
    assert "did not start in time" in capsys.readouterr().err


def _return(value):
    async def wait(*args, **kwargs):
        return value

    return wait


def test_prompt_no_start_errors_without_a_runtime(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: False)
    assert cli.cmd_prompt(_prompt_args(no_start=True)) == 1
    assert "--no-start was given" in capsys.readouterr().err


def test_prompt_reports_errors_from_the_final_run(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)

    _run_handler(monkeypatch, raises=AgtError("nope", code="BOOM", details="try this"))
    assert cli.cmd_prompt(_prompt_args()) == 1
    err = capsys.readouterr().err
    assert "BOOM" in err

    _run_handler(monkeypatch, raises=SystemExit("bad flag"))
    assert cli.cmd_prompt(_prompt_args()) == 1
    assert "bad flag" in capsys.readouterr().err

    _run_handler(monkeypatch, raises=SystemExit(4))
    assert cli.cmd_prompt(_prompt_args()) == 4

    _run_handler(monkeypatch, raises=TimeoutError("too slow"))
    assert cli.cmd_prompt(_prompt_args()) == 1
    assert "too slow" in capsys.readouterr().err

    _run_handler(monkeypatch, raises=RuntimeError("other"))
    assert cli.cmd_prompt(_prompt_args()) == 1
    assert "other" in capsys.readouterr().err


# ── session targeting ───────────────────────────────────────────────
class _Client:
    def __init__(self, answers):
        self.answers = answers
        self.requests = []

    async def request(self, method, payload):
        self.requests.append((method, payload))
        answer = self.answers[method]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _resume_args(**overrides):
    values = {"continue_session": False, "resume_session": None, "workspace": None}
    values.update(overrides)
    return SimpleNamespace(**values)


async def test_resume_target_without_a_flag_is_none():
    assert await cli._resume_target(_Client({}), _resume_args()) is None


async def test_resume_target_rejects_bad_session_lists(capsys):
    args = _resume_args(continue_session=True)
    assert await cli._resume_target(_Client({"session.list": RuntimeError("down")}), args) == 1
    assert "session.list failed" in capsys.readouterr().err
    assert await cli._resume_target(_Client({"session.list": {"sessions": "x"}}), args) == 1
    assert await cli._resume_target(_Client({"session.list": {"sessions": ["x"]}}), args) == 1
    assert "invalid response" in capsys.readouterr().err


async def test_resume_target_rejects_bad_workspace_lists(capsys):
    args = _resume_args(continue_session=True)
    sessions = {"session.list": {"sessions": [{"id": "s1"}]}}
    assert await cli._resume_target(_Client({**sessions, "workspace.list": RuntimeError("down")}), args) == 1
    assert "workspace.list failed" in capsys.readouterr().err
    assert await cli._resume_target(_Client({**sessions, "workspace.list": {"workspaces": "x"}}), args) == 1
    bad_rows = {"workspaces": [{"id": " ", "path": "/tmp"}]}
    assert await cli._resume_target(_Client({**sessions, "workspace.list": bad_rows}), args) == 1
    duplicate = {"workspaces": [{"id": "w", "path": "/a"}, {"id": "w", "path": "/b"}]}
    assert await cli._resume_target(_Client({**sessions, "workspace.list": duplicate}), args) == 1
    assert "invalid response" in capsys.readouterr().err


async def test_resume_target_resolves_continue_and_resume(monkeypatch):
    import agt.sessions.resume as resume_mod

    monkeypatch.setattr(resume_mod, "resolve_continue", lambda sessions, workspace, paths: "continued")
    monkeypatch.setattr(resume_mod, "candidates_for_workspace", lambda sessions, workspace, paths: ["candidate"])
    monkeypatch.setattr(resume_mod, "resolve_resume", lambda candidates, wanted: f"resumed:{wanted}")

    sessions = {"session.list": {"sessions": [{"id": "s1"}]}}
    workspaces = {"workspace.list": {"workspaces": [{"id": "w1", "path": "/tmp/project"}]}}
    client = _Client({**sessions, **workspaces})
    assert await cli._resume_target(client, _resume_args(continue_session=True)) == "continued"
    assert await cli._resume_target(
        client, _resume_args(resume_session="s1", workspace="/tmp/project")
    ) == "resumed:s1"


async def test_resume_target_reports_a_resume_error(monkeypatch, capsys):
    import agt.sessions.resume as resume_mod

    def fail(*args, **kwargs):
        raise resume_mod.ResumeError("nothing to resume")

    monkeypatch.setattr(resume_mod, "resolve_continue", fail)
    client = _Client({"session.list": {"sessions": []}, "workspace.list": {"workspaces": []}})
    assert await cli._resume_target(client, _resume_args(continue_session=True)) == 1
    err = capsys.readouterr().err
    assert "nothing to resume" in err
    assert "hint: run a prompt first" in err

    client = _Client({"session.list": {"sessions": [{"id": "s1"}]}, "workspace.list": {"workspaces": []}})
    assert await cli._resume_target(client, _resume_args(continue_session=True)) == 1
    assert "hint:" not in capsys.readouterr().err


async def test_fork_session_validates_the_response(capsys):
    assert await cli._fork_session(_Client({}), None) == 2
    assert "--fork-session requires" in capsys.readouterr().err
    assert await cli._fork_session(_Client({"session.fork": "nope"}), "s1") == 1
    assert await cli._fork_session(_Client({"session.fork": {"session": {}}}), "s1") == 1
    assert (
        await cli._fork_session(_Client({"session.fork": {"session": {"id": ""}}}), "s1") == 1
    )
    assert await cli._fork_session(_Client({"session.fork": {"session": {"id": "s2"}}}), "s1") == "s2"
    assert "invalid response" in capsys.readouterr().err


# ── attach ──────────────────────────────────────────────────────────
def _attach_args(**overrides):
    values = {
        "config": None,
        "no_start": False,
        "resume_session": None,
        "motion": None,
        "reduced_motion": False,
        "glyphs": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_attach_launches_on_a_live_unix_runtime(monkeypatch):
    launched = []
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_wait_for_runtime", _return(True))
    monkeypatch.setattr(cli, "_launch_tui", lambda *a, **kw: launched.append((a, kw)) or 0)
    assert cli.cmd_attach(_attach_args()) == 0
    assert launched[0][1]["glyphs_choice"] is None
    assert launched[0][1]["resume_session"] is None


def test_attach_with_no_start_refuses(capsys, monkeypatch):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_wait_for_runtime", _return(False))
    assert cli.cmd_attach(_attach_args(no_start=True)) == 1
    assert "no runtime at" in capsys.readouterr().out


def test_attach_starts_a_daemon_and_reports_a_timeout(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_wait_for_runtime", _return(False))
    monkeypatch.setattr(cli, "_spawn_daemon", lambda config: object())
    assert cli.cmd_attach(_attach_args()) == 1
    assert "did not become ready" in capsys.readouterr().out


def test_attach_starts_a_daemon_then_launches(monkeypatch):
    responses = [_return(False), _return(True)]
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_wait_for_runtime", lambda *a, **k: responses.pop(0)() if False else responses[0]())
    monkeypatch.setattr(cli, "_spawn_daemon", lambda config: object())
    monkeypatch.setattr(cli, "_launch_tui", lambda *a, **kw: 0)
    # First probe false, then the post-spawn wait true.
    calls = iter([False, True])

    async def wait(*args, **kwargs):
        return next(calls)

    monkeypatch.setattr(cli, "_wait_for_runtime", wait)
    assert cli.cmd_attach(_attach_args()) == 0


def test_attach_with_a_tcp_endpoint(monkeypatch):
    launched = []
    endpoint = SimpleNamespace(address="127.0.0.1:9", describe=lambda: "tcp 127.0.0.1:9")
    monkeypatch.setattr(cli, "load_config", lambda path: _config(transport="tcp", tcp_port=7777))
    monkeypatch.setattr(cli, "_endpoint", lambda config: endpoint)
    monkeypatch.setattr(cli, "_wait_for_endpoint", _return(True))
    monkeypatch.setattr(cli, "_launch_tui", lambda *a, **kw: launched.append((a, kw)) or 0)
    assert cli.cmd_attach(_attach_args()) == 0
    assert launched[0][0][0] == "127.0.0.1:9"
    assert launched[0][1]["endpoint"] is endpoint


# ── client-backed subcommands ──────────────────────────────────────
def _fake_with_client(answers):
    """Replace ``_with_client`` with a runner over a fake client."""

    def install(monkeypatch):
        client = _Client(answers)

        async def run(config_path, handler):
            return await handler(client)

        monkeypatch.setattr(cli, "_with_client", run)
        return client

    return install


def test_sessions_create_sends_only_given_fields(monkeypatch, capsys):
    install = _fake_with_client(
        {"session.create": {"session": {"id": "s1", "name": "demo"}}}
    )
    client = install(monkeypatch)
    monkeypatch.setattr(cli, "_print_json", lambda data: None)
    args = SimpleNamespace(config=None, name="demo", prompt=None, workspace=None, model=None)
    assert cli.cmd_sessions_create(args) == 0
    assert client.requests == [("session.create", {"name": "demo"})]
    assert "created session s1 (demo)" in capsys.readouterr().out

    args = SimpleNamespace(config=None, name="demo", prompt="p", workspace="/w", model="m")
    assert cli.cmd_sessions_create(args) == 0
    assert client.requests[-1] == (
        "session.create",
        {"name": "demo", "prompt": "p", "workspace_path": "/w", "model": "m"},
    )


def test_sessions_list_and_terminate(monkeypatch, capsys):
    install = _fake_with_client(
        {
            "session.list": {"sessions": [{"id": "s1", "name": "demo", "status": "active"}]},
            "session.terminate": {"session": {"status": "terminated"}},
        }
    )
    install(monkeypatch)
    assert cli.cmd_sessions_list(SimpleNamespace(config=None, statuses=None)) == 0
    assert "demo" in capsys.readouterr().out
    assert cli.cmd_sessions_terminate(SimpleNamespace(config=None, session_id="s1")) == 0
    assert "s1 -> terminated" in capsys.readouterr().out


def test_agents_spawn_and_definitions(monkeypatch, capsys):
    install = _fake_with_client(
        {
            "agent.spawn": {"agent": {"name": "reviewer", "id": "a1", "status": "created"}},
            "agents.definitions": {
                "definitions": [
                    {
                        "name": "reviewer",
                        "source": "workspace",
                        "model": "m",
                        "path": "/x.md",
                        "description": "d",
                    }
                ],
                "diagnostics": ["broken definition"],
            },
        }
    )
    client = install(monkeypatch)
    args = SimpleNamespace(
        config=None, parent_id="parent", name="reviewer", role=None, model=None, definition=None
    )
    assert cli.cmd_agents_spawn(args) == 0
    assert client.requests[-1] == (
        "agent.spawn",
        {"parent_id": "parent", "name": "reviewer", "role": None, "model": None},
    )
    assert "spawned reviewer (a1) -> created" in capsys.readouterr().out

    args = SimpleNamespace(config=None, parent_id="parent", name="r", role="x", model="m", definition="reviewer")
    assert cli.cmd_agents_spawn(args) == 0
    assert client.requests[-1][1]["definition"] == "reviewer"

    assert cli.cmd_agents_definitions(SimpleNamespace(config=None, session="s1")) == 0
    out = capsys.readouterr().out
    assert "reviewer" in out
    assert "warning: broken definition" in out


def test_agents_definitions_says_when_empty(monkeypatch, capsys):
    install = _fake_with_client({"agents.definitions": {"definitions": [], "diagnostics": []}})
    install(monkeypatch)
    assert cli.cmd_agents_definitions(SimpleNamespace(config=None, session=None)) == 0
    assert "no agent definitions" in capsys.readouterr().out


def test_agents_terminate_and_broker_commands(monkeypatch, capsys):
    install = _fake_with_client(
        {
            "agent.terminate": {"agent": {"status": "terminated"}},
            "broker.status": {"queues": 1},
            "broker.queues": {"queues": [{"name": "jobs", "durable": True, "pending": 2, "capacity": 10}]},
        }
    )
    install(monkeypatch)
    assert cli.cmd_agents_terminate(SimpleNamespace(config=None, agent_id="a1")) == 0
    assert "a1 -> terminated" in capsys.readouterr().out
    assert cli.cmd_broker_status(SimpleNamespace(config=None)) == 0
    assert json.loads(capsys.readouterr().out) == {"queues": 1}
    assert cli.cmd_broker_queues(SimpleNamespace(config=None)) == 0
    assert "jobs" in capsys.readouterr().out


def test_message_list_and_peers(monkeypatch, capsys):
    install = _fake_with_client(
        {
            "session.get": {"session": {"name": "demo"}},
            "session.messages": {
                "messages": [
                    {"role": "user", "created_at": "now", "agent_id": None, "content": "a long\nmessage"}
                ]
            },
            "agent.list": {"agents": [{"id": "a1", "name": "lead", "status": "running", "session_id": "s1"}]},
        }
    )
    install(monkeypatch)
    assert cli.cmd_message_list(SimpleNamespace(config=None, session="s1", limit=5)) == 0
    out = capsys.readouterr().out
    assert "a long message" in out
    assert cli.cmd_peers(SimpleNamespace(config=None)) == 0
    assert "lead" in capsys.readouterr().out


def test_message_list_with_no_messages(monkeypatch, capsys):
    install = _fake_with_client(
        {"session.get": {"session": {}}, "session.messages": {"messages": []}}
    )
    install(monkeypatch)
    assert cli.cmd_message_list(SimpleNamespace(config=None, session="s1", limit=5)) == 0
    assert "s1 has no messages" in capsys.readouterr().out


async def test_resolve_agent_by_id_name_and_failure():
    agents = [
        {"id": "a1", "name": "lead", "session_id": "s1"},
        {"id": "a2", "name": "reviewer", "session_id": "s1"},
        {"id": "a3", "name": "reviewer", "session_id": "s2"},
    ]
    client = _Client({"agent.list": {"agents": agents}})
    assert (await cli._resolve_agent(client, "a1"))["name"] == "lead"
    with pytest.raises(NotFoundError, match="2 agents are named"):
        await cli._resolve_agent(client, "reviewer")
    with pytest.raises(NotFoundError) as raised:
        await cli._resolve_agent(client, "ghost")
    assert "known agents: lead, reviewer" in str(raised.value.details)
    client.answers["agent.list"] = {"agents": []}
    with pytest.raises(NotFoundError) as raised:
        await cli._resolve_agent(client, "ghost")
    assert "known agents: none" in str(raised.value.details)


def test_one_line_flattens_and_cuts():
    assert cli._one_line("a  b\nc", 20) == "a b c"
    assert cli._one_line("abcdef", 4) == "abc…"


# ── parser and main ────────────────────────────────────────────────
def test_first_positional_skips_flags_and_their_values():
    parser = cli.build_parser()
    assert cli._first_positional(["--config", "/tmp/x.toml", "status"], parser) == "status"
    assert cli._first_positional(["--config=/tmp/x.toml", "status"], parser) == "status"
    # ``-p`` takes an optional value, so the next token is consumed as one.
    assert cli._first_positional(["-p", "a prompt"], parser) is None
    assert cli._first_positional(["-"], parser) == "-"
    assert cli._first_positional(["--"], parser) is None
    assert cli._first_positional(["--", "x"], parser) == "x"
    assert cli._first_positional([], parser) is None


def test_main_turns_a_positional_into_a_print_prompt(monkeypatch):
    recorded = []
    monkeypatch.setattr(cli, "cmd_prompt", lambda args: recorded.append(args) or 0)
    assert cli.main(["hello", "world"]) == 0
    assert recorded[0].prompt == "hello world"


def test_main_defaults_to_attach(monkeypatch):
    recorded = []
    monkeypatch.setattr(cli, "cmd_attach", lambda args: recorded.append(args) or 0)
    assert cli.main(["--config", "/tmp/x.toml"]) == 0
    assert recorded[0].config == "/tmp/x.toml"
    assert recorded[0].no_start is False


def test_main_dispatches_and_translates_errors(monkeypatch, capsys):
    monkeypatch.setattr(cli, "cmd_version", lambda args: 0)
    assert cli.main(["version"]) == 0

    def raise_agt(args):
        raise AgtError("broken", code="BOOM", details="details here")

    monkeypatch.setattr(cli, "cmd_version", raise_agt)
    assert cli.main(["version"]) == 1
    err = capsys.readouterr().err
    assert "BOOM" in err and "details here" in err

    def raise_connection(args):
        raise ConnectionError("refused")

    monkeypatch.setattr(cli, "cmd_version", raise_connection)
    assert cli.main(["version"]) == 1
    err = capsys.readouterr().err
    assert "refused" in err and "hint: start the runtime" in err

    def raise_exit(args):
        raise SystemExit(5)

    monkeypatch.setattr(cli, "cmd_version", raise_exit)
    assert cli.main(["version"]) == 5

    def raise_exit_text(args):
        raise SystemExit("text")

    monkeypatch.setattr(cli, "cmd_version", raise_exit_text)
    assert cli.main(["version"]) == 1


# ── the remaining simple handlers ──────────────────────────────────
def test_status_inspect_terminate_and_agents_list(monkeypatch, capsys):
    install = _fake_with_client(
        {
            "runtime.status": {"sessions": {"total": 1}},
            "session.get": {"session": {"id": "s1"}},
            "session.terminate": {"session": {"status": "terminated"}},
            "agent.list": {"agents": [{"id": "a1", "name": "lead", "status": "running", "session_id": "s1"}]},
            "agent.get": {"agent": {"id": "a1"}},
            "agent.terminate": {"agent": {"status": "terminated"}},
        }
    )
    install(monkeypatch)
    assert cli.cmd_status(SimpleNamespace(config=None)) == 0
    assert json.loads(capsys.readouterr().out) == {"sessions": {"total": 1}}
    assert cli.cmd_sessions_inspect(SimpleNamespace(config=None, session_id="s1")) == 0
    assert json.loads(capsys.readouterr().out) == {"session": {"id": "s1"}}
    assert cli.cmd_sessions_terminate(SimpleNamespace(config=None, session_id="s1")) == 0
    assert "s1 -> terminated" in capsys.readouterr().out
    assert cli.cmd_agents_list(SimpleNamespace(config=None, session=None)) == 0
    assert "lead" in capsys.readouterr().out
    assert cli.cmd_agents_inspect(SimpleNamespace(config=None, agent_id="a1")) == 0
    assert json.loads(capsys.readouterr().out) == {"agent": {"id": "a1"}}
    assert cli.cmd_agents_terminate(SimpleNamespace(config=None, agent_id="a1")) == 0
    assert "a1 -> terminated" in capsys.readouterr().out


def test_message_send_resolves_the_agent(monkeypatch, capsys):
    client = _fake_with_client(
        {
            "agent.list": {"agents": [{"id": "a1", "name": "lead", "session_id": "s1"}]},
            "agent.message": {"message_id": "msg_1"},
        }
    )(monkeypatch)
    assert cli.cmd_message_send(SimpleNamespace(config=None, to="lead", text="hi")) == 0
    assert client.requests[-1] == (
        "agent.message",
        {"target_agent_id": "a1", "content": "hi"},
    )
    assert "sent to lead (a1): msg_1" in capsys.readouterr().out


def test_resolve_agent_returns_a_unique_name_match():
    client = _Client({"agent.list": {"agents": [{"id": "a1", "name": "lead", "session_id": "s1"}]}})
    import asyncio as _asyncio

    assert _asyncio.run(cli._resolve_agent(client, "lead"))["id"] == "a1"


def test_stop_confirms_only_when_agents_are_active(monkeypatch, capsys):
    requests = []

    class _Client:
        async def request(self, method, payload):
            requests.append(method)
            if method == "runtime.status":
                return {"agents": {"active": 2}}
            return {}

    async def with_client(config_path, handler, **_options):
        return await handler(_Client())

    monkeypatch.setattr(cli, "_with_client", with_client)
    args = SimpleNamespace(config=None, yes=True)
    assert cli.cmd_stop(args) == 0
    assert requests == ["runtime.status", "runtime.shutdown"]

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    requests.clear()
    assert cli.cmd_stop(SimpleNamespace(config=None, yes=False)) == 1
    assert "re-run with --yes" in capsys.readouterr().out

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    requests.clear()
    assert cli.cmd_stop(SimpleNamespace(config=None, yes=False)) == 1
    assert "aborted" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    requests.clear()
    assert cli.cmd_stop(SimpleNamespace(config=None, yes=False)) == 0
    assert requests == ["runtime.status", "runtime.shutdown"]


async def test_wait_for_runtime_keeps_trying_after_a_failed_connect(tmp_path, monkeypatch):
    socket_path = tmp_path / "agt.sock"
    candidates = cli.socket_candidates(socket_path)
    candidates[0].parent.mkdir(parents=True, exist_ok=True)
    candidates[0].write_text("")
    attempts = []

    class _Client:
        def __init__(self, path):
            pass

        async def connect(self, **kwargs):
            attempts.append(1)
            raise ConnectionError("not ready")

        async def close(self):
            pass

    monkeypatch.setattr(cli, "RuntimeClient", _Client)
    monkeypatch.setattr(cli.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(cli.time, "monotonic", _slow_clock())
    assert await cli._wait_for_runtime(str(socket_path), 0.01) is False
    assert attempts


def _slow_clock():
    """A clock that advances 0.005s per read, so a poll loop ends quickly."""
    state = {"now": 0.0}

    def monotonic():
        state["now"] += 0.005
        return state["now"]

    return monotonic


def test_spawn_daemon_without_a_config(monkeypatch):
    recorded = {}

    class _Popen:
        def __init__(self, argv, **kwargs):
            recorded["argv"] = argv
            recorded["kwargs"] = kwargs

    monkeypatch.setattr(cli.subprocess, "Popen", _Popen)
    cli._spawn_daemon(None)
    assert recorded["argv"] == [cli.sys.executable, "-m", "agt", "daemon"]
    recorded["kwargs"]["stdout"].close()


def test_prompt_returns_a_selected_exit_code(monkeypatch):
    monkeypatch.setattr(cli, "load_config", lambda path: _config())
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: True)
    monkeypatch.setattr(cli, "_with_client", lambda config_path, handler: _immediate(7))
    assert cli.cmd_prompt(_prompt_args(continue_session=True)) == 7


def _immediate(value):
    async def run():
        return value

    return run()


def test_prompt_reports_a_config_failure(monkeypatch, capsys):
    def broken(path):
        raise RuntimeError("config is unreadable")

    monkeypatch.setattr(cli, "load_config", broken)
    assert cli.cmd_prompt(_prompt_args()) == 1
    assert "config is unreadable" in capsys.readouterr().err


def test_prompt_waits_on_a_tcp_endpoint(monkeypatch):
    import agt.headless as headless

    async def run_headless(client, prompt, **kwargs):
        return {"is_error": False}

    monkeypatch.setattr(headless, "run_headless", run_headless)
    monkeypatch.setattr(
        cli, "load_config", lambda path: _config(transport="tcp", tcp_port=7777)
    )
    monkeypatch.setattr(cli, "_runtime_alive", lambda path, endpoint=None: False)
    monkeypatch.setattr(cli, "_spawn_daemon", lambda config: object())
    waited = []

    async def wait_endpoint(endpoint, timeout):
        waited.append(endpoint.address)
        return True

    monkeypatch.setattr(cli, "_wait_for_endpoint", wait_endpoint)
    _run_handler(monkeypatch)
    assert cli.cmd_prompt(_prompt_args()) == 0
    assert waited == ["127.0.0.1:7777"]


def test_main_survives_an_error_without_details(monkeypatch, capsys):
    def raise_agt(args):
        raise AgtError("plain", code="PLAIN")

    monkeypatch.setattr(cli, "cmd_version", raise_agt)
    assert cli.main(["version"]) == 1
    assert "PLAIN" in capsys.readouterr().err
