"""The conversation viewport: a scroll container that says when it scrolled.

Textual has no ``Scroll`` event — a scroll is a *reactive* attribute change, not
a message — so a page that wants to react to scrolling has to watch the
attribute. That is what this subclass is for: ``watch_scroll_y`` posts one
:class:`ConversationScroll.Scrolled` message per change, and the session page
answers it.

This is not a nicety. ``SessionPage`` used to define ``on_scroll``, and *nothing
ever called it*: the follow pill (TERM-04) and the sticky prompt header (TERM-09)
both hang off the scroll position, and both were silently dead in the real
runtime while their unit tests passed (the tests call the handler directly). It
was found by scrolling a long transcript in tmux and watching the pill fail to
appear — the class of bug only the real terminal shows.
"""

from __future__ import annotations

from textual.containers import VerticalScroll
from textual.message import Message

__all__ = ["ConversationScroll"]


class ConversationScroll(VerticalScroll):
    """A vertical scroller that emits a message whenever its offset changes."""

    #: The transcript is *not* a focus target. Textual picks the first focusable
    #: widget when a screen mounts and on every Tab, and without this the scroll
    #: container took the caret: one Tab on the session page moved focus out of
    #: the prompt and nothing (not even clicking in it) brought it back — the
    #: user's words went nowhere and the composer was dead for the rest of the
    #: session (found in tmux). Scrolling needs no focus: the wheel and the
    #: PgUp/PgDn bindings reach it, and the page's keys are handled by the app.
    can_focus = False

    class Scrolled(Message):
        """The viewport scrolled; ``y`` is the new vertical offset."""

        def __init__(self, y: float) -> None:
            super().__init__()
            self.y = y

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        """Post :class:`Scrolled` — the only hook Textual gives for this.

        Deliberately *not* debounced: the page's handlers are cheap (a set
        comparison and, at most, one widget update), and coalescing here would
        make the pill lag the scroll a frame behind.
        """
        if old_value == new_value:
            return
        self.post_message(self.Scrolled(float(new_value)))
