"""TUI package: multi-page Textual terminal application.

The application is imported on first use: the daemon reads
:mod:`agt.tui.templates` and plugins read :mod:`agt.tui.commands`, neither of
which may load Textual.
"""

from typing import Any

__all__ = ["AgtApp", "run_tui"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from agt.tui import app

        return getattr(app, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
