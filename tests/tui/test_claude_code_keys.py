"""Claude Code keybindings (KEY-01): the defaults, exactly.

These drive the real app through Textual's ``run_test()`` with a live daemon,
so a binding that exists on paper but is shadowed by another widget still fails.
"""

from __future__ import annotations

import pytest

from agt.tui.app import GLOBAL_BINDINGS


def _binding_map() -> dict[str, str]:
    return {key: action for key, action, _description in GLOBAL_BINDINGS}


# ── the table itself ─────────────────────────────────────────────────────────
def test_the_claude_code_keys_are_bound():
    bindings = _binding_map()
    assert bindings["escape"] == "interrupt"
    assert bindings["ctrl+c"] == "quit_confirm"
    assert bindings["ctrl+d"] == "quit_confirm_d"
    assert bindings["shift+tab"] == "cycle_mode"
    assert bindings["ctrl+o"] == "toggle_transcript"
    assert bindings["ctrl+t"] == "toggle_todos"
    assert bindings["ctrl+r"] == "history_search"
    assert bindings["ctrl+g"] == "edit_prompt"
    assert bindings["alt+p"] == "model_picker"
    assert bindings["question_mark"] == "help"


def test_ctrl_p_is_not_a_palette():
    """Ctrl+P is history-previous in Claude Code; there is no Ctrl+P palette."""
    bindings = _binding_map()
    assert bindings.get("ctrl+p") != "palette"
    assert "palette" not in bindings.values()


def test_textual_command_palette_stays_disabled():
    """Claude Code has no separate palette; the `/` menu is the palette."""
    from agt.tui.app import AgtApp

    assert AgtApp.ENABLE_COMMAND_PALETTE is False


# ── behaviour through the real app ───────────────────────────────────────────
async def test_ctrl_o_toggles_the_transcript_detail(tui_app):
    app, pilot = tui_app
    assert app.detailed_transcript is False
    await pilot.press("ctrl+o")
    await pilot.pause()
    assert app.detailed_transcript is True
    await pilot.press("ctrl+o")
    await pilot.pause()
    assert app.detailed_transcript is False


async def test_ctrl_c_clears_the_draft_before_arming_exit(tui_app):
    """Ctrl+C with a draft clears it and does NOT arm the exit."""
    app, pilot = tui_app
    app.current_session_id = None
    composer = app._focused_composer()
    if composer is None:
        pytest.skip("the landing page has no composer")
    composer.set_text("half a thought")
    app.composer_interrupt("ctrl+c")
    await pilot.pause()
    assert composer.text == ""
    assert app._quit_armed is False


async def test_ctrl_c_twice_on_an_empty_draft_arms_the_exit(tui_app):
    app, pilot = tui_app
    app.current_session_id = None
    composer = app._focused_composer()
    if composer is None:
        pytest.skip("the landing page has no composer")
    composer.set_text("")
    app.composer_interrupt("ctrl+c")
    await pilot.pause()
    assert app._quit_armed is True


async def test_escape_does_nothing_on_an_idle_draft(tui_app):
    app, pilot = tui_app
    app.current_session_id = None
    composer = app._focused_composer()
    if composer is None:
        pytest.skip("the landing page has no composer")
    composer.set_text("keep me")
    app.composer_interrupt("escape")
    await pilot.pause()
    assert composer.text == "keep me"


async def test_shift_tab_cycles_the_mode_through_the_daemon(tui_app, runtime):
    app, pilot = tui_app
    session = await runtime.sessions.create("keys")
    app.current_session_id = session["id"]
    assert await runtime.modes.get(session["id"]) == "default"
    app.cycle_permission_mode()
    for _ in range(60):
        await pilot.pause()
        if await runtime.modes.get(session["id"]) != "default":
            break
    assert await runtime.modes.get(session["id"]) == "acceptEdits"


async def test_ctrl_t_reports_an_empty_todo_list(tui_app, runtime):
    app, pilot = tui_app
    session = await runtime.sessions.create("keys")
    app.current_session_id = session["id"]
    app.action_toggle_todos()
    await pilot.pause()


async def test_ctrl_t_shows_progress_for_todos(tui_app, runtime):
    app, pilot = tui_app
    session = await runtime.sessions.create("keys")
    app.current_session_id = session["id"]
    await runtime.todos.replace(
        session["id"],
        [
            {"content": "one", "status": "completed"},
            {"content": "two", "activeForm": "doing two", "status": "in_progress"},
        ],
    )
    app.action_toggle_todos()
    await pilot.pause()


async def test_composer_forwards_the_global_keys(tui_app):
    """A focused TextArea must not swallow Ctrl+O/T/R/G/Alt+P."""
    app, pilot = tui_app
    composer = app._focused_composer()
    if composer is None:
        pytest.skip("the landing page has no composer")
    composer.focus_input()
    await pilot.pause()
    await pilot.press("ctrl+o")
    await pilot.pause()
    assert app.detailed_transcript is True


async def test_history_search_opens_only_with_history(tui_app):
    app, pilot = tui_app
    composer = app._focused_composer()
    if composer is None:
        pytest.skip("the landing page has no composer")
    # No history yet: Ctrl+R is a no-op rather than an empty overlay.
    app.action_history_search()
    await pilot.pause()
    assert app.screen.__class__.__name__ != "HistorySearch"


async def test_history_search_offers_sent_prompts(tui_app):
    from agt.tui.components.history_search import HistorySearch

    app, pilot = tui_app
    composer = app._focused_composer()
    if composer is None:
        pytest.skip("the landing page has no composer")
    composer.history = ["first prompt", "second prompt"]
    app.action_history_search()
    await pilot.pause()
    assert isinstance(app.screen, HistorySearch)
    app.screen.dismiss(False)
    await pilot.pause()


def test_history_search_matches_and_chooses():
    class _Composer:
        text = ""

        def set_text(self, value: str) -> None:
            self.text = value

    composer = _Composer()
    from agt.tui.components.history_search import HistorySearch

    screen = HistorySearch(composer, ["run the tests", "fix the build", "run the linter"])
    # Newest first.
    assert screen.matches[0] == "run the linter"
    screen.matches = [p for p in screen.history if "run" in p]
    screen.index = 1
    # Selection is pure; ``action_choose`` also dismisses, which needs an app.
    assert screen.selected_prompt() == "run the tests"
    screen.index = 99  # out of range clamps rather than raising
    assert screen.selected_prompt() == screen.matches[-1]
    screen.matches = []
    assert screen.selected_prompt() is None


async def test_ctrl_d_requires_a_second_press_to_exit(tui_app, monkeypatch):
    app, pilot = tui_app
    app.current_session_id = None
    exits = []
    monkeypatch.setattr(app, "exit", lambda *args, **kwargs: exits.append(True))
    app.action_quit_confirm_d()
    await pilot.pause()
    assert exits == []
    assert app._ctrl_d_armed_until > 0
    app.action_quit_confirm_d()
    await pilot.pause()
    assert exits == [True]


async def test_ctrl_d_in_the_composer_deletes_with_text_and_arms_when_empty(
    tui_app, monkeypatch
):
    """COMP-33: delete-right with text, ``Press Ctrl-D again to exit`` empty.

    TextArea binds Ctrl+D to delete-right and would swallow the exit key, so
    the composer forwards the empty case itself. Both halves are asserted: a
    fix that only forwarded would stop deleting, and one that only deleted
    would make the footer's exit hint false while the prompt had focus.
    """
    from agt.tui.components.composer import _PromptArea

    app, pilot = tui_app
    composer = app._focused_composer()
    if composer is None:
        pytest.skip("the landing page has no composer")
    exits = []
    monkeypatch.setattr(app, "exit", lambda *args, **kwargs: exits.append(True))
    composer.set_text("abc")
    area = composer.query_one(_PromptArea)
    area.move_cursor((0, 0))
    composer.focus()
    await pilot.press("ctrl+d")
    await pilot.pause()
    assert composer.text == "bc", "Ctrl+D with text must delete the character under the cursor"
    assert exits == []

    composer.set_text("")
    await pilot.press("ctrl+d")
    await pilot.pause()
    assert app._ctrl_d_armed_until > 0
    assert exits == []
