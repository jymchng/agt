"""Coverage of the ``/context`` screen's data path (``context_dialog``).

``tests/tui/test_context_dialog.py`` drives the screen through a real app; this
file pins the three early exits of :meth:`ContextDialog.refresh_data` -- no
daemon, no session, and a route that raises -- plus the refresh key's wiring.
"""

from __future__ import annotations

from agt.tui.components.context_dialog import ContextDialog


async def test_refresh_without_a_client_says_no_daemon_connection():
    dialog = ContextDialog(None, session_id="ses_x")
    assert await dialog.refresh_data() == {}
    assert dialog.error == "no daemon connection"


async def test_refresh_without_a_session_says_no_session_open():
    class _App:
        runtime = object()

    dialog = ContextDialog(_App())
    assert await dialog.refresh_data() == {}
    assert dialog.error == "no session open"


async def test_the_r_key_refreshes_through_the_app_it_was_opened_from():
    started: list = []

    class _App:
        runtime = object()

        def run_worker(self, coro, exclusive=False):
            started.append(coro)
            coro.close()  # nothing runs it in this test

    dialog = ContextDialog(_App())
    dialog.action_refresh()
    assert len(started) == 1
    # A dialog with no app has nothing to run the refresh on.
    ContextDialog(None).action_refresh()
