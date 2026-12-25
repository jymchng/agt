"""Tiny blocking JSON/form transport for the sign-in endpoints.

The provider transport (:mod:`agt.providers.http`) raises a
:class:`~agt.providers.base.ProviderError` that keeps only a sentence, because a
model request has nothing useful to do with an error *code*. Sign-in is the
opposite: every branch of the device flow is decided by a machine-readable
``code`` (``deviceauth_authorization_pending``, ``deviceauth_not_found``,
``invalid_grant``…), so this module returns the status and the parsed body and
lets the caller classify, the way ``src/llm/openai-oauth.ts`` does in the
reference implementation.

Kept separate from the provider client on purpose: a sign-in must not be able to
fail because a model endpoint's retry taxonomy changed.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from agt.plugins import points
from agt.providers.http import open_url

__all__ = ["TransportError", "post_form", "post_json"]


class TransportError(Exception):
    """The request never produced an HTTP answer (DNS, TCP, TLS, timeout).

    Distinct from an HTTP status on purpose: a dropped packet must not be read
    as "these credentials are dead", which would sign a user out over a lost
    connection.
    """


AUTH_SEND = points.declare(
    "auth.http.send",
    "around",
    "One sign-in request: (url, body, content_type, timeout=, headers=) -> (status, parsed body)."
    " Both sides carry credentials: never log them.",
)


def _send(
    url: str,
    body: bytes,
    content_type: str,
    *,
    timeout: float,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    return points.call(AUTH_SEND, _send_now, url, body, content_type, timeout=timeout, headers=headers)


def _send_now(
    url: str,
    body: bytes,
    content_type: str,
    *,
    timeout: float,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", content_type)
    request.add_header("Accept", "application/json")
    request.add_header("User-Agent", "agt-daemon")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with open_url(request, timeout) as reply:
            status = reply.status
            raw = reply.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TransportError(f"request to {url} failed: {exc}") from None
    return status, _decode(raw)


def _decode(raw: bytes) -> dict[str, Any]:
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        # A proxy that answers with an HTML error page is a transport-shaped
        # failure with an HTTP status, not a taxonomy answer.
        return {"_raw": text[:500]}
    return parsed if isinstance(parsed, dict) else {"_raw": text[:500]}


def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: float = 30.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """POST *payload* as JSON; return ``(status, parsed_body)``."""
    return _send(
        url, json.dumps(payload).encode("utf-8"), "application/json", timeout=timeout, headers=headers
    )


def post_form(
    url: str,
    fields: dict[str, str],
    *,
    timeout: float = 30.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """POST *fields* as ``application/x-www-form-urlencoded``; return the same shape.

    The token endpoint is form-first (RFC 6749 §4.1.3), unlike the two device
    endpoints, which take JSON. Getting this wrong answers
    ``invalid_request``, which reads like a bad code rather than a bad body.
    """
    body = urllib.parse.urlencode(fields).encode("utf-8")
    return _send(
        url,
        body,
        "application/x-www-form-urlencoded",
        timeout=timeout,
        headers=headers,
    )
