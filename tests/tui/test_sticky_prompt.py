"""The sticky prompt header: ``❯ <prompt…>`` pinned once it scrolls away (TERM-09).

Claude Code shows the most recent prompt as one dim row at the top of the
transcript viewport when it is no longer visible, so a reader at the end of a
long answer can still see what was asked. Two things make it easy to get wrong,
and both are pinned here: it must not appear while the prompt is *visible* (that
would say the same thing twice on one screen), and it must not appear before
anything has been asked (there is nothing to repeat).

The header is a render-time decision over the same rows the transcript draws,
so it needs no second model: ``Transcript.render`` reports which row the last
prompt starts on, and the page compares that with the viewport's scroll offset.
"""

from __future__ import annotations

from agt.tui.transcript import Transcript, sticky_prompt_row

# ── the row ─────────────────────────────────────────────────────────────────


def test_the_sticky_row_is_the_prompt_under_a_caret() -> None:
    row = sticky_prompt_row("explain this repo in one line", width=60).plain
    assert row.startswith("❯ ")
    assert "explain this repo in one line" in row


def test_the_sticky_row_is_dim_so_it_does_not_compete_with_the_answer() -> None:
    from agt.tui.theme import style

    row = sticky_prompt_row("a prompt", width=60)
    assert row.spans[-1].style == style("subtle")


def test_the_sticky_row_is_cut_not_wrapped() -> None:
    """The header is exactly one row, whatever the prompt's length."""
    row = sticky_prompt_row("word " * 200, width=40).plain
    assert "\n" not in row
    assert len(row) <= 40
    assert row.endswith("…")


def test_a_multi_line_prompt_is_condensed_to_one_row() -> None:
    row = sticky_prompt_row("first line\nsecond line", width=60).plain
    assert "\n" not in row
    assert "first line second line" in row


def test_an_empty_prompt_draws_the_caret_alone() -> None:
    """Nothing to repeat, but the row is still a well-formed header."""
    row = sticky_prompt_row("", width=40).plain
    assert row.startswith("❯")


# ── where the last prompt sits in the rendered transcript ────────────────────


def test_render_reports_the_row_the_last_prompt_starts_on() -> None:
    transcript = Transcript()
    transcript.add_user("first prompt")
    transcript.add_agent("first answer")
    transcript.add_user("second prompt")
    transcript.add_agent("second answer")
    marks: dict = {}
    transcript.render(60, marks=marks)
    row_index, text = marks["last_prompt"]
    assert text == "second prompt"
    assert row_index > 0, "the second prompt cannot be the first row"


def test_a_transcript_with_no_prompt_marks_none() -> None:
    transcript = Transcript()
    transcript.add_agent("an answer with no question")
    marks: dict = {}
    transcript.render(60, marks=marks)
    assert marks["last_prompt"] is None


def test_render_without_marks_still_returns_the_rows() -> None:
    """The marks are optional: every existing caller keeps working."""
    transcript = Transcript()
    transcript.add_user("hi")
    rows = transcript.render(60)
    assert any("hi" in row.plain for row in rows)


# ── the page: the widget exists only when it should ─────────────────────────


class _Client:
    """Answers the two reads a session page makes while it mounts."""

    def __init__(self, items):
        self.items = items

    async def request(self, request_type, payload=None, timeout=30.0):
        _ = (payload, timeout)
        if request_type == "session.get":
            return {
                "session": {"id": "sess_1", "name": "sticky", "status": "idle"},
                "agents": [],
            }
        if request_type == "items.list":
            return {"items": self.items}
        return {}


class _State:
    def __init__(self):
        self.agents = {}
        self.approvals = {}
        self.mode = "default"
        self.frame = 0


class _App:
    working_directory = ""
    version = "test"
    permission_mode = ""
    current_session_id = None
    detailed_transcript = False

    def __init__(self, client):
        self.runtime = client
        self.state = _State()
        self.session_model = ""

    def run_worker(self, *args, **kwargs):
        return None

    def status_state(self):
        from agt.tui.statusline import StatusState

        return StatusState()

    def set_session_title(self, _title):
        return None

    def set_goal(self, _goal):
        return None

    def set_session_model(self, _session_id, _choice):
        return None


async def _mounted(items, size=(100, 30)):
    from contextlib import asynccontextmanager

    from textual.app import App, ComposeResult

    from agt.tui.pages.session import SessionPage

    page = SessionPage(_App(_Client(items)), {"session_id": "sess_1"})

    class _Host(App):
        def __init__(self):
            super().__init__()
            self.agt_app = None

        def compose(self) -> ComposeResult:
            yield page

    @asynccontextmanager
    async def run():
        app = _Host()
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            yield pilot

    return page, run()


async def test_the_header_is_absent_while_the_prompt_is_on_screen():
    items = [
        {"kind": "user", "content": "what does this repo do?", "role": "user", "seq": 1},
        {"kind": "assistant", "content": "It is an agent runtime.", "role": "assistant", "seq": 2},
    ]
    page, run = await _mounted(items)
    async with run as pilot:
        await pilot.pause()
        assert not _header_text(page)


async def test_the_header_shows_the_prompt_once_it_scrolls_out_of_view():
    """A long answer pushes the prompt off the top; the header then repeats it."""
    long_answer = "\n".join(f"line {n} of a long answer" for n in range(200))
    items = [
        {"kind": "user", "content": "what does this repo do?", "role": "user", "seq": 1},
        {"kind": "assistant", "content": long_answer, "role": "assistant", "seq": 2},
    ]
    page, run = await _mounted(items)
    async with run as pilot:
        await pilot.pause()
        view = page.query_one("#conversation")
        view.scroll_to(y=80, animate=False)
        await pilot.pause()
        page._refresh_sticky_prompt()
        text = _header_text(page)
        assert "what does this repo do?" in text, f"header was {text!r}"


async def test_no_prompt_means_no_header():
    items = [
        {"kind": "assistant", "content": "an answer to nothing", "role": "assistant", "seq": 1},
    ]
    page, run = await _mounted(items)
    async with run as pilot:
        await pilot.pause()
        text = _header_text(page)
        assert "an answer to nothing" not in text


def _header_text(page) -> str:
    """What the sticky-prompt widget currently says (``""`` when it says nothing)."""
    painted = page.query_one("#sticky-prompt").render()
    return painted.plain if hasattr(painted, "plain") else str(painted)


async def test_scrolling_back_to_the_prompt_hides_the_header_again():
    """Visibility follows the scroll both ways, not just the first time."""
    long_answer = "\n".join(f"line {n} of a long answer" for n in range(200))
    items = [
        {"kind": "user", "content": "what does this repo do?", "role": "user", "seq": 1},
        {"kind": "assistant", "content": long_answer, "role": "assistant", "seq": 2},
    ]
    page, run = await _mounted(items)
    async with run as pilot:
        await pilot.pause()
        view = page.query_one("#conversation")
        view.scroll_to(y=80, animate=False)
        await pilot.pause()
        page._refresh_sticky_prompt()
        assert "what does this repo do?" in _header_text(page)
        view.scroll_to(y=0, animate=False)
        await pilot.pause()
        page._refresh_sticky_prompt()
        assert _header_text(page) == "", "the header repeated a prompt that is on screen"
