"""Permission request models, categories and decision policies."""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from agt.utils import iso_now, new_id


class PermissionCategory(StrEnum):
    SHELL = "shell"
    FILE_WRITE = "file_write"
    FILE_DELETE = "file_delete"
    NETWORK = "network"
    GIT = "git"
    AGENT_SPAWN = "agent_spawn"
    WORKSPACE_MODIFY = "workspace_modify"
    EXTERNAL = "external"


class PermissionDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


class RequestStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    AUTO_APPROVED = "auto_approved"
    REJECTED = "rejected"
    AUTO_DENIED = "auto_denied"
    EXPIRED = "expired"


class PermissionPolicyTable:
    """Category -> decision mapping with validated defaults."""

    DEFAULTS: ClassVar[dict[PermissionCategory, PermissionDecision]] = {
        PermissionCategory.SHELL: PermissionDecision.ASK,
        PermissionCategory.FILE_WRITE: PermissionDecision.ASK,
        PermissionCategory.FILE_DELETE: PermissionDecision.DENY,
        PermissionCategory.NETWORK: PermissionDecision.ASK,
        PermissionCategory.GIT: PermissionDecision.ALLOW,
        PermissionCategory.AGENT_SPAWN: PermissionDecision.ALLOW,
        PermissionCategory.WORKSPACE_MODIFY: PermissionDecision.ASK,
        PermissionCategory.EXTERNAL: PermissionDecision.ASK,
    }

    def __init__(self, overrides: dict[str, str] | None = None) -> None:
        self._policies: dict[PermissionCategory, PermissionDecision] = dict(self.DEFAULTS)
        for category, decision in (overrides or {}).items():
            cat = PermissionCategory(category)
            dec = PermissionDecision(decision)
            self._policies[cat] = dec

    def decide(self, category: PermissionCategory | str) -> PermissionDecision:
        try:
            cat = PermissionCategory(category)
        except ValueError:
            # Unknown categories are conservatively gated behind a prompt.
            return PermissionDecision.ASK
        return self._policies.get(cat, PermissionDecision.ASK)

    def snapshot(self) -> dict[str, str]:
        return {cat.value: dec.value for cat, dec in self._policies.items()}


def new_request_id() -> str:
    return new_id("perm")


def request_payload(
    *,
    agent_id: str,
    session_id: str | None,
    category: str,
    operation: str,
    args: dict,
    reason: str | None,
) -> dict:
    return {
        "agent_id": agent_id,
        "session_id": session_id,
        "category": category,
        "operation": operation,
        "args": args,
        "reason": reason,
        "timestamp": iso_now(),
    }
