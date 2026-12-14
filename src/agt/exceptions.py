"""Structured exception hierarchy for agt.

Every error carries a stable machine-readable ``code`` used in IPC error
frames, plus a human-readable message.
"""

from __future__ import annotations

from typing import Any


class AgtError(Exception):
    """Base class for all agt errors."""

    code = "INTERNAL"

    def __init__(self, message: str, *, code: str | None = None, details: Any = None) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.details = details


class ConfigurationError(AgtError):
    code = "CONFIG_INVALID"


class PersistenceError(AgtError):
    code = "PERSISTENCE"


class ProtocolError(AgtError):
    code = "INVALID_MESSAGE"


class AuthenticationError(AgtError):
    code = "UNAUTHORIZED"


class AuthorizationError(AgtError):
    code = "FORBIDDEN"


class AgentIdentityError(AgtError):
    code = "AGENT_ID_MISMATCH"


class NotFoundError(AgtError):
    code = "NOT_FOUND"


class LimitExceededError(AgtError):
    code = "LIMIT_EXCEEDED"


class StateTransitionError(AgtError):
    code = "INVALID_STATE"


class BrokerError(AgtError):
    code = "BROKER"


class QueueFullError(BrokerError):
    code = "BROKER_QUEUE_FULL"


class DeliveryError(BrokerError):
    code = "BROKER_DELIVERY"


class ProcessError(AgtError):
    code = "PROCESS"


class PermissionDeniedError(AgtError):
    code = "PERMISSION_DENIED"


class PermissionTimeoutError(PermissionDeniedError):
    code = "PERMISSION_TIMEOUT"


class WorkspaceError(AgtError):
    code = "WORKSPACE"


class WorkspaceTrustRequiredError(WorkspaceError):
    code = "WORKSPACE_TRUST_REQUIRED"


class PathSafetyError(WorkspaceError):
    code = "PATH_UNSAFE"


class GitError(WorkspaceError):
    code = "GIT"


class OperationTimeoutError(AgtError):
    code = "TIMEOUT"

    def __init__(self, message: str = "operation timed out") -> None:
        super().__init__(message, code="TIMEOUT")


class RuntimeNotRunningError(AgtError):
    code = "RUNTIME_UNAVAILABLE"
