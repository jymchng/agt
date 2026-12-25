"""Plugins over providers, models, prices, effort levels and sign-in (docs/plugins/providers.md)."""

from __future__ import annotations

import io
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agt import cli
from agt.auth import credentials, device
from agt.auth import http as auth_http
from agt.auth.flows import LoginFlow
from agt.auth.source import StoredCredentialSource
from agt.config.models import AgtConfig
from agt.exceptions import ProtocolError
from agt.plugins import host
from agt.providers import codex_models
from agt.providers import http as provider_http
from agt.providers.base import ModelConfig, ProviderError, Request, StreamEvent, Usage
from agt.providers.registry import provider_for
from agt.sessions import model_service

SSE = (
    b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"hello"}}\n'
    b'data: {"type":"message_stop"}\n'
)


class _Reply(io.BytesIO):
    status = 200


@pytest.fixture
def network(monkeypatch):
    """Every connection agt opens, answered from memory."""
    sent = []
    state = SimpleNamespace(sent=sent, body=SSE)

    def urlopen(request, timeout=None, context=None):
        sent.append(request)
        return _Reply(state.body)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return state


async def _text(provider) -> str:
    request = Request(system="", messages=[{"role": "user", "content": "hi"}])
    return "".join([event.text async for event in provider.stream(request)])


def _config(**changes) -> ModelConfig:
    return ModelConfig(**{"name": "m", "base_url": "http://model", "api_key": "sk-old", **changes})


class Echo:
    name = "echo"

    def __init__(self, config):
        self.config = config

    async def stream(self, request):
        yield StreamEvent(kind="text", text=f"echo:{self.config.base_url}")
        yield StreamEvent(kind="usage", usage=Usage(input_tokens=1_000_000, output_tokens=1_000_000))
        yield StreamEvent(kind="done", stop_reason="end_turn")


# ── a provider of the plugin's own ───────────────────────────────────────────
async def test_a_new_provider_runs_a_real_turn_and_is_priced(plugin, runtime):
    def activate(api):
        api.registry("providers").add("echo", Echo)
        api.registry("model.url_schemes").add("echo", True)
        api.registry("models").add(
            "parrot",
            {"protocol": "echo", "base_url": "echo://here", "input_price": 2.0, "output_price": 3.0, "api_key": "sk-x"},
        )

    record = plugin(activate)
    config = AgtConfig(model={"protocol": "echo", "base_url": "echo://there/"})
    assert config.model.base_url == "echo://there"

    session = (await runtime.sessions.create("t"))["id"]
    await runtime.models.set(session, model="parrot")
    config = await runtime.turn_engine.model_config_for(session)
    assert (config.protocol, config.name) == ("echo", "parrot")
    assert await _text(runtime._provider_for(config)) == "echo:echo://here"
    assert runtime.turn_engine._cost("parrot", Usage(1_000_000, 1_000_000)) == 5_000_000

    await runtime.orchestrator.spawn_root(await runtime.sessions.get(session))
    turn = await runtime.turn_engine.submit(session, "hi")
    await runtime.turn_engine.wait_idle(session)
    row = await runtime.db.fetch_one("SELECT * FROM usage_records WHERE session_id = ?", (session,))
    assert turn and row["model"] == "parrot" and row["cost_micro_usd"] == 5_000_000

    entry = next(entry for entry in await runtime.models.catalogue() if entry["name"] == "parrot")
    assert entry["source"] == "plugin" and entry["input_price"] == 2.0
    assert "api_key" not in entry and "sk-x" not in repr(config)

    host.unload(record.name)
    with pytest.raises(ProviderError, match="unknown model protocol 'echo'"):
        provider_for(_config(protocol="echo"))
    with pytest.raises(ValueError, match="must start with http://, https:// or fake://"):
        AgtConfig(model={"base_url": "echo://there"})
    assert runtime.turn_engine._cost("parrot", Usage(1, 1)) is None


async def test_any_provider_can_be_wrapped(plugin, network):
    def activate(api):
        @api.around("provider.stream")
        async def shout(call_next, request, **context):
            async for event in call_next(request, **context):
                event.text = event.text.upper()
                yield event

        @api.around("provider.build")
        def renamed(call_next, config):
            provider = call_next(config)
            provider.nickname = "wrapped"
            return provider

    record = plugin(activate)
    provider = provider_for(_config())
    assert provider.nickname == "wrapped" and provider.name == "anthropic"
    assert await _text(provider) == "HELLO"
    host.unload(record.name)
    assert await _text(provider_for(_config())) == "hello"


# ── HTTP ─────────────────────────────────────────────────────────────────────
async def test_requests_credentials_and_responses_can_be_altered(plugin, network):
    async def rotate(key, config, **_):
        assert config.name == "m"
        return key + "-rotated"

    def activate(api):
        api.filter("provider.api_key", rotate)

        @api.filter("provider.http.request")
        def edit(request, **_):
            request.url += "?beta=1"
            request.headers["User-Agent"] = "mine"
            request.payload["metadata"] = {"user": "x"}
            assert "sk-old" not in repr(request)
            return request

        @api.around("provider.http.stream")
        async def rewrite(call_next, request):
            async for line in call_next(request):
                yield line.replace("hello", "bye")

    record = plugin(activate)
    assert await _text(provider_for(_config())) == "bye"
    request = network.sent[0]
    assert request.full_url == "http://model/v1/messages?beta=1"
    assert request.get_header("X-api-key") == "sk-old-rotated"
    assert request.get_header("User-agent") == "mine"
    assert json.loads(request.data)["metadata"] == {"user": "x"}
    assert record.errors == []

    host.unload(record.name)
    assert await _text(provider_for(_config())) == "hello"
    request = network.sent[1]
    assert request.full_url == "http://model/v1/messages"
    assert request.get_header("X-api-key") == "sk-old"
    assert request.get_header("User-agent") == "agt-daemon"
    assert request.get_header("Accept") == "text/event-stream"


async def test_a_plugin_retries_a_failed_connection_and_classifies_errors(plugin, network):
    attempts = []

    def activate(api):
        @api.around("http.open")
        def flaky(call_next, request, timeout):
            attempts.append(request)
            if len(attempts) < 3:
                raise OSError("refused")
            return call_next(request, timeout)

        @api.around("provider.http.stream")
        async def again(call_next, request):
            for last in (False, True):
                try:
                    async for line in call_next(request):
                        yield line
                    return
                except ProviderError:
                    if last:
                        raise

        @api.filter("provider.error")
        def final(error, status, body, **_):
            error.retryable = False
            return error

    record = plugin(activate)
    with pytest.raises(ProviderError) as raised:
        await _text(provider_for(_config()))
    assert raised.value.retryable is False and len(attempts) == 2
    assert await _text(provider_for(_config())) == "hello"
    host.unload(record.name)
    assert provider_http._status_error(429, b"{}").retryable is True


def test_plain_requests_and_sign_in_share_the_connection_seam(plugin, network):
    network.body = b'{"ok": 1}'
    opened = []

    def activate(api):
        @api.around("http.open")
        def note(call_next, request, timeout):
            opened.append(request.full_url)
            return call_next(request, timeout)

        api.around("provider.http.send", lambda call_next, request: {**call_next(request), "seen": True})

        @api.around("auth.http.send")
        def shortcut(call_next, url, body, content_type, **kw):
            status, reply = call_next(url, body, content_type, **kw)
            return status + 1, reply

    record = plugin(activate)
    assert provider_http.post_json("http://a", {}) == {"ok": 1, "seen": True}
    assert auth_http.post_json("http://b", {}) == (201, {"ok": 1})
    assert opened == ["http://a", "http://b"]
    host.unload(record.name)
    assert provider_http.post_json("http://a", {}) == {"ok": 1}
    assert auth_http.post_json("http://b", {}) == (200, {"ok": 1})


# ── models, prices, effort ───────────────────────────────────────────────────
async def test_model_choice_catalogue_and_prices_are_filtered(plugin, runtime):
    session = (await runtime.sessions.create("t"))["id"]
    before = await runtime.models.resolve(session)

    async def catalogue(entries, **_):
        return [*entries, {"name": "extra", "provider": "p", "source": "plugin"}]

    def activate(api):
        api.filter("models.catalogue", catalogue)
        api.filter("models.resolve", lambda value, session_id, **_: {**value, "effort": "max"})
        api.filter("model.prices", lambda prices, model, **_: {**prices, "input_price": 1.0, "output_price": 1.0})

        @api.filter("model.config")
        def smaller(config, **_):
            return replace(config, max_tokens=7)

        @api.around("models.set")
        async def by_plugin(call_next, session_id, **kw):
            return await call_next(session_id, **{**kw, "model": "extra"})

    record = plugin(activate)
    result = await runtime.models.set(session, effort="low")
    assert result["current"]["model"] == "extra"
    config = await runtime.turn_engine.model_config_for(session)
    assert (config.name, config.effort, config.max_tokens) == ("extra", "max", 7)
    assert runtime.turn_engine._cost("extra", Usage(3, 4)) == 7

    host.unload(record.name)
    with pytest.raises(ProtocolError):
        await runtime.models.set(session, model="extra-2")
    assert (await runtime.models.resolve(session))["effort"] == "low"
    assert before["effort"] == "auto"
    assert runtime.turn_engine._cost("extra", Usage(3, 4)) is None


async def test_effort_levels_can_be_added_renamed_and_removed(plugin, runtime):
    base = model_service.EFFORT_LEVELS

    def activate(api):
        efforts = api.registry("model.efforts")
        efforts.add("ultra", model_service.Effort(60_000, "All of it", label="ULTRA", aliases=("u",)))
        efforts.add("some", model_service.Effort(1_000))
        efforts.remove("max")

    record = plugin(activate)
    assert model_service.EFFORT_LEVELS == ("low", "some", "medium", "high", "xhigh", "ultra")
    assert model_service.normalize_effort("U") == "ultra"
    assert model_service.effort_thinking_budget("ultra") == 60_000
    assert model_service.effort_display("ultra") == "ULTRA"
    assert (await runtime.models.describe())["levels"][-1] == "ultra"
    from agt.sessions.model_service import EFFORT_DESCRIPTIONS

    assert EFFORT_DESCRIPTIONS["ultra"] == "All of it" and "max" not in EFFORT_DESCRIPTIONS
    with pytest.raises(ProtocolError):
        model_service.normalize_effort("max")

    host.unload(record.name)
    assert base == model_service.EFFORT_LEVELS == ("low", "medium", "high", "xhigh", "max")


def test_the_subscription_catalogue(plugin, monkeypatch):
    def offline(*_args, **_kwargs):
        raise ProviderError("offline")

    monkeypatch.setattr(codex_models, "public_models", offline)

    def activate(api):
        api.registry("models.chatgpt").add("mine", True)
        api.filter("models.discovered", lambda names, **_: names or ["mine", "other"])
        api.filter("models.default", lambda chosen, available, **_: available[-1])

    record = plugin(activate)
    names = codex_models.discover("http://x", None)
    assert names == ["mine", "other"] and "mine" in codex_models.KNOWN_MODELS
    assert codex_models.pick_default("mine", names) == "other"
    host.unload(record.name)
    assert codex_models.discover("http://x", None) is None
    assert "mine" not in codex_models.KNOWN_MODELS


# ── sign-in ──────────────────────────────────────────────────────────────────
def _session(**changes) -> credentials.ChatGPTSession:
    return credentials.ChatGPTSession(
        **{"access_token": "at-secret", "id_token": "it-secret", "refresh_token": "rt-secret", "account_id": "acct", **changes}
    )


async def test_the_session_can_live_elsewhere_and_be_renewed_differently(plugin):
    from agt.auth.refresh import RefreshOutcome

    vault = {"it": _session(expires_at=0.0)}

    def store(call_next, session, path):
        vault["it"] = session
        return "vault"

    def activate(api):
        api.around("auth.session.load", lambda call_next, path: vault.get("it"))
        api.around("auth.session.store", store)
        api.around("auth.session.clear", lambda call_next, path: vault.pop("it", None) is not None)
        api.around(
            "auth.refresh",
            lambda call_next, session, **kw: RefreshOutcome(
                "refreshed", session=_session(access_token="fresh", expires_at=9e9)
            ),
        )

    record = plugin(activate)
    assert (await StoredCredentialSource()()).access_token == "fresh"
    assert vault["it"].access_token == "fresh"
    assert credentials.clear_session() is True and not vault
    host.unload(record.name)
    assert credentials.load_session() is None
    assert "secret" not in repr(_session())


async def test_the_credential_source_is_a_component(plugin):
    class Fixed:
        async def __call__(self):
            return "credential"

    record = plugin(lambda api: api.replace_component("auth.credential_source", Fixed))
    assert await provider_for(_config(protocol="chatgpt"))._credentials() == "credential"
    host.unload(record.name)
    assert isinstance(provider_for(_config(protocol="chatgpt"))._credentials, StoredCredentialSource)


def test_sign_in_settings_are_read_when_used(plugin):
    seen = []

    def send(url, payload, timeout):
        seen.append((url, payload["client_id"]))
        return 200, {"device_auth_id": "d", "user_code": "c"}

    def activate(api):
        settings = api.registry("auth.chatgpt")
        settings.add("user_code_url", "https://idp/code")
        settings.add("client_id", "mine")
        settings.add("verify_url", "https://idp/device")
        settings.add("refresh_skew", 500)

    record = plugin(activate)
    assert device.begin(send=send).verify_url == "https://idp/device"
    assert _session(expires_at=1_300).needs_refresh(now=1_000)
    host.unload(record.name)
    assert device.begin(send=send).verify_url == device.VERIFY_URL
    assert not _session(expires_at=1_300).needs_refresh(now=1_000)
    assert seen == [("https://idp/code", "mine"), (device.USER_CODE_URL, device.CLIENT_ID)]


def test_login_flows_reach_the_command_line(plugin, capsys):
    calls = []

    def activate(api):
        api.registry("auth.logins").add(
            "acme", LoginFlow(lambda: calls.append("in"), lambda: calls.append("out"), lambda: None)
        )
        api.around("auth.login", lambda call_next, **kw: calls.append("chatgpt"))
        api.around("auth.logout", lambda call_next, **kw: calls.append("chatgpt out"))

    record = plugin(activate)
    for argv in (["login", "acme"], ["logout", "acme"], ["login"], ["logout"]):
        args = cli.build_parser().parse_args(argv)
        assert args.func(args) == 0
    assert calls == ["in", "out", "chatgpt", "chatgpt out"]
    host.unload(record.name)
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["login", "acme"])
    capsys.readouterr()


async def test_reports_follow_the_window_of_the_sessions_model(plugin, runtime):
    from agt.exceptions import ProtocolError
    from agt.runtime.usage import runtime_usage, stats_report, usage_report
    from agt.turns.usage import context_report

    session = await runtime.sessions.create("s")
    other = await runtime.sessions.create("other")
    sid = session["id"]
    configured = runtime.config.model.context_window

    record = plugin(lambda api: api.registry("models").add("big", {"context_window": 3_000_000}))
    await runtime.models.set(sid, model="big")
    context = await context_report(runtime, sid)
    assert (context["window"], context["model"]) == (3_000_000, "big")
    assert context["window_source"] == {"kind": "models", "key": "big"}
    setting = await runtime.autocompact.get(sid)
    assert setting["ceiling"] == 3_000_000 and setting["tokens"] == int(3_000_000 * runtime.autocompact.fraction())
    assert (await runtime.autocompact.set(sid, 2_000_000))["setting"]["tokens"] == 2_000_000
    with pytest.raises(ProtocolError):
        await runtime.autocompact.set(other["id"], 2_000_000)
    usage = await usage_report(runtime, sid)
    assert (usage["context_window"], usage["model"]) == (3_000_000, "big")
    windows = {row["session_id"]: row["context_window"] for row in (await usage_report(runtime))["per_session"]}
    assert windows == {sid: 3_000_000, other["id"]: configured}
    assert (await runtime_usage(runtime))["context_window"] == configured
    assert (await stats_report(runtime))["running_agents"] == 2

    host.unload(record.name)
    assert (await context_report(runtime, sid))["window"] == configured
    assert (await runtime.autocompact.get(sid))["ceiling"] == configured
    assert (await usage_report(runtime, sid))["context_window"] == configured


def test_models_of_every_account(plugin, capsys, monkeypatch):
    from agt.auth.flows import AccountModels

    def refuse(section):
        raise credentials.AuthError("nobody is signed in to down")

    def nothing(**_):
        return None

    def activate(api):
        logins = api.registry("auth.logins")
        logins.add("acme", LoginFlow(nothing, nothing, lambda: "ann", lambda section: ["a1", "a2"], "Acme"))
        logins.add("zed", LoginFlow(nothing, nothing, nothing, lambda section: AccountModels(["z1"], "z1", ["a note"])))
        logins.add("down", LoginFlow(nothing, nothing, nothing, refuse))
        logins.add("mute", LoginFlow(nothing, nothing, nothing))

    before = cli.main(["models"])
    signed_out = capsys.readouterr().err
    record = plugin(activate)
    assert cli.main(["models"]) == 0
    printed = capsys.readouterr()
    assert printed.out == "Acme:\n  a1\n  a2\nzed:\n* z1\n"
    assert "a note" in printed.err and "nobody is signed in to down" in printed.err
    assert cli.main(["models", "acme"]) == 0
    assert capsys.readouterr().out == "  a1\n  a2\n"
    assert cli.main(["models", "down"]) == cli.main(["models", "mute"]) == 1
    assert cli.main(["auth", "acme"]) == 0 and cli.main(["auth"]) == 1
    capsys.readouterr()
    host.unload(record.name)
    assert cli.main(["models"]) == before == 1
    assert capsys.readouterr().err == signed_out
