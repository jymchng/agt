"""Centralized page navigation with history (PRD 14.3)."""

from __future__ import annotations

from collections.abc import Callable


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
        screen = self.builder(page, params)
        self.history.append(page)
        self.app.push_screen(screen)
        await self._focus_input(screen)

    async def _focus_input(self, screen) -> None:
        """Put the cursor where the user is about to type.

        The composer is the reason the TUI exists, so it takes the keyboard on
        arrival: a page that carries one focuses it, and the user can start
        typing without first hunting for the prompt.
        """
        focus = getattr(screen, "focus_composer", None)
        if focus is None:
            return
        try:
            await focus()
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
