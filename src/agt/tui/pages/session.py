"""Session page: the conversation and the composer, drawn like OpenCode (PRD 14.6).

Layout, top to bottom::

     One-line repo explanation     +

      ┃
      ┃  explain what this repo does in one line
      ┃

         + 6 commands, 7 thoughts

         /tmp/craft-rewrite is a multi-client, session-oriented AI coding-agent
         platform: a persistent daemon-hosted agent runtime.

         Build · gpt-6-luna · 22.8s · 123.8 tok/s

      ┃
      ┃
      ┃
      ┃  Safe · gpt-6-luna · high
      ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
      /tmp/craft-rewrite                      17.0K (8%)  ? for shortcuts

The top row is the session's title with the new-session mark, the transcript is
rendered by :mod:`agt.tui.transcript`, and the composer is the only control
surface.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import ClassVar

from rich.cells import cell_len
from rich.text import Text
from textual.containers import Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.widgets import Static

from agt.plugins import points
from agt.tui.commands import resolve_command
from agt.tui.components.composer import Composer
from agt.tui.components.external_imports import ask_external_imports
from agt.tui.follow import follows, pill_text
from agt.tui.formatters import cut_cells
from agt.tui.items import fill_transcript
from agt.tui.live_tail import LiveTails, LiveTailTicker
from agt.tui.mentions import route_mention, unknown_mention_at_start
from agt.tui.pages.base import PageBase
from agt.tui.parts import construct, declare_limit, limit
from agt.tui.permission_actions import Decision, prompt_for
from agt.tui.permission_prompt_widget import PermissionPrompt
from agt.tui.plan_prompt import PlanState, editor_name, planning_header, planning_state
from agt.tui.running import elapsed_words, running_row
from agt.tui.scroll_view import ConversationScroll
from agt.tui.state.store import changes_the_session
from agt.tui.theme import glyphs, style
from agt.tui.transcript import Transcript, queued_rows, sticky_prompt_row

#: The fastest the transcript is repainted while text streams (ARCH-10).
#: A fast model emits hundreds of tokens a second and a terminal repaint each is
#: wasted work, so a delta arriving inside this window joins the next paint
#: instead of causing one. 30 frames a second is above what a reader perceives
#: and far below what the socket can deliver.
STREAM_PAINT_SECONDS = declare_limit("session.paint_seconds", 1 / 30)

__all__ = ["SessionPage"]


def _chosen_editor() -> str:
    """The editor ``$VISUAL``/``$EDITOR`` names, or ``vi``.

    The dialog prints the editor it would launch (``ctrl+g to edit in Vim``), so
    the name has to be the real one rather than a fixed string.
    """
    return os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"

class SessionPage(PageBase):
    page_name = "session"

    BINDINGS: ClassVar[list] = [
        ("i", "interrupt", "Interrupt root"),
        # Ctrl+End is Claude Code's jump-to-bottom (TERM-04). Textual's
        # VerticalScroll binds it to scroll_end already; the action exists so
        # the *follow state* is resumed too, not only the scroll offset.
        ("ctrl+end", "jump_to_bottom", "Jump to bottom"),
        ("g", "goto_agents", "Agents"),
        ("t", "goto_tasks", "Tasks"),
        ("p", "goto_approvals", "Approvals"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    SessionPage { background: ansi_default; }
    SessionPage #conversation {
        height: 1fr;
        /* Claude Code has no scrollbar at all: the transcript runs to the
           right edge and scrolling is the wheel, PgUp/PgDn and ctrl+End
           (TERM-04). A 1-column bar drew a ragged `▃`/`▆` strip down the last
           column of every captured screen. */
        padding: 1 0 0 0;
        background: ansi_default;
        scrollbar-size-vertical: 0;
    }
    SessionPage .section { height: 1; padding: 0 1; background: ansi_default; }
    SessionPage #session-tools { height: auto; max-height: 6; }
    /* No inset: Claude Code's composer rules run edge to edge
       (``captures/tui/06-first-exchange.txt``), and the ``❯`` caret is now the
       composer's own leading column rather than a padded gutter. */
    SessionPage #session-composer { padding: 0; }
    /* The prompt takes the composer's place (PERM-01), so while a request is
       pending the input is not merely obscured — it is not there at all. */
    SessionPage .hidden-by-prompt { display: none; }
    SessionPage #plan-header { height: auto; padding: 0; background: ansi_default; }
    /* The running turn's line (REND-05): a fixed slot above the composer, so
       the composer sits still whether a turn is running or not, and the line's
       own rows are the only thing that changes height. */
    SessionPage #running-line { height: auto; padding: 0; background: ansi_default; }
    SessionPage #queued-line { height: auto; padding: 0; background: ansi_default; }
    /* The sticky prompt (TERM-09): one dim row that exists only when the last
       prompt has scrolled out of view, so it does not move the composer. */
    SessionPage #sticky-prompt { height: auto; padding: 0; background: ansi_default; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.session_id = (params or {}).get("session_id", "")
        self._transcript = Transcript()
        #: Live tails of the shell commands still running (REND-10).
        self._live_tails = LiveTails()
        self._live_ticker: LiveTailTicker | None = None
        self._forget_plugins: Callable[[], None] | None = None
        #: How many spoken messages the last rebuild drew, so ``/clear`` knows
        #: where to start hiding and the echo can be redrawn.
        self._seen_messages = 0
        #: The item log's shape when it was last drawn: ``(count, last id)``.
        #: ``None`` forces the next refresh to rebuild whatever changed.
        self._last_signature: tuple[int, str] | None = None
        #: Calls the daemon has told this page are running, by ``tool_use_id``.
        #: A rebuild from the items must not *guess* this from a missing
        #: ``tool_result``: an interrupted call has none either, and a spinner
        #: over one would never stop (REND-18).
        self._live_calls: set[str] = set()
        #: When the streaming answer was last painted, and the timer for a paint
        #: queued at the end of the current window (ARCH-10's frame cap).
        self._last_stream_paint: float = 0.0
        self._stream_paint_timer = None
        #: Focus view (TERM-10): hide tool rows and the collapsed runs so a long
        #: autonomous turn reads as a conversation. A view flag only — the items
        #: are never dropped, and toggling off restores every row.
        self._focus_view = False
        #: How many leading messages ``/clear`` has hidden from this view.
        self._hidden_messages = 0
        self._title = ""
        self._status = ""
        #: The session's workspace path, resolved once for the ``@`` file popup.
        #: Empty until the daemon answers, which keeps the popup to agents only.
        self._workspace_path = ""
        #: The workspace's agent definitions, listed by the ``@`` popup so a
        #: *type* can be told apart from a live agent of that name.
        self._definitions: list[dict] = []
        #: The project's own slash commands (``.agt/commands/*.md``), which join
        #: the ``/`` menu after the built-ins.
        self._custom_commands: list[dict] = []
        #: Whether new output may move the viewport (TERM-04). Scrolling up
        #: pauses it; ``Ctrl+End`` resumes it.
        self._following = True
        #: How many redraws have arrived since the view was paused, for the pill.
        self._new_since_pause = 0
        #: The session's plan, as the daemon reports it (PLAN-02).
        self._plan: PlanState = PlanState()
        #: The plan the dialog is currently open for (an "already open" guard);
        #: distinct from the daemon's request id below.
        self._plan_dialog_request: str | None = None
        #: The daemon permission request id the plan dialog will answer.
        self._plan_request_id: str | None = None
        #: Which row the last user prompt starts on and what it said, so the
        #: sticky header can tell when it has scrolled out of view (TERM-09).
        self._last_prompt: tuple[int, str] | None = None
        #: When the turn on screen started (``None`` when none is running), and
        #: how much output it has written. This is what the live line under the
        #: conversation reports (REND-05): a turn's own clock, so a reattach to a
        #: session already working shows the elapsed time it really has.
        self._turn_started: float | None = None
        self._turn_tokens: int = 0
        #: The turn's seed, so its verb and its tips do not change mid-turn.
        self._turn_seed: str = ""
        #: Whether the model is currently reasoning, and how long it reasoned for
        #: once it stopped: the live line's third field, ``· thinking`` while it
        #: thinks and ``· thought for 7s`` after (live 2026-12-07 capture:
        #: ``✢ Burrowing… (39s · ↓ 436 tokens · thought for 7s)``).
        self._turn_thinking: bool = False
        self._turn_thought_seconds: float = 0.0
        self._turn_thinking_since: float | None = None
        #: The 1 s cadence that makes the live line's clock advance (REND-05).
        self._turn_ticker: LiveTailTicker | None = None
        #: The user's own prompts queued behind the running turn (COMP-28), as
        #: ``turn.queue`` returns them: the daemon filters out its own input.
        self._queued: list[dict] = []

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="session-body"):
            # The last prompt, pinned here once it has scrolled out of view
            # (TERM-09). Empty and zero-height while the prompt is visible, so
            # it costs no row in the common case.
            yield Static("", id="sticky-prompt")
            with construct("tui.conversation", ConversationScroll, id="conversation"):
                yield Static("", id="conversation-text")
            # The running turn's line and its tip, in the transcript's own slot
            # beside the composer rather than scrolled away inside it (REND-05):
            # a turn that has printed a long answer must still show that it is
            # working, and the live line has to be *just above the input bar*
            # where the eye already is.
            # The queued prompts and their hint sit above the spinner, exactly
            # where Claude Code echoes them (COMP-28, captures/tui/21-queued-input).
            yield Static("", id="queued-line", markup=False)
            yield Static("", id="running-line", markup=False)
            # `Planning: <plan path>` above the composer while the session is
            # in plan mode (PLAN-02); empty and zero-height otherwise.
            yield Static("", id="plan-header", markup=False)
            # The approval prompt takes the composer's place while a request is
            # pending (PERM-01): exactly one of the two is displayed at a time.
            yield construct("tui.permission_prompt", PermissionPrompt, id="permission-prompt")
            yield construct("tui.composer", Composer, target_label="root agent", id="session-composer")
        yield from self.compose_dock()

    def title_row(self) -> Text:
        """``◆ <session> · anthropic:gpt-6-luna`` over the directory.

        The header says whose frame this is (agt's brand diamond), *which*
        session it is (COMP-34: the session's name, ``session`` until the
        daemon has answered), and then the provider and the model the next
        request will use, over the directory the agent works in — everything
        needed to tell several open terminals apart. Every field comes from the
        daemon (``runtime.status``, ``session.get`` and the session's workspace);
        a fact the daemon does not report is omitted rather than printed as a
        placeholder. A line that will not fit is cut rather than wrapped, so the
        header stays two rows tall.

        The build number is deliberately *not* here. It identifies nothing about
        the session on screen — every terminal shows the same one — while the
        provider, model and directory are what differ between two open windows
        (the owner asked for it gone from the frame; ``/status`` and
        ``/release-notes`` still name it exactly).
        """
        g = glyphs()
        try:
            width = self.size.width or self.app.size.width
        except Exception:
            width = 80
        room = max(1, width - 2)

        def cut(text: str, limit: int | None = None) -> str:
            available = room if limit is None else max(0, limit)
            if cell_len(text) <= available:
                return text
            if available <= 1:
                return ""
            return cut_cells(text, available - 1).rstrip() + g.ellipsis

        status = getattr(getattr(self.agt_app, "state", None), "runtime_status", None) or {}
        model = str(getattr(self.agt_app, "session_model", "") or status.get("model") or "")
        provider = str(status.get("provider") or "")

        identity = f"{provider}:{model}" if provider else model
        name = self._title or "session"
        row = Text(no_wrap=True, overflow="crop")
        row.append(g.diamond, style=style("agent"))
        row.append(" ")
        name_text = cut(name)
        row.append(name_text, style=style("text", bold=True))
        # The model is secondary to the session's name, so it follows it at the
        # subtle weight and only with the room the name left - cutting both
        # against the whole width let the pair overflow.
        if identity:
            tail = cut(f" · {identity}", room - cell_len(name_text))
            if tail.strip(" ·"):
                row.append(tail, style=style("subtle"))
        if self._workspace_path:
            row.append("\n")
            row.append(cut(self._workspace_path), style=style("subtle"))
        return row

    def _plugins_changed(self, **_context) -> None:
        """What the rows on screen were drawn with is gone: read and draw them again."""
        self._last_signature = None
        self._redraw_transcript()
        self.agt_app.run_worker(self._update_transcript(), exclusive=False)

    def component_restored(self) -> None:
        super().component_restored()
        self._sync_permission_prompt({"event_type": "permission.requested"})

    def on_unmount(self) -> None:
        if self._forget_plugins is not None:
            self._forget_plugins()

    async def on_mount(self) -> None:
        self._forget_plugins = points.add("agt", "event", "plugins.changed", self._plugins_changed)
        self.publish_session(self.session_id)
        # REND-10: the elapsed time in a live tail ticks once a second.
        self._live_ticker = LiveTailTicker(
            self._redraw_transcript, active=lambda: self._live_tails.active
        )
        self._live_ticker.attach(self)
        # The running turn's line has to *tick*, and the app's animation clock
        # only advances while an agent row is working — a turn the engine runs
        # for a session's root agent is not one, so the line froze at ``(0s)``
        # in tmux. This page therefore owns the cadence for its own live line,
        # exactly as it already does for a running shell's tail.
        self._turn_ticker = LiveTailTicker(
            self._redraw_transcript, active=lambda: self._turn_started is not None
        )
        self._turn_ticker.attach(self)
        await self.refresh_data()
        if self.session_id:
            # In a worker of the app: the question outlives a page that is left.
            self.app.run_worker(
                ask_external_imports(self.app, self.client, session_id=self.session_id), exclusive=False
            )

    @property
    def composer(self) -> Composer | None:
        """The page's composer, or ``None`` before the page is mounted.

        The Claude Code keys act on this composer, and ``_deliver`` records the
        submitted prompt on it for ghost continuation. Both run against a
        ``SessionPage`` instance that a test (or a navigation in progress) may
        not have composed into a screen yet — ``query_one`` raises ``NoMatches``
        there, so "no composer yet" is answered as ``None`` rather than as a
        crash on a submit path that has nothing to do with the composer.
        """
        try:
            return self.query_one("#session-composer", Composer)
        except NoMatches:
            return None

    async def focus_composer(self) -> None:
        """The session page opens with the cursor in the composer."""
        if self.composer is not None:
            self.composer.focus_input()

    def on_resize(self) -> None:
        super().on_resize()
        self._redraw_title()
        self._redraw_plan_header()
        self._redraw_transcript()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            result = await self.client.request("session.get", {"session_id": self.session_id})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        session = result["session"]
        agents = result["agents"]
        for agent in agents:
            self.store.agents[agent["id"]] = agent

        # An older daemon names only the session's own choice, in its row.
        self.agt_app.set_session_model(self.session_id, result.get("model") or session)
        self._title = str(session["name"])
        self._status = str(session["status"])
        # The tab names the session, so a row of terminals says which is which
        # (TERM-14).
        self.publish_window_title(self._title)
        # The footer's pill names the mode this session will send with; the
        # daemon owns it, so it is read rather than remembered.
        await self._publish_mode()
        await self._publish_goal()
        await self._publish_background()
        await self._publish_plan()
        await self._publish_workspace(session)
        await self._publish_definitions()
        await self._publish_custom_commands()
        self.page_note = ""
        self._redraw_title()
        await self._update_transcript()
        self._update_composer(session, agents)
        await self.refresh_queue()
        self.refresh_status()

    async def _publish_background(self) -> None:
        """Re-read the footer's background counts from the daemon (BG-01/BG-02).

        ``StatusState.shells``/``monitors`` are drawn from
        ``state.runtime_status["background"]``, and until now only the landing
        page ever filled it: a shell the model started mid-session changed the
        daemon's count but never the footer's copy. Refreshing on every
        ``refresh_data`` (which follows every session event, including the tool
        completion that started the shell) keeps the pill equal to what the
        daemon reports — and a failure leaves the previous number rather than
        blanking a pill the user is reading.
        """
        status = None
        try:
            status = await self.client.request("runtime.status", {})
        except Exception:
            return
        if isinstance(status, dict):
            self.agt_app.state.runtime_status = status
        self.refresh_status()

    async def _publish_plan(self) -> None:
        """Read the session's plan and paint the ``Planning:`` row (PLAN-02).

        The path comes from the daemon or not at all: a client that derived one
        would name a file that may not exist. A failure leaves the previous
        state rather than blanking a row the user is reading.
        """
        if not self.session_id:
            self._plan = PlanState()
            self._redraw_plan_header()
            return
        try:
            result = await self.client.request(
                "session.plan", {"session_id": self.session_id}
            )
        except Exception:
            self._plan = PlanState(active=self.store.mode == "plan")
            self._redraw_plan_header()
            return
        self._plan = planning_state(result, mode=self.store.mode)
        self._redraw_plan_header()

    def _redraw_plan_header(self) -> None:
        """Paint ``Planning: <plan path>`` above the composer, or clear it."""
        try:
            widget = self.query_one("#plan-header", Static)
        except Exception:
            return
        width = max(20, widget.size.width or self.size.width or 80)
        rows = planning_header(self._plan, self.session_id, width=width, mode=self.store.mode)
        if not rows:
            widget.update("")
            return
        body = Text()
        for index, row in enumerate(rows):
            if index:
                body.append("\n")
            body.append_text(row)
        widget.update(body)

    async def _publish_definitions(self) -> None:
        """Fetch the workspace's agent definitions for the ``@`` popup.

        A failure leaves the list empty rather than blocking the page: the
        popup still offers live agents and files.
        """
        if self._definitions:
            return
        try:
            result = await self.client.request(
                "agents.definitions", {"session_id": self.session_id or None}
            )
        except Exception:
            return
        self._definitions = result.get("definitions") or []

    async def _publish_custom_commands(self) -> None:
        """Fetch the workspace's custom commands for the ``/`` menu.

        They are read by the daemon, not the client, so the menu lists the files
        of the *session's* workspace even when the TUI was started elsewhere.
        """
        if self._custom_commands:
            return
        try:
            result = await self.client.request(
                "commands.list", {"session_id": self.session_id or None}
            )
        except Exception:
            return
        self._custom_commands = result.get("commands") or []

    async def _publish_workspace(self, session: dict) -> None:
        """Resolve the workspace path the ``@`` file popup walks.

        The session row carries a ``workspace_id``, not a path, so the path is
        read from the workspace list once and cached. A failure leaves the
        popup offering agents only rather than guessing a directory.
        """
        workspace_id = str(session.get("workspace_id") or "")
        if not workspace_id or self._workspace_path:
            return
        try:
            result = await self.client.request("workspace.list", {})
        except Exception:
            return
        for row in result.get("workspaces", []):
            if str(row.get("id")) == workspace_id:
                self._workspace_path = str(row.get("path") or "")
                # The header names the directory, so it is stale until this
                # lands: the first paint of a session happens before the
                # workspace list has been read.
                self._redraw_title()
                return

    async def _publish_mode(self) -> None:
        """Read the session's permission mode and hand it to the footer."""
        if not self.session_id:
            return
        try:
            result = await self.client.request(
                "session.mode", {"session_id": self.session_id}
            )
        except Exception:
            self.publish_mode("")
            return
        self.publish_mode(str(result.get("mode") or ""))

    async def _publish_goal(self) -> None:
        """Read the session's goal and hand it to the footer (BG-26).

        Read rather than remembered: the goal belongs to the daemon, another
        client can clear it, and the engine changes its state as it evaluates
        the condition. A failure leaves the footer's segment blank, which is the
        honest reading of "we do not know of a goal".
        """
        if not self.session_id:
            return
        try:
            result = await self.client.request("goal.get", {"session_id": self.session_id})
        except Exception:
            self.agt_app.set_goal(None)
            return
        self.agt_app.set_goal(result.get("goal"))

    def _redraw_title(self) -> None:
        try:
            self.query_one("#page-title", Static).update(self.title_row())
        except Exception:
            return

    async def _update_transcript(self) -> None:
        """Rebuild the narrative from the session's durable items.

        ``items.list``, not ``session.messages``: the turn engine records both
        sides of a turn as conversation *items*, while ``session.messages``
        reads the older ``conversations`` table that only the agent-inbox route
        writes to. Reading that one is why a real reply never appeared.

        The items also carry what the closing line needs — the turn's
        ``turn_summary`` holds the duration, the assistant item its model and
        token count — so ``✻ Worked for 3s · done 3:30 PM`` is reported from the
        record rather than guessed by the page.
        """
        try:
            result = await self.client.request(
                "items.list", {"session_id": self.session_id}
            )
        except Exception:
            return
        items = result.get("items") or []
        # The redraw key has to cover what the *closing line* reads, not just
        # how many messages there are: the turn's ``turn_summary`` item is
        # appended after its answer, so a count of spoken items alone would
        # decide "nothing changed" and leave ``✻ Done`` on screen for a turn
        # whose duration was recorded a millisecond later.
        signature = (len(items), str(items[-1].get("id")) if items else "")
        if signature == self._last_signature:
            return
        count = fill_transcript(
            self._transcript,
            items,
            agents=self.store.agents,
            mode=self.store.mode,
            hidden=self._hidden_messages,
            live=self._live_calls,
        )
        self._last_signature = signature
        self._seen_messages = count
        if count:
            self._redraw_transcript()

    def clear_transcript(self) -> None:
        """Hide the session's history from this page (``/clear``).

        Clearing is a view action: the runtime's conversation store is the
        record a session is rebuilt from and is never truncated here, so the
        page remembers how many messages it has hidden and starts drawing after
        them. Otherwise the next ``refresh_data`` would bring the cleared
        transcript straight back.
        """
        self._transcript.clear()
        self._hidden_messages = self._seen_messages
        self._worked_seconds = 0.0
        self._last_signature = None
        # The rows are gone, so what was known about them is gone too: a call
        # still in flight must be able to draw its spinner again (REND-18).
        self._live_calls.clear()
        self._redraw_transcript()

    def toggle_focus_view(self) -> bool:
        """Flip the focus view; returns its new state (TERM-10).

        Returning the state rather than nothing lets the command report what it
        did, and keeps the decision in one place instead of the caller reading a
        private attribute.
        """
        self._focus_view = not self._focus_view
        self._last_signature = None
        self._redraw_transcript()
        return self._focus_view

    def refresh_transcript(self) -> None:
        """Redraw the transcript after the app changed the detail level (KEY-01).

        Ctrl+O toggles ``AgtApp.detailed_transcript``. The page cannot read that
        flag at build time — the transcript comes from the item log — so the
        *rendering* detail is a property of the widget: this pushes the app's
        setting into ``Transcript.collapse_tools`` and repaints. Without it
        Ctrl+O announced "transcript: detailed" and changed nothing.
        """
        detailed = bool(getattr(self.agt_app, "detailed_transcript", False))
        self._transcript.collapse_tools = not detailed
        self._last_signature = None
        self._redraw_transcript()

    @property
    def focus_view(self) -> bool:
        """Whether tool rows are hidden (``/focus``)."""
        return self._focus_view

    def repaint_animation(self) -> None:
        """Advance the animated marks one frame (REND-18).

        The app's clock calls this once a tick while something runs: the
        transcript is one ``Static`` painted from the entries, so without a
        repaint a running tool's marker would be drawn once and stand still. The
        work is a re-render, not a timer of its own — the page owns no clock, and
        at ``reduced``/``off`` the renderers freeze the marks themselves
        (:mod:`agt.tui.motion`), so this stays a no-op in effect.

        The live line is repainted here too, not only from the transcript's
        redraw: its mark spins and its counters tick, and a long tool call leaves
        the transcript untouched for seconds at a time, which froze the line on
        the last frame it happened to be drawn on.
        """
        self._redraw_transcript()
        self._paint_running_line(max(20, self.size.width or 0))

    def _redraw_transcript(self) -> None:
        # The *level* is a property of the widget, so it is applied before the
        # early return for "not mounted yet": a page built outside an app (a
        # unit test, a page mid-mount) must still render at the right detail,
        # and Ctrl+O's setting must never be silently dropped.
        self._transcript.focus_view = self._focus_view
        self._transcript.collapse_tools = not bool(
            getattr(self.agt_app, "detailed_transcript", False)
        )
        # Claude Code's ``showTurnDuration`` (REND-13): a setting, so read it
        # from the config on every repaint rather than caching a value a
        # reload would leave stale.
        self._transcript.show_turn_duration = bool(
            getattr(self.agt_app, "show_turn_duration", True)
        )
        # The module-level switch, not a per-transcript flag: the markdown
        # renderer is shared by every answer, the plan box and the capture
        # template, and a block must not be coloured on one surface and plain on
        # the next (REND-04).
        from agt.tui.markdown import set_syntax_highlighting

        set_syntax_highlighting(bool(getattr(self.agt_app, "syntax_highlighting", True)))
        # A running tool's marker advances with the app's one clock (REND-18),
        # so every surface shows the same phase and a late frame shows the later
        # one rather than making this row drift behind the others.
        self._transcript.frame = int(getattr(self.agt_app.state, "frame", 0) or 0)
        try:
            widget = self.query_one("#conversation-text", Static)
        except Exception:
            return
        # The transcript is laid out at the pane's full width: an echoed user
        # message must line up, bar for bar, with the composer below it.
        width = max(20, widget.size.width or self.size.width)
        marks: dict = {}
        rows = self._transcript.render(width, marks=marks)
        self._last_prompt = marks.get("last_prompt")
        self._update_sticky_prompt(self._last_prompt, width)
        # A running shell command's tail hangs under the conversation at the
        # answer's indent, above the composer that will replace it (REND-10).
        live = self._live_tails.render(width, indent=2)
        if live:
            rows = [*rows, Text(""), *live]
        self._paint_queued_line(width)
        self._paint_running_line(width)
        if not self._following:
            # New output arrived while the user was reading history: count it
            # for the pill instead of yanking the viewport away (TERM-04).
            self._new_since_pause += 1
        self._paint_transcript(rows, width)
        # Auto-follow (TERM-04): new output moves the viewport only while the
        # user is watching the end. Once they scroll up to read, the view stays
        # where they put it and the pill says how to come back.
        if self._following:
            try:
                self.query_one("#conversation", VerticalScroll).scroll_end(animate=False)
            except Exception:
                pass

    # ── the running turn's line (REND-05) ────────────────────────────────────

    def _start_turn(self, seed: str = "") -> None:
        """Note that a turn is running, and when it started.

        Called both when this page submits a prompt and when the daemon reports
        ``turn.started``, because a session can be *entered* while a turn is
        already in flight (the reference's reattach capture shows the same line
        there). Starting twice is harmless: the first clock wins, so the elapsed
        time is the turn's, not the page's.
        """
        if self._turn_started is None:
            self._turn_started = time.monotonic()
            self._turn_seed = seed or f"{self.session_id}{self._turn_started}"
            # The footer offers ``esc to interrupt`` for exactly as long as a
            # turn runs (REND-05), so the app is told here rather than left to
            # infer it from the daemon's agent rows — those read idle for a
            # session's root-agent turn.
            self.agt_app.state.turn_running = True

    def _end_turn(self) -> None:
        """The turn is over: the live line goes with it (a summary replaces it)."""
        self._turn_started = None
        self._turn_tokens = 0
        self._turn_seed = ""
        self._turn_thinking = False
        self._turn_thought_seconds = 0.0
        self.agt_app.state.turn_running = False

    def _paint_running_line(self, width: int) -> None:
        """Draw the live line and its tip into the slot above the composer.

        The row is a widget of its own, not a tail appended to the transcript:
        the transcript scrolls (a long answer would carry the line off the top,
        so a turn that had printed anything would stop saying it was working),
        and the user's report of exactly that was the reason for the move — the
        line belongs *just above the input bar*, where the eye already is.
        """
        try:
            widget = self.query_one("#running-line", Static)
        except Exception:
            return
        rows = self._running_rows(width)
        if not rows:
            widget.update(Text(""))
            return
        composed = Text()
        for index, row in enumerate(rows):
            if index:
                composed.append("\n")
            composed.append_text(row)
        widget.update(composed)

    async def refresh_queue(self) -> None:
        """Re-read the user's queued prompts and repaint the hint (COMP-28).

        ``turn.queue`` is the daemon's answer, filtered to the user's own
        prompts there: the queue also carries steered input and notices the
        daemon enqueued for itself, and none of those may be listed, counted or
        taken back. A failed read leaves the last drawn queue alone rather than
        claiming it is empty.
        """
        if not self.session_id:
            return
        try:
            reply = await self.client.request("turn.queue", {"session_id": self.session_id})
        except Exception:
            return
        self._queued = list(reply.get("queued") or [])
        if self.composer is not None:
            self.composer.set_queued(len(self._queued))
        try:
            width = max(20, self.size.width or 0)
        except Exception:
            # The page can be torn down while the queue read is in flight; a
            # widget with no active app has no size to paint into.
            return
        self._paint_queued_line(width)

    def _paint_queued_line(self, width: int) -> None:
        """Draw the queued prompts and their hint into the slot above the spinner."""
        try:
            widget = self.query_one("#queued-line", Static)
        except Exception:
            return
        rows = queued_rows(self._queued, width)
        if not rows:
            widget.update(Text(""))
            return
        composed = Text()
        for index, row in enumerate(rows):
            if index:
                composed.append("\n")
            composed.append_text(row)
        widget.update(composed)

    def on_composer_take_back_queued(self, event: Composer.TakeBackQueued) -> None:
        """Up on an empty prompt: put the newest queued message back in the draft."""
        event.stop()
        self.agt_app.run_worker(self._take_back_queued(), exclusive=False)

    async def _take_back_queued(self) -> None:
        """Move every queued user prompt above the draft, oldest first (COMP-29).

        One route call per message, because ``turn.take_back`` pops one row; the
        loop stops at the first empty answer, so a daemon-side row the user does
        not own can never be pulled into the draft. The draft is kept, and the
        caret moves down by exactly the inserted block when it was not empty.
        """
        taken: list[str] = []
        try:
            while True:
                reply = await self.client.request(
                    "turn.take_back", {"session_id": self.session_id}
                )
                prompt = str(reply.get("prompt") or "")
                if not prompt:
                    break
                taken.append(prompt)
        except Exception as exc:
            self._safe_notify(f"take back failed: {exc}", "error")
            return
        composer = self.composer
        if taken and composer is not None:
            block = "\n".join(reversed(taken))
            draft = composer.text
            caret = composer.caret_location()
            offset = sum(len(line) + 1 for line in draft.split("\n")[: caret[0]]) + caret[1]
            if draft.strip():
                composer.set_text(f"{block}\n{draft}")
                placed = len(block) + 1 + offset
            else:
                composer.set_text(block)
                placed = len(block)
            rows = composer.text[:placed].split("\n")
            composer.move_caret((len(rows) - 1, len(rows[-1])))
        await self.refresh_queue()

    def on_composer_send_queued_now(self, event: Composer.SendQueuedNow) -> None:
        """Ctrl+X Ctrl+S: deliver the queue to the running turn now."""
        event.stop()
        self.agt_app.run_worker(self._send_queued_now(), exclusive=False)

    async def _send_queued_now(self) -> None:
        try:
            await self.client.request("turn.send_now", {"session_id": self.session_id})
        except Exception as exc:
            self._safe_notify(f"send now failed: {exc}", "error")
            return
        await self.refresh_queue()

    def _running_rows(self, width: int) -> list[Text]:
        """The live line and its tip, while a turn runs; ``[]`` when idle.

        The elapsed time is recomputed here rather than carried in a timer: the
        app's animation clock already repaints this page while anything runs, so
        the line advances with the spinner instead of on a second schedule that
        could disagree with it.
        """
        if self._turn_started is None:
            return []
        elapsed = max(0.0, time.monotonic() - self._turn_started)
        return running_row(
            elapsed,
            verb=self._turn_verb(),
            tokens_out=self._turn_tokens,
            turn_seed=self._turn_seed,
            width=width,
            frame=int(getattr(self.agt_app.state, "frame", 0) or 0),
            state=self._turn_state(),
        )

    def _turn_state(self) -> str:
        """The live line's third field: what the turn is doing right now.

        Claude Code puts a short phrase after the counters — ``thinking`` while
        reasoning streams, ``running 1 shell command`` while a foreground command
        is in flight, ``thought for 7s`` once the reasoning block has closed
        (``captures/tui/messaging/25-notification-not-read-during-long-reasoning.txt``,
        ``agent-hub-research.md``). Only one fact is reported at a time, in that
        order: the most recent thing the turn did is the most useful thing to
        say, and three clauses at once collapse into noise at 80 columns.
        """
        if self._turn_thinking:
            if self._turn_thinking_since is not None:
                span = time.monotonic() - self._turn_thinking_since
                return f"thinking {elapsed_words(span)}"
            return "thinking"
        if self._live_calls:
            count = len(self._live_calls)
            noun = "shell command" if count == 1 else "shell commands"
            return f"running {count} {noun}"
        if self._turn_thought_seconds >= 1.0:
            return f"thought for {elapsed_words(self._turn_thought_seconds)}"
        return ""

    def _turn_verb(self) -> str:
        """The participle this turn's line shows, fixed for the turn.

        Picked from the turn's own seed so it is stable across repaints — a
        verb that changed each frame would read as a malfunction — and taken
        from :data:`agt.tui.transcript.TURN_VERBS` so the running line and the
        closing summary speak the same vocabulary (``Brewed`` … ``Brewing``).
        """
        from agt.tui.transcript import running_verb, turn_verb

        base = turn_verb(0.0, seed=self._turn_seed)
        return running_verb(base)

    # ── the sticky prompt (TERM-09) ──────────────────────────────────────────

    def _update_sticky_prompt(self, last_prompt: tuple[int, str] | None, width: int) -> None:
        """Show the last prompt above the viewport once it has scrolled away.

        Claude Code pins the most recent prompt to the top of the transcript
        viewport when it is no longer visible, so a reader at the end of a long
        answer can still see what was asked. The decision needs two facts —
        where the prompt's rows start, and how far the viewport has scrolled —
        and both come from the record, not from a guess:

        * a prompt that has never been sent draws nothing (nothing to repeat);
        * a prompt whose first row is still on screen draws nothing (the row is
          right there, and a pinned copy would say it twice);
        * the header is one dim row, never more, so the composer does not move
          as it appears.
        """
        try:
            widget = self.query_one("#sticky-prompt", Static)
        except Exception:
            return
        if not last_prompt or self._focus_view:
            widget.update("")
            return
        row_index, text = last_prompt
        if not (text or "").strip():
            widget.update("")
            return
        if self._prompt_visible(row_index):
            # Still on screen: the header would repeat a row a few lines below.
            widget.update("")
            return
        widget.update(sticky_prompt_row(text, width=width))

    def _prompt_visible(self, row_index: int) -> bool:
        """Whether the transcript's row *row_index* is inside the viewport now.

        Compared against the scroll offset minus the viewport's top padding: the
        conversation carries one padded row above the transcript
        (``padding: 1 0 0 0``), so at the very top of the transcript
        ``scroll_y`` is 1, and testing ``row_index < scroll_y`` alone reported
        row 0 as scrolled away — the header then repeated a prompt that was on
        screen two rows below it (found live in tmux).
        """
        try:
            view = self.query_one("#conversation", VerticalScroll)
            scrolled = float(view.scroll_y)

            padding = view.styles.padding
            top = float(getattr(padding.top, "value", 0) or 0) if padding else 0.0
        except Exception:
            return True
        return row_index >= scrolled - top

    # ── auto-follow and the jump-to-bottom pill (TERM-04) ────────────────────

    def _is_at_bottom(self) -> bool:
        """Whether the conversation viewport is at the end of its content."""
        try:
            view = self.query_one("#conversation", VerticalScroll)
            return follows(
                scroll_y=float(view.scroll_y),
                viewport_height=int(view.size.height or 0),
                max_scroll_y=float(view.max_scroll_y),
            )
        except Exception:
            return True

    def _paint_transcript(self, rows: list[Text], width: int) -> None:
        """Draw the transcript, with the jump-to-bottom pill when paused.

        The pill is part of the transcript text rather than an overlay widget:
        it must sit on the *last row of the transcript*, right-aligned, exactly
        where the reference draws it, and the transcript is one ``Static``.
        """
        try:
            widget = self.query_one("#conversation-text", Static)
        except Exception:
            return
        body: list[Text] = []
        for row in rows:
            copy = Text()
            copy.append_text(row)
            body.append(copy)
        label = pill_text(paused=not self._following, new_count=self._new_since_pause)
        if label and body:
            room = width - cell_len(label) - 1
            target = body[-1].plain.rstrip()
            if room <= 0:
                body[-1] = Text(label[:width], style=style("accent"))
            else:
                line = Text(target[:room])
                line.append(" " * max(1, width - cell_len(line.plain) - cell_len(label)))
                line.append(label, style=style("accent"))
                body[-1] = line
        text = Text()
        for index, row in enumerate(body):
            if index:
                text.append("\n")
            text.append_text(row)
        widget.update(text)

    def _draw_follow_pill(self) -> None:
        """Repaint the transcript so the pill matches the current follow state."""
        try:
            widget = self.query_one("#conversation-text", Static)
        except Exception:
            return
        width = max(20, widget.size.width or self.size.width)
        self._paint_transcript(self._transcript.render(width), width)

    async def on_conversation_scroll_scrolled(self, event) -> None:
        """React to the viewport moving: auto-follow and the sticky prompt.

        Textual has no ``Scroll`` event, so this arrives from
        :class:`agt.tui.scroll_view.ConversationScroll`, which posts it from
        ``watch_scroll_y``. The old ``on_scroll`` handler was never called by
        anything, which left TERM-04's pill and TERM-09's header dead in the
        real runtime (found by scrolling a long transcript in tmux).
        """
        event.stop()
        # Read the offset from the widget rather than the message: `follows`
        # applies the one-row slack a bare `y >= max_scroll_y` comparison misses.
        following = self._is_at_bottom()
        if following:
            self._new_since_pause = 0
        if following != self._following:
            self._following = following
            self._draw_follow_pill()
        self._refresh_sticky_prompt()

    def _refresh_sticky_prompt(self) -> None:
        """Redraw the sticky header for the scroll position it now has."""
        try:
            widget = self.query_one("#conversation-text", Static)
            width = max(20, widget.size.width or self.size.width)
        except Exception:
            return
        self._update_sticky_prompt(self._last_prompt, width)

    def action_jump_to_bottom(self) -> None:
        """``Ctrl+End``: resume following and go to the end of the transcript."""
        self._following = True
        self._new_since_pause = 0
        try:
            self.query_one("#conversation", VerticalScroll).scroll_end(animate=False)
        except Exception:
            pass
        self._draw_follow_pill()

    def _update_composer(self, session: dict, agents: list[dict]) -> None:
        """Name the mode and the model the next message will be sent with.

        The model comes from the session's root agent: it is the one that will
        answer, so it is the truthful thing for the metadata row to say. When
        the agent has no model yet the field is left out rather than guessed.
        """
        try:
            composer = self.query_one("#session-composer", Composer)
        except Exception:
            return
        composer.set_mode(self.store.mode)
        root = session.get("root_agent_id")
        row = next((a for a in agents if a.get("id") == root), {})
        composer.set_model(str(row.get("model") or ""))
        composer.set_target(f"@{row['name']}" if row.get("name") else "root agent")
        # What an ``@`` may name: this session's agents (its daemon rows, so a
        # name is never invented) and the session's workspace path, so the file
        # half of the popup lists the tree the agent will actually read.
        composer.set_mention_sources(agents, self._workspace_path, self._definitions)
        composer.set_custom_commands(self._custom_commands)

    # ── interaction ──────────────────────────────────────────────────────────

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        event.stop()
        if getattr(event, "shell", False):
            # Shell mode (COMP-19): ``!command`` runs on this machine through
            # ``session.shell``; it is not a message and no message is
            # submitted. The daemon asks for approval itself when the command
            # mutates something.
            self.agt_app.run_worker(self._run_shell(event.text), exclusive=False)
            return
        # ``event.files`` is the structured half of an ``@`` mention (COMP-17):
        # the workspace paths the prompt actually references. Dropping it here
        # would leave the daemon only the words, so the file's contents would
        # never reach the model.
        self.agt_app.run_worker(
            self._send_message(event.text, event.files), exclusive=False
        )

    async def _run_shell(self, command: str) -> None:
        """Run a user's ``!command`` and draw it in the transcript (COMP-19).

        The row is drawn *before* the call so the user sees what they asked for
        while it runs; the daemon's answer fills in the result, and a refusal
        (the approval was rejected) is drawn as a failed row rather than an
        invented success.
        """
        text = command.strip()
        if not text:
            return
        self._transcript.add_user(f"!{text}")
        self._redraw_transcript()
        started = time.monotonic()
        try:
            answer = await self.client.request(
                "session.shell",
                {
                    "session_id": self.session_id,
                    "command": text,
                    "elapsed_ms": 0.0,
                },
            )
        except Exception as exc:
            self._transcript.add_tool(
                "Shell", text, ok=False, output=str(exc)
            )
            self._redraw_transcript()
            return
        shell = (answer or {}).get("shell") or {}
        elapsed = (time.monotonic() - started) * 1000.0
        self._transcript.add_tool(
            "Shell",
            text,
            ok=bool(shell.get("ok", True)),
            duration_ms=elapsed,
            output=str(shell.get("output") or ""),
        )
        self._redraw_transcript()

    async def _send_message(self, text: str, files: list[dict] | None = None) -> None:
        prompt = await self.prompt_to_send(text, files)
        if prompt is None:
            return
        text = prompt
        # A leading "/" is a command for the TUI, never chat for the agent: the
        # composer is the only control surface, so /sessions must not arrive in
        # the transcript as prose. The app settles every command in one place so
        # a handler (which may scope a page to this session) always wins over a
        # bare navigation.
        if resolve_command(text) is not None:
            await self.agt_app.run_slash_command(text)
            return
        try:
            session = await self.client.request("session.get", {"session_id": self.session_id})
            root_agent = session["session"].get("root_agent_id")
            if not root_agent:
                self._safe_notify("session has no root agent", "error")
                return
            agents = session["agents"]
            if not self._definitions:
                await self._publish_definitions()
            if not self._custom_commands:
                await self._publish_custom_commands()
            unknown = unknown_mention_at_start(text, agents)
            # A mention that names no *live* agent may still name a definition
            # the session can spawn from (the popup lists both). Spawning on the
            # first message is what makes a definition usable from the composer:
            # `@reviewer look at this` starts the reviewer type and hands it the
            # words after the mention.
            if unknown is not None:
                spawned_id = await self._spawn_for_mention(unknown)
                if spawned_id is None:
                    # A message that *opens* with a mention and names nobody is a
                    # mistyped address, not prose: saying so beats sending it to
                    # the root agent and letting the user wonder why it answered.
                    self._safe_notify(
                        f"no agent or definition named {unknown!r} in this session", "error"
                    )
                    return
                # The mention is the address: what follows it is the message.
                body = text.split(None, 1)[1].strip() if " " in text.strip() else ""
                queued = False
                if body:
                    queued = await self._deliver(spawned_id, body, files)
                if not queued:
                    self._transcript.add_user(body or text)
                self._last_signature = None
                self._redraw_transcript()
                await self.refresh_data()
                return
            # A mention may sit anywhere in the line (the popup offers it
            # anywhere); the first one that names an agent takes the message.
            target, content = route_mention(text, agents)
            if target is not None:
                root_agent = target
            content = content.strip()
            queued = await self._deliver(root_agent, content, files)
            # Echo the prompt now rather than after a round trip: the daemon
            # records it as an item, and the next refresh rebuilds the
            # transcript from that same log. A queued prompt is not echoed
            # here: it is drawn in the queued block until the daemon runs it.
            if not queued:
                self._transcript.add_user(content)
            self._last_signature = None
            self._redraw_transcript()
        except Exception as exc:
            self._safe_notify(f"message failed: {exc}", "error")

    async def _deliver(
        self, agent_id: str, content: str, files: list[dict] | None = None
    ) -> bool:
        """Send *content* to *agent_id* in a way that actually gets answered.

        ``agent.message`` publishes into the agent's durable inbox, which an
        agent process drains — but the turn engine is what runs a *turn*, and a
        queued inbox message alone does not start one. So the prompt goes
        through ``turn.submit`` addressed at the agent, which is the same path
        the CLI and the hub use; the inbox route stays for agent-to-agent
        messaging where the receiver is already running.

        *files* are the ``@``-mentioned workspace paths (COMP-17); the daemon
        validates them against the session workspace and renders their contents
        into the request, so they travel with the prompt rather than in it.
        """
        if not content.strip():
            return False
        # The live line starts with the keystroke, not with the daemon's
        # ``turn.started``: the round trip is the first thing a user waits for,
        # and a turn that has been submitted is running from their point of view.
        self._start_turn(seed=content)
        # The prompt just sent is what a ghost continuation continues (COMP-24),
        # and the suggestions setting comes from the app so one config key cannot
        # mean two things on two surfaces. A page that is not mounted yet has no
        # composer to record it on; the turn is still submitted.
        if self.composer is not None:
            self.composer.last_prompt = content
            self.composer.suggestions_enabled = bool(
                getattr(self.agt_app, "prompt_suggestions", True)
            )
        reply = await self.client.request(
            "turn.submit",
            {
                "session_id": self.session_id,
                "prompt": content,
                "agent_id": agent_id,
                "source": "user",
                "files": list(files or []),
            },
        )
        # A prompt submitted while a turn runs is queued, not echoed: Claude
        # Code draws it in the queued block with its hint, and the user prompt
        # appears in the transcript when the daemon actually runs it (COMP-28).
        queued = bool((reply.get("turn") or {}).get("queued"))
        if queued:
            await self.refresh_queue()
        return queued

    async def _spawn_for_mention(self, name: str) -> str | None:
        """Spawn the agent *name* names as a definition; its new id, or ``None``.

        Only a name the workspace actually defines is spawned — a typo must
        not invent an agent. The name also has to be free: an existing agent of
        that name would already have been found by ``route_mention``.
        """
        if not any(str(row.get("name")) == name for row in self._definitions):
            return None
        try:
            session = await self.client.request("session.get", {"session_id": self.session_id})
            root = session["session"].get("root_agent_id")
            if not root:
                return None
            spawned = await self.client.request(
                "agent.spawn",
                {"parent_id": root, "name": name, "definition": name},
            )
            self._safe_notify(f"spawned {name} from its definition", "info")
            return str(spawned["agent"]["id"])
        except Exception as exc:
            self._safe_notify(f"could not spawn {name!r}: {exc}", "error")
            return None

    async def on_runtime_event(self, envelope: dict) -> None:
        """Fold the event into the narrative: tools become rows, not a log."""
        touched = self.store.apply_event(envelope)
        if envelope.get("session_id") != self.session_id:
            return
        payload = envelope.get("payload") or {}
        kind = str(payload.get("kind") or "")
        if kind == "thinking" and payload.get("text"):
            # Reasoning is streaming: the live line says ``· thinking`` (and how
            # long) until the first visible text arrives.
            if not self._turn_thinking:
                self._turn_thinking = True
                self._turn_thinking_since = time.monotonic()
            return
        if kind == "text" and payload.get("text") and self._turn_thinking:
            # The reasoning block closed and the answer began: the line switches
            # to ``· thought for Ns``, which is the reference's own sequence.
            self._turn_thinking = False
            if self._turn_thinking_since is not None:
                self._turn_thought_seconds = time.monotonic() - self._turn_thinking_since
            self._turn_thinking_since = None
        # The live line is a claim about a *turn*, so it starts and ends on the
        # daemon's own turn events rather than on the page's guesses (REND-05).
        if envelope.get("event_type") == "turn.started":
            self._start_turn()
            self._redraw_transcript()
        # The queue changes without the session changing: a prompt joins it,
        # leaves it, or is sent now. Re-read it so the block and the placeholder
        # never describe a queue that has moved (COMP-28).
        if envelope.get("event_type") in {
            "turn.submitted",
            "turn.queue_removed",
            "turn.queue_sent",
            "turn.queued_delivered",
        }:
            await self.refresh_queue()
        # A running command's output streams into its live tail (REND-10);
        # the finished call's 3-line preview is what replaces it on completion.
        if self._live_tails.absorb(envelope):
            self._redraw_transcript()
        if self._absorb_tool_event(envelope):
            self._redraw_transcript()
        self._sync_permission_prompt(envelope)
        self._sync_plan(envelope)
        # The footer's goal segment follows the daemon's record (BG-26); the
        # event says *that* it changed, the read says what it now is, so a
        # second client's /goal or /goal clear lands here too.
        if str(envelope.get("event_type") or "").startswith("goal."):
            await self._publish_goal()
        if self._absorb_stream(envelope):
            return
        # Only a session-changing event earns the refetch. ``apply_event``
        # answers with a dict for every envelope, and the socket delivers one
        # per streamed token, so the old `if touched:` refetched the session
        # (eight daemon round-trips plus a full transcript rebuild) thousands of
        # times per turn — the stutter, and the reason the footer's spinner
        # lagged the model.
        if touched and changes_the_session(envelope):
            # A turn that just ended has an answer already on screen from the
            # stream; move it into the transcript so the items re-read dedupes
            # against it rather than drawing the same words twice.
            if envelope.get("event_type") in {"turn.completed", "turn.failed", "turn.cancelled"}:
                # The live line belongs to the turn, so it goes before the
                # closing summary is drawn: two footers over one answer is the
                # failure this ordering prevents (REND-05).
                self._end_turn()
                self._finish_stream()
            await self.refresh_data()

    def _absorb_stream(self, envelope: dict) -> bool:
        """Grow the answer on screen from a streamed delta; ``True`` when drawn.

        The daemon emits one ``turn.delta`` per streamed token, so this must stay
        cheap — no daemon call, no transcript rebuild, just the one entry's text
        growing. The *repaint* is capped at :data:`STREAM_PAINT_SECONDS`
        (ARCH-10): a fast model can emit hundreds of tokens a second and a
        terminal repaint each is wasted work, so a delta inside the window joins
        the next paint while its text is already in the transcript. That keeps
        the screen one frame behind the model at worst, which is invisible.
        """
        if envelope.get("event_type") != "turn.delta":
            return False
        if envelope.get("session_id") != self.session_id:
            return False
        payload = envelope.get("payload") or {}
        # A delta means a turn is running: this is also how a session *entered*
        # mid-turn learns about it, since the store does not fold the turn into
        # the agent rows (REND-05).
        self._start_turn()
        if payload.get("kind") != "text":
            return False
        text = str(payload.get("text") or "")
        if not text:
            return False
        self._turn_tokens += len(text.split())
        agent_name = ""
        agent_id = envelope.get("agent_id") or ""
        if agent_id:
            agent_name = str((self.store.agents.get(agent_id) or {}).get("name") or "")
        self._transcript.stream_delta(text, agent=agent_name)
        self._paint_stream()
        return True

    def _paint_stream(self) -> None:
        """Repaint the streaming answer, at most once per paint window."""
        now = time.monotonic()
        elapsed = now - self._last_stream_paint
        interval = limit("session.paint_seconds", STREAM_PAINT_SECONDS)
        if elapsed >= interval:
            self._last_stream_paint = now
            self._redraw_transcript()
            return
        if self._stream_paint_timer is not None:
            return  # a paint is already queued for the end of this window
        delay = interval - elapsed
        self._stream_paint_timer = self.set_timer(delay, self._flush_stream_paint)

    def _flush_stream_paint(self) -> None:
        """Draw the text that arrived during the closed window."""
        self._stream_paint_timer = None
        self._last_stream_paint = time.monotonic()
        self._redraw_transcript()

    def _finish_stream(self) -> None:
        """Move the streamed answer into the transcript before a re-read."""
        if self._transcript.streaming is None:
            return
        if self._transcript.finish_stream() is not None:
            # Invalidate the item signature: the durable item for this text has
            # not been seen yet, and the next read must not skip it as unchanged.
            self._last_signature = None

    # ── plan mode (PLAN-02/04) ───────────────────────────────────────────────

    def _sync_plan(self, envelope: dict) -> None:
        """React to the plan events: the header and the approval dialog.

        The header is repainted whenever the plan or the mode changes, because
        ``Planning:`` is shown only while the session really is in plan mode.
        The dialog opens once per proposed plan: ``session.plan_proposed`` is
        emitted by the engine *before* it raises the ``ExitPlanMode`` request, so
        the user sees the plan the moment the model stops to ask, rather than a
        generic permission row.
        """
        event_type = envelope.get("event_type", "")
        if event_type in {
            "session.plan_updated",
            "session.plan_proposed",
            "session.plan_decided",
        }:
            self.agt_app.run_worker(self._publish_plan(), exclusive=False)
        if event_type in {"session.mode_changed", "session.mode"}:
            self._redraw_plan_header()
        if event_type == "session.plan_proposed":
            payload = envelope.get("payload") or {}
            plan = str(payload.get("plan") or "")
            request_id = str(payload.get("request_id") or "") or None
            if plan.strip():
                self._open_plan_dialog(plan, request_id)

    def _open_plan_dialog(self, plan: str, request_id: str | None) -> None:
        """Push the ``Ready to code?`` dialog for *plan* (PLAN-04)."""
        marker = request_id or plan[:64]
        if self._plan_dialog_request == marker:
            # Already open (or already answered) for this exact plan: a second
            # event must not stack a second dialog on the stack.
            return
        self._plan_dialog_request = marker
        # The *request id* is what the daemon knows; the marker is only this
        # page's "already open" guard, and the two must not be confused.
        self._plan_request_id = request_id
        from agt.tui.components.plan_dialog import PlanDialog

        root = self.agt_app.state.agents.get(
            self.agt_app.state.sessions.get(self.session_id, {}).get("root_agent_id", ""),
            {},
        )
        assistant = str(root.get("name") or "Claude")
        dialog = construct(
            "tui.plan_dialog",
            PlanDialog,
            {"args": {"plan": plan}},
            decide=self._decide_plan,
            assistant=assistant,
            editor=editor_name(_chosen_editor()),
            plan_path=self._plan.path,
            clear_context=bool(getattr(self.agt_app, "clear_context_on_plan", False)),
            on_edit=self._edit_plan,
        )
        try:
            self.agt_app.push_screen(dialog)
        except Exception:
            self._plan_dialog_request = None

    async def _decide_plan(self, decision) -> None:
        """Send the dialog's answer through ``session.plan.decide``."""
        request_id = self._plan_request_id
        payload = {
            "session_id": self.session_id,
            "choice": decision.key,
            "approve": decision.approve,
        }
        if decision.feedback:
            payload["feedback"] = decision.feedback
        if request_id:
            payload["request_id"] = request_id
        try:
            await self.client.request("session.plan.decide", payload)
        except Exception as exc:
            self._safe_notify(f"could not record the plan decision: {exc}", "error")
        finally:
            self._plan_dialog_request = None
            self._plan_request_id = None
        await self._publish_mode()
        await self._publish_plan()
        await self.refresh_data()

    def _edit_plan(self) -> None:
        """``ctrl+g`` in the dialog: hand the plan file to ``$EDITOR``."""
        edit = getattr(self.agt_app, "edit_session_plan", None)
        if edit is None:
            self._safe_notify("no editor available", "error")
            return
        self.agt_app.run_worker(edit(self.session_id), exclusive=False)

    # ── the approval prompt (PERM-01) ────────────────────────────────────────

    def _sync_permission_prompt(self, envelope: dict) -> None:
        """Show the pending request in the composer's place, or give it back.

        The prompt is driven by the store, not by this one event: a request can
        land while the page is mounted, be answered by *another* client, or be
        expired by the daemon, and each of those must leave the page showing
        exactly what is still waiting. So the event is only a cue to re-read the
        store, and :func:`agt.tui.permission_actions.prompt_for` decides which
        request — if any — holds this page's composer.
        """
        event_type = envelope.get("event_type", "")
        try:
            prompt = self.query_one("#permission-prompt", PermissionPrompt)
        except Exception:
            return
        if event_type in {
            "permission.requested",
            "permission.approved",
            "permission.rejected",
        }:
            wanted = prompt_for(self.store.approvals.values(), self.session_id)
            # The running tool row's marker is a claim about progress, and while
            # a request is pending the call is not progressing (REND-18): the
            # row goes steady when the request lands and spins again — or
            # settles — when it is answered. This event is the only cue: the
            # request is broadcast *after* the call's own start event, so the
            # row was drawn spinning and would stay that way.
            if self._transcript.set_awaiting(wanted is not None):
                self._redraw_transcript()
            current = prompt.request or {}
            if wanted is not None and wanted.get("id") == current.get("id"):
                # Same request still waiting: keep the user's focus and any
                # half-typed amendment rather than resetting the prompt.
                prompt.agents = self.store.agents
                return
            if wanted is not None:
                prompt.show(wanted, self.store.agents)
                prompt.focus()
                self._sync_composer_visibility(False)
                return
            if prompt.visible:
                prompt.hide()
                self._sync_composer_visibility(True)

    def _sync_composer_visibility(self, composer_visible: bool) -> None:
        """Show exactly one of the prompt and the composer."""
        try:
            composer = self.query_one("#session-composer", Composer)
        except Exception:
            return
        if composer_visible:
            composer.remove_class("hidden-by-prompt")
            composer.focus_input()
        else:
            composer.add_class("hidden-by-prompt")

    def on_permission_prompt_decided(self, event: PermissionPrompt.Decided) -> None:
        """Carry out the prompt's decision: mode, grant, then the answer."""
        event.stop()
        self._sync_composer_visibility(True)
        self.agt_app.run_worker(self._apply_decision(event.decision), exclusive=False)

    def on_permission_prompt_cancelled(self, _event: PermissionPrompt.Cancelled) -> None:
        self._sync_composer_visibility(True)

    async def _apply_decision(self, decision: Decision) -> None:
        """Send the decision's parts in the order that makes them true.

        The grant goes first, so the rule is durable before the call it
        authorises runs; then the mode change, because a ``switch to accept
        edits`` decision is about the *session*, not this one call; then the
        answer itself, which is what unblocks the waiting tool.
        """
        if decision.grant:
            try:
                await self.client.request(
                    "grant.add",
                    {
                        "session_id": self.session_id,
                        "scope": decision.scope,
                        "kind": decision.category or "shell",
                        "pattern": decision.grant,
                        "decision": "allow",
                    },
                )
            except Exception as exc:
                self._safe_notify(f"could not record the grant: {exc}", "error")
        if decision.mode:
            try:
                await self.client.request(
                    "session.mode.set",
                    {"session_id": self.session_id, "mode": decision.mode},
                )
                await self._publish_mode()
                self._update_composer(
                    {"root_agent_id": ""}, list(self.store.agents.values())
                )
            except Exception as exc:
                self._safe_notify(f"could not switch mode: {exc}", "error")
        try:
            await self.client.request(
                "permission.respond",
                {
                    "request_id": decision.request_id,
                    "approve": decision.approve,
                    "note": decision.note,
                },
            )
        except Exception as exc:
            self._safe_notify(f"response failed: {exc}", "error")
            return
        self.store.approvals.pop(decision.request_id, None)
        try:
            prompt = self.query_one("#permission-prompt", PermissionPrompt)
            if prompt.request.get("id") == decision.request_id:
                prompt.hide()
                self._sync_composer_visibility(True)
        except Exception:
            pass

    def _absorb_tool_event(self, envelope: dict) -> bool:
        """Fold a tool event into the transcript; ``True`` when a row changed."""
        event_type = envelope.get("event_type", "")
        payload = envelope.get("payload") or {}
        if event_type not in {
            "tool.execution.completed",
            "tool.execution.failed",
            "tool.execution.started",
        }:
            return False
        tool = str(payload.get("tool") or "tool")
        args = payload.get("args")
        summary = ""
        if isinstance(args, dict):
            summary = str(
                args.get("path")
                or args.get("command")
                or args.get("pattern")
                or next(iter(args.values()), "")
            )
        elif args:
            summary = str(args)
        execution_id = str(payload.get("tool_use_id") or payload.get("execution_id") or "")
        if event_type == "tool.execution.started":
            # The row goes up *before* the call runs, so a long tool is
            # visible while it works rather than only once it is over — and a
            # call parked on an approval shows a still marker instead of
            # looking like a hung one (REND-18). A re-sent start (the daemon
            # retries) must not draw the same call twice.
            for entry in self._transcript.entries:
                if entry.kind == "tool" and entry.execution_id == execution_id:
                    return False
            self._live_calls.add(execution_id)
            # Drawn spinning: the call is in flight. Whether it is *parked* is
            # learned from the permission event, which arrives after this one
            # and settles the marker at that point (REND-18).
            self._transcript.add_tool(
                tool,
                summary,
                execution_id=execution_id,
                running=bool(execution_id),
                details={"input": args if isinstance(args, dict) else {}},
            )
            return True
        ok = event_type == "tool.execution.completed"
        output = ""
        if not ok:
            output = str(payload.get("error") or "failed")
        else:
            rows = payload.get("output_lines")
            if isinstance(rows, list):
                output = "\n".join(str(r) for r in rows[:4])
        # A file tool reports the content it wrote or changed, which is what
        # lets the row draw Claude Code's numbered preview under the result
        # line. Absent for a shell command, so the argument stays empty rather
        # than becoming an empty diff.
        after = str(payload.get("after") or "")
        before = str(payload.get("before") or "")
        settled = self._transcript.settle_tool(
            execution_id,
            ok=ok,
            duration_ms=payload.get("duration_ms"),
            output=output,
            before=before,
            after=after,
            frame=int(getattr(self.agt_app.state, "frame", 0) or 0),
        )
        if execution_id:
            self._live_calls.discard(execution_id)
        if settled is None:
            # No start event reached this page (it mounted mid-call), so the
            # finished row is drawn now; it carries no spinner either way,
            # because the call is over.
            self._transcript.add_tool(
                tool,
                summary,
                ok=ok,
                duration_ms=payload.get("duration_ms"),
                output=output,
                before=before,
                after=after,
                thoughts=int(payload.get("thoughts") or 0),
                execution_id=execution_id,
            )
        return True

    def action_interrupt(self) -> None:
        self.agt_app.run_worker(self._interrupt(), exclusive=False)

    async def _interrupt(self) -> None:
        try:
            session = await self.client.request("session.get", {"session_id": self.session_id})
            root = session["session"].get("root_agent_id")
            if root:
                await self.client.request("agent.interrupt", {"agent_id": root})
                self.show_notice("warning", "interrupt sent to the root agent")
        except Exception as exc:
            self._safe_notify(f"interrupt failed: {exc}", "error")

    def action_goto_agents(self) -> None:
        self.agt_app.run_worker(
            self.navigator.navigate("agents", session_id=self.session_id), exclusive=False
        )

    def action_goto_tasks(self) -> None:
        self.agt_app.run_worker(
            self.navigator.navigate("tasks", session_id=self.session_id), exclusive=False
        )

    def action_goto_approvals(self) -> None:
        self.agt_app.run_worker(self.navigator.navigate("approvals"), exclusive=False)
