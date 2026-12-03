"""Authentication and identity binding for IPC connections.

Local processes are authenticated through kernel-provided peer credentials
(SO_PEERCRED). Agent processes must additionally register an identity that
matches what the process supervisor spawned, which prevents an arbitrary
local process from impersonating a managed agent.
"""

from __future__ import annotations

import logging
from typing import Protocol

from agt.exceptions import AgentIdentityError, AuthenticationError
from agt.ipc.protocol import KIND_AGENT, KIND_CLI, KIND_TUI

logger = logging.getLogger(__name__)

VALID_KINDS = {KIND_TUI, KIND_CLI, KIND_AGENT}


class AgentRegistrationValidator(Protocol):
    """Validates agent registrations against supervisor records."""

    def validate_registration(
        self, agent_id: str, process_instance_id: str, peer_pid: int | None
    ) -> dict: ...


class AuthManager:
    """Performs the hello handshake and binds identities to connections."""

    def __init__(self, agent_validator: AgentRegistrationValidator | None = None) -> None:
        self._agent_validator = agent_validator

    async def authenticate(self, conn, payload: dict) -> dict:
        """Process a ``runtime.hello`` payload; returns the welcome payload."""
        if conn.authenticated:
            raise AuthenticationError("connection already authenticated")
        kind = payload.get("client_kind")
        if kind not in VALID_KINDS:
            raise AuthenticationError(
                f"client_kind must be one of {sorted(VALID_KINDS)}, got {kind!r}"
            )
        conn.client_kind = kind

        welcome: dict = {"client_kind": kind, "peer_pid": conn.peer_pid}

        if kind == KIND_AGENT:
            agent_id = payload.get("agent_id")
            instance_id = payload.get("process_instance_id")
            if not agent_id or not instance_id:
                raise AuthenticationError("agents must provide agent_id and process_instance_id")
            if self._agent_validator is None:
                raise AuthenticationError("runtime does not accept agent registrations")
            try:
                context = self._agent_validator.validate_registration(
                    agent_id, instance_id, conn.peer_pid
                )
            except AgentIdentityError:
                logger.warning(
                    "rejected agent registration: agent=%s instance=%s peer_pid=%s",
                    agent_id,
                    instance_id,
                    conn.peer_pid,
                )
                raise
            conn.agent_id = agent_id
            conn.process_instance_id = instance_id
            conn.capabilities = payload.get("capabilities") or {}
            welcome["agent_id"] = agent_id
            welcome["context"] = context
        else:
            conn.capabilities = payload.get("capabilities") or {}

        conn.authenticated = True
        logger.info(
            "client authenticated: kind=%s agent=%s conn=%s pid=%s",
            kind,
            conn.agent_id,
            conn.connection_id,
            conn.peer_pid,
        )
        return welcome

    def assert_authorized_source(self, conn, frame) -> None:
        """Reject frames whose source agent differs from the bound identity."""
        if (
            frame.source
            and frame.source.agent_id
            and conn.agent_id
            and frame.source.agent_id != conn.agent_id
        ):
            raise AgentIdentityError(
                    f"source agent {frame.source.agent_id!r} does not match bound"
                    f" identity {conn.agent_id!r}"
                )

    def require_authenticated(self, conn, action: str) -> None:
        if not conn.authenticated:
            raise AuthenticationError(f"must send runtime.hello before {action}")
