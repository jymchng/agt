"""Ctrl+O must actually change the transcript, not just say it did (KEY-01).

The bug was visible in the real TUI: pressing Ctrl+O printed "transcript:
detailed" and the screen did not change, because the app called
`screen.refresh_transcript`, which the session page did not have. A toast that
announces a change that did not happen is worse than no key at all — the user
believes they are looking at the detail view when they are not.
"""

from __future__ import annotations

from agt.tui.transcript import Transcript


class _App:
    def __init__(self, detailed: bool = False) -> None:
        self.detailed_transcript = detailed
        self.state = type("S", (), {"agents": {}, "mode": "manual", "runtime_status": {}})()

    def run_worker(self, *_a, **_k):
        return None


async def _page(detailed: bool = False):
    from agt.tui.pages.session import SessionPage

    page = SessionPage(_App(detailed), {"session_id": "s"})
    page._transcript = Transcript()
    page._transcript.add_user("go")
    page._transcript.add_tool("Bash", "sleep 3", ok=True)
    page._transcript.add_agent("done", agent="main")
    return page


def _drawn(page) -> str:
    return "\n".join(row.plain for row in page._transcript.render(80))


async def test_refresh_transcript_exists_and_expands() -> None:
    """The app calls this by name; a missing method was the whole bug."""
    page = await _page()
    assert hasattr(page, "refresh_transcript")
    assert "Ran 1 shell command" in _drawn(page)

    page.agt_app.detailed_transcript = True
    page.refresh_transcript()
    assert "sleep 3" in _drawn(page), "the individual call is drawn in detail"


async def test_toggling_back_collapses_again() -> None:
    page = await _page(detailed=True)
    page.refresh_transcript()
    assert "sleep 3" in _drawn(page)

    page.agt_app.detailed_transcript = False
    page.refresh_transcript()
    assert "Ran 1 shell command" in _drawn(page)


async def test_a_plain_redraw_honours_the_apps_level() -> None:
    """Ctrl+O must survive the next redraw (a turn, a resize, a menu repaint)."""
    page = await _page(detailed=True)
    page._redraw_transcript()
    assert "sleep 3" in _drawn(page)


async def test_the_app_binding_calls_it() -> None:
    """The wiring, not just the method: the app must find the page's hook."""
    called: list[int] = []

    class _Screen:
        def refresh_transcript(self) -> None:
            called.append(1)

    app = _App()
    app.screen = _Screen()
    app._notify = lambda *_a, **_k: None
    from agt.tui.app import AgtApp

    AgtApp.action_toggle_transcript(app)  # type: ignore[arg-type]
    assert called, "Ctrl+O must repaint the page"
    assert app.detailed_transcript is True
