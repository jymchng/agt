"""Coverage for the device-code sign-in edge paths (``auth.device``)."""

from __future__ import annotations

import pytest

from agt.auth import device
from agt.auth.credentials import AuthError
from agt.auth.http import TransportError


def _challenge(**overrides):
    values = {"device_auth_id": "dev-1", "user_code": "CODE-1", "interval": 0, "expires_at": 0.0}
    values.update(overrides)
    return device.DeviceCodeChallenge(**values)


def _sender(status, body, *, record=None):
    def send(url, payload, *, timeout=30.0):
        if record is not None:
            record.append((url, payload))
        if isinstance(body, Exception):
            raise body
        return status, body

    return send


# ── protocol helpers ────────────────────────────────────────────────────────
def test_error_code_prefers_the_nested_non_empty_code():
    assert device.error_code({"error": {"code": "nested"}}) == "nested"
    assert device.error_code({"error": {"code": ""}, "code": "flat"}) == "flat"
    assert device.error_code({"error": "text"}) == ""
    assert device.error_code({"code": 7}) == ""
    assert device.error_code({}) == ""


def test_error_message_reads_every_documented_shape():
    assert device.error_message({"error": {"message": "nested"}}, "fallback") == "nested"
    assert device.error_message({"error_description": "described"}, "fallback") == "described"
    assert device.error_message({"message": "flat"}, "fallback") == "flat"
    assert device.error_message({"error": "plain error"}, "fallback") == "plain error"
    assert device.error_message({"error": "invalid_request_error"}, "fallback") == "fallback"
    assert device.error_message({"error": {"message": ""}}, "fallback") == "fallback"
    assert device.error_message({}, "fallback") == "fallback"


def test_verification_text_names_both_urls():
    text = device.verification_text(_challenge())
    assert device.VERIFY_URL in text
    assert device.VERIFY_URL_ALTERNATE in text
    assert "CODE-1" in text


def test_challenge_expiry_needs_a_deadline():
    assert _challenge(expires_at=0.0).expired(now=10_000) is False
    assert _challenge(expires_at=100.0).expired(now=99) is False
    assert _challenge(expires_at=100.0).expired(now=100) is True


# ── begin ─────────────────────────────────────────────────────────────────
def test_begin_reads_the_measured_answer():
    record = []
    challenge = device.begin(
        send=_sender(
            200,
            {
                "device_auth_id": "dev-9",
                "user_code": "ABCD-1234",
                "interval": "5",
                "expires_at": "2026-12-06T12:00:00Z",
            },
            record=record,
        )
    )
    assert challenge.device_auth_id == "dev-9"
    assert challenge.user_code == "ABCD-1234"
    assert challenge.interval == 5.0
    assert challenge.expires_at > 0
    assert record[0][0] == device.USER_CODE_URL
    assert record[0][1] == {"client_id": device.CLIENT_ID}


def test_begin_defaults_when_interval_is_missing_nonsense_or_negative():
    base = {"device_auth_id": "dev", "user_code": "code", "expires_at": "2026-12-06T12:00:00Z"}
    assert device.begin(send=_sender(200, dict(base))).interval == device.DEFAULT_INTERVAL
    assert device.begin(send=_sender(200, {**base, "interval": "soon"})).interval == device.DEFAULT_INTERVAL
    assert device.begin(send=_sender(200, {**base, "interval": 0})).interval == device.DEFAULT_INTERVAL
    assert device.begin(send=_sender(200, {**base, "interval": 2})).interval == 2.0


def test_begin_defaults_the_lifetime_when_expiry_is_unreadable():
    challenge = device.begin(
        send=_sender(200, {"device_auth_id": "d", "user_code": "c", "expires_at": "tomorrow"})
    )
    assert challenge.expires_at > 0


def test_begin_rejects_an_answer_without_an_attempt_id():
    with pytest.raises(AuthError, match="no attempt id"):
        device.begin(send=_sender(200, {"user_code": "c"}))


def test_begin_reports_a_refusal_with_the_code_and_message():
    with pytest.raises(AuthError) as raised:
        device.begin(
            send=_sender(400, {"error": {"code": "invalid_client", "message": "This app is unavailable"}})
        )
    assert "invalid_client" in str(raised.value)
    assert "This app is unavailable" in str(raised.value)


def test_begin_reports_a_refusal_without_a_code():
    with pytest.raises(AuthError, match=r"HTTP 503"):
        device.begin(send=_sender(503, {}))


def test_begin_wraps_a_transport_failure():
    with pytest.raises(AuthError, match="could not reach OpenAI"):
        device.begin(send=_sender(0, TransportError("no route")))


# ── poll ─────────────────────────────────────────────────────────────────
def test_poll_expired_code_does_not_call_the_endpoint():
    def send(*args, **kwargs):
        raise AssertionError("must not poll an expired code")

    result = device.poll(_challenge(expires_at=50.0), send=send, now=100.0)
    assert result.kind == "expired"
    assert "expired" in result.message


def test_poll_transport_failure_stays_pending():
    result = device.poll(_challenge(), send=_sender(0, TransportError("dropped")))
    assert result.kind == "pending"


def test_poll_pending_code_is_pending():
    body = {"error": {"code": device.PENDING_CODE}}
    assert device.poll(_challenge(), send=_sender(403, body)).kind == "pending"


@pytest.mark.parametrize("code", [device.NOT_FOUND_CODE, device.USER_CODE_MISMATCH_CODE])
def test_poll_known_failure_codes_are_terminal(code):
    result = device.poll(_challenge(), send=_sender(400, {"error": {"code": code}}))
    assert result.kind == "failed"
    assert result.message


def test_poll_generic_error_reports_status_code_and_message():
    result = device.poll(
        _challenge(), send=_sender(500, {"error": {"code": "server_error", "message": "down"}})
    )
    assert result.kind == "failed"
    assert result.message == 'OpenAI reported "server_error": down'
    plain = device.poll(_challenge(), send=_sender(500, {}))
    assert "HTTP 500" in plain.message


def test_poll_approved_without_authorization_code_fails():
    result = device.poll(_challenge(), send=_sender(200, {"code_verifier": "v"}))
    assert result.kind == "failed"
    assert "no authorization code" in result.message


def test_poll_approved_without_verifier_fails():
    result = device.poll(_challenge(), send=_sender(200, {"authorization_code": "c"}))
    assert result.kind == "failed"
    assert "no code verifier" in result.message


def test_poll_reports_an_exchange_failure_as_failed(monkeypatch):
    def explode(**kwargs):
        raise AuthError("OpenAI would not exchange the authorization code")

    monkeypatch.setattr(device, "exchange_authorization_code", explode)
    result = device.poll(
        _challenge(), send=_sender(200, {"authorization_code": "c", "code_verifier": "v"})
    )
    assert result.kind == "failed"
    assert "exchange" in result.message


# ── exchange ─────────────────────────────────────────────────────────────
def _id_token(account_id: str = "account-1") -> str:
    import base64
    import json

    payload = {
        "email": "dev@example.com",
        "https://api.openai.com/auth": {"chatgpt_account_id": account_id},
    }
    segment = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"header.{segment}.sig"


def test_exchange_sends_the_pkce_pair_and_reads_the_session():
    record = []
    body = {
        "access_token": "at",
        "refresh_token": "rt",
        "id_token": _id_token(),
    }
    session = device.exchange_authorization_code(
        code="auth-code",
        code_verifier="verifier",
        send=_sender(200, body, record=record),
    )
    assert session.access_token == "at"
    url, fields = record[0]
    assert url == device.TOKEN_URL
    assert fields["grant_type"] == "authorization_code"
    assert fields["code"] == "auth-code"
    assert fields["code_verifier"] == "verifier"
    assert fields["redirect_uri"] == device.DEVICE_REDIRECT_URI
    assert fields["client_id"] == device.CLIENT_ID


def test_exchange_reports_a_refusal():
    with pytest.raises(AuthError) as raised:
        device.exchange_authorization_code(
            code="c", code_verifier="v", send=_sender(401, {"error": {"code": "token_expired", "message": "stale"}})
        )
    assert "stale" in str(raised.value)
    assert "token_expired" in str(raised.value)
    assert "Sign in again" in str(raised.value)


def test_exchange_wraps_a_transport_failure():
    with pytest.raises(AuthError, match="could not reach OpenAI"):
        device.exchange_authorization_code(code="c", code_verifier="v", send=_sender(0, TransportError("x")))


def test_begin_rejects_an_answer_without_a_user_code():
    with pytest.raises(AuthError, match="no user code"):
        device.begin(send=_sender(200, {"device_auth_id": "d"}))


def test_parse_expiry_ignores_non_strings():
    assert device._parse_expiry(None) == 0.0
    assert device._parse_expiry(123) == 0.0
    assert device._parse_expiry("") == 0.0
    assert device._parse_expiry("2026-12-06T12:00:00Z") > 0
