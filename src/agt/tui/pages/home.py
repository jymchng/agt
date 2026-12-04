"""Home page: OpenCode's empty state — a centred wordmark and one hint line.

The landing screen is not a dashboard. It is the banner the reference shows
before the first prompt::

                                        ▄
                  █▀▀█ █▀▀▀ █▀▀█
                  █▄▄█ █ ▀█  █
                  ▀  ▀ ▀▀▀▀  ▀

                        /help to see the keys

Every block is centred on the rendered cells, so it stays centred as the
terminal resizes, and it degrades by dropping lines rather than by wrapping.
There is no table, no identity block and no key map: the reference's empty
state is a wordmark and a hint, and the footer carries the keys.

Keys: ``s`` sessions, ``a`` agents, ``t`` tasks, ``p`` approvals, ``v``
activity, ``w`` workspace, ``c`` settings, ``r`` refresh. Those stay bound but
are not drawn: the reference's empty state advertises no key map.
"""

from __future__ import annotations

from typing import ClassVar

from rich.cells import cell_len
from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Static

from agt.tui.pages.base import PageBase
from agt.tui.theme import glyphs, style

__all__ = ["HomePage"]

#: The hint under the wordmark; the reference names the command that lists more.
HINT = "/help to see the keys"


def _centred(line: Text, width: int) -> Text:
    """*line* padded on the left so it sits in the middle of *width* cells."""
    pad = max(0, (width - cell_len(line.plain)) // 2)
    return Text(" " * pad) + line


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
        height: 1fr;
        content-align: center middle;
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
        """No title rule: the empty state opens with the wordmark, as the reference does."""
        return Text("")

    def on_resize(self) -> None:
        super().on_resize()
        self._render_identity()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        """Keep the store fed from the runtime so the rest of the TUI agrees.

        The landing screen draws nothing but its wordmark, but it is the first
        page that runs on launch: filling the store here is what makes the
        session and agent counts correct by the time the user navigates.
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
        """The wordmark block, vertically centred, with the hint under it.

        The banner is drawn from the theme's glyph set, so ``glyphs = "ascii"``
        replaces it with a boxed ``agt`` rather than leaving block characters
        in a terminal that cannot draw them. An empty spacer row above and
        below is what centres the block in the panel the way the reference does.
        """
        try:
            widget = self.query_one("#home-identity", Static)
        except Exception:
            return
        width = widget.size.width or self.size.width or 80
        g = glyphs()
        block: list[Text] = []

        for mascot_row in g.mascot:
            block.append(_centred(Text(mascot_row, style=style("accent")), width))
        block.append(Text(""))
        block.append(_centred(Text(g.wordmark_caret, style=style("subtle")), width))
        for wordmark_row in g.wordmark:
            block.append(_centred(Text(wordmark_row, style=style("accent")), width))
        block.append(Text(""))
        block.append(_centred(Text(HINT, style=style("subtle")), width))
        rendered = Text(no_wrap=True, overflow="crop")
        for index, row in enumerate(block):
            if index:
                rendered.append("\n")
            rendered.append_text(row)
        widget.update(rendered)

    # ── interaction ──────────────────────────────────────────────────────────

    def action_goto(self, page: str) -> None:
        self.agt_app.run_worker(self.navigator.navigate(page), exclusive=False)

    async def on_runtime_event(self, envelope: dict) -> None:
        """Fold every event into the store: the landing screen is where the TUI starts."""
        self.store.apply_event(envelope)
        await self.refresh_data()

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
