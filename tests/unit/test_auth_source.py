"""The credential source: refreshing before a request, and never losing a session.

The source is the only place that may refresh and store, so its three outcomes
are pinned here: a stale token is renewed and written back, a dead refresh token
raises a sentence that names the fix, and a *transient* refresh failure proceeds
with the current token rather than signing the user out over a lost packet.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from agt.auth.credentials import (
    ChatGPTSession,
    load_session,
    session_from_token_response,
    store_session,
)
from agt.auth.refresh import RefreshOutcome
from agt.auth.source import StoredCredentialSource
from agt.providers.base import ProviderError


def _jwt(payload: dict[str, Any]) -> str:
    import base64

    def segment(value: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(__import__("json").dumps(value).encode()).decode().rstrip("=")

    return f"{segment({'alg': 'none'})}.{segment(payload)}.unchecked"


def _id_token(account: str = "acct-1") -> str:
    return _jwt({"https://api.openai.com/auth": {"chatgpt_account_id": account, "chatgpt_plan_type": "plus"}})


def _body(access: str = "at-fresh", expires_in: int = 3600) -> dict[str, Any]:
    return {
        "access_token": access,
        "id_token": _id_token(),
        "refresh_token": "rt.1.x",
        "expires_in": expires_in,
    }


def _stored(path: Path, *, access: str = "at-old", stale: bool = False) -> ChatGPTSession:
    """Write a session, stale when asked.

    Staleness is set on ``expires_at`` directly rather than through
    ``expires_in``: a token endpoint body with ``expires_in: 0`` is answered with
    the 600-second fallback, so that body describes a *fresh* token and a test
    built on it would assert nothing.
    """
    session = session_from_token_response(_body(access), client_id="app_x")
    if stale:
        session.expires_at = time.time() - 1
    store_session(session, path)
    return session


async def test_it_yields_the_stored_credential_without_refreshing(tmp_path: Path):
    _stored(tmp_path / "c.json")
    source = StoredCredentialSource(tmp_path / "c.json", session_id="session-7")
    credential = await source()
    assert credential.access_token == "at-old"
    assert credential.account_id == "acct-1"
    assert credential.session_id == "session-7"


async def test_it_refreshes_a_stale_token_and_writes_the_new_one_back(tmp_path: Path, monkeypatch):
    path = tmp_path / "c.json"
    _stored(path, access="at-old", stale=True)  # already expiring

    def fake_refresh(session: ChatGPTSession, **_: Any) -> RefreshOutcome:
        renewed = session_from_token_response(_body("at-new"), client_id="app_x")
        return RefreshOutcome("refreshed", session=renewed)

    monkeypatch.setattr("agt.auth.source.refresh", fake_refresh)
    credential = await StoredCredentialSource(path)()
    assert credential.access_token == "at-new"
    # The refreshed session is persisted, so the next process does not repeat it.
    stored = load_session(path)
    assert stored is not None and stored.access_token == "at-new"


async def test_a_dead_refresh_token_raises_a_sentence_that_names_the_fix(tmp_path: Path, monkeypatch):
    path = tmp_path / "c.json"
    _stored(path, stale=True)
    monkeypatch.setattr(
        "agt.auth.source.refresh",
        lambda session, **_: RefreshOutcome("reauthenticate", reason="refresh_token_expired"),
    )
    with pytest.raises(ProviderError, match="can no longer be renewed"):
        await StoredCredentialSource(path)()


async def test_a_transient_refresh_failure_proceeds_with_the_current_token(tmp_path: Path, monkeypatch):
    """A rate limit must not sign the user out: the old token still works."""
    path = tmp_path / "c.json"
    _stored(path, access="at-old", stale=True)
    monkeypatch.setattr(
        "agt.auth.source.refresh",
        lambda session, **_: RefreshOutcome("retry", reason="HTTP 429"),
    )
    credential = await StoredCredentialSource(path)()
    assert credential.access_token == "at-old"


async def test_no_stored_session_says_to_sign_in(tmp_path: Path):
    with pytest.raises(ProviderError, match="agt login chatgpt"):
        await StoredCredentialSource(tmp_path / "absent.json")()


async def test_a_corrupt_store_is_reported_rather_than_read_as_signed_out(tmp_path: Path):
    path = tmp_path / "c.json"
    path.write_text("{not json")
    with pytest.raises(ProviderError, match="not valid JSON"):
        await StoredCredentialSource(path)()


async def test_a_failed_store_of_the_refreshed_session_does_not_lose_the_live_token(
    tmp_path: Path, monkeypatch
):
    """The in-memory token is good even if the disk write fails."""
    path = tmp_path / "c.json"
    _stored(path, stale=True)

    def fake_refresh(session: ChatGPTSession, **_: Any) -> RefreshOutcome:
        return RefreshOutcome("refreshed", session=session_from_token_response(_body("at-new"), client_id="app_x"))

    def refuse_store(*_: Any, **__: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr("agt.auth.source.refresh", fake_refresh)
    monkeypatch.setattr("agt.auth.source.store_session", refuse_store)
    credential = await StoredCredentialSource(path)()
    assert credential.access_token == "at-new"


def test_session_helper_reports_expiry_in_seconds(tmp_path: Path):
    session = session_from_token_response(_body(), client_id="app_x", now=time.time())
    assert 3590 < session.expires_in() <= 3600
    assert session.needs_refresh() is False
