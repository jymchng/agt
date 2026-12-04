"""Home page: Claude Code's empty state — a short welcome header, then the hub.

Claude Code's first screen is not a dashboard and has no mascot::

           Claude Code v2.1.333
           gpt-6-luna with xhigh effort · API Usage Billing

``claude-code-parity/docs/cc-parity/captures/tui/03-welcome-120x40.txt`` is the
whole of it: a left-indented version line and a model line, both above the
transcript, both scrolled away by the first prompt. agt draws the same two
lines — its own version, then the model and provider the next turn will use —
left-aligned in the same columns, and nothing above them. The footer carries the
keys, so the empty state does not repeat them.

The header is drawn from *runtime* facts only (``runtime.status`` names the
model), and a line whose fact the daemon does not know is left out rather than
filled with a placeholder.

Keys: ``s`` sessions, ``a`` agents, ``t`` tasks, ``p`` approvals, ``v``
activity, ``w`` workspace, ``c`` settings, ``r`` refresh. Those stay bound but
are not drawn: Claude Code's empty state advertises no key map.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Static

from agt.tui.pages.base import PageBase
from agt.tui.theme import style

__all__ = ["HomePage"]

#: Where the header lines start: Claude Code indents them past the logo column.
WELCOME_INDENT = 11


class HomePage(PageBase):
    page_name = "home"

    BINDINGS: ClassVar[list] = [
        ("s", "goto('sessions')", "Sessions"),
        ("a", "goto('agents')", "Agents"),
        ("t", "goto('tasks')", "Tasks"),
        ("p", "goto('approvals')", "Approvals"),
        ("v", "goto('activity')", "Activity"),
        ("w", "goto('workspace')", "Workspace"),
        ("c", "goto('settings')", "Settings"),
        ("r", "refresh", "Refresh"),
    ]

    DEFAULT_CSS = """
    HomePage { background: ansi_default; }
    HomePage #home-panel { height: 1fr; background: ansi_default; }
    HomePage #home-identity {
        height: auto;
        background: ansi_default;
    }
    """

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="home-panel"):
            yield Static("", id="home-identity")
        yield from self.compose_dock()

    def on_mount(self) -> None:
        self._render_identity()

    def title_row(self) -> Text:
        """No title rule: the empty state opens with the welcome header."""
        return Text("")

    def on_resize(self) -> None:
        super().on_resize()
        self._render_identity()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        """Keep the store fed from the runtime so the rest of the TUI agrees.

        The landing screen draws only its header, but it is the first page that
        runs on launch: filling the store here is what makes the session and
        agent counts correct by the time the user navigates.
        """
        try:
            status = await self.client.request("runtime.status", {})
            result = await self.client.request("session.list", {})
        except Exception:
            self._safe_notify("runtime unreachable", "error")
            self._render_identity()
            return
        self.store.runtime_status = status
        self.store.replace_sessions(result["sessions"])
        self._render_identity()
        self.refresh_status()

    def _render_identity(self) -> None:
        """``agt v<version>`` and ``<model> with <effort> effort · <provider>``.

        Two lines, in Claude Code's order and indent. A fact the daemon does not
        report is dropped with the punctuation that would have introduced it, so
        the line never ends in a dangling separator or claims an unknown model.
        """
        try:
            widget = self.query_one("#home-identity", Static)
        except Exception:
            return
        status = self.store.runtime_status or {}
        title = Text(" " * WELCOME_INDENT)
        title.append("agt", style=style("accent", bold=True))
        if self.agt_app is not None and self.agt_app.version:
            title.append(f" v{self.agt_app.version}", style=style("muted"))

        subtitle = Text(" " * WELCOME_INDENT)
        model = str(status.get("model") or "")
        effort = str(status.get("effort") or "")
        provider = str(status.get("provider") or "")
        pieces: list[tuple[str, str]] = []
        if model:
            pieces.append((f"{model} with {effort} effort" if effort else model, "muted"))
        if provider:
            pieces.append((provider, "subtle"))
        for index, (fragment, token) in enumerate(pieces):
            if index:
                subtitle.append(" · ", style=style("subtle"))
            subtitle.append(fragment, style=style(token))

        body = Text(no_wrap=True, overflow="crop")
        body.append_text(title)
        body.append("\n")
        body.append_text(subtitle)
        widget.update(body)

    # ── interaction ──────────────────────────────────────────────────────────

    def action_goto(self, page: str) -> None:
        self.agt_app.run_worker(self.navigator.navigate(page), exclusive=False)

    async def on_runtime_event(self, envelope: dict) -> None:
        """Fold every event into the store: the landing screen is where the TUI starts."""
        self.store.apply_event(envelope)
        await self.refresh_data()

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
