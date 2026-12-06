"""The ChatGPT device-code sign-in: protocol shapes, storage and the flow.

Three layers are pinned here, deliberately in this order:

1. **The protocol.** Every status and error code below was measured against the
   live endpoints on 2026-12-06 (no account used), so the tests assert what the
   endpoint actually answered, not what RFC 8628 would have answered. The
   pending answer is a ``403``, ``interval`` is a string, and the approved answer
   is a code plus a verifier rather than a token — each of those is a documented
   trap and each gets its own test.
2. **The store.** A credential is a file with mode ``0600``, written atomically,
   and never printed. The mode is asserted, not assumed.
3. **The flow.** :func:`agt.auth.login.login` with every collaborator injected,
   so the waiting, the expiry and the cancellation are tested without a network
   or a real clock.

Nothing here needs a credential; the one thing it cannot prove is that a real
account can sign in, because that requires a human to approve a code.
"""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path
from typing import Any

import pytest

from agt.auth import device
from agt.auth.credentials import (
    AuthError,
    ChatGPTSession,
    auth_claim,
    claims,
    clear_session,
    load_session,
    session_from_token_response,
    store_session,
)
from agt.auth.http import TransportError
from agt.auth.login import describe_session, login, logout, status
from agt.auth.refresh import (
    is_dead_refresh_code,
    refresh,
    refresh_body,
)

# ── helpers ─────────────────────────────────────────────────────────────────
ACCOUNT_ID = "f3e1d2c4-0000-4000-8000-abcdefabcdef"


def _jwt(payload: dict[str, Any]) -> str:
    """An unsigned JWT with *payload* (the signature is never checked here)."""
    import base64

    def segment(value: dict[str, Any]) -> str:
        raw = json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return f"{segment({'alg': 'none'})}.{segment(payload)}.signature-unchecked"


def _id_token(account_id: str = ACCOUNT_ID, *, email: str = "dev@example.com", plan: str = "plus") -> str:
    return _jwt(
        {
            "email": email,
            "https://api.openai.com/auth": {
                "chatgpt_account_id": account_id,
                "chatgpt_plan_type": plan,
            },
        }
    )


def _token_body(**overrides: Any) -> dict[str, Any]:
    body = {
        "access_token": "at-1",
        "id_token": _id_token(),
        "refresh_token": "rt.1.abc",
        "expires_in": 3600,
    }
    body.update(overrides)
    return body


class _Sender:
    """A scripted replacement for ``agt.auth.http.post_json``/``post_form``."""

    def __init__(self, *answers: tuple[int, dict[str, Any]] | Exception) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, payload: dict[str, Any], **_: Any) -> tuple[int, dict[str, Any]]:
        self.calls.append((url, payload))
        if not self.answers:
            raise AssertionError(f"unexpected extra call to {url}")
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


# ── 1. the protocol ─────────────────────────────────────────────────────────
def test_begin_parses_the_measured_answer_including_a_string_interval():
    """Measured: ``{"device_auth_id", "user_code", "interval": "5", "expires_at"}``."""
    sender = _Sender(
        (
            200,
            {
                "device_auth_id": "deviceauth_abc",
                "user_code": "LZH9-DI5P5",
                "interval": "5",
                "expires_at": "2026-12-06T14:13:45.982900+00:00",
            },
        )
    )
    challenge = device.begin(send=sender)
    assert challenge.user_code == "LZH9-DI5P5"
    assert challenge.device_auth_id == "deviceauth_abc"
    # ``interval`` is a STRING in the real answer; a cast would have made this 0.
    assert challenge.interval == 5.0
    assert challenge.expires_at > 1_700_000_000


def test_begin_survives_a_missing_or_nonsense_interval():
    sender = _Sender((200, {"device_auth_id": "d", "user_code": "U", "interval": "soon"}))
    challenge = device.begin(send=sender)
    assert challenge.interval == device.DEFAULT_INTERVAL
    assert challenge.expires_at > time.time()


def test_begin_refuses_an_answer_with_no_user_code():
    sender = _Sender((200, {"device_auth_id": "d"}))
    with pytest.raises(AuthError, match="no user code"):
        device.begin(send=sender)


def test_begin_reports_a_refused_client_by_its_code():
    """Measured: an unregistered client answers ``400 invalid_client`` ("This app is unavailable")."""
    sender = _Sender(
        (400, {"error": {"code": "invalid_client", "message": "This app is unavailable"}})
    )
    with pytest.raises(AuthError) as caught:
        device.begin(send=sender)
    assert "invalid_client" in str(caught.value)
    assert "This app is unavailable" in str(caught.value)


def test_begin_reports_an_unreachable_endpoint_as_a_connection_problem():
    sender = _Sender(TransportError("connection refused"))
    with pytest.raises(AuthError, match="could not reach OpenAI"):
        device.begin(send=sender)


def test_poll_treats_403_authorization_pending_as_pending():
    """Measured: pending is a ``403``, where RFC 8628 says ``400``."""
    sender = _Sender(
        (
            403,
            {
                "error": {
                    "message": "Device authorization is pending. Please try again.",
                    "type": "invalid_request_error",
                    "code": "deviceauth_authorization_pending",
                }
            },
        )
    )
    challenge = device.DeviceCodeChallenge("deviceauth_a", "U", expires_at=time.time() + 600)
    assert device.poll(challenge, send=sender).kind == "pending"


def test_poll_treats_a_dropped_packet_as_pending_not_as_a_failure():
    """A lost connection mid-consent must not throw the attempt away."""
    sender = _Sender(TransportError("timed out"))
    challenge = device.DeviceCodeChallenge("deviceauth_a", "U", expires_at=time.time() + 600)
    assert device.poll(challenge, send=sender).kind == "pending"


def test_poll_reports_an_unknown_attempt_as_terminal():
    """Measured: ``404 deviceauth_not_found``."""
    sender = _Sender(
        (404, {"error": {"message": "Resource not found", "code": "deviceauth_not_found"}})
    )
    challenge = device.DeviceCodeChallenge("deviceauth_a", "U", expires_at=time.time() + 600)
    result = device.poll(challenge, send=sender)
    assert result.kind == "failed"
    assert "does not recognise" in result.message


def test_poll_reports_a_wrong_user_code_as_terminal():
    sender = _Sender(
        (400, {"error": {"code": "deviceauth_user_code_mismatch", "message": "mismatch"}})
    )
    challenge = device.DeviceCodeChallenge("deviceauth_a", "U", expires_at=time.time() + 600)
    result = device.poll(challenge, send=sender)
    assert result.kind == "failed"
    assert "Start the sign-in again" in result.message


def test_poll_reports_an_expired_challenge_without_asking_the_endpoint():
    sender = _Sender()  # any call would raise
    challenge = device.DeviceCodeChallenge("deviceauth_a", "U", expires_at=time.time() - 1)
    result = device.poll(challenge, send=sender)
    assert result.kind == "expired"
    assert sender.calls == []


def test_poll_uses_the_device_redirect_uri_when_exchanging(monkeypatch):
    """The approved answer must be redeemed with the *device* redirect, never a loopback one."""
    captured: dict[str, Any] = {}

    def fake_poll_send(url: str, payload: dict[str, Any], **_: Any):
        return 200, {"authorization_code": "ac-1", "code_verifier": "ver-1"}

    def fake_exchange_send(url: str, fields: dict[str, Any], **_: Any):
        captured["url"] = url
        captured["fields"] = fields
        return 200, _token_body()

    monkeypatch.setattr(device, "post_form", fake_exchange_send)
    challenge = device.DeviceCodeChallenge("deviceauth_a", "U", expires_at=time.time() + 600)
    result = device.poll(challenge, send=fake_poll_send)
    assert result.kind == "signed_in"
    assert captured["url"] == device.TOKEN_URL
    assert captured["fields"]["redirect_uri"] == "https://auth.openai.com/deviceauth/callback"
    assert captured["fields"]["grant_type"] == "authorization_code"
    assert captured["fields"]["code_verifier"] == "ver-1"
    assert result.session is not None
    assert result.session.account_id == ACCOUNT_ID


def test_poll_refuses_an_approval_with_no_exchangeable_code():
    sender = _Sender((200, {"code_verifier": "v"}))
    challenge = device.DeviceCodeChallenge("deviceauth_a", "U", expires_at=time.time() + 600)
    result = device.poll(challenge, send=sender)
    assert result.kind == "failed"
    assert "no authorization code" in result.message


def test_exchange_reports_the_endpoints_own_code():
    sender = _Sender(
        (401, {"error": {"message": "Could not validate your token.", "code": "token_expired"}})
    )
    with pytest.raises(AuthError) as caught:
        device.exchange_authorization_code(code="bogus", code_verifier="v", send=sender)
    assert "token_expired" in str(caught.value)
    assert "Could not validate your token" in str(caught.value)


def test_exchange_reports_an_unreachable_endpoint():
    sender = _Sender(TransportError("no route"))
    with pytest.raises(AuthError, match="could not reach OpenAI"):
        device.exchange_authorization_code(code="c", code_verifier="v", send=sender)


def test_verification_text_names_the_page_and_the_code():
    challenge = device.DeviceCodeChallenge("d", "ABCD-EFGHJ", verify_url=device.VERIFY_URL)
    text = device.verification_text(challenge)
    assert device.VERIFY_URL in text
    assert "ABCD-EFGHJ" in text
    # The alternate route is offered, because the first page is a product page
    # that may not load in every network.
    assert device.VERIFY_URL_ALTERNATE in text


# ── 2. what a session is, and where it lives ────────────────────────────────
def test_session_from_token_response_reads_the_account_from_the_id_token():
    session = session_from_token_response(_token_body(), client_id="app_x", now=1000.0)
    assert session.account_id == ACCOUNT_ID
    assert session.email == "dev@example.com"
    assert session.plan_type == "plus"
    assert session.expires_at == 1000.0 + 3600
    assert session.client_id == "app_x"


def test_session_from_token_response_refuses_a_response_without_an_account_id():
    body = _token_body(id_token=_jwt({"email": "dev@example.com"}))
    with pytest.raises(AuthError, match="chatgpt_account_id"):
        session_from_token_response(body, client_id="app_x")


def test_session_from_token_response_refuses_a_response_without_an_id_token():
    body = _token_body()
    del body["id_token"]
    with pytest.raises(AuthError, match="no id token"):
        session_from_token_response(body, client_id="app_x")


def test_claims_are_decoded_but_never_verified():
    """The docstring claims this, so a test states it: no signature check exists."""
    token = _jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "x"}})
    assert claims(token)["https://api.openai.com/auth"]["chatgpt_account_id"] == "x"
    assert auth_claim(token)["chatgpt_account_id"] == "x"


def test_claims_of_a_malformed_token_are_empty_rather_than_an_error():
    for token in ["", "not-a-jwt", "a.b", "a.!!!.c"]:
        assert claims(token) == {}
        assert auth_claim(token) == {}


def test_store_session_writes_mode_0600_and_round_trips(tmp_path: Path):
    path = tmp_path / "chatgpt.json"
    session = session_from_token_response(_token_body(), client_id="app_x")
    store_session(session, path)
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert mode == 0o600, f"credential file is {oct(mode)}, not 0600"
    loaded = load_session(path)
    assert loaded is not None
    assert loaded.access_token == "at-1"
    assert loaded.account_id == ACCOUNT_ID


def test_store_session_leaves_no_temporary_file_behind(tmp_path: Path):
    path = tmp_path / "chatgpt.json"
    store_session(session_from_token_response(_token_body(), client_id="app_x"), path)
    assert [entry.name for entry in tmp_path.iterdir()] == ["chatgpt.json"]


def test_load_session_returns_none_when_nothing_is_stored(tmp_path: Path):
    assert load_session(tmp_path / "absent.json") is None


def test_load_session_reports_a_corrupt_file_instead_of_reading_as_signed_out(tmp_path: Path):
    path = tmp_path / "chatgpt.json"
    path.write_text("{not json")
    with pytest.raises(AuthError, match="not valid JSON"):
        load_session(path)


def test_load_session_reports_a_file_with_no_access_token(tmp_path: Path):
    path = tmp_path / "chatgpt.json"
    path.write_text(json.dumps({"id_token": "x"}))
    with pytest.raises(AuthError, match="no access token"):
        load_session(path)


def test_clear_session_reports_whether_anything_was_there(tmp_path: Path):
    path = tmp_path / "chatgpt.json"
    session = session_from_token_response(_token_body(), client_id="app_x")
    store_session(session, path)
    assert clear_session(path) is True
    assert clear_session(path) is False


def test_public_view_carries_no_credential():
    session = session_from_token_response(_token_body(), client_id="app_x")
    public = session.public()
    for secret in ("at-1", "rt.1.abc", session.id_token):
        assert secret not in json.dumps(public)
    assert public["account_id"] == ACCOUNT_ID


def test_needs_refresh_is_true_inside_the_skew_and_false_outside_it():
    session = ChatGPTSession(access_token="a", id_token="i", expires_at=1000.0)
    assert session.needs_refresh(now=1000.0 - 61) is False
    assert session.needs_refresh(now=1000.0 - 30) is True
    assert session.expired(now=1001.0) is True


# ── 3. refresh: the taxonomy that decides "sign in again" ───────────────────
def _stored(**overrides: Any) -> ChatGPTSession:
    session = session_from_token_response(_token_body(), client_id="app_x")
    for key, value in overrides.items():
        setattr(session, key, value)
    return session


def test_refresh_body_carries_the_grant_client_and_scope():
    body = refresh_body("rt.1.x", client_id="app_x")
    assert body["grant_type"] == "refresh_token"
    assert body["refresh_token"] == "rt.1.x"
    assert body["client_id"] == "app_x"
    assert "offline_access" in body["scope"]


def test_refresh_returns_a_new_session_for_the_same_account():
    sender = _Sender((200, _token_body(access_token="at-2")))
    outcome = refresh(_stored(), send=sender)
    assert outcome.kind == "refreshed"
    assert outcome.session is not None and outcome.session.access_token == "at-2"


def test_refresh_keeps_the_old_refresh_token_when_the_answer_omits_one():
    body = _token_body(access_token="at-2")
    del body["refresh_token"]
    sender = _Sender((200, body))
    outcome = refresh(_stored(refresh_token="rt.old"), send=sender)
    assert outcome.kind == "refreshed"
    assert outcome.session is not None and outcome.session.refresh_token == "rt.old"


def test_refresh_ends_the_session_when_the_account_changed():
    """A token for somebody else's subscription must not be adopted."""
    body = _token_body(access_token="at-2", id_token=_id_token("another-account"))
    sender = _Sender((200, body))
    outcome = refresh(_stored(), send=sender)
    assert outcome.kind == "reauthenticate"
    assert "different account" in outcome.reason


def test_refresh_keeps_the_session_on_a_rate_limit():
    """A 429 is also a 4xx; treating it as a dead token signs the user out for nothing."""
    sender = _Sender((429, {"error": {"code": "rate_limit_exceeded", "message": "slow down"}}))
    assert refresh(_stored(), send=sender).kind == "retry"


def test_refresh_keeps_the_session_on_a_server_error():
    sender = _Sender((500, {"_raw": "<html>upstream</html>"}))
    assert refresh(_stored(), send=sender).kind == "retry"


def test_refresh_keeps_the_session_when_the_endpoint_is_unreachable():
    sender = _Sender(TransportError("connection reset"))
    assert refresh(_stored(), send=sender).kind == "retry"


@pytest.mark.parametrize(
    "code",
    [
        "invalid_refresh_token_encoding",
        "refresh_token_expired",
        "refresh_token_reused",
        "refresh_token_invalidated",
        "refresh_token_not_found",
        "invalid_grant",
    ],
)
def test_refresh_ends_the_session_on_any_dead_code(code: str):
    sender = _Sender((400, {"error": {"code": code, "message": "dead"}}))
    assert refresh(_stored(), send=sender).kind == "reauthenticate"
    assert is_dead_refresh_code(code)


def test_refresh_without_a_refresh_token_says_so():
    outcome = refresh(_stored(refresh_token=""), send=_Sender())
    assert outcome.kind == "reauthenticate"
    assert "no refresh token" in outcome.reason


# ── 4. the flow end to end, with the clock and the network injected ─────────
def _challenge(expires_in: float = 600.0) -> device.DeviceCodeChallenge:
    return device.DeviceCodeChallenge(
        "deviceauth_a", "CODE-12345", verify_url=device.VERIFY_URL, interval=0.0,
        expires_at=time.time() + expires_in,
    )


def test_login_shows_the_code_then_stores_the_session(tmp_path: Path):
    lines: list[str] = []
    pauses: list[float] = []
    stored: list[ChatGPTSession] = []
    session = session_from_token_response(_token_body(), client_id="app_x")
    answers = iter(
        [device.DevicePoll("pending"), device.DevicePoll("pending"), device.DevicePoll("signed_in", session=session)]
    )
    result = login(
        out=lines.append,
        pause=pauses.append,
        begin=lambda **_: _challenge(),
        poll=lambda *_, **__: next(answers),
        store=lambda value: stored.append(value) or (tmp_path / "chatgpt.json"),
    )
    assert result is session
    assert stored == [session]
    printed = "\n".join(lines)
    assert "CODE-12345" in printed
    assert device.VERIFY_URL in printed
    assert "signed in as dev@example.com" in printed
    # Two pending answers means two waits, at the endpoint's own interval.
    assert pauses == [0.0, 0.0]
    # The credential itself is never printed.
    assert "at-1" not in printed and session.id_token not in printed


def test_login_reports_a_failed_poll_without_storing_anything():
    stored: list[ChatGPTSession] = []
    with pytest.raises(AuthError, match="does not recognise"):
        login(
            out=lambda _line: None,
            pause=lambda _seconds: None,
            begin=lambda **_: _challenge(),
            poll=lambda *_, **__: device.DevicePoll("failed", message="does not recognise this code"),
            store=lambda value: stored.append(value),
        )
    assert stored == []


def test_login_stops_at_expiry_rather_than_polling_forever():
    """The clock is injected, so this test is instant and deterministic.

    The challenge's ``expires_at`` is expressed in the *injected* clock's domain,
    not the wall clock's: mixing the two is how an expiry test passes or fails
    for a reason that has nothing to do with the code under test.
    """
    ticks = iter([0.0, 1.0, 4.0, 6.0])
    challenge = device.DeviceCodeChallenge(
        "deviceauth_a", "CODE-12345", interval=0.0, expires_at=5.0
    )
    with pytest.raises(AuthError, match="expired"):
        login(
            out=lambda _line: None,
            pause=lambda _seconds: None,
            now=lambda: next(ticks),
            begin=lambda **_: challenge,
            poll=lambda *_, **__: device.DevicePoll("pending"),
            store=lambda value: None,
        )


def test_login_stores_nothing_when_the_wait_is_cancelled():
    stored: list[ChatGPTSession] = []

    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(AuthError, match="cancelled"):
        login(
            out=lambda _line: None,
            pause=interrupt,
            begin=lambda **_: _challenge(),
            poll=lambda *_, **__: device.DevicePoll("pending"),
            store=lambda value: stored.append(value),
        )
    assert stored == []


def test_login_says_the_code_lifetime_from_the_answer(monkeypatch):
    """The code lives 900 s, so the sentence must not claim ten minutes."""
    lines: list[str] = []
    session = session_from_token_response(_token_body(), client_id="app_x")
    login(
        out=lines.append,
        pause=lambda _seconds: None,
        begin=lambda **_: _challenge(expires_in=900.0),
        poll=lambda *_, **__: device.DevicePoll("signed_in", session=session),
        store=lambda value: Path("/tmp/unused"),
    )
    assert "expires in 15 minutes" in "\n".join(lines)


def test_logout_and_status_talk_about_the_stored_file(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    lines: list[str] = []
    assert status(out=lines.append) is None
    assert "not signed in" in lines[-1]

    store_session(session_from_token_response(_token_body(), client_id="app_x"))
    lines.clear()
    shown = status(out=lines.append)
    assert shown is not None
    assert "signed in as dev@example.com" in lines[-1]

    assert logout(out=lines.append) is True
    assert "signed out" in lines[-1]


def test_describe_session_flags_an_expired_token_without_the_credential():
    session = ChatGPTSession(
        access_token="at-secret", id_token="id-secret", account_id=ACCOUNT_ID, expires_at=0.0
    )
    text = describe_session(session)
    assert "expired" in text
    assert "at-secret" not in text
