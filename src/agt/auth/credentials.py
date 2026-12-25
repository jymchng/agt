"""What a signed-in ChatGPT session is, and where it lives.

Two rules shape this module.

**A credential is a file with mode ``0600``, never an environment variable and
never a log line.** The IPC transport in this repo made the same choice for the
same reason (``docs/ipc-protocol.md``): an environment variable inherits to
every child process and every ``ps e`` dump, and a log line is forever. The
store here writes to ``$XDG_DATA_HOME/agt/chatgpt.json`` (mode ``0600``) through
a temporary file in the same directory, so a crash mid-write leaves either the
old session or the new one and never half of each.

**The token is not verified here, and that is stated rather than implied.** The
signature belongs to OpenAI and the audience is a client this repository does
not own, so :func:`claims` decodes without checking. Every claim is therefore
treated as user-editable text: it is used for routing (which account a request
is billed to) and for display (e-mail, plan), never to grant a capability. The
server that matters verifies the token itself.
"""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agt.config.paths import data_dir
from agt.plugins import points, registry

__all__ = [
    "SESSION_ENV",
    "AuthError",
    "ChatGPTSession",
    "auth_claim",
    "claims",
    "clear_session",
    "load_session",
    "session_path",
    "store_session",
]

#: Names the session file explicitly, for a deployment with no home directory.
#: A *file* path, never the credential itself: a secret in the environment is
#: readable by every process and lands in `docker inspect`-shaped output.
SESSION_ENV = "AGT_CHATGPT_SESSION"

#: How early the access token must be refreshed before a request, in seconds.
#: A minute is longer than any single request needs to start, and shorter than
#: the token's life, so a request never begins on a token that dies mid-flight.
REFRESH_SKEW_SECONDS = 60

#: The claim namespace OpenAI puts the account facts under.
AUTH_CLAIM = "https://api.openai.com/auth"


SESSION_LOAD = points.declare(
    "auth.session.load", "around", "Read the stored sign-in: (path) -> ChatGPTSession or None. Keep it anywhere."
)
SESSION_STORE = points.declare(
    "auth.session.store", "around", "Save the sign-in: (session, path) -> where it went. The session holds tokens."
)
SESSION_CLEAR = points.declare("auth.session.clear", "around", "Forget the sign-in: (path) -> whether there was one.")


class AuthError(Exception):
    """A sign-in or session operation failed, with a sentence to show a user."""


@dataclass
class ChatGPTSession:
    """One signed-in account, as the provider layer needs it.

    The account id is a separate field rather than a property because it is not
    derivable from the access token: it lives in the id token's
    ``https://api.openai.com/auth`` claim, and the Codex transport sends it as
    its own ``chatgpt-account-id`` header.
    """

    # The tokens stay out of the repr, so no log line or traceback shows them.
    access_token: str = field(repr=False)
    id_token: str = field(repr=False)
    refresh_token: str = field(default="", repr=False)
    #: Absolute epoch seconds, computed from ``expires_in`` when it was issued.
    expires_at: float = 0.0
    #: ``chatgpt_account_id`` from the id token; the ``chatgpt-account-id`` header.
    account_id: str = ""
    #: Display only. Empty when the id token carried no e-mail claim.
    email: str = ""
    #: ``chatgpt_plan_type``, as reported. Informational: it comes from the
    #: user's own token, so it is never used to decide what is allowed.
    plan_type: str = ""
    #: Which client id minted this. Stored **with** the session, because a
    #: refresh must go back to the endpoint that issued the refresh token; a
    #: later config change must not silently invalidate a working session.
    client_id: str = ""
    #: When the store wrote it (epoch seconds), so a stale file is visible.
    obtained_at: float = field(default_factory=time.time)

    def expires_in(self, *, now: float | None = None) -> float:
        """Seconds until the access token expires (negative once it has)."""
        return self.expires_at - (time.time() if now is None else now)

    def needs_refresh(self, *, now: float | None = None) -> bool:
        """True when the access token is close enough to expiry to refresh first."""
        return self.expires_in(now=now) <= registry("auth.chatgpt").get("refresh_skew", REFRESH_SKEW_SECONDS)

    def expired(self, *, now: float | None = None) -> bool:
        return self.expires_in(now=now) <= 0

    def public(self) -> dict[str, Any]:
        """The session without any credential in it, for status output and logs."""
        return {
            "account_id": self.account_id,
            "email": self.email,
            "plan_type": self.plan_type,
            "expires_at": self.expires_at,
            "expired": self.expired(),
            "needs_refresh": self.needs_refresh(),
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatGPTSession:
        def text(key: str) -> str:
            value = data.get(key)
            return value if isinstance(value, str) else ""

        def number(key: str) -> float:
            value = data.get(key)
            return float(value) if isinstance(value, (int, float)) else 0.0

        return cls(
            access_token=text("access_token"),
            id_token=text("id_token"),
            refresh_token=text("refresh_token"),
            expires_at=number("expires_at"),
            account_id=text("account_id"),
            email=text("email"),
            plan_type=text("plan_type"),
            client_id=text("client_id"),
            obtained_at=number("obtained_at"),
        )


def session_path() -> Path:
    """Where the session file lives (``$XDG_DATA_HOME/agt/chatgpt.json``).

    ``AGT_CHATGPT_SESSION`` overrides it, which is how a deployment supplies a
    credential it does not want to place in a home directory: a Wasmer Edge app
    has no ``HOME`` at all, and its filesystem is ephemeral unless a volume is
    mounted. The override names a *file*, so the same 0600 rules apply — it is
    a credential, not a token in an environment variable.
    """
    override = os.environ.get(SESSION_ENV)
    if override:
        return Path(override).expanduser()
    return data_dir() / "chatgpt.json"


def claims(token: str) -> dict[str, Any]:
    """A JWT's payload, decoded but **not** verified; ``{}`` when unreadable.

    Unverified on purpose — see the module docstring. Padding is restored
    because JWT segments drop it, and a malformed token from a proxy error page
    must not raise: it means "no claims", which the caller reports as a missing
    account id rather than as a crash.
    """
    parts = token.split(".")
    if len(parts) < 2 or not parts[1]:
        return {}
    payload = parts[1].replace("-", "+").replace("_", "/")
    payload += "=" * (-len(payload) % 4)
    try:
        raw = base64.b64decode(payload)
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def auth_claim(token: str) -> dict[str, Any]:
    """The ``https://api.openai.com/auth`` claim, or ``{}``."""
    nested = claims(token).get(AUTH_CLAIM)
    return nested if isinstance(nested, dict) else {}


def session_from_token_response(
    body: dict[str, Any],
    *,
    client_id: str,
    now: float | None = None,
) -> ChatGPTSession:
    """Build a :class:`ChatGPTSession` from a token endpoint body.

    Raises :class:`AuthError` when the body has no access token, no id token or
    no account id. Accepting such a body would move the failure to the first
    model request, where it reads as "the model could not be reached" — which is
    exactly the misdiagnosis the reference implementation records.
    """
    access_token = body.get("access_token")
    id_token = body.get("id_token")
    if not isinstance(access_token, str) or not access_token:
        raise AuthError(
            "OpenAI returned a token response with no access token, so the sign-in "
            "cannot be used."
        )
    if not isinstance(id_token, str) or not id_token:
        raise AuthError(
            "OpenAI returned a token response with no id token, so no account could be "
            "identified; this sign-in cannot be used for inference."
        )
    account_id = auth_claim(id_token).get("chatgpt_account_id")
    if not isinstance(account_id, str) or not account_id:
        raise AuthError(
            "OpenAI's id token carries no chatgpt_account_id, so this account cannot be "
            "used for inference. Sign in again; if it repeats, the account may not have "
            "ChatGPT access."
        )
    expires_in = body.get("expires_in")
    seconds = (
        float(expires_in)
        if isinstance(expires_in, (int, float)) and float(expires_in) > 0
        else 600.0
    )
    minted_at = time.time() if now is None else now
    tokens = claims(id_token)
    auth = auth_claim(id_token)
    refresh = body.get("refresh_token")
    email = tokens.get("email")
    plan = auth.get("chatgpt_plan_type")
    return ChatGPTSession(
        access_token=access_token,
        id_token=id_token,
        refresh_token=refresh if isinstance(refresh, str) else "",
        expires_at=minted_at + seconds,
        account_id=account_id,
        email=email if isinstance(email, str) else "",
        plan_type=plan if isinstance(plan, str) else "",
        client_id=client_id,
        obtained_at=minted_at,
    )


def store_session(session: ChatGPTSession, path: Path | None = None) -> Path:
    """Write *session* to disk with mode ``0600``; return the path.

    Written to a sibling temporary file then renamed, so a concurrent reader
    sees either the previous session or this one. The mode is set on the
    temporary file *before* the rename, because ``rename`` keeps the inode's
    mode: creating the destination first and chmod-ing after would leave a
    window in which the credential is world-readable.
    """
    return points.call(SESSION_STORE, _store_session, session, path)


def _store_session(session: ChatGPTSession, path: Path | None = None) -> Path:
    target = path or session_path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    payload = json.dumps(session.to_dict(), indent=2).encode("utf-8")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise AuthError(f"could not write the session file {target}: {exc}") from None
    return target


def load_session(path: Path | None = None) -> ChatGPTSession | None:
    """Read the stored session, or ``None`` when there is none.

    A file that cannot be parsed raises rather than reading as "not signed in":
    a corrupt credential is a fact the user must be told about, and silently
    re-prompting for a sign-in would discard a session that may be recoverable.
    """
    return points.call(SESSION_LOAD, _load_session, path)


def _load_session(path: Path | None = None) -> ChatGPTSession | None:
    target = path or session_path()
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AuthError(f"could not read the session file {target}: {exc}") from None
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise AuthError(
            f"the session file {target} is not valid JSON ({exc}); sign in again to replace it"
        ) from None
    if not isinstance(parsed, dict):
        raise AuthError(f"the session file {target} does not contain an object; sign in again")
    session = ChatGPTSession.from_dict(parsed)
    if not session.access_token:
        raise AuthError(f"the session file {target} holds no access token; sign in again")
    return session


def clear_session(path: Path | None = None) -> bool:
    """Delete the stored session; return whether one was removed.

    ``None`` as the path means the default location. The token is not
    revocation — OpenAI's revocation endpoint is not part of the device flow —
    so this is stated as what it is: the local credential is gone.
    """
    return points.call(SESSION_CLEAR, _clear_session, path)


def _clear_session(path: Path | None = None) -> bool:
    target = path or session_path()
    try:
        target.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise AuthError(f"could not remove the session file {target}: {exc}") from None
    return True
