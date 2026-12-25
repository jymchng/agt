"""Keeping a signed-in session alive, and telling two failures apart.

The taxonomy here is the important part, and it is copied from the reference
implementation because it was learned against the live endpoint:

* **A dead refresh token means "sign in again".** Measured codes:
  ``invalid_refresh_token_encoding`` for a malformed one, plus the CLI's own
  strings (``refresh_token_expired``, ``refresh_token_reused``,
  ``refresh_token_invalidated``, ``refresh_token_not_found``) and RFC 6749's
  ``invalid_grant``.
* **Anything else means "retry later".** A rate limit and a malformed request
  are also ``4xx``; treating either as a dead token signs the user out for a
  transient condition, which costs them real work. A dropped packet is not even
  an HTTP status (:class:`agt.auth.http.TransportError`), so it cannot be
  mistaken for one.
* **A refresh must return the same account.** A response carrying a different
  ``chatgpt_account_id`` would point the user's requests at somebody else's
  subscription, so it ends the session rather than being stored.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from agt.auth.credentials import (
    AuthError,
    ChatGPTSession,
    session_from_token_response,
)
from agt.auth.device import SETTINGS
from agt.auth.http import TransportError, post_form
from agt.plugins import points

__all__ = [
    "DEAD_REFRESH_CODES",
    "RefreshOutcome",
    "is_dead_refresh_code",
    "refresh",
    "refresh_body",
]

#: The codes that end a session. Deliberately a list rather than "any 4xx": see
#: the module docstring.
DEAD_REFRESH_CODES: frozenset[str] = frozenset(
    {
        "invalid_refresh_token_encoding",
        "invalid_refresh_token",
        "refresh_token_expired",
        "refresh_token_reused",
        "refresh_token_invalidated",
        "refresh_token_not_found",
        "invalid_grant",
    }
)


AUTH_REFRESH = points.declare(
    "auth.refresh", "around", "Renew a sign-in: (session, send=, url=, timeout=, now=) -> RefreshOutcome. Runs in a thread."
)


@dataclass(frozen=True)
class RefreshOutcome:
    """What one refresh attempt means.

    ``kind`` is ``refreshed`` (carries :attr:`session`), ``reauthenticate``
    (the refresh token is dead; :attr:`reason` says so) or ``retry`` (a
    transport or server problem; the caller keeps the session).
    """

    kind: str
    session: ChatGPTSession | None = None
    reason: str = ""
    status: int | None = None


def is_dead_refresh_code(code: str) -> bool:
    """True when *code* means the refresh token will never work again."""
    return code in DEAD_REFRESH_CODES


def refresh_body(refresh_token: str, *, client_id: str | None = None, scope: str | None = None) -> dict[str, str]:
    """The form fields of a refresh.

    The scope is repeated because the Codex CLI does; the endpoint does not
    document a ``scope`` parameter, and repeating an unsupported parameter at a
    stricter endpoint is how a refresh starts failing for a reason that looks
    like a dead token.
    """
    return {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id or SETTINGS["client_id"],
        "scope": scope or SETTINGS["scope"],
    }


def _code_of(body: dict[str, Any]) -> str:
    nested = body.get("error")
    if isinstance(nested, dict):
        code = nested.get("code")
        if isinstance(code, str) and code:
            return code
        kind = nested.get("type")
        if isinstance(kind, str):
            return kind
    flat = body.get("error_code")
    if isinstance(flat, str):
        return flat
    value = body.get("error")
    return value if isinstance(value, str) else ""


def _message_of(body: dict[str, Any], fallback: str) -> str:
    nested = body.get("error")
    if isinstance(nested, dict):
        message = nested.get("message")
        if isinstance(message, str) and message:
            return message
    for key in ("error_description", "message"):
        value = body.get(key)
        if isinstance(value, str) and value:
            return value
    return fallback


def refresh(
    session: ChatGPTSession,
    *,
    send: Any = post_form,
    url: str | None = None,
    timeout: float = 30.0,
    now: float | None = None,
) -> RefreshOutcome:
    """Redeem *session*'s refresh token for a new access token.

    Never mutates *session*: the caller decides whether to store the result, so
    "who can change the credential" stays one place
    (:func:`agt.auth.credentials.store_session`).
    """
    return points.call(AUTH_REFRESH, _refresh, session, send=send, url=url, timeout=timeout, now=now)


def _refresh(
    session: ChatGPTSession, *, send: Any, url: str | None, timeout: float, now: float | None
) -> RefreshOutcome:
    if not session.refresh_token:
        return RefreshOutcome(
            "reauthenticate",
            reason=(
                "this session has no refresh token, so it cannot be renewed. "
                "Sign in again."
            ),
        )
    client_id = session.client_id or SETTINGS["client_id"]
    try:
        status, body = send(
            url or SETTINGS["token_url"], refresh_body(session.refresh_token, client_id=client_id), timeout=timeout
        )
    except TransportError as exc:
        return RefreshOutcome("retry", reason=f"could not reach the token endpoint ({exc})")

    if 200 <= status < 300:
        try:
            renewed = session_from_token_response(body, client_id=client_id, now=now)
        except AuthError as exc:
            return RefreshOutcome("reauthenticate", reason=str(exc), status=status)
        if renewed.account_id != session.account_id:
            return RefreshOutcome(
                "reauthenticate",
                reason=(
                    "the refreshed token is for a different account than the one you signed "
                    "in with, so the session was ended. Sign in again."
                ),
                status=status,
            )
        if not renewed.refresh_token:
            # A refresh response may omit the refresh token; the old one stays
            # valid in that case, and dropping it would end the session at the
            # next renewal.
            renewed.refresh_token = session.refresh_token
        return RefreshOutcome("refreshed", session=renewed, status=status)

    code = _code_of(body)
    message = _message_of(body, f"the token endpoint answered HTTP {status}")
    if is_dead_refresh_code(code):
        return RefreshOutcome("reauthenticate", reason=message, status=status)
    return RefreshOutcome("retry", reason=message, status=status)


def seconds_until_refresh(session: ChatGPTSession, *, now: float | None = None, skew: float = 60.0) -> float:
    """Seconds until the token should be refreshed (negative once it should have been)."""
    moment = time.time() if now is None else now
    return session.expires_at - skew - moment
