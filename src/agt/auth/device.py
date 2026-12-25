"""The device-code sign-in, measured against the live endpoints.

**This is not RFC 8628.** OpenAI's discovery document advertises no
``device_authorization_endpoint`` and its ``grant_types_supported`` lists only
``authorization_code`` and ``refresh_token``; what exists is the Codex CLI's own
pair of private paths. Everything recorded here was probed on 2026-12-06 with a
bogus or absent credential (no account was used), and the reference
implementation's own record agrees with every answer:

===========================================================  ==========================================
request                                                       answer
===========================================================  ==========================================
``POST /api/accounts/deviceauth/usercode {"client_id": …}``  ``200 {device_auth_id, user_code,
                                                              interval: "5", expires_at}``
``POST /api/accounts/deviceauth/token`` before approval        ``403 {error:{code:
                                                              "deviceauth_authorization_pending"}}``
``POST /api/accounts/deviceauth/token`` with an unknown id    ``404 {error:{code:
                                                              "deviceauth_not_found"}}``
``POST /api/accounts/deviceauth/token`` wrong user code       ``400 {error:{code:
                                                              "deviceauth_user_code_mismatch"}}``
``POST /oauth/token`` with a stale code                        ``401 {error:{code:"token_expired"}}``
===========================================================  ==========================================

Three details that a standards-based client gets wrong, all of them measured
rather than inferred:

1. **The pending answer is ``403``**, not the RFC's ``400``. A client that keys
   on the status retries nothing and reports a failure while the user is still
   mid-consent.
2. **``interval`` is a string** (``"5"``), not a number.
3. **The success answer is not a token.** It is ``{authorization_code,
   code_challenge, code_verifier}`` — a code plus the PKCE pair the *server*
   chose — and it still has to be exchanged at ``/oauth/token`` with
   ``redirect_uri=https://auth.openai.com/deviceauth/callback``, a URL that
   exists only as a registered redirect and is never visited. Treating the
   ``200`` as a credential produces a flow that dies one step later with an
   unreadable parse error.

Classification keys on the **error code**, not the status, for the same reason:
the codes are the protocol and the statuses have already been wrong once.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from agt.auth.credentials import REFRESH_SKEW_SECONDS, AuthError, ChatGPTSession, session_from_token_response
from agt.auth.http import TransportError, post_form, post_json
from agt.plugins import registry

__all__ = [
    "AUTH_ORIGIN",
    "CLIENT_ID",
    "DEVICE_REDIRECT_URI",
    "VERIFY_URL",
    "DeviceCodeChallenge",
    "DevicePoll",
    "begin",
    "exchange_authorization_code",
    "poll",
    "verification_text",
]

#: The Codex CLI's public client id. The device endpoints are bound to *a*
#: registration, and this is the one observed to answer ``200`` for it; a
#: browser-oriented client id such as ``dynamic_agent_client`` is refused with
#: ``400 invalid_client`` ("This app is unavailable"), so wiring this flow to
#: one would be a button that always fails.
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"

AUTH_ORIGIN = "https://auth.openai.com"

USER_CODE_URL = f"{AUTH_ORIGIN}/api/accounts/deviceauth/usercode"
DEVICE_TOKEN_URL = f"{AUTH_ORIGIN}/api/accounts/deviceauth/token"
TOKEN_URL = f"{AUTH_ORIGIN}/oauth/token"

#: The registered redirect for the device flow: never visited, required so the
#: token exchange carries a ``redirect_uri`` that matches the registration.
DEVICE_REDIRECT_URI = f"{AUTH_ORIGIN}/deviceauth/callback"

#: The Codex CLI builds this browser entry point from its issuer. It redirects
#: through OpenAI's device authorization flow and prompts for sign-in as needed.
VERIFY_URL = f"{AUTH_ORIGIN}/codex/device"
VERIFY_URL_ALTERNATE = f"{AUTH_ORIGIN}/api/accounts/deviceauth/authorize"

#: The scope the CLI requests. ``offline_access`` is what makes a refresh token
#: exist at all; without it the session dies with the access token.
SCOPE = "openid profile email offline_access"

SETTINGS = registry(
    "auth.chatgpt",
    {
        "client_id": CLIENT_ID,
        "scope": SCOPE,
        "user_code_url": USER_CODE_URL,
        "device_token_url": DEVICE_TOKEN_URL,
        "token_url": TOKEN_URL,
        "redirect_uri": DEVICE_REDIRECT_URI,
        "verify_url": VERIFY_URL,
        "verify_url_alternate": VERIFY_URL_ALTERNATE,
        "refresh_skew": REFRESH_SKEW_SECONDS,
    },
    "The ChatGPT sign-in's endpoints, client id, scope, and how early (seconds) a token is refreshed.",
)

#: The three error codes the device poll uses to mean something.
PENDING_CODE = "deviceauth_authorization_pending"
NOT_FOUND_CODE = "deviceauth_not_found"
USER_CODE_MISMATCH_CODE = "deviceauth_user_code_mismatch"

#: Default poll interval and lifetime, used when the answer omits them.
#: Measured: ``expires_at`` is the issue time **plus 900 s**, so ten minutes
#: would have made the code look dead three minutes early — the one direction of
#: error that throws away an attempt the user is still completing.
DEFAULT_INTERVAL = 5.0
DEFAULT_LIFETIME = 900.0

Sender = Callable[..., tuple[int, dict[str, Any]]]


@dataclass(frozen=True)
class DeviceCodeChallenge:
    """One device-code attempt, as a caller needs to show it."""

    device_auth_id: str
    user_code: str
    verify_url: str = field(default_factory=lambda: SETTINGS["verify_url"])
    interval: float = DEFAULT_INTERVAL
    #: Absolute epoch seconds; the code stops working then.
    expires_at: float = 0.0

    def expired(self, *, now: float | None = None) -> bool:
        moment = time.time() if now is None else now
        return self.expires_at > 0 and moment >= self.expires_at


@dataclass(frozen=True)
class DevicePoll:
    """What one poll of the device endpoint means.

    ``kind`` is ``pending`` (keep polling), ``signed_in`` (carries
    :attr:`session`), ``expired`` (the code is dead, start again) or ``failed``
    (terminal; :attr:`message` says why).
    """

    kind: str
    session: ChatGPTSession | None = None
    message: str = ""


def error_code(body: dict[str, Any]) -> str:
    """The machine-readable code in a failure body, from either nesting OpenAI uses."""
    nested = body.get("error")
    if isinstance(nested, dict):
        code = nested.get("code")
        if isinstance(code, str) and code:
            return code
    flat = body.get("code")
    return flat if isinstance(flat, str) else ""


def error_message(body: dict[str, Any], fallback: str) -> str:
    """The human sentence in a failure body, or *fallback*."""
    nested = body.get("error")
    if isinstance(nested, dict):
        message = nested.get("message")
        if isinstance(message, str) and message:
            return message
    for key in ("error_description", "message"):
        value = body.get(key)
        if isinstance(value, str) and value:
            return value
    if isinstance(nested, str) and nested and nested != "invalid_request_error":
        return nested
    return fallback


def verification_text(challenge: DeviceCodeChallenge) -> str:
    """The two lines a terminal shows for a device code."""
    return (
        f"Open {challenge.verify_url} and enter the code: {challenge.user_code}\n"
        f"If that page does not load, try {SETTINGS['verify_url_alternate']}."
    )


def begin(*, send: Sender = post_json, client_id: str | None = None, timeout: float = 30.0) -> DeviceCodeChallenge:
    """Ask OpenAI for a user code.

    Raises :class:`~agt.auth.credentials.AuthError` when the endpoint refuses or
    the answer carries no code: there is nothing useful to show without one, and
    a half-started flow would leave a polling loop with no code to poll for.
    """
    try:
        status, body = send(SETTINGS["user_code_url"], {"client_id": client_id or SETTINGS["client_id"]}, timeout=timeout)
    except TransportError as exc:
        raise AuthError(
            f"the device-code sign-in could not reach OpenAI ({exc}). Check the connection "
            "and try again."
        ) from None
    if status < 200 or status >= 300:
        code = error_code(body)
        detail = f" ({code})" if code else f" (HTTP {status})"
        raise AuthError(
            f"OpenAI refused to start a device-code sign-in{detail}. "
            f"{error_message(body, 'The client may not be registered for it.')}"
        )
    device_auth_id = body.get("device_auth_id")
    user_code = body.get("user_code")
    if not isinstance(device_auth_id, str) or not device_auth_id:
        raise AuthError("OpenAI's device-code response carried no attempt id, so there is nothing to poll.")
    if not isinstance(user_code, str) or not user_code:
        raise AuthError("OpenAI's device-code response carried no user code, so there is nothing to show.")
    # ``interval`` is a STRING in the real answer. Coercing rather than casting
    # keeps a numeric answer working too, and a nonsense value falls back.
    raw_interval = body.get("interval")
    try:
        interval = float(raw_interval) if raw_interval is not None else DEFAULT_INTERVAL
    except (TypeError, ValueError):
        interval = DEFAULT_INTERVAL
    if interval <= 0:
        interval = DEFAULT_INTERVAL
    expires_at = _parse_expiry(body.get("expires_at"))
    return DeviceCodeChallenge(
        device_auth_id=device_auth_id,
        user_code=user_code,
        interval=interval,
        expires_at=expires_at or (time.time() + DEFAULT_LIFETIME),
    )


def _parse_expiry(raw: Any) -> float:
    """Parse the answer's ISO-8601 ``expires_at`` into epoch seconds (``0.0`` if unreadable)."""
    if not isinstance(raw, str) or not raw:
        return 0.0
    from datetime import datetime

    text = raw.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    return parsed.timestamp()


def exchange_authorization_code(
    *,
    code: str,
    code_verifier: str,
    client_id: str | None = None,
    redirect_uri: str | None = None,
    scope: str | None = None,
    send: Sender = post_form,
    timeout: float = 30.0,
    now: float | None = None,
) -> ChatGPTSession:
    """Redeem an authorization code for a session.

    The PKCE verifier is the *server's*, handed back with the code by the device
    endpoint, so the pair is self-consistent and does not have to be generated
    here. This is also the one place that proves the ``200`` above was not a
    credential: nothing before this call is a token.
    """
    client_id = client_id or SETTINGS["client_id"]
    fields = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri or SETTINGS["redirect_uri"],
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    try:
        status, body = send(SETTINGS["token_url"], fields, timeout=timeout)
    except TransportError as exc:
        raise AuthError(f"the token exchange could not reach OpenAI ({exc})") from None
    if status < 200 or status >= 300:
        message = error_message(body, f"the token endpoint answered HTTP {status}")
        code_text = error_code(body)
        suffix = f" ({code_text})" if code_text else ""
        raise AuthError(
            f"OpenAI would not exchange the authorization code: {message}{suffix}. "
            "Sign in again for a fresh code."
        )
    return session_from_token_response(body, client_id=client_id, now=now)


def poll(
    challenge: DeviceCodeChallenge,
    *,
    send: Sender = post_json,
    client_id: str | None = None,
    timeout: float = 30.0,
    now: float | None = None,
) -> DevicePoll:
    """Poll once, and say what the answer means.

    The caller owns the cadence: a poll loop belongs to the caller that can show
    a countdown and cancel, and putting it here would make this untestable
    without a clock. A *transport* failure is ``pending`` rather than
    ``failed``, because the user may still be mid-consent and a dropped packet
    must not throw the attempt away.
    """
    moment = time.time() if now is None else now
    if challenge.expired(now=moment):
        return DevicePoll("expired", message="The code expired. Start the sign-in again for a new one.")
    try:
        status, body = send(
            SETTINGS["device_token_url"],
            {"device_auth_id": challenge.device_auth_id, "user_code": challenge.user_code},
            timeout=timeout,
        )
    except TransportError:
        return DevicePoll("pending")

    code = error_code(body)
    if code == PENDING_CODE:
        return DevicePoll("pending")
    if code == NOT_FOUND_CODE:
        return DevicePoll(
            "failed",
            message="OpenAI does not recognise this sign-in code. Start the sign-in again for a new one.",
        )
    if code == USER_CODE_MISMATCH_CODE:
        return DevicePoll(
            "failed",
            message="OpenAI rejected that combination of attempt and code. Start the sign-in again.",
        )
    if status < 200 or status >= 300:
        detail = f'"{code}"' if code else f"HTTP {status}"
        message = error_message(body, "the sign-in did not complete")
        return DevicePoll("failed", message=f"OpenAI reported {detail}: {message}")

    # Approved: a code plus the server's PKCE pair, NOT tokens.
    authorization_code = body.get("authorization_code")
    verifier = body.get("code_verifier")
    if not isinstance(authorization_code, str) or not authorization_code:
        return DevicePoll(
            "failed",
            message=(
                "OpenAI approved the code but returned no authorization code, so the sign-in "
                "cannot be completed."
            ),
        )
    if not isinstance(verifier, str) or not verifier:
        return DevicePoll(
            "failed",
            message=(
                "OpenAI approved the code but returned no code verifier, so the token exchange "
                "could not be made."
            ),
        )
    try:
        session = exchange_authorization_code(
            code=authorization_code,
            code_verifier=verifier,
            client_id=client_id,
            send=post_form,
            timeout=timeout,
            now=moment,
        )
    except AuthError as exc:
        return DevicePoll("failed", message=str(exc))
    return DevicePoll("signed_in", session=session)
