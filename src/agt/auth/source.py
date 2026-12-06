"""A credential source for :class:`agt.providers.chatgpt.ChatGPTProvider`.

The provider needs one coroutine that always yields a usable credential. This
module is the only thing that may refresh and store, so "who can change the
credential" keeps one answer — the same rule the reference implementation
arrives at from the other direction.

What it does, in order, for every one model request:

1. load the stored session (no session → a sentence saying to sign in);
2. if the access token is close to expiry, refresh it and store the result;
3. hand back the token and the account id the ``chatgpt-account-id`` header needs.

A ``retry`` refresh outcome (a dropped packet, a rate limit, a 5xx) **keeps** the
old token and lets the request proceed: a request that fails on a stale token
reports a stale token, whereas signing the user out over a lost packet costs
them their session. A ``reauthenticate`` outcome does the opposite, and says so —
the refresh token will never work again, so there is nothing to retry.
"""

from __future__ import annotations

import logging
from pathlib import Path

from agt.auth.credentials import ChatGPTSession, load_session, store_session
from agt.auth.refresh import refresh
from agt.providers.base import ProviderError
from agt.providers.chatgpt import CodexCredential

__all__ = ["StoredCredentialSource"]

logger = logging.getLogger(__name__)


class StoredCredentialSource:
    """Yields the stored session's credential, refreshing it when it is stale."""

    def __init__(self, path: Path | None = None, *, session_id: str = "") -> None:
        self._path = path
        self._session_id = session_id

    def path(self) -> Path | None:
        return self._path

    def session(self) -> ChatGPTSession | None:
        """The stored session, or ``None``. Raises on an unreadable file."""
        return load_session(self._path)

    async def __call__(self) -> CodexCredential:
        try:
            session = load_session(self._path)
        except Exception as exc:
            raise ProviderError(str(exc)) from None
        if session is None:
            raise ProviderError(
                "no ChatGPT account is signed in. Run `agt login chatgpt` to sign in with the "
                "subscription you already pay for."
            )
        if session.needs_refresh():
            session = await self._renew(session)
        return CodexCredential(session.access_token, session.account_id, self._session_id)

    async def _renew(self, session: ChatGPTSession) -> ChatGPTSession:
        import asyncio

        # The refresh call is blocking stdlib HTTP; keeping it off the loop is
        # what lets a turn stay cancellable while it runs.
        outcome = await asyncio.to_thread(refresh, session)
        if outcome.kind == "refreshed" and outcome.session is not None:
            try:
                store_session(outcome.session, self._path)
            except Exception as exc:  # a store failure must not lose the live token
                logger.warning("could not store the refreshed ChatGPT session: %s", exc)
            return outcome.session
        if outcome.kind == "reauthenticate":
            raise ProviderError(
                f"the ChatGPT session can no longer be renewed: {outcome.reason}"
            )
        # ``retry``: keep the current token and let the request say what happens.
        logger.warning("could not refresh the ChatGPT session (%s); using the current token", outcome.reason)
        return session
