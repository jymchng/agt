"""Import a Codex CLI login into agt's ChatGPT credential store.

Codex keeps its session in ``~/.codex/auth.json``; agt keeps the same facts in
``$XDG_DATA_HOME/agt/chatgpt.json`` with mode ``0600``. This converts one to the
other (never printing a token) so an existing subscription sign-in can be used
by ``agt`` without repeating the device flow.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "src")

from agt.auth.credentials import ChatGPTSession, claims, store_session


def auth_claim(id_token: str) -> dict:
    payload = claims(id_token)
    value = payload.get("https://api.openai.com/auth")
    return value if isinstance(value, dict) else {}


def main() -> int:
    source = Path(sys.argv[1] if len(sys.argv) > 1 else "~/.codex/auth.json").expanduser()
    if not source.exists():
        print(f"no Codex login at {source}", file=sys.stderr)
        return 2
    data = json.loads(source.read_text())
    tokens = data.get("tokens") or {}
    id_token = tokens.get("id_token") or ""
    if not id_token:
        print("the Codex login has no id token", file=sys.stderr)
        return 2
    auth = auth_claim(id_token)
    payload = claims(id_token)
    session = ChatGPTSession(
        access_token=tokens.get("access_token") or "",
        id_token=id_token,
        refresh_token=tokens.get("refresh_token") or "",
        account_id=auth.get("chatgpt_account_id") or tokens.get("account_id") or "",
        email=payload.get("email") or "",
        plan_type=auth.get("chatgpt_plan_type") or "",
        client_id=(tokens.get("oauth_provenance") or {}).get("client_id") or "",
    )
    # Codex does not record an absolute expiry; treat the token as fresh for the
    # remainder of the hour it was minted for, which the source refreshes as it
    # closes in.
    import time

    session.expires_at = time.time() + 3300
    path = store_session(session)
    print(f"wrote {path} (mode {oct(path.stat().st_mode & 0o777)})")
    print(f"account {session.account_id[:8]}… plan {session.plan_type or 'unknown'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
