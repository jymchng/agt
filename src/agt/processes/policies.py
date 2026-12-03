"""Restart policies and exponential backoff calculation."""

from __future__ import annotations

import logging

from agt.config.models import RestartPolicy
from agt.processes.models import ProcessExitKind

logger = logging.getLogger(__name__)


class RestartCalculator:
    """Decides whether and when to restart a process after exit."""

    def __init__(
        self,
        *,
        max_attempts: int = 5,
        backoff_base: float = 0.5,
        backoff_max: float = 30.0,
    ) -> None:
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max

    def should_restart(
        self,
        policy: RestartPolicy | str,
        *,
        exit_kind: ProcessExitKind,
        exit_code: int | None,
        explicitly_stopped: bool,
        completed_ok: bool = False,
        attempts: int = 0,
    ) -> bool:
        """Decide if a restart is warranted.

        The supervisor MUST NOT blindly restart agents that already completed
        successfully or were explicitly terminated (PRD 5.3).
        """
        if explicitly_stopped or completed_ok:
            return False
        policy = RestartPolicy(policy)
        if policy is RestartPolicy.NEVER:
            return False
        if attempts >= self.max_attempts:
            logger.warning(
                "restart budget exhausted after %d attempts; giving up", attempts
            )
            return False
        if policy is RestartPolicy.ALWAYS:
            return True
        if policy is RestartPolicy.ON_FAILURE:
            return exit_kind in (ProcessExitKind.FAILURE, ProcessExitKind.SIGNAL)
        if policy is RestartPolicy.ON_DISCONNECT:
            return exit_kind in (ProcessExitKind.DISCONNECT,)
        return False

    def backoff_delay(self, attempt: int) -> float:
        """Exponential backoff capped at ``backoff_max``.

        Attempt numbering starts at 1: first restart waits ``backoff_base``.
        """
        attempt = max(attempt, 1)
        delay = self.backoff_base * (2 ** (attempt - 1))
        return min(delay, self.backoff_max)
