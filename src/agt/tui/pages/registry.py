"""Page registry: builds pages by name with parameters."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

from agt.plugins import PluginVeto, points, registry
from agt.tui.pages.activity import ActivityPage
from agt.tui.pages.agent import AgentPage
from agt.tui.pages.agents import AgentsPage
from agt.tui.pages.approvals import ApprovalsPage
from agt.tui.pages.home import HomePage
from agt.tui.pages.hub import HubPage
from agt.tui.pages.session import SessionPage
from agt.tui.pages.sessions import SessionsPage
from agt.tui.pages.settings import SettingsPage
from agt.tui.pages.task import TaskPage
from agt.tui.pages.tasks import TasksPage
from agt.tui.pages.workspace import WorkspacePage

__all__ = ["PAGES", "PageRegistry", "UnknownPage"]

PAGES = registry(
    "tui.pages",
    {
        page_cls.page_name: page_cls
        for page_cls in (
            HomePage,
            SessionsPage,
            SessionPage,
            AgentsPage,
            HubPage,
            AgentPage,
            TasksPage,
            TaskPage,
            WorkspacePage,
            ApprovalsPage,
            ActivityPage,
            SettingsPage,
        )
    },
    "Pages: name -> factory(app, params) giving a Screen, usually a PageBase subclass.",
)


class UnknownPage(KeyError):
    """No page has that name: a typo, or its plugin has gone."""


class PageRegistry:
    """The pages one app can open: its own registrations over :data:`PAGES`."""

    def __init__(self) -> None:
        self._factories: dict[str, Callable[..., Any]] = {}

    def register(self, name: str, page_cls: Callable[..., Any]) -> None:
        self._factories[name] = page_cls

    def build(self, name: str, params: dict, app: Any = None) -> Any:
        page_cls = self._factories.get(name) or PAGES.get(name)
        if page_cls is None:
            raise UnknownPage(f"unknown page {name!r}")
        own = self._factories.get(name) or PAGES.own(name)
        try:
            screen = page_cls(app, params)
        except Exception as exc:
            if own is None or own is page_cls or isinstance(exc, PluginVeto):
                raise
            points.report(PAGES.owners(name)[-1], f"{PAGES.name}[{name}]", exc)
            screen = own(app, params)
        if own is not None and type(screen) is not own:
            # What `Shell.absorb` puts on screen should this one fail there.
            screen.agt_own = partial(own, app, params)
        if getattr(screen, "page_name", "base") == "base":
            # A page that does not name itself takes the name it was opened by:
            # its title, its keys and its slots are all found through it.
            screen.page_name = name
        return screen

    def bind(self, app: Any) -> Callable[[str, dict], Any]:
        """Return a builder bound to a concrete app instance."""
        return lambda name, params: self.build(name, params, app)

    def names(self) -> list[str]:
        return sorted({*self._factories, *PAGES})
