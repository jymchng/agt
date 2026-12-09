"""Device sign-in and credential renewal independent of HTTP and storage."""

import base64
import hashlib
import hmac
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
from agt_session.completion import DEFAULT_MODEL

LOGGER = logging.getLogger("agt-session")
SESSION_LIFETIME = 30 * 24 * 60 * 60
KEY_PREFIX = "sk_agt_"
KEY_PATTERN = re.compile(r"(?:sk_)?agt_[a-zA-Z0-9_-]{43}")
BROWSER_PATTERN = re.compile(r"agt_browser_[a-zA-Z0-9_-]{43}")
MAX_KEYS = 30
ORIGINAL_KEY = "original"


def key_digest(key: str) -> bytes:
    return hashlib.sha256(key.encode("ascii")).digest()


class SessionTransaction(Protocol):
    def create(self, key: bytes, expires: float, payload: dict) -> None: ...
    def get(self, key: bytes, *, lock: bool = False) -> dict | None: ...
    def update(self, key: bytes, expires: float, payload: dict) -> None: ...
    def delete(self, key: bytes) -> None: ...


class SessionStore(Protocol):
    def initialize(self) -> None: ...
    def transaction(self) -> AbstractContextManager[SessionTransaction]: ...


class RenewalUnavailable(Exception):
    pass


class KeyErrorResponse(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def derive_api_key(browser_key: str, identifier: str) -> str:
    if identifier == ORIGINAL_KEY:
        return browser_key
    digest = hmac.digest(
        browser_key.encode("ascii"), f"agt session API key:{identifier}".encode("ascii"), "sha256"
    )
    return KEY_PREFIX + base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def key_metadata(browser_key: str, record: dict) -> list[dict]:
    keys = list(record.get("keys", []))
    if KEY_PATTERN.fullmatch(browser_key) and not record.get("original_revoked"):
        keys.insert(
            0,
            {
                "id": ORIGINAL_KEY,
                "name": record.get("original_name", "Original key"),
                "suffix": browser_key[-4:],
            },
        )
    return keys


@dataclass
class BrowserSession:
    key: str = ""
    record: dict | None = None
    message: str = ""

    def payload(self) -> dict:
        if not self.record:
            return {"status": "signed_out", "message": self.message}
        if "session" in self.record:
            session = ChatGPTSession.from_dict(self.record["session"])
            account = {"email": session.email, "plan": session.plan_type}
            if not session.email:
                account["account_id"] = session.account_id
            return {
                "status": "signed_in",
                "account": account,
                "keys": key_metadata(self.key, self.record),
                "model": DEFAULT_MODEL,
            }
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
            return BrowserSession(key, transaction.get(key_digest(key)))

    def start(self, old_key: str) -> BrowserSession:
        current = self.state(old_key)
        if current.record:
            return current
        challenge = device.begin(timeout=20)
        key = f"agt_browser_{secrets.token_urlsafe(32)}"
        record = {"challenge": asdict(challenge), "poll_after": time.time() + challenge.interval}
        with self.store.transaction() as transaction:
            transaction.create(key_digest(key), challenge.expires_at, record)
        return BrowserSession(key, record)

    def poll(self, key: str) -> BrowserSession:
        if not key:
            return BrowserSession()
        approved = False
        owner = key_digest(key)
        with self.store.transaction() as transaction:
            record = transaction.get(owner, lock=True)
            if not record or "challenge" not in record or time.time() < record["poll_after"]:
                return BrowserSession(key, record)
            challenge = device.DeviceCodeChallenge(**record["challenge"])
            result = device.poll(challenge, timeout=15)
            if result.kind == "pending":
                record["poll_after"] = time.time() + challenge.interval
                transaction.update(owner, challenge.expires_at, record)
            elif result.session:
                expires = time.time() + SESSION_LIFETIME
                record = {"session": result.session.to_dict(), "expires": expires}
                transaction.update(owner, expires, record)
                if BROWSER_PATTERN.fullmatch(key):
                    self.add_key(transaction, key, record, "Default")
                approved = True
            else:
                transaction.delete(owner)
                return BrowserSession(message=result.message)
        if approved:
            LOGGER.info("ChatGPT device sign-in completed")
        return BrowserSession(key, record)

    def logout(self, key: str) -> None:
        if key:
            owner = key_digest(key)
            with self.store.transaction() as transaction:
                record = transaction.get(owner, lock=True)
                for entry in record.get("keys", []) if record else ():
                    transaction.delete(key_digest(derive_api_key(key, entry["id"])))
                transaction.delete(owner)

    def add_key(self, transaction: SessionTransaction, browser_key: str, record: dict, name: str) -> dict:
        identifier = secrets.token_hex(16)
        raw = derive_api_key(browser_key, identifier)
        metadata = {"id": identifier, "name": name, "suffix": raw[-4:]}
        owner = key_digest(browser_key)
        transaction.create(
            key_digest(raw), record["expires"], {"key_owner": owner.hex(), "key_id": identifier}
        )
        record.setdefault("keys", []).append(metadata)
        transaction.update(owner, record["expires"], record)
        return metadata

    def manage_key(self, browser_key: str, action: str, body: dict) -> dict:
        if not browser_key:
            raise KeyErrorResponse(401, "Sign in to manage session keys.")
        owner = key_digest(browser_key)
        with self.store.transaction() as transaction:
            record = transaction.get(owner, lock=True)
            if not record or "session" not in record:
                raise KeyErrorResponse(401, "Sign in to manage session keys.")
            keys = key_metadata(browser_key, record)
            if action in ("create", "rename"):
                name = body.get("name")
                if action == "create" and "name" not in body:
                    used = {key["name"] for key in keys}
                    name = next(
                        f"Key {number}" for number in range(1, MAX_KEYS + 2) if f"Key {number}" not in used
                    )
                if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
                    raise KeyErrorResponse(400, "Enter a key name between 1 and 60 characters.")
                name = name.strip()
            if action == "create":
                if len(keys) >= MAX_KEYS:
                    raise KeyErrorResponse(409, f"Revoke a key before creating more than {MAX_KEYS}.")
                entry = self.add_key(transaction, browser_key, record, name)
                return {"keys": key_metadata(browser_key, record), "created": entry["id"]}

            identifier = body.get("id")
            entry = next((item for item in keys if item["id"] == identifier), None)
            if entry is None:
                raise KeyErrorResponse(404, "This key is no longer available.")
            if action == "reveal":
                return {"key": derive_api_key(browser_key, identifier)}
            if action == "rename":
                if identifier == ORIGINAL_KEY:
                    record["original_name"] = name
                else:
                    entry["name"] = name
            elif identifier == ORIGINAL_KEY:
                record["original_revoked"] = True
            else:
                transaction.delete(key_digest(derive_api_key(browser_key, identifier)))
                record["keys"] = [item for item in record["keys"] if item["id"] != identifier]
            transaction.update(owner, record["expires"], record)
            return {"keys": key_metadata(browser_key, record)}

    def credential(self, key: str) -> CodexCredential | None:
        owner = key_digest(key)
        with self.store.transaction() as transaction:
            record = transaction.get(owner)
            if record and "key_owner" in record:
                reference = record
                owner = bytes.fromhex(reference["key_owner"])
                record = transaction.get(owner)
                if record and not any(item["id"] == reference["key_id"] for item in record.get("keys", [])):
                    return None
            elif record and record.get("original_revoked"):
                return None
        if not record or "session" not in record:
            return None
        session = ChatGPTSession.from_dict(record["session"])
        if session.needs_refresh():
            session = self.renew(owner)
        if session is None:
            return None
        return CodexCredential(session.access_token, session.account_id, owner.hex())

    def renew(self, key: bytes) -> ChatGPTSession | None:
        with self.store.transaction() as transaction:
            record = transaction.get(key, lock=True)
            if not record or "session" not in record:
                return None
            current = ChatGPTSession.from_dict(record["session"])
            if not current.needs_refresh():
                return current
            result = refresh.refresh(current, timeout=15)
            if result.session:
                renewed = result.session
                renewed.email = renewed.email or current.email
                renewed.plan_type = renewed.plan_type or current.plan_type
                record["session"] = renewed.to_dict()
                transaction.update(key, record["expires"], record)
                return renewed
            if result.kind == "reauthenticate":
                transaction.delete(key)
                return None
            if current.expired():
                raise RenewalUnavailable()
            return current
