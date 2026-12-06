"""The prompt must keep the keyboard: one Tab used to take it away for good.

A user pressed Tab on the session page and the composer went dead — no caret, no
echo, and no key that brought it back. The cause was Textual's default Tab
action (``app.action_focus_next``): with no popup open the key fell through,
focus moved to the transcript's ``VerticalScroll``, and a widget only reacts to
clicking *inside itself*, so clicking the prompt did not return it either.

Two fixes are pinned here, because either one alone would hide the other's
regression:

* the conversation viewport is not a focus target at all
  (``ConversationScroll.can_focus is False``) — it needs none, since the wheel
  and the page's own keys scroll it;
* the prompt consumes Tab itself, so no focus ring is walked from it.

These are asserted on the mounted app, not on the handlers: the failure was in
the wiring between Textual's default binding and the widget tree, which only the
real app reproduces.
"""

from __future__ import annotations

from textual.widgets import TextArea

from agt.tui.components.composer import Composer


async def _open_session(app, pilot) -> Composer:
    await app.navigator.navigate("session")
    for _ in range(12):
        await pilot.pause()
    composer = app.screen.query_one(Composer)
    composer.focus_input()
    await pilot.pause()
    return composer


async def test_tab_leaves_the_caret_in_the_prompt(tui_app) -> None:
    """The reported bug: Tab at an empty prompt dropped focus to the transcript."""
    app, pilot = tui_app
    composer = await _open_session(app, pilot)
    await pilot.press("h", "i")
    await pilot.pause()
    await pilot.press("tab")
    for _ in range(4):
        await pilot.pause()
    assert app.focused is composer.query_one("#composer-input", TextArea)
    assert composer.text == "hi", "Tab must not edit the draft either"


async def test_typing_still_works_after_tab(tui_app) -> None:
    """The damage was permanent, so one Tab is the whole test."""
    app, pilot = tui_app
    composer = await _open_session(app, pilot)
    await pilot.press("tab")
    for _ in range(4):
        await pilot.pause()
    await pilot.press("a", "b", "c")
    await pilot.pause()
    assert composer.text == "abc"
    assert app.focused is composer.query_one("#composer-input", TextArea)


async def test_the_conversation_is_not_a_focus_target(tui_app) -> None:
    """Textual picks it first otherwise, which is how the caret escaped."""
    app, pilot = tui_app
    await _open_session(app, pilot)
    view = app.screen.query_one("#conversation")
    assert view.can_focus is False


async def test_tab_still_accepts_a_completion(tui_app) -> None:
    """The fix must not eat the completion the popup advertises."""
    app, pilot = tui_app
    composer = await _open_session(app, pilot)
    await pilot.press("slash")
    await pilot.pause()
    assert composer.menu_open, "typing / opens the menu"
    await pilot.press("m", "o")
    await pilot.pause()
    await pilot.press("tab")
    await pilot.pause()
    assert composer.text.startswith("/mo"), composer.text
    assert not composer.menu_open
    assert app.focused is composer.query_one("#composer-input", TextArea)
