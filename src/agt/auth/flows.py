"""The accounts agt can sign in to: what ``agt login <name>`` runs.

Separate from :mod:`agt.auth.login` because the command line needs the names to
build its parser, and must not pay for an HTTP client to print ``--help``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from agt.plugins import registry

__all__ = ["LOGINS", "AccountModels", "LoginFlow"]


@dataclass(frozen=True)
class AccountModels:
    """What an account may use."""

    names: list[str]
    #: The one the next request would name, when that is not simply ``[model] name``.
    in_use: str = ""
    #: Lines for the user, such as where the names came from.
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class LoginFlow:
    """One account ``agt login <name>`` can sign in to.

    All raise :class:`~agt.auth.credentials.AuthError` with a sentence for the
    user, and none may print a credential. ``login``, ``logout`` and ``status``
    are called without arguments by the command line, and in a thread with
    ``out=`` by the TUI, where nothing may be printed: it takes one line of text.
    ``logout`` returns ``False`` when there was nothing to remove, ``status``
    ``None`` when nobody is signed in.
    """

    login: Callable[..., Any]
    logout: Callable[..., Any]
    status: Callable[..., Any]
    #: ``([model] section)`` -> the names this account may use, or an
    #: :class:`AccountModels`. ``None`` when there is nothing to ask.
    models: Callable[[Any], AccountModels | Sequence[str]] | None = None
    #: What people call the account; the name in the table by default.
    title: str = ""


def _chatgpt(action: str) -> Callable[..., Any]:
    def run(**options: Any) -> Any:
        from agt.auth import login

        return getattr(login, action)(**options)

    return run


def _chatgpt_models(model: Any) -> AccountModels:
    """A subscription's catalogue belongs to the *account*, so the only honest
    source is the endpoint. A failure to read it is said rather than papered
    over with a guessed list.
    """
    from agt.auth.credentials import AuthError, load_session
    from agt.providers.chatgpt import CodexCredential
    from agt.providers.codex_models import KNOWN_MODELS, discover, pick_default

    session = load_session()
    if session is None:
        raise AuthError("no ChatGPT account is signed in. Run `agt login chatgpt` first.")
    credential = CodexCredential(access_token=session.access_token, account_id=session.account_id)
    names = discover(model.base_url.rstrip("/"), credential, timeout=model.timeout)
    notes = []
    if names is None:
        notes.append("the catalogue could not be read; these are the measured defaults:")
        names = list(KNOWN_MODELS)
    return AccountModels(names, pick_default(model.name, names), notes)


LOGINS = registry(
    "auth.logins",
    {"chatgpt": LoginFlow(_chatgpt("login"), _chatgpt("logout"), _chatgpt("status"), _chatgpt_models, "ChatGPT")},
    "Name -> LoginFlow: the accounts `agt login <name>` can sign in to.",
)
