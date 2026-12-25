"""Permission request models, categories and decision policies."""

from __future__ import annotations

from enum import StrEnum

from agt.plugins import registry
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


CATEGORIES = registry(
    "permissions.categories",
    {
        PermissionCategory.SHELL.value: PermissionDecision.ASK,
        PermissionCategory.FILE_WRITE.value: PermissionDecision.ASK,
        PermissionCategory.FILE_DELETE.value: PermissionDecision.DENY,
        PermissionCategory.NETWORK.value: PermissionDecision.ASK,
        PermissionCategory.GIT.value: PermissionDecision.ALLOW,
        PermissionCategory.AGENT_SPAWN.value: PermissionDecision.ALLOW,
        PermissionCategory.WORKSPACE_MODIFY.value: PermissionDecision.ASK,
        PermissionCategory.EXTERNAL.value: PermissionDecision.ASK,
    },
    "Permission category -> allow, deny or ask. A plugin's entry is above the user's config file.",
)


class PermissionPolicyTable:
    """Category -> decision: the table's defaults, the config's choices, then plugins."""

    def __init__(self, overrides: dict[str, str] | None = None) -> None:
        self._overrides: dict[str, PermissionDecision] = {}
        for category, decision in (overrides or {}).items():
            if category not in CATEGORIES:
                PermissionCategory(category)  # raises: a category nobody defined
            self._overrides[str(category)] = PermissionDecision(decision)

    def decide(self, category: PermissionCategory | str) -> PermissionDecision:
        key = str(category)
        try:
            if key in self._overrides:
                return PermissionDecision(CATEGORIES.resolve(key, self._overrides[key]))
            return PermissionDecision(CATEGORIES.resolve(key))
        except (KeyError, ValueError):
            # Unknown categories are conservatively gated behind a prompt.
            return PermissionDecision.ASK

    def snapshot(self) -> dict[str, str]:
        return {key: self.decide(key).value for key in dict.fromkeys((*CATEGORIES, *self._overrides))}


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
