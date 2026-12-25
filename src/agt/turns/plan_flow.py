"""What a plan approval *does*, shared by every client that can decide it.

The plan approval is a daemon permission request (``category="plan"``,
``operation="ExitPlanMode"``): the turn engine parks on it inside
:meth:`agt.turns.engine.TurnEngine._approve_plan`, and **any** client may answer
it — the approval dialog in the TUI (PLAN-04), the generic approvals page, the
hub. Agent connections may not: a model never approves its own plan.

That leaves one question with one answer, so it lives here rather than in two
callers: what does an approval change?

* the plan's record (``sessions.plan_state``) gains ``approved`` and the
  ``decision`` that produced it;
* the session's permission mode moves — ``acceptEdits`` for option 1 ("yes, and
  accept edits"), ``default`` for option 2 ("yes, manually approve edits"),
  ``plan`` for a rejection, which is what keeps the model revising (Claude
  Code behaves the same way);
* a session still carrying its launch-time placeholder name is named from the
  plan's first line, so the picker does not show a wall of "session" rows;
* ``session.plan_decided`` is emitted once, so every attached client converges.

The ``decision`` key in ``plan_state`` is also the handshake with the engine:
:meth:`_approve_plan` applies the decision itself only when no client has
recorded one, so a rejection through the dialog cannot be overwritten a moment
later by the engine's default "approved" bookkeeping.
"""

from __future__ import annotations

import json

from agt.plugins import registry
from agt.seams import operation as around
from agt.sessions.plans import is_placeholder_name, plan_path_if_exists, title_from_plan
from agt.utils import iso_now

__all__ = ["apply_plan_decision", "mode_for_choice"]

#: Approval choice keys, as the dialog names them (``agt.tui.plan_prompt``).
ACCEPT_EDITS = "accept_edits"
ACCEPT_MANUAL = "accept_manual"
FEEDBACK = "feedback"
CLEAR_CONTEXT = "clear_context"
REJECT = "reject"

CHOICE_MODES = registry(
    "plan.choices",
    {ACCEPT_EDITS: "acceptEdits", ACCEPT_MANUAL: "default", REJECT: "plan"},
    "The permission mode an answer to a plan leaves the session in. Any other approval counts as accept_edits.",
)


def mode_for_choice(approve: bool, choice: str = "") -> str:
    """The permission mode a decision leaves the session in."""
    if not approve:
        return CHOICE_MODES.get(REJECT, "plan")
    return CHOICE_MODES.get(choice) or CHOICE_MODES.get(ACCEPT_EDITS, "acceptEdits")


@around("plan.decide", "(runtime, session_id, *, approve, choice, by) -> what changed: apply an answer to a plan.")
async def apply_plan_decision(
    runtime,
    session_id: str,
    *,
    approve: bool,
    choice: str = "",
    by: str = "user",
) -> dict:
    """Record a plan decision and apply its effects; return what changed.

    Idempotent in the sense that matters: applying the same decision twice
    leaves the same state. It does not raise when the session has no plan — a
    client may answer a stale request, and a leftover request must not become
    an error the user has to interpret.
    """
    row = await runtime.db.fetch_one(
        "SELECT plan_state, name FROM sessions WHERE id = ?", (session_id,)
    )
    if row is None:
        from agt.exceptions import NotFoundError

        raise NotFoundError(f"session {session_id!r} not found")
    state = json.loads(row["plan_state"]) if row["plan_state"] else {}
    if not isinstance(state, dict):
        state = {}
    content = str(state.get("content") or "")
    mode = mode_for_choice(approve, choice)
    stored = json.dumps(
        {
            **state,
            "content": content,
            "approved": approve,
            "decision": choice or ("approve" if approve else REJECT),
            "updated_at": iso_now(),
        }
    )
    await runtime.db.execute(
        "UPDATE sessions SET plan_state = ?, updated_at = ? WHERE id = ?",
        (stored, iso_now(), session_id),
    )
    await runtime.modes.set(session_id, mode, by=f"plan-approval:{by}")

    name = None
    if approve and is_placeholder_name(row["name"]):
        title = title_from_plan(content)
        if title:
            name = (await runtime.sessions.rename(session_id, title)).get("name")

    await runtime.dispatcher.emit(
        "session.plan_decided",
        session_id=session_id,
        approved=approve,
        choice=choice or ("approve" if approve else REJECT),
        mode=mode,
        name=name,
    )
    return {
        "plan": {**json.loads(stored), "path": plan_path_if_exists(runtime.config, session_id)},
        "mode": mode,
        "approved": approve,
        "name": name,
        "choice": choice or ("approve" if approve else REJECT),
    }
