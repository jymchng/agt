"""The model catalogue: ask the plan, never guess.

The failure these cover is the one measured by hand on 2026-12-06: a correct
credential, a well-formed request, and ``The 'gpt-5.1-codex' model is not
supported when using Codex with a ChatGPT account`` — an error that looks like
broken authentication and is not.
"""

from __future__ import annotations

import pytest

from agt.providers import codex_models
from agt.providers.base import ModelConfig, ProviderError
from agt.providers.chatgpt import ChatGPTProvider, CodexCredential
from agt.providers.codex_models import (
    CLIENT_VERSION,
    KNOWN_MODELS,
    discover,
    pick_default,
    public_models,
)


@pytest.fixture(autouse=True)
def _clear_cache():
    codex_models._CACHE.clear()
    yield
    codex_models._CACHE.clear()


def _credential() -> CodexCredential:
    return CodexCredential(access_token="stub-token", account_id="acct-1")


def _catalogue(*slugs: tuple[str, str]) -> dict:
    return {
        "models": [
            {"slug": slug, "display_name": slug.upper(), "visibility": visibility}
            for slug, visibility in slugs
        ]
    }


def test_the_catalogue_url_is_a_sibling_of_the_inference_path():
    from agt.providers.codex_models import _catalogue_url

    assert (
        _catalogue_url("https://chatgpt.com/backend-api/codex")
        == f"https://chatgpt.com/backend-api/codex/models?client_version={CLIENT_VERSION}"
    )


def test_the_catalogue_url_survives_a_full_responses_url():
    from agt.providers.codex_models import _catalogue_url

    assert _catalogue_url("https://chatgpt.com/backend-api/codex/responses").endswith(
        f"/codex/models?client_version={CLIENT_VERSION}"
    )


def test_hidden_models_are_not_offered(monkeypatch):
    monkeypatch.setattr(
        codex_models,
        "public_models",
        lambda *a, **k: _catalogue(("gpt-6.2-sol", "list"), ("gpt-reserve", "hide"))["models"],
    )
    assert discover("https://x/backend-api/codex", _credential()) == ["gpt-6.2-sol"]


def test_an_unreadable_catalogue_is_none_not_a_guess(monkeypatch):
    """``None`` means "we do not know", which must not rewrite a good config."""

    def explode(*args, **kwargs):
        raise ProviderError("HTTP 400")

    monkeypatch.setattr(codex_models, "public_models", explode)
    assert discover("https://x/backend-api/codex", _credential()) is None


def test_an_empty_catalogue_is_none_too(monkeypatch):
    monkeypatch.setattr(codex_models, "public_models", lambda *a, **k: [])
    assert discover("https://x/backend-api/codex", _credential()) is None


def test_pick_default_keeps_a_name_the_plan_allows():
    assert pick_default("gpt-6-luna", ["gpt-6.2-sol", "gpt-6-luna"]) == "gpt-6-luna"


def test_pick_default_falls_to_the_plans_own_first_choice():
    assert pick_default("gpt-5.1-codex", ["gpt-6.2-sol", "gpt-6-luna"]) == "gpt-6.2-sol"


def test_pick_default_without_a_catalogue_keeps_the_configured_name():
    assert pick_default("gpt-5.1-codex", []) == "gpt-5.1-codex"


def test_the_known_models_are_all_slugs():
    assert KNOWN_MODELS and all(m and " " not in m for m in KNOWN_MODELS)


def test_public_models_raises_with_the_endpoints_own_sentence(monkeypatch):
    import urllib.error
    import urllib.request

    def refuse(request, timeout=None, context=None):
        raise urllib.error.HTTPError(
            request.full_url,
            400,
            "Bad Request",
            {},
            __import__("io").BytesIO(b'{"detail": "client_version is required"}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(ProviderError) as caught:
        public_models("https://x/backend-api/codex", _credential())
    assert "HTTP 400" in str(caught.value)
    assert "client_version" in str(caught.value)


def test_public_models_is_cached_per_account(monkeypatch):
    calls = []

    class _Answer:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            calls.append(1)
            return b'{"models": [{"slug": "gpt-6.2-sol", "visibility": "list"}]}'

    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: _Answer())
    first = public_models("https://x/backend-api/codex", _credential())
    second = public_models("https://x/backend-api/codex", _credential())
    assert first == second
    assert len(calls) == 1


class _Server:
    """A Responses endpoint that answers one text turn, recording requests."""

    def __init__(self) -> None:
        self.requests: list[dict] = []

    async def stream(self, url, body, headers, timeout):
        self.requests.append({"url": url, "json": body, "headers": headers})
        yield 'data: {"type": "response.output_text.delta", "delta": "ok"}'
        yield 'data: {"type": "response.completed"}'


async def _drain(provider, request):
    return [event async for event in provider.stream(request)]


async def _stub_credential() -> CodexCredential:
    """A credential the provider accepts without any stored login.

    These tests are about which *model* is sent, not about authentication. Using
    :class:`StoredCredentialSource` made them read the real session file, so they
    passed only on a machine where someone had signed in — and failed in CI and
    after ``agt logout``. A stub keeps the assertion about the catalogue.
    """
    return _credential()


def _request():
    from agt.providers.base import Request

    return Request(messages=[{"role": "user", "content": "hi"}], tools=[], system="")


@pytest.mark.asyncio
async def test_a_disallowed_model_is_replaced_by_the_plans_own_choice(monkeypatch):
    import agt.providers.chatgpt as module

    server = _Server()

    async def fake_stream(url, body, headers, timeout):
        server.requests.append({"json": body, "headers": headers})
        yield 'data: {"type": "response.output_text.delta", "delta": "ok"}'
        yield 'data: {"type": "response.completed"}'

    monkeypatch.setattr(module, "post_json_stream", fake_stream)
    monkeypatch.setattr(
        module, "discover", lambda url, cred, timeout=0: ["gpt-6.2-sol", "gpt-6-luna"]
    )
    provider = ChatGPTProvider(
        ModelConfig(
            name="gpt-5.1-codex",
            base_url="https://chatgpt.com/backend-api/codex",
            protocol="chatgpt",
        ),
        _stub_credential,
    )
    await _drain(provider, _request())
    assert server.requests[0]["json"]["model"] == "gpt-6.2-sol"


@pytest.mark.asyncio
async def test_an_unreadable_catalogue_sends_the_configured_model(monkeypatch):
    import agt.providers.chatgpt as module

    server = _Server()

    async def fake_stream(url, body, headers, timeout):
        server.requests.append({"json": body, "headers": headers})
        yield 'data: {"type": "response.completed"}'

    monkeypatch.setattr(module, "post_json_stream", fake_stream)
    monkeypatch.setattr(module, "discover", lambda url, cred, timeout=0: None)
    provider = ChatGPTProvider(
        ModelConfig(
            name="gpt-5.1-codex",
            base_url="https://chatgpt.com/backend-api/codex",
            protocol="chatgpt",
        ),
        _stub_credential,
    )
    await _drain(provider, _request())
    assert server.requests[0]["json"]["model"] == "gpt-5.1-codex"


@pytest.mark.asyncio
async def test_the_catalogue_is_asked_once_per_provider(monkeypatch):
    import agt.providers.chatgpt as module

    calls = []

    async def fake_stream(url, body, headers, timeout):
        yield 'data: {"type": "response.completed"}'

    def counting(url, cred, timeout=0):
        calls.append(1)
        return ["gpt-6.2-sol"]

    monkeypatch.setattr(module, "post_json_stream", fake_stream)
    monkeypatch.setattr(module, "discover", counting)
    provider = ChatGPTProvider(
        ModelConfig(
            name="gpt-5.1-codex",
            base_url="https://chatgpt.com/backend-api/codex",
            protocol="chatgpt",
        ),
        _stub_credential,
    )
    await _drain(provider, _request())
    await _drain(provider, _request())
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_the_public_api_is_not_asked_for_a_catalogue(monkeypatch):
    """``api.openai.com`` has no Codex catalogue; it must not be probed."""
    import agt.providers.chatgpt as module

    calls = []

    async def fake_stream(url, body, headers, timeout):
        yield 'data: {"type": "response.completed"}'

    monkeypatch.setattr(module, "post_json_stream", fake_stream)
    monkeypatch.setattr(module, "discover", lambda *a, **k: calls.append(1) or [])
    provider = ChatGPTProvider(
        ModelConfig(name="gpt-5.1", base_url="https://api.openai.com/v1", protocol="chatgpt"),
        _stub_credential,
    )
    await _drain(provider, _request())
    assert calls == []
