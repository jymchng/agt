"""The accounts agt can sign in to: what ``agt login <name>`` runs.

Separate from :mod:`agt.auth.login` because the command line needs the names to
build its parser, and must not pay for an HTTP client to print ``--help``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agt.plugins import registry

__all__ = ["LOGINS", "LoginFlow"]


@dataclass(frozen=True)
class LoginFlow:
    """One account ``agt login <name>`` can sign in to.

    ``login`` and ``logout`` raise :class:`~agt.auth.credentials.AuthError` with
    a sentence for the user; ``status`` prints its answer and returns ``None``
    when nobody is signed in. None of them may print a credential.
    """

    login: Callable[[], Any]
    logout: Callable[[], Any]
    status: Callable[[], Any]


def _chatgpt(action: str) -> Callable[[], Any]:
    def run() -> Any:
        from agt.auth import login

        return getattr(login, action)()

    return run


LOGINS = registry(
    "auth.logins",
    {"chatgpt": LoginFlow(_chatgpt("login"), _chatgpt("logout"), _chatgpt("status"))},
    "Name -> LoginFlow: the accounts `agt login <name>` can sign in to.",
)
