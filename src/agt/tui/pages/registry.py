"""Page registry: builds pages by name with parameters."""

from __future__ import annotations

from collections.abc import Callable

from agt.tui.pages.base import PageBase


class PageRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, type[PageBase]] = {}

    def register(self, name: str, page_cls: type[PageBase]) -> None:
        self._factories[name] = page_cls

    def build(self, name: str, params: dict) -> PageBase:
        page_cls = self._factories.get(name)
        if page_cls is None:
            raise KeyError(f"unknown page {name!r}")
        return page_cls(None, params)

    def bind(self, app) -> Callable[[str, dict], PageBase]:
        """Return a builder bound to a concrete app instance."""
        registry = self

        def build(name: str, params: dict) -> PageBase:
            page_cls = registry._factories[name]
            if page_cls is None:
                raise KeyError(f"unknown page {name!r}")
            return page_cls(app, params)

        return build

    def names(self) -> list[str]:
        return sorted(self._factories.keys())
