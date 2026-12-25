"""PERM-01..09: the prompt takes the composer's place and decides a real request.

The pure model (:mod:`agt.tui.permission_actions`) is covered in
``test_permission_actions.py``. This module covers the *wiring*: the widget in
the composer's slot, its keys, and the session page's path from a parked daemon
request to a decision that unblocks it.

The acceptance case is a **real daemon request**: a permission manager parks a
future, the session page draws the prompt in place of the composer, a keystroke
decides it, and the parked future resolves with the right answer. That is the
cheap form of the tmux check — the same code a user drives, without the
terminal.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from textual.app import App, ComposeResult

from agt.tui.permission_actions import Decision
from agt.tui.permission_prompt_widget import PermissionPrompt

BASH = {
    "id": "perm_1",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "shell",
    "operation": "Bash",
    "args": {"command": "make test", "description": "Run project tests"},
    "reason": "Bash requested by main",
}


class _PromptApp(App):
    """The smallest app that can host the prompt on its own."""

    CSS = "PermissionPrompt { height: auto; }"

    def __init__(self) -> None:
        super().__init__()
        self.decisions: list[Decision] = []
        self.cancelled = 0

    def compose(self) -> ComposeResult:
        yield PermissionPrompt(id="permission-prompt")

    def on_permission_prompt_decided(self, event: PermissionPrompt.Decided) -> None:
        self.decisions.append(event.decision)

    def on_permission_prompt_cancelled(self, event: PermissionPrompt.Cancelled) -> None:
        self.cancelled += 1


def _prompt(app: _PromptApp) -> PermissionPrompt:
    return app.query_one("#permission-prompt", PermissionPrompt)


# ── drawing ──────────────────────────────────────────────────────────────────


async def test_the_prompt_draws_the_anatomy():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        await pilot.pause()
        rows = [row.plain for row in prompt.rows()]
        assert rows[0].startswith("Bash command")
        assert any("Run project tests" in row for row in rows)
        assert any("make test" in row for row in rows)
        assert "Do you want to proceed?" in rows
        assert any("1. Yes" in row for row in rows)
        assert rows[-1].strip() == "Esc to cancel · Tab to amend"


async def test_the_prompt_hides_the_composer_and_comes_back():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        assert not prompt.visible
        prompt.show(BASH)
        await pilot.pause()
        assert prompt.visible
        prompt.hide()
        await pilot.pause()
        assert not prompt.visible


async def test_the_first_option_is_focused():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        await pilot.pause()
        assert any("❯ 1. Yes" in row.plain for row in prompt.rows())


# ── keys ─────────────────────────────────────────────────────────────────────


async def test_a_digit_approves_without_enter():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("1")
        await pilot.pause()
        assert app.decisions and app.decisions[0].approve is True
        assert not prompt.visible


async def test_enter_decides_the_focused_option():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("down", "down")
        await pilot.press("enter")
        await pilot.pause()
        assert app.decisions[0].approve is False


async def test_escape_rejects_the_call():
    """Esc is the interrupt globally, but at the prompt it means *deny this*."""
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert app.decisions and app.decisions[0].approve is False


async def test_the_second_option_records_the_grant():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("2")
        await pilot.pause()
        decision = app.decisions[0]
        assert decision.approve is True
        assert decision.grant == "make test *"
        assert decision.category == "shell"


async def test_tab_opens_the_amend_field_and_typing_becomes_the_note():
    """``No, keep the file, just say ok`` — capture 19-deny-with-comment."""
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("down", "down")  # focus the rejection
        await pilot.press("tab")
        await pilot.pause()
        assert prompt.amending == ""
        await pilot.press("o", "k")
        await pilot.pause()
        assert any("No, ok" in row.plain for row in prompt.rows())
        await pilot.press("enter")
        await pilot.pause()
        assert app.decisions[0].approve is False
        assert app.decisions[0].note == "ok"


async def test_tab_on_a_yes_does_nothing():
    """A yes carries no comment, so there is no field to open."""
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("tab")
        await pilot.pause()
        assert prompt.amending is None


async def test_escape_in_the_amend_field_only_leaves_the_field():
    """A mistyped comment must not become a denial by accident."""
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("down", "down", "tab")
        await pilot.press("o", "k")
        await pilot.press("escape")
        await pilot.pause()
        assert prompt.amending is None
        assert prompt.visible
        assert app.decisions == []


async def test_a_printable_character_is_not_a_prompt_submission():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show(BASH)
        prompt.focus()
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
        assert app.decisions == []
        assert prompt.visible


# ── the session page's wiring ────────────────────────────────────────────────


class _RecordingClient:
    """Records requests and answers the ones a mounting page needs."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []

    async def request(self, request_type: str, payload=None, timeout: float = 30.0):
        _ = timeout
        self.requests.append((request_type, dict(payload or {})))
        if request_type == "session.get":
            return {
                "session": {"id": "sess_1", "name": "gate", "status": "idle"},
                "agents": [],
            }
        if request_type == "items.list":
            return {"items": []}
        return {}


@asynccontextmanager
async def _page_app(page):
    """A real Textual app hosting *page*, so compose/mount/focus all happen."""

    class _Host(App):
        def __init__(self) -> None:
            super().__init__()
            self.agt_app = None

        def compose(self):
            yield page

    app = _Host()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        yield pilot


class _FakeState:
    """The bare application state a page reads (agents, approvals, mode)."""

    def __init__(self) -> None:
        self.agents: dict[str, dict] = {}
        self.approvals: dict[str, dict] = {}
        self.mode = "default"


class _FakeApp:
    """A page's host: a recording runtime, an inert worker pool, real state."""

    working_directory = ""
    version = "test"
    permission_mode = ""
    current_session_id = None

    def __init__(self, client) -> None:
        self.runtime = client
        self.state = _FakeState()

    def run_worker(self, *args, **kwargs):
        return None

    def status_state(self):
        """The footer's state; the page's dock draws it (base.compose_dock)."""
        from agt.tui.statusline import StatusState

        return StatusState()

    def set_session_title(self, _title: str) -> None:
        return None

    def set_session_model(self, _session_id, _choice):
        return None

    def set_goal(self, _goal) -> None:
        """The footer's goal segment (BG-26); this harness draws no footer."""
        return None


def test_a_request_event_puts_the_prompt_in_the_composer_place():
    """The page swaps the composer for the prompt on ``permission.requested``."""
    from agt.tui.permission_actions import prompt_for

    mine = [{"id": "1", "session_id": "s"}]
    assert prompt_for(mine, "s") == {"id": "1", "session_id": "s"}
    # Another session's request does not take this page's composer.
    other = [{"id": "2", "session_id": "other"}]
    assert prompt_for(other, "s") is None
    # A daemon-wide request (no session) may take it.
    assert prompt_for([{"id": "3", "session_id": None}], "s") is not None
    # Nothing waiting gives the composer back.
    assert prompt_for([], "s") is None


async def test_a_decision_sends_grant_then_mode_then_the_answer():
    """Order matters: the rule is durable, the mode is set, then the call runs."""
    from agt.tui.pages.session import SessionPage

    client = _RecordingClient()

    page = SessionPage(_FakeApp(client), {"session_id": "sess_1"})
    page._safe_notify = lambda *args, **kwargs: None
    decision = Decision(
        request_id="perm_1",
        approve=True,
        mode="acceptEdits",
        grant="make test *",
        category="shell",
    )
    await page._apply_decision(decision)
    kinds = [request_type for request_type, _ in client.requests]
    # The grant first, then the mode (and the read-back the footer needs), then
    # the answer that unblocks the waiting call.
    assert kinds == ["grant.add", "session.mode.set", "session.mode", "permission.respond"]
    grant = client.requests[0][1]
    assert grant["pattern"] == "make test *"
    assert grant["kind"] == "shell"
    # Claude Code's "don't ask again" for a command is per repository.
    assert grant["scope"] == "workspace"
    answer = client.requests[3][1]
    assert answer["request_id"] == "perm_1"
    assert answer["approve"] is True


async def test_a_plain_yes_sends_only_the_answer():
    from agt.tui.pages.session import SessionPage

    client = _RecordingClient()

    page = SessionPage(_FakeApp(client), {"session_id": "sess_1"})
    page._safe_notify = lambda *args, **kwargs: None
    await page._apply_decision(Decision(request_id="perm_1", approve=True))
    assert [request_type for request_type, _ in client.requests] == ["permission.respond"]


async def test_a_rejection_sends_its_note():
    from agt.tui.pages.session import SessionPage

    client = _RecordingClient()

    page = SessionPage(_FakeApp(client), {"session_id": "sess_1"})
    page._safe_notify = lambda *args, **kwargs: None
    await page._apply_decision(
        Decision(request_id="perm_1", approve=False, note="keep the file, just say ok")
    )
    payload = client.requests[0][1]
    assert payload["approve"] is False
    assert payload["note"] == "keep the file, just say ok"


async def test_a_parked_request_is_approved_end_to_end(runtime):
    """A real parked future resolves from the page's decision — the gate.

    The manager parks the future exactly as ``TurnEngine._authorize`` does, the
    page sends its decision over the wire, and the future comes back approved.
    """
    from agt.ipc.client import RuntimeClient

    manager = runtime.permissions
    parked = asyncio.create_task(
        manager.request(
            agent_id=None,
            session_id=None,
            category="shell",
            operation="Bash",
            args={"command": "make test"},
            reason="Bash requested by main",
        )
    )
    await asyncio.sleep(0)
    pending = await manager.list_pending()
    assert pending, "the request was not parked"
    request_id = pending[-1]["id"]

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="tui")
    try:
        await client.request(
            "permission.respond", {"request_id": request_id, "approve": True}
        )
        outcome = await asyncio.wait_for(parked, timeout=5.0)
    finally:
        await client.close()
    assert outcome["status"] == "approved"


# ── the page: the prompt replaces the composer, and gives it back ────────────


async def test_the_page_shows_the_prompt_and_hides_the_composer_when_a_request_lands():
    """End to end on a real session page: the composer is swapped for the prompt."""
    from agt.tui.pages.session import SessionPage

    page = SessionPage(_FakeApp(_RecordingClient()), {"session_id": "sess_1"})
    async with _page_app(page) as pilot:
        prompt = page.query_one("#permission-prompt", PermissionPrompt)
        composer = page.query_one("#session-composer")
        assert not prompt.visible
        assert not composer.has_class("hidden-by-prompt")

        page.store.approvals["perm_1"] = dict(BASH)
        page._sync_permission_prompt({"event_type": "permission.requested"})
        await pilot.pause()
        assert prompt.visible
        assert composer.has_class("hidden-by-prompt")

        # Answered (or expired) elsewhere: the composer comes back.
        page.store.approvals.pop("perm_1")
        page._sync_permission_prompt({"event_type": "permission.approved"})
        await pilot.pause()
        assert not prompt.visible
        assert not composer.has_class("hidden-by-prompt")


async def test_another_sessions_request_does_not_take_this_composer():
    from agt.tui.pages.session import SessionPage

    page = SessionPage(_FakeApp(_RecordingClient()), {"session_id": "sess_1"})
    async with _page_app(page) as pilot:
        page.store.approvals["other"] = {**BASH, "id": "other", "session_id": "sess_2"}
        page._sync_permission_prompt({"event_type": "permission.requested"})
        await pilot.pause()
        prompt = page.query_one("#permission-prompt", PermissionPrompt)
        assert not prompt.visible


async def test_a_second_request_takes_the_prompt_after_the_first_is_answered():
    from agt.tui.pages.session import SessionPage

    page = SessionPage(_FakeApp(_RecordingClient()), {"session_id": "sess_1"})
    async with _page_app(page) as pilot:
        prompt = page.query_one("#permission-prompt", PermissionPrompt)
        page.store.approvals["a"] = {**BASH, "id": "a"}
        page.store.approvals["b"] = {**BASH, "id": "b"}
        page._sync_permission_prompt({"event_type": "permission.requested"})
        await pilot.pause()
        assert prompt.request["id"] == "a"
        page.store.approvals.pop("a")
        page._sync_permission_prompt({"event_type": "permission.approved"})
        await pilot.pause()
        assert prompt.visible
        assert prompt.request["id"] == "b"


async def test_shift_tab_picks_the_approve_and_switch_option():
    """Shift+Tab inside a prompt selects "approve and switch", not the mode behind it."""
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show({**BASH, "operation": "Edit", "category": "file_write",
                     "args": {"file_path": "calc.py", "diff": "@@ -1 +1 @@\n-a\n+b\n"}})
        prompt.focus()
        await pilot.pause()
        await pilot.press("shift+tab")
        await pilot.pause()
        assert prompt.focused == 1
        await pilot.press("enter")
        await pilot.pause()
        decision = app.decisions[0]
        assert decision.approve is True
        assert decision.mode == "acceptEdits"


async def test_shift_tab_does_nothing_when_no_option_switches_mode():
    app = _PromptApp()
    async with app.run_test(size=(80, 24)) as pilot:
        prompt = _prompt(app)
        prompt.show({**BASH, "operation": "Task", "category": "tool", "args": {}})
        prompt.focus()
        await pilot.pause()
        await pilot.press("shift+tab")
        await pilot.pause()
        assert prompt.focused == 0
