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
from agt.plugins import points, registry

logger = logging.getLogger(__name__)

VALID_KINDS = registry(
    "ipc.client_kinds",
    dict.fromkeys((KIND_TUI, KIND_CLI, KIND_AGENT), True),
    "Client kinds the hello handshake accepts (the keys).",
)
AUTHENTICATE = points.declare(
    "ipc.authenticate", "around", "A client says hello: (connection, payload) -> welcome; raise to refuse."
)


class AgentRegistrationValidator(Protocol):
    """Validates agent registrations against supervisor records."""

    def validate_registration(
        self, agent_id: str, process_instance_id: str, peer_pid: int | None
    ) -> dict: ...


class AuthManager:
    """Performs the hello handshake and binds identities to connections."""

    def __init__(
        self,
        agent_validator: AgentRegistrationValidator | None = None,
        *,
        expected_token: str = "",
    ) -> None:
        self._agent_validator = agent_validator
        #: The credential a token-authenticated connection must present. Empty
        #: means the transport supplies kernel peer credentials (a Unix socket),
        #: so no token is expected and none is accepted: a client cannot pick a
        #: weaker handshake than the daemon configured.
        self.expected_token = expected_token

    async def authenticate(self, conn, payload: dict) -> dict:
        """Process a ``runtime.hello`` payload; returns the welcome payload."""
        return await points.call(AUTHENTICATE, self._authenticate, conn, payload)

    async def _authenticate(self, conn, payload: dict) -> dict:
        if conn.authenticated:
            raise AuthenticationError("connection already authenticated")
        if self.expected_token:
            self._check_token(payload.get("token"))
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
            conn.session_id = context.get("session_id") or None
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

    def _check_token(self, presented: object) -> None:
        """Compare a connection's token with the runtime's, in constant time.

        A missing token and a wrong one fail the same way on purpose: the answer
        must not tell an attacker whether they guessed the shape right. The
        comparison uses :func:`hmac.compare_digest` because a byte-by-byte one
        leaks the length of the shared prefix to an attacker who can time it.
        """
        import hmac

        if not isinstance(presented, str) or not presented:
            raise AuthenticationError("this runtime requires a token")
        if not hmac.compare_digest(presented, self.expected_token):
            raise AuthenticationError("invalid runtime token")

