"""Device sign-in and credential renewal independent of HTTP and storage."""

import hashlib
import logging
import re
import secrets
import time
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from typing import Protocol

from agt.auth import device, refresh
from agt.auth.credentials import ChatGPTSession
from agt.providers.chatgpt import CodexCredential
from agt.session_api.completion import DEFAULT_MODEL

LOGGER = logging.getLogger("agt-session")
SESSION_LIFETIME = 30 * 24 * 60 * 60
KEY_PREFIX = "sk_agt_"
KEY_PATTERN = re.compile(r"(?:sk_)?agt_[a-zA-Z0-9_-]{43}")


def key_digest(key: str) -> bytes:
    return hashlib.sha256(key.encode("ascii")).digest()


class SessionTransaction(Protocol):
    def create(self, key: str, expires: float, payload: dict) -> None: ...
    def get(self, key: str, *, lock: bool = False) -> dict | None: ...
    def update(self, key: str, expires: float, payload: dict) -> None: ...
    def delete(self, key: str) -> None: ...


class SessionStore(Protocol):
    def initialize(self) -> None: ...
    def transaction(self) -> AbstractContextManager[SessionTransaction]: ...


class RenewalUnavailable(Exception):
    pass


@dataclass
class BrowserSession:
    key: str = ""
    record: dict | None = None
    message: str = ""

    def payload(self) -> dict:
        if not self.record:
            return {"status": "signed_out", "message": self.message}
        if "session" in self.record:
            return {"status": "signed_in", "api_key": self.key, "model": DEFAULT_MODEL}
        challenge = self.record["challenge"]
        return {
            "status": "pending",
            "code": challenge["user_code"],
            "verification_url": device.VERIFY_URL,
            "interval": challenge["interval"],
            "expires_at": challenge["expires_at"],
        }

    def cookie(self) -> tuple[str, int]:
        if not self.record:
            return "", 0
        expires = (
            self.record["expires"] if "session" in self.record else self.record["challenge"]["expires_at"]
        )
        return self.key, max(1, round(expires - time.time()))


class Sessions:
    def __init__(self, store: SessionStore):
        self.store = store

    def state(self, key: str) -> BrowserSession:
        if not key:
            return BrowserSession()
        with self.store.transaction() as transaction:
            return BrowserSession(key, transaction.get(key))

    def start(self, old_key: str) -> BrowserSession:
        current = self.state(old_key)
        if current.record:
            return current
        challenge = device.begin(timeout=20)
        key = f"{KEY_PREFIX}{secrets.token_urlsafe(32)}"
        record = {"challenge": asdict(challenge), "poll_after": time.time() + challenge.interval}
        with self.store.transaction() as transaction:
            transaction.create(key, challenge.expires_at, record)
        return BrowserSession(key, record)

    def poll(self, key: str) -> BrowserSession:
        if not key:
            return BrowserSession()
        approved = False
        with self.store.transaction() as transaction:
            record = transaction.get(key, lock=True)
            if not record or "challenge" not in record or time.time() < record["poll_after"]:
                return BrowserSession(key, record)
            challenge = device.DeviceCodeChallenge(**record["challenge"])
            result = device.poll(challenge, timeout=15)
            if result.kind == "pending":
                record["poll_after"] = time.time() + challenge.interval
                transaction.update(key, challenge.expires_at, record)
            elif result.session:
                expires = time.time() + SESSION_LIFETIME
                record = {"session": result.session.to_dict(), "expires": expires}
                transaction.update(key, expires, record)
                approved = True
            else:
                transaction.delete(key)
                return BrowserSession(message=result.message)
        if approved:
            LOGGER.info("ChatGPT device sign-in completed")
        return BrowserSession(key, record)

    def logout(self, key: str) -> None:
        if key:
            with self.store.transaction() as transaction:
                transaction.delete(key)

    def credential(self, key: str) -> CodexCredential | None:
        with self.store.transaction() as transaction:
            record = transaction.get(key)
        if not record or "session" not in record:
            return None
        session = ChatGPTSession.from_dict(record["session"])
        if session.needs_refresh():
            session = self.renew(key)
        if session is None:
            return None
        return CodexCredential(session.access_token, session.account_id, key_digest(key).hex())

    def renew(self, key: str) -> ChatGPTSession | None:
        with self.store.transaction() as transaction:
            record = transaction.get(key, lock=True)
            if not record or "session" not in record:
                return None
            current = ChatGPTSession.from_dict(record["session"])
            if not current.needs_refresh():
                return current
            result = refresh.refresh(current, timeout=15)
            if result.session:
                record["session"] = result.session.to_dict()
                transaction.update(key, record["expires"], record)
                return result.session
            if result.kind == "reauthenticate":
                transaction.delete(key)
                return None
            if current.expired():
                raise RenewalUnavailable()
            return current
