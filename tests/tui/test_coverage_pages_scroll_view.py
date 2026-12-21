"""The conversation viewport posts :class:`ConversationScroll.Scrolled` on scroll.

Textual has no ``Scroll`` event: a scroll is a reactive attribute change. The
session page's follow pill and sticky prompt both hang off this message, and
they were once silently dead because nothing ever posted it, so the test drives
a real scroll in a real app and asserts the message arrives with the new offset.
"""

from __future__ import annotations

from textual.app import App

from agt.tui.scroll_view import ConversationScroll


class _ScrollHost(App):
    def __init__(self) -> None:
        super().__init__()
        self.scrolled: list[float] = []

    def compose(self):
        with ConversationScroll(id="scroll"):
            for index in range(50):
                from textual.widgets import Static

                yield Static(f"row {index}")

    def on_conversation_scroll_scrolled(self, event: ConversationScroll.Scrolled) -> None:
        self.scrolled.append(event.y)


async def test_scrolling_the_conversation_posts_a_scrolled_message() -> None:
    app = _ScrollHost()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        view = app.query_one("#scroll", ConversationScroll)
        view.scroll_to(y=10, animate=False)
        await pilot.pause()
        assert app.scrolled, "a real scroll must post Scrolled"
        assert app.scrolled[-1] == 10


async def test_a_scroll_to_the_same_offset_posts_nothing() -> None:
    app = _ScrollHost()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        view = app.query_one("#scroll", ConversationScroll)
        view.scroll_to(y=5, animate=False)
        await pilot.pause()
        count = len(app.scrolled)
        # ``watch_scroll_y`` returns early when the value did not change.
        view.watch_scroll_y(5.0, 5.0)
        await pilot.pause()
        assert len(app.scrolled) == count


def test_the_viewport_is_not_a_focus_target() -> None:
    """Tab must not move the caret out of the prompt into the transcript."""
    assert ConversationScroll.can_focus is False


def test_the_scrolled_message_carries_its_offset() -> None:
    message = ConversationScroll.Scrolled(12.5)
    assert message.y == 12.5
