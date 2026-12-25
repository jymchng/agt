"""``agt login`` / ``agt logout``: signing in with a ChatGPT subscription.

The flow, and why each step exists:

1. Ask OpenAI for a user code (:func:`agt.auth.device.begin`).
2. Print the code and the page to type it into, and **wait**.
3. Poll while the user confirms, honouring the answer's own interval, and print
   a visible tick so a long wait does not look like a hang.
4. On approval, exchange the code for a session and store it with mode ``0600``.

Two deliberate choices.

**The code is printed by this process, and the process does not open a browser.**
An agent runtime runs on machines without one — a container, a remote host, a
WASIX guest — and shelling out to ``xdg-open`` there fails in a way that reads as
"sign-in is broken". The user can open the page wherever they like, including on
a phone, which is the whole point of a device code.

**Nothing here ever prints a token.** The account id, e-mail and plan are shown;
the credential is written to the file and never echoed, because a value printed
to a terminal ends up in scrollback, a log, and a pasted bug report.

Cancellation matters: ``Ctrl+C`` during the wait must not leave a stored session
from a half-finished exchange, so the store happens once, after a complete
approval, on the success path only.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from agt.auth import device
from agt.auth.credentials import (
    AuthError,
    ChatGPTSession,
    clear_session,
    load_session,
    session_path,
    store_session,
)
from agt.plugins import points

__all__ = ["describe_session", "login", "logout", "status"]

LOGIN = points.declare(
    "auth.login", "around", "The whole ChatGPT sign-in: (**collaborators, out=) -> ChatGPTSession. Runs in a thread in the TUI."
)
LOGOUT = points.declare("auth.logout", "around", "The ChatGPT sign-out: (out=) -> whether a session was removed.")


def describe_session(session: ChatGPTSession) -> str:
    """A one-line summary with no credential in it."""
    who = session.email or session.account_id or "(unknown account)"
    plan = f" · plan {session.plan_type}" if session.plan_type else ""
    minutes = session.expires_in() / 60.0
    fresh = (
        f"access token valid for {minutes:.0f} min"
        if minutes > 0
        else "access token expired (it will be refreshed on the next request)"
    )
    return f"signed in as {who}{plan} · {fresh}"


def login(
    *,
    out: Callable[[str], None] | None = None,
    pause: Callable[[float], None] | None = None,
    now: Callable[[], float] | None = None,
    begin: Callable[..., device.DeviceCodeChallenge] | None = None,
    poll: Callable[..., device.DevicePoll] | None = None,
    store: Callable[[ChatGPTSession], object] | None = None,
    max_polls: int | None = None,
) -> ChatGPTSession:
    """Run the device-code sign-in to completion; return the stored session.

    Every collaborator is injectable so the whole flow — including the waiting,
    the pending answers and the expiry — is testable without a network or a real
    clock.

    They are resolved *at call time*, not as default arguments. A default
    argument binds the function object at definition time, so replacing
    ``agt.auth.device.begin`` to script a flow would silently do nothing and the
    test would make a real network call — which is exactly what happened once
    while this package was being written. Resolving here keeps the injection
    point where a reader expects it.
    """
    return points.call(
        LOGIN, _login, out=out, pause=pause, now=now, begin=begin, poll=poll, store=store, max_polls=max_polls
    )


def _login(
    *,
    out: Callable[[str], None] | None = None,
    pause: Callable[[float], None] | None = None,
    now: Callable[[], float] | None = None,
    begin: Callable[..., device.DeviceCodeChallenge] | None = None,
    poll: Callable[..., device.DevicePoll] | None = None,
    store: Callable[[ChatGPTSession], object] | None = None,
    max_polls: int | None = None,
) -> ChatGPTSession:
    write = out or (lambda line: print(line, file=sys.stdout))
    wait = pause or time.sleep
    clock = now or time.time
    begin_flow = begin or device.begin
    poll_flow = poll or device.poll
    store_session_result = store or store_session

    challenge = begin_flow()
    write("Sign in with your ChatGPT account.")
    write("")
    write(f"  1. Open  {challenge.verify_url}")
    write(f"  2. Enter {challenge.user_code}")
    write("")
    # Rounded, not truncated: a code with 14m50s left has fifteen minutes, and
    # saying fourteen would understate what the user still has.
    lifetime = round(max(0.0, challenge.expires_at - clock()) / 60.0)
    write(f"The code expires in {lifetime:.0f} minutes. Waiting for approval… (Ctrl+C to cancel)")

    polls = 0
    try:
        while True:
            if challenge.expired(now=clock()):
                raise AuthError(
                    "the code expired before it was approved. Run `agt login chatgpt` again."
                )
            if max_polls is not None and polls >= max_polls:
                raise AuthError("the sign-in was not approved in time.")
            result = poll_flow(challenge)
            polls += 1
            if result.kind == "pending":
                write("  … still waiting")
                wait(challenge.interval)
                continue
            if result.kind == "expired":
                raise AuthError(result.message or "the code expired.")
            if result.kind == "failed":
                raise AuthError(result.message or "the sign-in did not complete.")
            if result.kind != "signed_in" or result.session is None:  # pragma: no cover - defensive
                raise AuthError(f"unexpected sign-in answer {result.kind!r}")
            session = result.session
            path = store_session_result(session)
            write("")
            write(f"✓ {describe_session(session)}")
            write(f"  credential written to {path} (mode 0600)")
            return session
    except KeyboardInterrupt:
        raise AuthError("the sign-in was cancelled; nothing was stored.") from None


def logout(*, out: Callable[[str], None] | None = None) -> bool:
    """Remove the stored session; return whether one was there."""
    return points.call(LOGOUT, _logout, out=out)


def _logout(*, out: Callable[[str], None] | None = None) -> bool:
    write = out or (lambda line: print(line, file=sys.stdout))
    removed = clear_session()
    if removed:
        write(f"signed out: removed {session_path()}")
    else:
        write("not signed in: there is no stored ChatGPT session")
    return removed


def status(*, out: Callable[[str], None] | None = None) -> ChatGPTSession | None:
    """Print the current sign-in state (no credential) and return the session."""
    write = out or (lambda line: print(line, file=sys.stdout))
    session = load_session()
    if session is None:
        write("not signed in — run `agt login chatgpt`")
        return None
    write(describe_session(session))
    if session.needs_refresh():
        write("the access token is due for a refresh; the next request will renew it")
    return session
