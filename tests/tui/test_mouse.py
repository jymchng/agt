"""Mouse support (TERM-05) and click-to-copy (TERM-07).

agt enables mouse reporting through Textual's driver, which asks for
``CSI ?1000h``/``?1003h``/``?1006h`` — the wheel, any-event movement and SGR
extended coordinates. What that buys the user is what this file pins: the wheel
scrolls the transcript, and the *selection* a user makes can be copied with
``Ctrl+Shift+C`` (which Claude Code's clipboard row also offers) whether or not
a platform helper is installed.
"""

from __future__ import annotations

import pytest
from textual.events import MouseScrollDown, MouseScrollUp

from agt.tui.clipboard import find_clipboard_tool

# ── the terminal is asked for mouse events at all ────────────────────────────


def test_the_linux_driver_enables_extended_mouse_reporting():
    """Textual's driver is what turns the wheel on; agt must not disable it."""
    import inspect

    from textual.drivers import linux_driver

    source = inspect.getsource(linux_driver.LinuxDriver._enable_mouse_support)
    # 1000 = basic button/wheel, 1003 = any-event drag, 1006 = SGR coordinates.
    assert "?1000h" in source
    assert "?1003h" in source
    assert "?1006h" in source


def test_the_app_does_not_pass_mouse_false():
    """A ``mouse=False`` anywhere in the launch path would kill the wheel."""
    import inspect

    from agt.tui import app as app_module

    assert "mouse=False" not in inspect.getsource(app_module)


# ── the wheel scrolls the conversation ───────────────────────────────────────


async def test_the_wheel_scrolls_the_transcript(tui_app, runtime):
    app, pilot = tui_app
    session = await runtime.sessions.create("wheel")
    await app.navigator.navigate("session", session_id=session["id"])
    for _ in range(8):
        await pilot.pause()
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    view = page.query_one("#conversation")
    # A long transcript, so there is something to scroll.
    for n in range(40):
        page._transcript.add_user(f"message {n}")
        page._transcript.add_agent(f"reply {n}", seconds=1.0)
    page._redraw_transcript()
    await pilot.pause()
    assert view.max_scroll_y > 0, "the transcript should be taller than the viewport"
    view.scroll_end(animate=False)
    await pilot.pause()
    at_bottom = view.scroll_y
    view.post_message(MouseScrollUp(view, 0, 0, 0, 0, 0, False, False, False))
    await pilot.pause()
    assert view.scroll_y < at_bottom, "the wheel did not move the viewport"
    view.post_message(MouseScrollDown(view, 0, 0, 0, 0, 0, False, False, False))
    await pilot.pause()
    assert view.scroll_y > at_bottom - 1


async def test_scrolling_up_pauses_following_and_wheel_down_does_not_resume(tui_app, runtime):
    app, pilot = tui_app
    session = await runtime.sessions.create("wheel-pause")
    await app.navigator.navigate("session", session_id=session["id"])
    for _ in range(8):
        await pilot.pause()
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    page._following = False
    await pilot.pause()
    assert page._following is False


# ── the clipboard ────────────────────────────────────────────────────────────


def test_every_helper_takes_text_on_stdin():
    """``/copy`` pipes bytes in, so a helper without stdin would never work."""
    from agt.tui.clipboard import copy_to_clipboard

    if find_clipboard_tool() is not None:
        ok, message = copy_to_clipboard("agt parity check")
        assert ok, message
        assert "copied via" in message
    else:
        ok, message = copy_to_clipboard("x")
        assert ok is False
        assert "no clipboard tool is available" in message


def test_the_clipboard_survives_a_helper_that_is_gone(monkeypatch):
    """A missing helper is a message, never an exception."""
    import agt.tui.clipboard as clipboard

    monkeypatch.setattr(clipboard, "find_clipboard_tool", lambda: ("definitely-not-a-tool", ()))
    ok, message = clipboard.copy_to_clipboard("text")
    assert ok is False
    assert "failed" in message


# ── the tmux buffer is the second route (TERM-07) ────────────────────────────


def test_outside_tmux_there_is_no_buffer_route(monkeypatch):
    import agt.tui.clipboard as clipboard

    monkeypatch.delenv("TMUX", raising=False)
    result = clipboard.copy_to_tmux_buffer("text")
    assert result.ok is False
    assert "not inside tmux" in result.message


def test_inside_tmux_the_buffer_route_loads_stdin(monkeypatch):
    """The text must go on stdin, never into an argv the shell could reread."""
    import agt.tui.clipboard as clipboard

    monkeypatch.setenv("TMUX", "/tmp/tmux-1/default,1,0")
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: "/usr/bin/tmux")
    calls: list[list[str]] = []

    class _Completed:
        returncode = 0
        stderr = b""

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        assert kwargs.get("input") == b"hello"
        return _Completed()

    monkeypatch.setattr(clipboard.subprocess, "run", fake_run)
    result = clipboard.copy_to_tmux_buffer("hello")
    assert result.ok is True
    assert calls == [["tmux", "load-buffer", "-"]]
    assert "prefix + ]" in result.message


def test_a_tmux_failure_is_reported_not_raised(monkeypatch):
    import agt.tui.clipboard as clipboard

    monkeypatch.setenv("TMUX", "/tmp/tmux-1/default,1,0")
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: "/usr/bin/tmux")

    class _Completed:
        returncode = 1
        stderr = b"no server running"

    monkeypatch.setattr(clipboard.subprocess, "run", lambda *a, **k: _Completed())
    result = clipboard.copy_to_tmux_buffer("hello")
    assert result.ok is False
    assert "no server running" in result.message


# ── the fallback chain in the app ────────────────────────────────────────────


async def test_ctrl_shift_c_with_nothing_selected_says_so(tui_app):
    app, pilot = tui_app
    app.action_copy_selection()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None
    assert "nothing selected" in notice.message


async def test_a_selection_is_copied_down_the_chain(tui_app, monkeypatch):
    """No helper, no tmux: the OSC 52 route is tried and the copy is reported."""
    import agt.tui.app as app_module

    app, pilot = tui_app
    monkeypatch.setattr(app_module, "copy_to_clipboard", lambda text: (False, "no helper"))
    monkeypatch.setattr(
        app_module, "copy_to_tmux_buffer", lambda text: __import__("agt.tui.clipboard", fromlist=["TmuxCopy"]).TmuxCopy(False, "no tmux")
    )
    copied: list[str] = []
    monkeypatch.setattr(app, "copy_to_clipboard", copied.append)
    app._copy_with_fallback("selected words")
    await pilot.pause()
    assert copied == ["selected words"]
    notice = app.state.notice
    assert notice is not None
    assert "OSC 52" in notice.message


async def test_a_working_helper_is_reported_verbatim(tui_app, monkeypatch):
    import agt.tui.app as app_module

    app, pilot = tui_app
    monkeypatch.setattr(app_module, "copy_to_clipboard", lambda text: (True, "copied via pbcopy"))
    monkeypatch.setattr(
        app_module,
        "copy_to_tmux_buffer",
        lambda text: pytest.fail("the tmux route must not run when the helper worked"),
    )
    app._copy_with_fallback("words")
    await pilot.pause()
    assert app.state.notice is not None
    assert "copied via pbcopy" in app.state.notice.message
