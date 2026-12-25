"""Centralized page navigation with history (PRD 14.3)."""

from __future__ import annotations

from collections.abc import Callable

from agt.plugins import points

NAVIGATE = points.declare(
    "tui.navigate", "around", "Open a page: async (call_next, page, **params)."
)


class PageNavigator:
    """Push/pop based navigation with a visited-pages history.

    Navigation never interrupts agent execution: pages are client-side
    screens and runtime work continues regardless of what the TUI shows
    (PRD 8.2, 14.3).
    """

    def __init__(self, app, builder: Callable[[str, dict], object]) -> None:
        self.app = app
        self.builder = builder
        self.history: list[str] = []

    async def navigate(self, page: str, **params) -> None:
        await points.call(NAVIGATE, self._navigate, page, **params)

    async def _navigate(self, page: str, **params) -> None:
        screen = self.builder(page, params)
        self.history.append(page)
        self.app.push_screen(screen)
        self._apply_size_guard(screen)
        await self._focus_input(screen)

    def _apply_size_guard(self, screen) -> None:
        """Tell a freshly pushed page whether the terminal is too small (TERM-11).

        A page mounts before its size is final, and its own ``on_mount`` does
        not have to call ``super()``, so the guard is applied here, once, from
        the one place that knows a page has just been pushed.
        """
        sync = getattr(screen, "sync_size_guard", None)
        if sync is None:
            return
        try:
            screen.call_after_refresh(sync)
        except Exception:
            pass

    async def _focus_input(self, screen) -> None:
        """Put the cursor where the user is about to type.

        The composer is the reason the TUI exists, so it takes the keyboard on
        arrival: a page that carries one focuses it, and the user can start
        typing without first hunting for the prompt.

        This is scheduled with ``call_after_refresh`` rather than awaited
        directly: Textual focuses the first focusable widget while a screen
        mounts (the transcript's scroll container here), and that would steal
        the cursor straight back from us.
        """
        focus = getattr(screen, "focus_composer", None)
        if focus is None:
            return
        try:
            screen.call_after_refresh(self._apply_focus, screen, focus)
        except Exception:
            pass

    def _apply_focus(self, screen, focus) -> None:
        """Focus the page's composer, unless the page has since gone away.

        A synchronous callback on purpose: ``call_after_refresh`` discards the
        return value, so an ``async def`` here would never be awaited. The
        coroutine therefore runs on a worker, and the stack check keeps a late
        callback from grabbing the cursor on a screen the user already left.
        """
        try:
            if not screen.is_current:
                return
        except Exception:
            return
        try:
            self.app.run_worker(focus(), exclusive=False)
        except Exception:
            # Focus is a convenience: a page that is not ready yet must still
            # render, and the next navigation will try again.
            pass

    async def back(self) -> None:
        if len(self.app.screen_stack) > 1:
            self.app.pop_screen()
            if self.history:
                self.history.pop()

    def current(self):
        screen = self.app.screen
        return screen if hasattr(screen, "page_name") else None
