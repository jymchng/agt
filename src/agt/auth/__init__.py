"""Signing in with an OpenAI/ChatGPT account, and keeping that session alive.

agt's default model endpoint is an Anthropic-compatible gateway configured in
``[model]``. This package adds a second, opt-in way to reach a model: the
subscription the user already pays for, driven by a ChatGPT account instead of
an API key. Nothing here is required for a normal run, and nothing here changes
the default transport.

The flow is the Codex CLI's **device-code** flow. It is deliberately not
RFC 8628, and :mod:`agt.auth.device` records what was measured rather than what
the standard says, because the two disagree:

* there is no ``device_authorization_endpoint`` in OpenAI's discovery document,
  and ``grant_types_supported`` lists only ``authorization_code`` and
  ``refresh_token``;
* the pending answer is a ``403`` where the RFC says ``400``;
* ``interval`` arrives as a **string**;
* the success answer is *not* a token — it is an authorization code plus a PKCE
  pair the server chose, which still has to be exchanged at ``/oauth/token``.

The device flow is used rather than a browser redirect because a redirect needs
a loopback listener, and that is exactly what an agent runtime cannot rely on:
a remote or containerised agt has no browser on the machine that would receive
it. A short code typed into a page, plus polling, needs nothing to be reachable.

Modules
-------
``device``
    The device-code flow and the token exchange.
``credentials``
    What a signed-in session is, and where it lives on disk (``0600``).
``refresh``
    Keeping the access token fresh, and telling a dead refresh token apart from
    a dropped packet.
"""

from __future__ import annotations

__all__: list[str] = []
