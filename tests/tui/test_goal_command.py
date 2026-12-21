"""``/goal <condition>`` must start work on the goal, not just record it.

``goal.set`` stores the condition and the engine checks it after every turn, but
a recorded goal that nobody is working on reads as the command having done
nothing. Typing ``/goal ship the tests`` is a request to *work on* that goal, so
it goes out as a turn the same way a typed prompt does.
"""

from __future__ import annotations

from agt.tui.command_actions import CommandActions


class _Client:
    def __init__(self, root_agent: str | None = "agent_root") -> None:
        self.requests: list[tuple[str, dict]] = []
        self._root = root_agent

    async def request(self, kind: str, payload: dict | None = None) -> dict:
        self.requests.append((kind, payload or {}))
        if kind == "goal.set":
            return {"goal": {"condition": payload["condition"], "state": "active"}}
        if kind == "goal.get":
            return {"goal": {"condition": "ship it", "state": "active"}}
        if kind == "goal.clear":
            return {"cleared": True}
        if kind == "session.get":
            return {"session": {"id": "s1", "root_agent_id": self._root}, "agents": []}
        if kind == "turn.submit":
            return {"turn": {"id": "turn_1"}}
        return {}


class _Screen:
    session_id = "s1"


class _App:
    def __init__(self, client) -> None:
        self.runtime = client
        self.said: list[tuple[str, str]] = []
        self.screen = _Screen()
        self.screens: list[object] = []

    def push_screen(self, screen) -> None:
        self.screens.append(screen)


class _Transcript:
    """Just enough of the real transcript to see what the echo added."""

    def __init__(self) -> None:
        self.users: list[str] = []

    def add_user(self, text: str) -> None:
        self.users.append(text)


class _Page(_Screen):
    """The session page as ``CommandActions`` reaches it: delivery plus echo."""

    def __init__(self, client) -> None:
        self.client = client
        self._transcript = _Transcript()
        self.delivered: list[tuple[str, str]] = []
        self.started: list[str] = []
        self.redraws = 0

    async def _deliver(self, agent_id: str, content: str, files=None) -> None:
        # The real page starts the live line and submits; the echo is what this
        # test is about, so the two side effects are recorded and nothing else.
        self.delivered.append((agent_id, content))
        self.started.append(content)
        await self.client.request(
            "turn.submit",
            {
                "session_id": self.session_id,
                "prompt": content,
                "agent_id": agent_id,
                "source": "user",
            },
        )

    def _redraw_transcript(self) -> None:
        self.redraws += 1


class _AppWithPage(_App):
    def __init__(self, client, page) -> None:
        super().__init__(client)
        self.screen = page


def _actions(app) -> CommandActions:
    actions = CommandActions(app)
    actions._say = lambda message, severity="info": app.said.append((message, severity))
    return actions


async def test_setting_a_goal_also_submits_the_turn():
    client = _Client()
    app = _App(client)
    await _actions(app)._do_goal("ship the tests")

    kinds = [kind for kind, _ in client.requests]
    assert "goal.set" in kinds
    assert "turn.submit" in kinds, kinds
    submit = next(payload for kind, payload in client.requests if kind == "turn.submit")
    assert submit["prompt"] == "Goal set: ship the tests"
    assert app.said == [("⎿ Goal set; starting work: ship the tests", "success")]
    assert submit["session_id"] == "s1"
    assert submit["agent_id"] == "agent_root"
    assert submit["source"] == "user"


async def test_reporting_a_goal_does_not_start_a_turn():
    client = _Client()
    app = _App(client)
    await _actions(app)._do_goal("")
    assert [kind for kind, _ in client.requests] == ["goal.get"]
    assert len(app.screens) == 1, "the status report is the Goal dialog"
    assert app.screens[0].goal["condition"] == "ship it"


async def test_clearing_a_goal_does_not_start_a_turn():
    client = _Client()
    app = _App(client)
    await _actions(app)._do_goal("clear")
    assert [kind for kind, _ in client.requests] == ["goal.clear"]


async def test_a_session_with_no_root_agent_says_so_rather_than_going_silent():
    client = _Client(root_agent=None)
    app = _App(client)
    await _actions(app)._do_goal("ship the tests")
    assert not any(kind == "turn.submit" for kind, _ in client.requests)
    assert any("no root agent" in message for message, _ in app.said), app.said


async def test_the_goal_prompt_is_echoed_into_the_transcript():
    """CMD-27: ``/goal`` must show the user's request, not only start the turn.

    A turn that runs with nothing in the transcript reads as the command having
    done nothing — the failure the owner hit live. The echo is the page's own
    entry, so it is on screen the moment the key is pressed.
    """
    client = _Client()
    page = _Page(client)
    app = _AppWithPage(client, page)

    await _actions(app)._do_goal("ship the tests")

    assert page._transcript.users, "no user entry was added to the transcript"
    echoed = page._transcript.users[0]
    assert echoed == "Goal set: ship the tests"
    assert page.delivered[0][1] == "Goal set: ship the tests"
    assert page.redraws >= 1, "the transcript was changed but never redrawn"


async def test_the_goal_goes_through_the_page_that_can_show_it():
    """The submission is the page's ``_deliver``: it starts the live line too."""
    client = _Client()
    page = _Page(client)
    app = _AppWithPage(client, page)

    await _actions(app)._do_goal("ship the tests")

    assert page.delivered, "the page never delivered the goal"
    agent_id, prompt = page.delivered[0]
    assert agent_id == "agent_root"
    assert prompt == "Goal set: ship the tests"
    assert page.started == [prompt], "the live line did not start with the prompt"
    submit = next(payload for kind, payload in client.requests if kind == "turn.submit")
    assert submit["prompt"] == prompt
    assert submit["source"] == "user"


async def test_a_goal_for_another_session_is_not_echoed_on_this_page():
    """The page shows one session; a goal for another must not appear in it.

    ``_do_goal`` derives its session from the visible page, so the two only
    differ when the helper is called for a session that page is not showing.
    """
    client = _Client()
    page = _Page(client)
    page.session_id = "other"
    app = _AppWithPage(client, page)

    await _actions(app)._start_on_goal("s1", "ship the tests")

    assert not page._transcript.users
    assert not page.delivered
    submit = next(payload for kind, payload in client.requests if kind == "turn.submit")
    assert submit["session_id"] == "s1"
    assert submit["prompt"] == "Goal set: ship the tests"


async def test_direct_submit_from_off_page_does_not_echo_on_visible_page():
    """Off-page delivery submits exact text without polluting another transcript."""
    client = _Client()
    page = _Page(client)
    page.session_id = "other"
    app = _AppWithPage(client, page)

    await _actions(app)._start_on_goal("s1", "ship the tests")

    submit = next(payload for kind, payload in client.requests if kind == "turn.submit")
    assert submit["session_id"] == "s1"
    assert submit["prompt"] == "Goal set: ship the tests"
    assert not page._transcript.users
    assert not page.delivered
