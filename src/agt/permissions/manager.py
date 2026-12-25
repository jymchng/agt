"""Permission enforcement: policies, pending requests and approvals.

Permissions are enforced by the runtime, never by the TUI (PRD section 12).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from agt.events.models import (
    PERMISSION_APPROVED,
    PERMISSION_REJECTED,
    PERMISSION_REQUESTED,
)
from agt.exceptions import NotFoundError, PermissionDeniedError
from agt.permissions.models import (
    PermissionDecision,
    PermissionPolicyTable,
    RequestStatus,
    new_request_id,
)
from agt.persistence.repositories.permissions import PermissionRepository
from agt.plugins import PluginVeto, points
from agt.seams import operation as around

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]

DECIDE = points.declare(
    "permission.decide",
    "around",
    "(request) -> 'allow', 'deny' or 'ask'; request has agent_id, session_id, category, operation, args, reason.",
)


class PermissionManager:
    """Evaluates tool/operation permission requests against configured policy."""

    def __init__(
        self,
        repo: PermissionRepository,
        emitter: Emitter,
        *,
        policy_overrides: dict[str, str] | None = None,
        request_timeout: float | None = None,
    ) -> None:
        self.repo = repo
        self.emitter = emitter
        self.policies = PermissionPolicyTable(policy_overrides)
        self.request_timeout = request_timeout
        self._pending_futures: dict[str, asyncio.Future] = {}

    def decide(self, category: str) -> str:
        return self.policies.decide(category).value

    def snapshot_policies(self) -> dict[str, str]:
        return self.policies.snapshot()

    async def _decision(self, request: dict[str, Any], *, always_ask: bool) -> PermissionDecision:
        """The policy's answer. A plugin that fails to give one leaves it to the user."""
        own = self.policies.decide(request["category"])
        if always_ask and own is PermissionDecision.ALLOW:
            own = PermissionDecision.ASK
        if not points.has("around", DECIDE):
            return own

        async def base(request: dict[str, Any]) -> PermissionDecision:
            decision = self.policies.decide(request["category"])
            return PermissionDecision.ASK if always_ask and decision is PermissionDecision.ALLOW else decision

        try:
            answer = points.call_checked(DECIDE, PermissionDecision, base, request)
            return await answer if inspect.isawaitable(answer) else answer
        except PluginVeto as exc:
            raise PermissionDeniedError(str(exc)) from exc
        except Exception as exc:
            culprit = points.raised_by(exc, DECIDE)
            if culprit is None:
                logger.exception("the permission policy failed on %s", request["operation"])
            else:
                points.report(culprit, DECIDE, exc)
            return PermissionDecision.DENY if own is PermissionDecision.DENY else PermissionDecision.ASK

    @around("permission.request", "(manager, **request) -> decision record: judge, and ask the user if needed.")
    async def request(
        self,
        *,
        agent_id: str | None,
        session_id: str | None,
        category: str,
        operation: str,
        args: dict | None = None,
        reason: str | None = None,
        on_requested: Callable[[str], Awaitable[None]] | None = None,
        always_ask: bool = False,
    ) -> dict:
        """Evaluate a permission request; returns the decision record.

        ``allow`` auto-approves, ``deny`` raises PermissionDeniedError,
        ``ask`` parks the request until a user approves or rejects it.

        *on_requested* is awaited with the request id once the request exists
        and is waiting, before the daemon blocks on the answer. A caller that
        has chrome to open for this request (the plan approval dialog, PLAN-04)
        passes it here so the id it puts in the event is one ``respond`` can
        find: announcing the request before it is inserted, as the plan flow
        used to, produced an answer the daemon could not match.

        *always_ask* turns the policy's ``allow`` into ``ask``; ``deny`` stays.
        """
        decision = await self._decision(
            {
                "agent_id": agent_id,
                "session_id": session_id,
                "category": category,
                "operation": operation,
                "args": args or {},
                "reason": reason,
            },
            always_ask=always_ask,
        )
        request_id = new_request_id()
        if decision is PermissionDecision.ALLOW:
            await self.repo.insert(
                request_id=request_id,
                session_id=session_id,
                agent_id=agent_id,
                category=category,
                operation=operation,
                args=args or {},
                reason=reason,
            )
            await self.repo.resolve(request_id, RequestStatus.AUTO_APPROVED.value, "policy")
            await self.emitter(
                PERMISSION_APPROVED,
                session_id=session_id,
                agent_id=agent_id,
                request_id=request_id,
                category=category,
                operation=operation,
                auto=True,
            )
            return {"request_id": request_id, "status": RequestStatus.AUTO_APPROVED.value}

        await self.repo.insert(
            request_id=request_id,
            session_id=session_id,
            agent_id=agent_id,
            category=category,
            operation=operation,
            args=args or {},
            reason=reason,
        )

        if decision is PermissionDecision.DENY:
            await self.repo.resolve(request_id, RequestStatus.AUTO_DENIED.value, "policy")
            await self.emitter(
                PERMISSION_REJECTED,
                session_id=session_id,
                agent_id=agent_id,
                request_id=request_id,
                category=category,
                operation=operation,
                auto=True,
            )
            raise PermissionDeniedError(
                f"operation {operation!r} in category {category!r} is denied by policy"
            )

        # ASK: park until a client responds.
        await self.emitter(
            PERMISSION_REQUESTED,
            session_id=session_id,
            agent_id=agent_id,
            request_id=request_id,
            category=category,
            operation=operation,
            args=args or {},
            reason=reason,
        )
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending_futures[request_id] = future
        if on_requested is not None:
            await on_requested(request_id)
        try:
            if self.request_timeout is not None:
                answer = await asyncio.wait_for(future, timeout=self.request_timeout)
            else:
                answer = await future
        except TimeoutError:
            self._pending_futures.pop(request_id, None)
            await self.repo.resolve(request_id, RequestStatus.EXPIRED.value, "timeout")
            raise PermissionDeniedError(
                f"permission request {request_id} expired without a decision"
            ) from None
        # The future carries the whole answer, not just the boolean: a
        # rejection may come with the comment the user typed (PERM-04), and the
        # model must be told what to do differently rather than only "no".
        approved = bool(answer.get("approve")) if isinstance(answer, dict) else bool(answer)
        note = answer.get("note") if isinstance(answer, dict) else None
        return {
            "request_id": request_id,
            "status": "approved" if approved else "rejected",
            "note": note,
        }

    @around("permission.respond", "(manager, request_id, approve, *, note, by) -> row: the user's answer.")
    async def respond(self, request_id: str, approve: bool, *, note: str | None = None, by: str = "user") -> dict:
        row = await self.repo.get(request_id)
        if row is None:
            raise NotFoundError(f"permission request {request_id!r} not found")
        if row["status"] != RequestStatus.PENDING.value:
            raise NotFoundError(f"permission request {request_id!r} is already {row['status']}")
        status = RequestStatus.APPROVED if approve else RequestStatus.REJECTED
        await self.repo.resolve(request_id, status.value, by, note)
        future = self._pending_futures.pop(request_id, None)
        if future is not None and not future.done():
            # The waiting ``request`` needs the comment too (PERM-04): a
            # rejection that says what to change is a different message to the
            # model than a bare no.
            future.set_result({"approve": approve, "note": note})
        await self.emitter(
            PERMISSION_APPROVED if approve else PERMISSION_REJECTED,
            session_id=row["session_id"],
            agent_id=row["agent_id"],
            request_id=request_id,
            category=row["category"],
            operation=row["operation"],
            by=by,
        )
        logger.info("permission request %s %s by %s", request_id, status.value, by)
        resolved = await self.repo.get(request_id)
        assert resolved is not None  # just resolved above
        return resolved

    async def list_pending(self) -> list[dict]:
        return await self.repo.list_pending()

    async def list_recent(self, limit: int = 100) -> list[dict]:
        return await self.repo.list_recent(limit)
