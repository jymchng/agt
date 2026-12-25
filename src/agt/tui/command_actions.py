"""What each slash command actually does, in one place.

:mod:`agt.tui.commands` owns the *vocabulary* — which commands exist and how a
prompt resolves into one. This module owns the *behaviour*: one handler per
command, called by :meth:`agt.tui.app.AgtApp.run_slash_command`, so a command is
settled here and can never fall through to an agent as chat.

The command set is Claude Code's, so some of its commands map onto something
agt's runtime really has — sessions, forks, checkpoints, goals, schedules,
grants, instructions, skills, plan mode, usage — and those do the real thing.
The rest are commands Claude Code has and agt has no backend for at all
(MCP, a cloud account, a mobile app, a sandbox policy UI…). Those still
exist, because the menu has to match, and they answer with the capability they
are missing (:data:`~agt.tui.commands.UNAVAILABLE`), because a silently
successful no-op is worse than an honest refusal.

Which handler a name runs is decided by the ``tui.commands`` registry, where a
plugin adds its own; the ``_do_*`` methods here are agt's.
"""

from __future__ import annotations

import inspect
import logging
import re
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from agt import __version__
from agt.auth.flows import LOGINS, LoginFlow
from agt.instructions.external import confine
from agt.plugins import build, host, points
from agt.plugins.components import outdated_components
from agt.plugins.host import kept_plugins
from agt.tui.clipboard import copy_to_clipboard
from agt.tui.commands import COMMANDS, TABLE, UNAVAILABLE, CommandInfo, resolve_command_name
from agt.tui.commands_data import (
    list_themes,
    load_model_state,
    rename_session,
    resume_session,
    switch_effort,
    switch_model,
    switch_theme,
)
from agt.tui.components.context_dialog import open_context_dialog
from agt.tui.components.external_imports import ask_external_imports, plain_name
from agt.tui.components.goal_dialog import GoalDialog
from agt.tui.components.plugins_dialog import PluginsDialog, merge_plugins
from agt.tui.components.scroll_speed_dialog import describe
from agt.tui.components.workspace_trust import WorkspaceTrustDialog
from agt.tui.formatters import compact_token_count, context_percent
from agt.tui.pages.status import open_settings_dialog
from agt.tui.parts import construct, declare_limit, limit
from agt.tui.scroll_speed import MAX_SPEED, ScrollSpeed, clamp_speed
from agt.tui.templates import load_templates
from agt.turns.recap import RECAP_NOTE

logger = logging.getLogger(__name__)

__all__ = [
    "UNAVAILABLE",
    "CommandActions",
    "argument_of",
    "current_session_id",
]

EXPORT = points.declare(
    "tui.export.text", "filter", "The markdown /export writes (context: session, messages, target)."
)
DOCTOR = points.declare("tui.doctor.checks", "filter", "The checks /doctor reports, as a list of strings.")
DEBUG = points.declare("tui.debug.fields", "filter", "The fields /debug reports, by name.")


def argument_of(command: str) -> str:
    """Everything typed after the command's name, stripped.

    ``run_slash_command`` receives the raw prompt, and a handler needs the same
    argument :func:`agt.tui.commands.parse_command` would have produced; this
    keeps that rule in one place rather than repeating the split at each call.
    """
    head, _, rest = command.strip().partition(" ")
    return rest.strip() if head else ""


def current_session_id(app) -> str:
    """The session the visible page is about, or ``""`` when it is not about one.

    The session page owns ``session_id`` outright; the agent page learns it once
    the agent has been loaded. Reading it from the screen rather than from a
    separate cursor keeps one source of truth for "where am I".
    """
    screen = getattr(app, "screen", None)
    session_id = getattr(screen, "session_id", "") if screen is not None else ""
    return str(session_id or "")


#: ``10m``, ``2h``, ``30s``, ``1d`` — what ``/loop`` takes as its interval.
_INTERVAL = re.compile(r"^\d+\s*[smhd]$", re.IGNORECASE)

#: The TUI's components that live as long as it does; the others are built per use.
_TUI_BUILT_ONCE = {"tui.app", "tui.navigator", "tui.runtime_client", "tui.state"}


def _skipped(files: list[dict]) -> str:
    """The files a rewind leaves alone, and why; the first few by name."""
    if not files:
        return ""
    named = ", ".join(f"{plain_name(item.get('path'))} ({plain_name(item.get('reason'))})" for item in files[:3])
    more = f" and {len(files) - 3} more" if len(files) > 3 else ""
    return f" · {len(files)} skipped: {named}{more}"


class CommandActions:
    """Dispatch one resolved ``/command`` to real behaviour or an honest answer.

    Every handler receives this object, a plugin's included. For those,
    :attr:`app`, :attr:`client`, :attr:`session_id`, :meth:`say` and
    :meth:`submit` are the supported surface.
    """

    def __init__(self, app) -> None:
        self.app = app

    # ── plumbing ─────────────────────────────────────────────────────────────

    @property
    def client(self):
        return self.app.runtime

    @property
    def session_id(self) -> str:
        """The session on screen, or ``""``."""
        return current_session_id(self.app)

    def say(self, message: str, severity: str = "info") -> None:
        """Answer the user: *severity* is info, success, warning or error."""
        self._say(message, severity)

    async def submit(self, prompt: str) -> None:
        """Send *prompt* to the session on screen as the user's own turn."""
        await self.client.request(
            "turn.submit",
            {"session_id": self.session_id, "prompt": prompt, "source": "user"},
        )

    def _say(self, message: str, severity: str = "info") -> None:
        """One notice line: the TUI's single channel for a command's result."""
        try:
            self.app.show_notice(severity, message)
        except Exception:
            logger.debug("notice skipped during teardown", exc_info=True)

    async def run(self, command: CommandInfo) -> None:
        """Run *command*; unknown names are answered, never forwarded.

        While a turn runs only the *reading* commands answer (CMD-51). Claude
        Code's rule, and the reason for it: a command that changes the session
        cannot take effect mid-turn — the turn already holds the context it is
        working from — so running it silently would report a change that has not
        happened yet. The reading commands (``Command.immediate``) are the ones whose answer is true
        whatever the turn is doing: ``/status``, ``/tasks``, ``/usage``,
        ``/model``, ``/effort``, ``/context`` (agt's own addition: it only
        reads the daemon's accounting) and ``/autocompact``.
        """
        # ``/cost`` shares command vocabulary with ``/usage``, but has its own
        # honest display: stored-text estimates are not a monetary price.
        # ``resolve_command_name`` keeps that one exception in one place.
        name = resolve_command_name(command.name)
        if name != command.name:
            command = CommandInfo(command.kind, name, target=command.target, argument=command.argument)
        # An unknown name is answered as unknown whether or not a turn runs:
        # the gate exists to defer work, and there is no work here to defer.
        entry = TABLE.get(name)
        if entry is not None and not entry.immediate and self._turn_running():
            # Not a refusal: the command has not been rejected, it has been
            # *deferred*, and saying which is the difference between a user who
            # waits and a user who thinks the command is broken.
            self._say(f"/{command.name} waits for the running turn · esc to interrupt", "warning")
            return
        handler = self._handler(name)
        if handler is None and entry is not None and entry.page:
            await self.app.navigator.navigate(entry.page)
            return
        if handler is None:
            # A project's own `.agt/commands/<name>.md` is a command too: its body
            # is the prompt, with what the user typed substituted in (CMD-46).
            if await self._run_template(name, command.argument):
                return
            self._say(f"Unknown command: /{command.name}", "warning")
            return
        try:
            answer = handler(command.argument)
            if inspect.isawaitable(answer):
                answer = await answer
            if isinstance(answer, str) and answer:
                self._say(answer)
        except Exception as exc:  # a command must never take the TUI down with it
            logger.debug("slash command /%s failed", command.name, exc_info=True)
            owner = COMMANDS.owners(name)[-1:]
            if owner and owner[0] in host.plugins:
                host.report(owner[0], f"/{name}", exc)
            self._say(f"/{command.name}: {exc}", "error")

    def _turn_running(self) -> bool:
        """Whether a turn is in flight in the session on screen (CMD-51).

        Asked of the app rather than the store: the app folds the daemon's
        ``working`` signal and the session's agents into one answer, and a
        second reading of the same state is a second answer that can disagree.
        """
        busy = getattr(self.app, "turn_running", None)
        return bool(busy()) if callable(busy) else False

    async def _run_template(self, name: str, argument: str) -> bool:
        """Run a custom command file's prompt; False when there is no such file.

        A template is a *prompt*, so it is submitted as the user's own turn —
        that is what makes a project command behave like the slash command it
        looks like rather than like a client-side macro.
        """
        workspace = await self._workspace_path()
        template = load_templates(workspace).get(name)
        if template is None:
            return False
        prompt = template.prompt(argument)
        if not prompt.strip():
            self._say(f"/{name} expanded to nothing", "warning")
            return True
        session_id = current_session_id(self.app)
        if not session_id:
            self._say(f"/{name} needs an open session", "warning")
            return True
        try:
            await self.submit(prompt)
        except Exception as exc:
            self._say(f"/{name} failed: {exc}", "error")
            return True
        return True

    async def _workspace_path(self) -> str:
        """The filesystem root of the session in view, or the cwd."""
        path = await self._session_workspace_path(current_session_id(self.app))
        return path or str(Path.cwd())

    def _handler(self, name: str):
        """``"/cd"`` → its registered handler; a refusal closure for an unsupported one."""
        entry = TABLE.get(name)
        if entry is not None and entry.run is not None:
            return partial(entry.run, self)
        reason = UNAVAILABLE.get(name)
        if reason is None:
            return None

        async def _refuse(_argument: str, *, _name: str = name, _reason: str = reason) -> None:
            self._say(f"/{_name} is unavailable: {_reason}", "warning")

        return _refuse

    def handles(self, name: str) -> bool:
        """Whether *name* is backed by a handler here (it wins over navigation)."""
        return self._handler(resolve_command_name(name)) is not None

    # ── help and navigation ──────────────────────────────────────────────────

    async def _do_help(self, _argument: str) -> None:
        """``/help`` — the app's help surface, whatever it is (a modal or a page).

        Preferring ``show_help`` keeps this handler correct when the help UI is
        a dialog rather than a screen: the command names the surface, the app
        owns its shape.
        """
        show_help = getattr(self.app, "show_help", None)
        if callable(show_help):
            show_help()
            return
        await self.app.navigator.navigate("help")

    async def _do_config(self, argument: str) -> None:
        """``/config`` — Claude Code's searchable settings list (CMD-02/CMD-30).

        Three forms: no argument opens the list; ``key=value`` sets one setting
        without opening anything (the daemon validates and saves it); anything
        else is a filter, so ``/config theme`` lands on the theme row.
        """
        wanted = argument.strip()
        if "=" in wanted and not wanted.startswith("="):
            key, _, raw = wanted.partition("=")
            await self._set_setting(key.strip(), raw.strip())
            return
        await self.app.navigator.navigate("settings")
        page = self._settings_page()
        if page is not None and wanted:
            page._filter = wanted.lower()
            page._searching = True
            page._paint_list(page._width())

    def _settings_page(self):
        """The settings page if it is the mounted screen, else ``None``."""
        try:
            screen = self.app.screen
        except Exception:
            return None
        return screen if getattr(screen, "page_name", "") == "settings" else None

    async def _set_setting(self, key: str, raw: str) -> None:
        """``/config key=value``: coerce the text and hand it to ``config.set``.

        The coercion is deliberately small — ``true/false``, an integer, a float,
        otherwise the string itself — because the daemon is the validator: a value
        the section's model refuses comes back as an error naming the field, and
        nothing is written.
        """
        lowered = raw.lower()
        if lowered in {"true", "on", "yes"}:
            value: object = True
        elif lowered in {"false", "off", "no"}:
            value = False
        else:
            try:
                value = int(raw)
            except ValueError:
                try:
                    value = float(raw)
                except ValueError:
                    value = raw
        try:
            await self.app.runtime.request("config.set", {"key": key, "value": value})
        except Exception as exc:
            self._say(f"/config {key}: {exc}", "error")
            return
        self._say(f"{key} = {raw}")
        page = self._settings_page()
        if page is not None:
            await page.refresh_data()
            page._apply_loaded_settings()

    def _account(self, argument: str) -> tuple[str, LoginFlow] | None:
        """The ``auth.logins`` entry *argument* names, and what to call it."""
        name = argument.strip() or "chatgpt"
        flow = LOGINS.get(name)
        if flow is None:
            self._say(f"cannot sign in to {name!r}; known: {', '.join(LOGINS) or '(none)'}", "error")
            return None
        return flow.title or name, flow

    async def _do_login(self, argument: str) -> None:
        """``/login [account]`` — sign in, in place; ChatGPT unless another is named.

        The ChatGPT flow is the device-code one ``agt login`` runs: it needs
        no browser on this machine and no listener, so the user can approve the
        code on a phone. The sign-in *waits for a human*, so it runs as a
        background worker — blocking the composer on it would freeze the app for
        as long as the user takes.

        Every line the flow prints becomes a notice, through
        :meth:`_login_notice`, which hops back to the app's thread. The claim
        "signed in" is only ever made after the credential has been written;
        a code that was merely issued is reported as a code.
        """
        import asyncio

        from agt.auth.credentials import ChatGPTSession
        from agt.auth.login import describe_session

        account = self._account(argument)
        if account is None:
            return
        title, flow = account
        device_code = LOGINS.get("chatgpt") is flow
        self._say(f"starting the {title} {'device-code ' if device_code else ''}sign-in…", "info")

        def run() -> None:
            try:
                session = flow.login(out=self._login_notice)
            except Exception as exc:  # a network or store failure is still a sentence
                self._login_notice("sign-in failed: " + str(exc))
                return
            who = describe_session(session) if isinstance(session, ChatGPTSession) else title
            self._login_notice("✓ signed in: " + who)

        # A sign-in is blocking HTTP plus a sleep between polls, so it
        # belongs on a thread; the worker keeps it off the event loop while
        # staying cancellable with the app.
        self.app.run_worker(asyncio.to_thread(run), exclusive=False)

    def _login_notice(self, line: str) -> None:
        """One line of the sign-in flow, as a notice on the app's own thread.

        The flow calls this from a worker thread, and Textual widgets may only
        be touched from the event loop: ``call_from_thread`` is what makes the
        line visible instead of raising "must run in the event loop" from inside
        a background sign-in.
        """
        text = line.rstrip()
        if not text:
            return
        try:
            self.app.call_from_thread(self._say, text, "info")
        except Exception:  # the app is shutting down; the line is not worth raising
            logger.debug("sign-in notice dropped at teardown", exc_info=True)

    async def _do_logout(self, argument: str) -> None:
        """``/logout [account]`` — remove a stored sign-in."""
        import asyncio

        account = self._account(argument)
        if account is None:
            return
        title, flow = account
        try:
            removed = await asyncio.to_thread(flow.logout, out=lambda _line: None)
        except Exception as exc:
            self._say(f"sign-out failed: {exc}", "error")
            return
        # Only ``False`` says there was nothing; a flow need not return anything.
        self._say(
            f"signed out: the stored {title} credential was removed"
            if removed is not False
            else f"not signed in: there is no stored {title} credential",
            "success" if removed is not False else "info",
        )

    async def _do_agents(self, argument: str) -> None:
        """``/agents`` — the agents page, or the definitions it can spawn from.

        With no argument this is the agents page, scoped to this session.
        ``/agents defs`` lists the ``.agt/agents`` definitions, which is what
        Claude Code's own ``/agents`` does in 2.1.333: "prints a reminder to ask
        Claude to create or manage subagents, or to edit directly"
        (``claude-code-subagents`` A12). A name that is a *definition* but not a
        live agent says so instead of "no agent named", because it is a
        different thing: a file the session can spawn from, not a running row.
        """
        session_id = current_session_id(self.app)
        if argument.strip().lower() in ("defs", "definitions", "list"):
            await self._list_definitions(session_id)
            return
        if argument:
            row = await self._find_agent(argument, session_id)
            if row is None:
                definition = await self._find_definition(argument, session_id)
                if definition is not None:
                    self._say(
                        f"{argument!r} is an agent definition, not a running agent — "
                        f"spawn it with: agt agent spawn --definition {argument}",
                        "info",
                    )
                    return
                self._say(f"no agent named {argument!r} in this session", "warning")
                return
            await self.app.navigator.navigate("agent", agent_id=row["id"])
            return
        # No argument means the hub — every session, grouped by what needs you —
        # which is what CC's bare `claude agents` opens (HUB-01).
        await self.app.navigator.navigate("hub")

    async def _definitions(self, session_id: str) -> dict:
        """The workspace's agent definitions, or an empty answer when unavailable."""
        try:
            return await self.client.request("agents.definitions", {"session_id": session_id or None})
        except Exception:
            return {"definitions": [], "diagnostics": []}

    async def _find_definition(self, name: str, session_id: str) -> dict | None:
        result = await self._definitions(session_id)
        wanted = name.strip().lower()
        for row in result.get("definitions") or []:
            if str(row.get("name") or "").lower() == wanted:
                return row
        return None

    async def _list_definitions(self, session_id: str) -> None:
        """``/agents defs``: the names, their source and the one-line description."""
        result = await self._definitions(session_id)
        rows = result.get("definitions") or []
        if not rows:
            self._say(
                "no agent definitions: add Markdown files with `name` and "
                "`description` frontmatter under .agt/agents/",
                "info",
            )
            return
        listing = ", ".join(f"{row['name']} ({row.get('source') or 'file'})" for row in rows)
        self._say(f"{len(rows)} agent definition(s): {listing}", "info")
        for problem in result.get("diagnostics") or []:
            self._say(problem, "warning")

    async def _find_agent(self, name: str, session_id: str) -> dict | None:
        result = await self.client.request("agent.list", {"session_id": session_id or None})
        wanted = name.strip().lower()
        for row in result.get("agents") or []:
            if (row.get("name") or "").lower() == wanted or row.get("id") == name:
                return row
        return None

    async def _do_back(self, _argument: str) -> None:
        await self.app.navigator.back()

    async def _do_refresh(self, _argument: str) -> None:
        refresh = getattr(self.app.screen, "refresh_data", None)
        if refresh is not None:
            await refresh()

    async def _do_exit(self, _argument: str) -> None:
        self.app.exit()

    # ── session ──────────────────────────────────────────────────────────────

    async def _do_clear(self, _argument: str) -> None:
        """``/clear`` — clear the open session's transcript.

        The page owns what it shows, so the clear is real for that page: it
        drops the rendered history and remembers the boundary, so the next
        refresh does not bring the old messages straight back. The runtime
        transcript is untouched — it is the record the session is rebuilt from.
        """
        screen = self.app.screen
        clear = getattr(screen, "clear_transcript", None)
        if clear is None:
            self._say("no session open to clear", "warning")
            return
        clear()
        self._say("session cleared")

    async def _do_rename(self, argument: str) -> None:
        """``/rename [name]`` — rename this session, or report its name."""
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open to rename", "warning")
            return
        if not argument:
            session = (await self.client.request("session.get", {"session_id": session_id}))[
                "session"
            ]
            self._say(f"session name: {session['name']}")
            return
        result = await rename_session(self.client, session_id, argument)
        self._say(result["message"], "success" if result["ok"] else "warning")
        await self._refresh_screen()

    async def _do_resume(self, argument: str) -> None:
        """``/resume [session]`` — the picker, or a named session.

        Without an argument this opens Claude Code's `Resume session` picker
        (SESS-03); with an argument (an id, an id prefix or a name) it resumes
        that session and opens its page.
        """
        if not argument:
            from agt.tui.components.resume_picker import ResumePicker

            sessions = getattr(getattr(self.app, "state", None), "sessions", {}) or {}
            current = sessions.get(current_session_id(self.app)) or {}
            self.app.push_screen(
                construct(
                    "tui.resume_picker",
                    ResumePicker,
                    self.client,
                    current_workspace_id=str(current.get("workspace_id") or ""),
                ),
                callback=self._resumed,
            )
            return
        row = await self._find_session(argument)
        if row is None:
            self._say(f"no session matching {argument!r}", "warning")
            return
        result = await resume_session(self.client, row["id"])
        self._say(result["message"], "success")
        await self.app.navigator.navigate("session", session_id=row["id"])

    async def _resumed(self, choice: dict | None) -> None:
        """The picker closed: open the chosen session, or say it was cancelled."""
        if not choice:
            self._say("Resume cancelled", "info")
            return
        await self.app.navigator.navigate("session", session_id=choice["session_id"])

    async def _find_session(self, wanted: str) -> dict | None:
        """Resolve an id, an id prefix or a session name to a ``session.list`` row."""
        result = await self.client.request("session.list", {})
        rows = result.get("sessions") or []
        needle = wanted.strip().lower()
        for row in rows:
            if str(row.get("id") or "").lower() == needle:
                return row
        for row in rows:
            if (row.get("name") or "").lower() == needle:
                return row
        for row in rows:
            if str(row.get("id") or "").lower().startswith(needle):
                return row
        return None

    async def _do_copy(self, _argument: str) -> None:
        """``/copy`` — copy the last assistant message to the clipboard.

        Textual's own ``copy_to_clipboard`` writes an OSC 52 escape, which most
        terminals ignore unless the user opted in; shelling out to the platform
        helper (``pbcopy``/``wl-copy``/``xclip``/``xsel``) is what actually
        reaches the clipboard. When none is installed the answer says so rather
        than reporting a copy that no application will ever see.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open", "warning")
            return
        result = await self.client.request("session.messages", {"session_id": session_id})
        last = next(
            (
                message
                for message in reversed(result.get("messages") or [])
                if message.get("role") != "user"
            ),
            None,
        )
        if last is None or not str(last.get("content") or "").strip():
            self._say("no assistant message to copy", "warning")
            return
        ok, message = copy_to_clipboard(str(last["content"]))
        # The terminal's own clipboard is still set as a fallback: on a desktop
        # with no helper installed, OSC 52 is the one route left.
        if not ok:
            self.app.copy_to_clipboard(str(last["content"]))
        self._say(
            "copied the last assistant message" if ok else message,
            "success" if ok else "warning",
        )

    async def _do_export(self, argument: str) -> None:
        """``/export`` — write this session's transcript to a markdown file.

        A real export: the messages come from the runtime's conversation store
        and the file is written beside the working directory (or at the path
        given), so the command leaves something the user can open.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open to export", "warning")
            return
        session = (await self.client.request("session.get", {"session_id": session_id}))["session"]
        messages = (
            await self.client.request("session.messages", {"session_id": session_id}) or {}
        ).get("messages") or []
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        target = (
            Path(argument).expanduser()
            if argument
            else confine(Path.cwd(), f"agt-{session['name']}-{stamp}.md")
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"# {session['name']}", ""]
        for message in messages:
            role = "You" if message.get("role") == "user" else "Agent"
            lines.extend((f"**{role}**", "", str(message.get("content") or ""), ""))
        text = points.apply(EXPORT, "\n".join(lines), session=session, messages=messages, target=target)
        target.write_text(text, encoding="utf-8")
        self._say(f"exported to {target}", "success")

    async def _do_rewind(self, argument: str) -> None:
        """``/rewind [checkpoint [confirm]]`` — restore files, hide newer turns.

        The runtime keeps checkpoints and can restore one, but restoring
        overwrites the user's files, so the runtime's own ``session.rewind``
        defaults to a dry run: naming the checkpoint previews what would come
        back and ``confirm`` is what actually restores it. The bare command
        lists the checkpoints, because "restore earlier code or conversation"
        with no argument is a picker.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open to rewind", "warning")
            return
        parts = argument.split()
        checkpoint_id = parts[0] if parts else ""
        confirm = any(part.lower() in {"confirm", "yes"} for part in parts[1:])
        if not checkpoint_id:
            try:
                rows = (
                    await self.client.request("session.checkpoints", {"session_id": session_id})
                )["checkpoints"]
            except Exception as exc:
                self._say(f"rewind failed: {exc}", "error")
                return
            if not rows:
                self._say("no checkpoints to rewind to")
                return
            listed = ", ".join(str(row.get("id")) for row in rows[:3])
            self._say(f"{len(rows)} checkpoint(s); /rewind <id> restores one: {listed}")
            return
        try:
            result = await self.client.request(
                "session.rewind",
                {"session_id": session_id, "checkpoint_id": checkpoint_id, "dry_run": not confirm},
            )
        except Exception as exc:
            self._say(f"rewind failed: {exc}", "error")
            return
        skipped = _skipped(result.get("skipped") or [])
        if result.get("dry_run"):
            self._say(
                f"rewind would restore {len(result.get('files') or [])} file(s){skipped};"
                f" run /rewind {checkpoint_id} confirm to do it",
                "warning",
            )
            return
        self._say(
            f"restored {result.get('files_restored', 0)} file(s){skipped}", "warning" if skipped else "success"
        )
        await self._refresh_screen()

    async def _do_compact(self, argument: str) -> None:
        """``/compact [keep]`` — drop older turns, but only on an explicit count.

        agt has no model-side summariser, so "compaction" here is truncation and
        the older turns are gone for good. Claude Code's ``/compact`` means
        "summarise and reduce", which is not destructive, so the bare command
        must never delete anything: it reports what would be removed and how to
        go ahead. Naming the count is the confirmation, which is why the preview
        quotes the same number back.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open to compact", "warning")
            return
        typed = argument.strip()
        keep = _compact_keep(typed)
        if keep is None:
            self._say(f"{typed!r} is not a number of messages to keep", "warning")
            return
        try:
            result = await self.client.request(
                "session.compact",
                {"session_id": session_id, "keep": keep, "dry_run": not typed},
            )
        except Exception as exc:
            self._say(f"compact failed: {exc}", "error")
            return
        if not result.get("removed"):
            self._say(f"nothing to compact ({result.get('kept', 0)} messages)")
            return
        if not typed:
            self._say(
                f"compaction removes {result['removed']} earlier messages and keeps the"
                f" newest {result['kept']}; run /compact {result['kept']} to do it"
            )
            return
        self._say(
            f"dropped {result['removed']} older messages, kept the last {result['kept']}",
            "success",
        )
        await self._refresh_screen()

    async def _do_fork(self, argument: str) -> None:
        """``/fork [name]`` — copy the session, transcript included, and open it.

        A fork is only useful if it stands on its own, so the runtime copies the
        conversation rows into the new session and this navigates to it; saying
        "forked" while leaving the user on the original would be half a feature.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open to fork", "warning")
            return
        payload: dict = {"session_id": session_id}
        if argument.strip():
            payload["name"] = argument.strip()
        try:
            result = await self.client.request("session.fork", payload)
        except Exception as exc:
            if getattr(exc, "code", None) != "WORKSPACE_TRUST_REQUIRED":
                self._say(f"fork failed: {exc}", "error")
                return
            workspace_path = str((getattr(exc, "details", None) or {}).get("workspace_path") or "")
            if not workspace_path or not await self.app.push_screen_wait(
                construct("tui.trust_dialog", WorkspaceTrustDialog, workspace_path)
            ):
                self._say(f"workspace not trusted · {workspace_path}", "warning")
                return
            try:
                await self.client.request("trust.set", {"workspace_path": workspace_path})
                result = await self.client.request("session.fork", payload)
            except Exception as retry_exc:
                self._say(f"fork failed: {retry_exc}", "error")
                return
        session = result["session"]
        self._say(f"forked to {session['name']}", "success")
        await self.app.navigator.navigate("session", session_id=session["id"])

    async def _do_branch(self, argument: str) -> None:
        """``/branch [name]`` — a fork of this conversation, opened here.

        Claude Code branches and switches into the branch; agt's
        ``session.fork`` copies the conversation into a new session, which is
        the same thing on this runtime, so the two share one implementation.
        """
        await self._do_fork(argument)

    async def _do_goal(self, argument: str) -> None:
        """``/goal [condition|clear]`` — set the goal *and* start working on it.

        ``goal.set``/``goal.get``/``goal.clear`` are real routes and the turn
        engine evaluates the condition after every turn (bounded by
        ``MAX_ATTEMPTS``), so this is a live loop rather than bookkeeping. The
        record alone is not the command, though: typing ``/goal ship the tests``
        is asking the agent to *work on* that goal, so the goal is also submitted
        as a turn exactly the way a typed prompt is (``turn.submit`` at the
        session's root agent). ``/goal`` with no argument still only reports, and
        ``/goal clear`` only clears — neither should start a turn.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("No session open to set a goal on.", "warning")
            return
        typed = argument.strip()
        engine_goal = None
        try:
            if not typed:
                result = await self.client.request("goal.get", {"session_id": session_id})
                goal = result.get("goal")
                if not goal:
                    self._say("No goal set. Use /goal <condition> to set one.")
                    return
                self.app.push_screen(
                    construct(
                        "tui.goal_dialog", GoalDialog, goal, result.get("stats"), result.get("reason") or ""
                    )
                )
                return
            if typed.lower() == "clear":
                cleared = (
                    await self.client.request("goal.clear", {"session_id": session_id})
                )["cleared"]
                self._say("Goal cleared." if cleared else "No goal to clear.")
                return
            engine_goal = (
                await self.client.request(
                    "goal.set", {"session_id": session_id, "condition": typed}
                )
            )["goal"]
        except Exception as exc:
            self._say(f"Goal failed: {exc}", "error")
            return
        self._say(f"⎿ Goal set; starting work: {engine_goal.get('condition')}", "success")
        # Now actually start on it. The wording is the goal itself, so the
        # transcript reads as the user's request rather than as a system notice,
        # and the engine's own condition check closes the loop afterwards.
        await self._start_on_goal(session_id, typed)

    async def _start_on_goal(self, session_id: str, condition: str) -> None:
        """Submit *condition* as a turn, the same way a typed prompt is sent.

        The prompt is the goal, so the turn reads as work on it rather than as a
        system notice; the engine's own condition check closes the loop
        afterwards. The submission goes through the session page's ``_deliver``
        when that page is the one on screen, because the page is what makes a
        prompt *visible*: ``_deliver`` echoes the words into the transcript and
        starts the live line before the round trip. Submitting from here alone
        left the transcript without the user's request until some unrelated
        event happened to refetch the session — the goal ran while the screen
        said nothing had been asked (CMD-27).

        A failure is reported rather than swallowed: a goal that is recorded but
        never worked on is exactly the confusion this command exists to avoid.
        """
        prompt = f"Goal set: {condition}"
        page = self.app.screen
        deliver = getattr(page, "_deliver", None)
        echo = getattr(page, "_transcript", None)
        if deliver is not None and getattr(page, "session_id", "") == session_id:
            try:
                await deliver(await self._goal_agent_id(session_id), prompt)
            except Exception as exc:
                self._say(f"Goal set, but the turn could not start: {exc}", "error")
                return
            # ``_deliver`` starts the live line but leaves the echo to the
            # composer path, which knows about ``@`` mentions and file
            # references. A slash command has neither, so the echo is here.
            if echo is not None:
                echo.add_user(prompt)
                redraw = getattr(page, "_redraw_transcript", None)
                if redraw is not None:
                    redraw()
            return
        # No session page on screen (a command run from another page): submit
        # directly, which is what the daemon needs and all that can be done.
        try:
            await self.client.request(
                "turn.submit",
                {
                    "session_id": session_id,
                    "prompt": prompt,
                    "agent_id": await self._goal_agent_id(session_id),
                    "source": "user",
                },
            )
        except Exception as exc:
            self._say(f"Goal set, but the turn could not start: {exc}", "error")

    async def _goal_agent_id(self, session_id: str) -> str:
        """The session's root agent, or a refusal that names why there is none."""
        session = await self.client.request("session.get", {"session_id": session_id})
        agent_id = (session.get("session") or {}).get("root_agent_id")
        if not agent_id:
            raise RuntimeError("this session has no root agent to run it")
        return str(agent_id)

    # ── working directory, diff, review ──────────────────────────────────────

    async def _do_cd(self, argument: str) -> None:
        """``/cd`` — report the session's working directory, or explain the limit.

        A session is bound to a workspace when it is created, and the runtime
        has no RPC to rebind it, so a typed path cannot become the live
        session's cwd. Saying which directory is in play is real information;
        claiming a change would not be.
        """
        session_id = current_session_id(self.app)
        path = await self._session_workspace_path(session_id)
        wanted = argument.strip()
        if not wanted:
            self._say(path or f"working directory: {Path.cwd()}", "info")
            return
        resolved = Path(wanted).expanduser().resolve()
        if not resolved.is_dir():
            self._say(f"{resolved} is not a directory", "error")
            return
        if path and resolved == Path(path):
            self._say(f"working directory: {path}")
            return
        self._say(
            f"a session's workspace is fixed at creation; {resolved} needs a new session",
            "warning",
        )

    async def _do_add_dir(self, argument: str) -> None:
        """``/add-dir [path]`` — the roots agt already has, and the one limit.

        agt binds a session to a single workspace at creation and confines tool
        calls to it; ``workspace.list`` is the real list of registered roots, so
        the command reports those. Adding an extra directory *to a session*
        would need a route the runtime does not have, and it says so rather than
        implying the path is now reachable.
        """
        try:
            workspaces = (await self.client.request("workspace.list", {}))["workspaces"]
        except Exception as exc:
            self._say(f"add-dir failed: {exc}", "error")
            return
        paths = [str(row.get("path") or "") for row in workspaces]
        if argument.strip():
            wanted = str(Path(argument.strip()).expanduser().resolve())
            if wanted in paths:
                self._say(f"{wanted} is already a workspace root")
                return
            self._say(
                f"adding {wanted} to this session is unavailable: agt confines a session"
                " to the workspace it was created in",
                "warning",
            )
            return
        if not paths:
            self._say("no workspace roots registered")
            return
        self._say(f"workspace roots: {', '.join(paths[:3])}")

    async def _session_workspace_path(self, session_id: str) -> str:
        """The path of the workspace *session_id* was created in, or ``""``."""
        if not session_id:
            return ""
        try:
            session = (await self.client.request("session.get", {"session_id": session_id}))[
                "session"
            ]
            workspace_id = session.get("workspace_id")
            if not workspace_id:
                return ""
            workspaces = (await self.client.request("workspace.list", {}))["workspaces"]
        except Exception:
            return ""
        for row in workspaces:
            if row.get("id") == workspace_id:
                return str(row.get("path") or "")
        return ""

    async def _do_diff(self, _argument: str) -> None:
        """``/diff`` — open the diff viewer for this session's workspace.

        The workspace page is agt's diff viewer: it lists worktrees and renders
        ``workspace.diff`` for the selected one. The command navigates there
        with the session's workspace selected rather than printing a diff into a
        one-line notice.
        """
        session_id = current_session_id(self.app)
        workspace_id = ""
        if session_id:
            try:
                session = (
                    await self.client.request("session.get", {"session_id": session_id})
                )["session"]
                workspace_id = str(session.get("workspace_id") or "")
            except Exception:
                workspace_id = ""
        if not workspace_id:
            self._say("no workspace attached to this session", "warning")
            return
        await self.app.navigator.navigate("workspace", workspace_id=workspace_id)

    async def _do_code_review(self, argument: str) -> None:
        """``/code-review [commit|branch|pr]`` — the changes, from real git.

        ``uncommitted``, ``commit`` and ``branch`` all have a backend
        (``workspace.review`` runs the matching ``git diff``), so the answer is a
        count of files that genuinely changed. ``pr`` has none: agt talks to a
        local checkout and to no forge, so it says so rather than showing an
        empty diff that reads like "no changes".
        """
        mode = argument.strip() or "uncommitted"
        if mode == "pr":
            self._say("no forge integration: agt cannot fetch a pull request", "warning")
            return
        if mode not in ("uncommitted", "commit", "branch"):
            self._say("usage: /code-review [commit|branch|pr]", "warning")
            return
        path = await self._session_workspace_path(current_session_id(self.app))
        if not path:
            self._say("no workspace attached to this session", "warning")
            return
        try:
            result = await self.client.request("workspace.review", {"path": path, "mode": mode})
        except Exception as exc:
            self._say(f"review failed: {exc}", "error")
            return
        if result.get("empty"):
            self._say(f"{result['label']}: no changes")
            return
        self._say(
            f"{result['label']}: {len(result['files'])} file(s) changed; /diff opens the viewer"
        )

    # ── model, effort, theme ─────────────────────────────────────────────────

    async def _do_model(self, argument: str) -> None:
        """``/model [model] [effort]`` — switch, or open the picker (CMD-06).

        ``/model <name>`` and ``/model <name> <effort>`` switch this session
        directly through the daemon; ``/model`` with no argument opens the
        picker, where Enter saves the default for new sessions and ``s`` applies
        to this session only. Both are the same ``model.set`` request with a
        different scope, so the command and the picker cannot disagree about
        what "switch" means.
        """
        parts = argument.split()
        typed = parts[0] if parts else ""
        extra = " ".join(parts[1:]).strip()
        if extra and not typed:
            self._say("usage: /model [model] [effort]", "warning")
            return
        # No open session means there is nothing session-scoped to change, and
        # the useful thing left is the default new sessions start with.
        session_id = current_session_id(self.app)
        scope = "session" if session_id else "user"
        if typed:
            # ``/model <name> <effort>`` sets both in one daemon request.
            result = await switch_model(
                self.client, typed, extra, session_id=session_id, scope=scope
            )
            self._say(result["message"], "success" if result["ok"] else "warning")
            self._after_model_change(result)
            return
        await self.open_model_picker()

    async def open_model_picker(self) -> None:
        """Open the model picker over the daemon's catalogue (``/model``).

        The screen holds no opinion of its own: it asks ``model.get``, draws the
        rows from :mod:`agt.tui.model_picker`, and sends ``model.set`` with the
        scope the user chose. When the app cannot push a screen the same
        information is printed, so the command never closes on a no-op.
        """
        session_id = current_session_id(self.app) or ""
        push = getattr(self.app, "open_model_picker", None)
        if callable(push):
            try:
                pushed = push(session_id)
            except Exception:  # pragma: no cover - no screen stack
                pushed = False
            if hasattr(pushed, "__await__"):
                pushed = await pushed
            if pushed:
                return
        try:
            state = await load_model_state(self.client, session_id)
        except Exception as exc:
            self._say(f"model: {exc}", "error")
            return
        current = state.get("current") or {}
        entries = state.get("models") or []
        if not entries:
            self._say("no model configured", "warning")
            return
        names = ", ".join(
            f"{entry['name']}*" if entry.get("name") == current.get("model") else entry["name"]
            for entry in entries
        )
        self._say(
            f"model: {current.get('model') or '—'} · {names}"
            f" · effort {current.get('effort') or 'auto'}"
        )

    def _after_model_change(self, result: dict) -> None:
        """Follow a switch: the composer's model label and the footer are stale.

        The session page redraws from ``session.get`` when it reloads, and the
        picker's own choice emits ``session.model_changed``; this is the command
        path, which has no event to follow, so the page is asked to refresh.
        """
        refresh = getattr(self.app.screen, "refresh_data", None)
        if callable(refresh):
            try:
                result_awaitable = refresh()
            except Exception:
                return
            if hasattr(result_awaitable, "__await__"):
                self.app.run_worker(result_awaitable, exclusive=False)

    async def _do_effort(self, argument: str) -> None:
        """``/effort [level]`` — the level in force, or set it (CMD-07's data half).

        Effort is session state now: ``effort.set`` stores it at ``session``
        scope and the engine applies it from the next model request. A level the
        endpoint cannot honour is a structured error, never a silent success.
        """
        typed = argument.strip()
        if not typed:
            try:
                state = await load_model_state(self.client, current_session_id(self.app) or "")
            except Exception as exc:
                self._say(f"effort failed: {exc}", "error")
                return
            current = state.get("current") or {}
            self._say(
                f"Current effort level: {current.get('effort') or 'auto'}"
                f" (from {((current.get('source') or {}).get('effort')) or 'config'})"
            )
            return
        session_id = current_session_id(self.app)
        result = await switch_effort(
            self.client,
            typed,
            session_id=session_id,
            # With no session open the only store that means anything is the
            # default for new sessions.
            scope="session" if session_id else "user",
        )
        self._say(result["message"], "success" if result["ok"] else "warning")

    async def _do_autocompact(self, argument: str) -> None:
        """``/autocompact [auto|<tokens>]`` — the session's auto-compact window (CMD-12).

        Claude Code sets a *window*, not a fraction: "compact at 150k", with
        ``auto`` for "whatever the model's window implies". The value belongs to
        the session — it describes one conversation's use of one window — so the
        daemon stores it (``session.autocompact``) and this handler only names
        it. The *setting* is what lands here; the automatic trigger is SESS-10
        and is not implemented, so the notice says what was recorded rather than
        implying compaction now happens at that point.

        The bare command is a read, which is why ``/autocompact`` can answer
        while a turn runs (CMD-51). An argument writes one row that no turn in
        flight consults, so it cannot change what that turn does.
        """
        session_id = current_session_id(self.app)
        typed = argument.strip()
        if not session_id:
            # The threshold is session state, so there is nothing to read or
            # write without one — say so rather than reporting the machine's
            # config as if it were this conversation's setting.
            self._say("no session open for an auto-compact window", "warning")
            return
        if not typed:
            try:
                setting = (
                    await self.client.request(
                        "session.autocompact", {"session_id": session_id}
                    )
                )["autocompact"]
            except Exception as exc:
                self._say(f"autocompact failed: {exc}", "error")
                return
            self._say(
                f"autocompact: {_describe_autocompact(setting)}"
                f" · {_change_hint(setting)}"
            )
            return
        value = _autocompact_argument(typed)
        if value is None:
            # Refused, not guessed: a mistyped window that silently became
            # ``auto`` would report a change the user did not ask for.
            self._say(
                f"{typed!r} is not an auto-compact window — type /autocompact auto"
                f" or a token count like 150k",
                "warning",
            )
            return
        try:
            reply = await self.client.request(
                "session.autocompact", {"session_id": session_id, "value": value}
            )
        except Exception as exc:
            self._say(f"autocompact not set: {exc}", "warning")
            return
        setting = reply["autocompact"]
        previous = reply.get("previous") or {}
        was = _name_autocompact(previous) if previous else ""
        self._say(
            f"autocompact set to {_describe_autocompact(setting)}"
            + (f", was {was}" if was else ""),
            "success",
        )

    async def _do_focus(self, _argument: str) -> None:
        """``/focus`` — the focus view: only the prompts and the answers (TERM-10).

        Claude Code's focus view is "just your prompt, summary, and response":
        the tool rows, the thought counts and the collapsed runs are hidden, so a
        long autonomous turn reads as a conversation instead of a log. It is a
        *view* toggle, not a data change — nothing is dropped from the session,
        and toggling back restores every row because the transcript is rebuilt
        from the same items.
        """
        screen = getattr(self.app, "screen", None)
        toggle = getattr(screen, "toggle_focus_view", None)
        if not callable(toggle):
            self._say("/focus needs an open session", "warning")
            return
        focused = bool(toggle())
        self._say("focus view on · showing prompts and responses" if focused else "focus view off")

    async def _do_scroll_speed(self, argument: str) -> None:
        """``/scroll-speed [1-10|accelerate|noaccelerate]`` — the wheel (CMD-42).

        Bare, it opens the dialog; the argument forms set one thing directly, for
        a user who knows what they want and does not want a modal in the way. The
        multiplier and the curve are display settings, so they persist to
        ``config.toml`` rather than to daemon state: they change what this client
        draws, and a second client on another terminal may want different ones.
        """
        typed = argument.strip().casefold()
        current = self.app.scroll_speed_setting()
        if not typed:
            self.app.open_scroll_speed_dialog()
            return
        speed, acceleration = current.speed, current.acceleration
        if typed in {"accelerate", "accel", "on"}:
            acceleration = True
        elif typed in {"noaccelerate", "no-accel", "off"}:
            acceleration = False
        else:
            try:
                speed = clamp_speed(int(typed))
            except ValueError:
                self._say(
                    f"/scroll-speed takes 1-{MAX_SPEED}, accelerate or noaccelerate",
                    "warning",
                )
                return
            if str(speed) != typed:
                # Name the clamp: silently turning 99 into 10 would leave the
                # user believing the setting is 99.
                self._say(f"scroll speed is 1-{MAX_SPEED}; using {speed}", "warning")
        self.app.apply_scroll_speed(ScrollSpeed(speed=speed, acceleration=acceleration))
        self._say(f"scroll speed: {describe(self.app.scroll_speed_setting())}", "success")

    async def _do_theme(self, argument: str) -> None:
        """``/theme [name]`` — switch theme by name, or name the active one."""
        if not argument:
            rows = list_themes()
            active = next((row["name"] for row in rows if row["active"]), "")
            self._say(f"theme: {active} · {', '.join(row['name'] for row in rows)}")
            return
        result = switch_theme(argument)
        self._say(result["message"], "success" if result["ok"] else "warning")
        if result["ok"]:
            try:
                from agt.tui.theme import current_theme

                self.app._apply_theme(current_theme())
            except Exception:
                logger.debug("could not apply the new theme to the app", exc_info=True)

    # ── context, plan, permissions, memory ───────────────────────────────────

    async def _do_context(self, argument: str) -> None:
        """``/context [all]`` — what fills the window, on its own screen (SESS-12).

        The report is ``session.usage``'s ``context``: an estimate per category
        (system prompt, system tools, memory, messages), the window, the room
        left and the daemon's own list of what it cannot measure. The numbers are
        estimates because no endpoint reports a request's token count, so the
        screen shows them as such.

        Why a modal rather than a line: Claude Code prints a 20×10 grid, a
        category list and a detail section, and none of that fits the notice row.
        ``all`` — the reference's own argument — opens it with the detail
        sections expanded.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open", "warning")
            return
        dialog = await open_context_dialog(self.app, session_id)
        if argument.strip().lower() == "all":
            dialog.set_expanded(True)

    async def _do_plan(self, argument: str) -> None:
        """``/plan [description]`` — turn plan mode on, and show the plan.

        Plan mode is a runtime permission mode (``session.mode.set``), so this
        really switches the session into it; the plan text, when there is one,
        comes from ``session.plan``. A description is recorded as the plan the
        user asked for, which is exactly what a plan-mode entry means.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open for plan mode", "warning")
            return
        typed = argument.strip()
        try:
            if typed:
                await self.client.request(
                    "session.plan.set",
                    {"session_id": session_id, "content": typed, "approved": False},
                )
            await self.client.request(
                "session.mode.set", {"session_id": session_id, "mode": "plan"}
            )
            state = (
                await self.client.request("session.plan", {"session_id": session_id})
            )["plan"]
        except Exception as exc:
            self._say(f"plan failed: {exc}", "error")
            return
        content = str((state or {}).get("content") or "").splitlines()
        if content and content[0]:
            self._say(f"plan mode on · {content[0][:60]}", "success")
            return
        self._say("plan mode on; no plan yet", "success")

    async def _do_permissions(self, _argument: str) -> None:
        """``/permissions`` — the session's mode and its standing grants.

        ``grant.list`` is the runtime's own record of "don't ask again"
        decisions, and the permission mode comes from ``session.mode``; together
        they are the real allow list. Editing a rule has its own routes on the
        approvals page, which takes a key press rather than a command argument.
        """
        session_id = current_session_id(self.app)
        try:
            grants = (
                await self.client.request("grant.list", {"session_id": session_id or None})
            )["grants"]
        except Exception as exc:
            self._say(f"permissions failed: {exc}", "error")
            return
        mode = ""
        if session_id:
            try:
                mode = (await self.client.request("session.mode", {"session_id": session_id}))[
                    "mode"
                ]
            except Exception:
                mode = ""
        head = f"mode {mode}" if mode else "no session open"
        if not grants:
            self._say(f"{head} · no grants")
            return
        patterns = ", ".join(
            f"{row.get('kind')}:{row.get('pattern')}" for row in grants[:4]
        )
        self._say(f"{head} · {len(grants)} grant(s): {patterns}")

    async def _do_skills(self, _argument: str) -> None:
        """``/skills`` — the ``SKILL.md`` packages this session can see (CMD-37).

        Claude Code's ``/skills`` is a list with each skill's source and a token
        estimate; the notice row is agt's one channel for a command's result, so
        the same facts are packed into a readable line: the count, then
        ``name (~N tok)`` per skill. ``~`` marks the count as an estimate, which
        it is — nothing reports what a request cost.

        An empty answer names the directories that were searched rather than
        saying "none": "no skills" without a path leaves a user with a file in
        the wrong place and no way to find out. The directory list comes from the
        daemon's own scan, so it cannot drift from where it actually looked.
        """
        result = await self._skill_scan("skills.list")
        if result is None:
            return
        rows = result.get("skills") or []
        if not rows:
            self._say(self._no_skills_line(result), "info")
            for problem in result.get("diagnostics") or []:
                self._say(problem, "warning")
            return
        listed = ", ".join(f"{row['name']} (~{row.get('tokens') or 0} tok)" for row in rows[:6])
        more = f" and {len(rows) - 6} more" if len(rows) > 6 else ""
        self._say(f"{len(rows)} skill(s): {listed}{more}")
        for problem in result.get("diagnostics") or []:
            self._say(problem, "warning")

    async def _do_reload_skills(self, _argument: str) -> None:
        """``/reload-skills`` — re-read the skill directories, then report (EXT-05).

        Claude Code's ``/reload-skills`` is "pick up skills added or changed on
        disk during this session", so this asks the daemon to scan again and
        reports what the new scan found — including the problems, because a file
        that appeared but could not be read is exactly what a user reloading
        after an edit needs to be told.
        """
        result = await self._skill_scan("skills.reload")
        if result is None:
            return
        rows = result.get("skills") or []
        diagnostics = result.get("diagnostics") or []
        if not rows:
            self._say(f"reloaded 0 skills · {self._searched_line(result)}", "info")
        else:
            self._say(f"reloaded {len(rows)} skill(s): {', '.join(str(row['name']) for row in rows[:6])}", "success")
        for problem in diagnostics:
            self._say(problem, "warning")

    async def _skill_scan(self, method: str) -> dict | None:
        """Ask the daemon for the skill directories; ``None`` when it cannot answer."""
        try:
            return await self.client.request(
                method, {"session_id": current_session_id(self.app) or None}
            )
        except Exception as exc:
            # A daemon older than this TUI has no skill routes at all, and that
            # is a different problem from a broken manifest: say which one it is
            # rather than reporting "no skills" for a daemon that cannot look.
            self._say(f"{method} failed: {exc}", "error")
            return None

    @staticmethod
    def _searched_line(result: dict) -> str:
        """``searched <a>, <b>`` — the directories the daemon actually read."""
        directories = [str(path) for path in result.get("directories") or []]
        if not directories:
            return "no skill directories to search"
        return f"searched {', '.join(directories)}"

    def _no_skills_line(self, result: dict) -> str:
        searched = self._searched_line(result)
        return f"no skills found — {searched}; add <dir>/<name>/SKILL.md to create one"

    async def _do_memory(self, argument: str) -> None:
        """``/memory`` — the instruction files the runtime actually loaded.

        ``instructions.list`` discovers CLAUDE.md/AGENTS.md (and their local and
        rule-directory variants) up the workspace chain plus the user-level
        files, and it is the same list that feeds the system prompt, so this is
        the file set in force rather than a guess at where they might live.

        ``/memory external`` asks again about the files outside the project.
        """
        session_id = current_session_id(self.app)
        if argument.strip() == "external":
            await self._memory_external(session_id)
            return
        try:
            listing = (
                await self.client.request(
                    "instructions.list", {"session_id": session_id or None}
                )
            )["instructions"]
        except Exception as exc:
            self._say(f"memory failed: {exc}", "error")
            return
        if not listing:
            self._say(f"no CLAUDE.md or AGENTS.md files loaded{await self._not_loaded(session_id)}")
            return
        paths = [str(row.get("path") or "") for row in listing]
        self._say(f"{len(paths)} memory file(s): {', '.join(paths[:3])}{await self._not_loaded(session_id)}")

    async def _not_loaded(self, session_id: str) -> str:
        """The files outside the project that the user has not approved."""
        try:
            report = await self.client.request("instructions.external", {"session_id": session_id})
        except Exception:  # an older daemon, or no workspace: nothing to add
            return ""
        if not report["files"] or report["decision"] == "approved":
            return ""
        return f" · {len(report['files'])} outside the project not loaded · /memory external"

    async def _memory_external(self, session_id: str) -> None:
        report = await ask_external_imports(self.app, self.client, again=True, session_id=session_id)
        if report is None:
            self._say("could not ask about external instruction files", "error")
        elif not report["files"]:
            self._say("this project names no instruction files outside it")
        else:
            state = "load" if report["decision"] == "approved" else "do not load"
            self._say(f"{len(report['files'])} instruction file(s) outside the project {state}")

    async def _do_list_agents(self, _argument: str) -> None:
        """``/list-agents`` — the agents in this session, with their state."""
        session_id = current_session_id(self.app)
        try:
            rows = (
                await self.client.request("agent.list", {"session_id": session_id or None})
            )["agents"]
        except Exception as exc:
            self._say(f"list-agents failed: {exc}", "error")
            return
        if not rows:
            self._say("no agents in this session")
            return
        listed = ", ".join(f"{row.get('name')} ({row.get('status')})" for row in rows[:4])
        self._say(f"{len(rows)} agent(s): {listed}")

    # ── plugins ──────────────────────────────────────────────────────────────

    async def _daemon_plugins(self, method: str) -> tuple[dict, str]:
        """The daemon's answer to *method*, and why there is none when it is empty.

        A daemon older than this TUI has no such route. That is reported by the
        caller, because the TUI's own plugins are still worth showing.
        """
        supports = getattr(self.client, "supports", None)
        if callable(supports) and not supports(method):
            return {}, "it is older than this TUI; stop it and start agt again"
        try:
            reply = await self.client.request(method, {})
        except Exception as exc:
            logger.debug("%s failed", method, exc_info=True)
            return {}, str(exc) or type(exc).__name__
        if not isinstance(reply, dict) or not isinstance(reply.get("plugins"), list):
            return {}, "it gave no list of plugins"
        return reply, ""

    async def _do_plugin(self, argument: str) -> None:
        """``/plugin [reload]`` — every plugin, its state, version and errors.

        A plugin is loaded separately into the TUI and into the daemon, and may
        work in one and fail in the other, so both are asked and a difference is
        shown rather than averaged away.
        """
        if argument.strip().lower() == "reload":
            await self._do_reload_plugins("")
            return
        daemon, _why = await self._daemon_plugins("plugins.list")
        if not (host.plugins or host.problems or daemon.get("plugins") or daemon.get("problems")):
            if not host.enabled:
                self._say("plugins are off (--no-plugins)")
                return
            self._say(f"no plugins · put a .py file in {self._plugin_directory()}")
            return
        self._show_plugins(daemon)

    def _show_plugins(self, daemon: dict) -> None:
        problems = list(host.problems)
        problems += [f"daemon: {item}" for item in daemon.get("problems") or () if item not in problems]
        problems += self._restarts(daemon)
        self.app.push_screen(
            build(
                "tui.plugins_dialog",
                PluginsDialog,
                merge_plugins([plugin.as_dict() for plugin in host.plugins.values()], daemon.get("plugins")),
                problems,
                daemon_known=bool(daemon),
            )
        )

    @staticmethod
    def _restarts(daemon: dict) -> list[str]:
        """What a reload does not reach: the parts built when a process started."""
        here = [name for name in outdated_components() if name in _TUI_BUILT_ONCE]
        there = daemon.get("restart_required") or []
        return [
            f"restart the {process} to change {', '.join(names)}"
            for process, names in (("TUI", here), ("daemon", there))
            if names
        ]

    async def _do_reload_plugins(self, _argument: str) -> None:
        """``/reload-plugins`` — read every plugin again, here and in the daemon."""
        if not host.enabled:
            self._say("plugins are off (--no-plugins); restart agt without it to use them", "warning")
            return
        host.reload()
        daemon, why = await self._daemon_plugins("plugins.reload")
        if daemon and daemon.get("enabled") is False:
            daemon, why = {}, "plugins are off there; run agt stop and start agt again to use them"
        rows = merge_plugins([plugin.as_dict() for plugin in host.plugins.values()], daemon.get("plugins"))
        failed = [row["name"] for row in rows if "failed" in (row["state"], row["daemon_state"])]
        active = sum("active" in (row["state"], row["daemon_state"]) for row in rows)
        where = "in the TUI and the daemon" if daemon else "in the TUI only"
        said = [f"reloaded {active} plugin(s) {where}"]
        if not daemon:
            said.append(f"the daemon did not reload: {why}")
        if failed:
            said.append(f"failed: {', '.join(failed)}")
        said += self._restarts(daemon)
        level = "success" if len(said) == 1 else "warning"
        kept = kept_plugins([*(plugin.as_dict() for plugin in host.plugins.values()), *(daemon.get("plugins") or ())])
        said += [kept] if kept else []
        self._say(" · ".join(said), level)
        if failed:
            self._show_plugins(daemon)

    async def _do_plugin_authoring(self, _argument: str) -> None:
        """``/plugin-authoring`` — where a plugin goes and what it must define."""
        self._say(
            f"a plugin is a Python file with activate(api) in {self._plugin_directory()}"
            " · docs/plugins.md · /reload-plugins loads it"
        )

    @staticmethod
    def _plugin_directory() -> Path:
        from agt.config.paths import config_file_path

        return config_file_path().parent / "plugins"

    # ── loops and health ─────────────────────────────────────────────────────

    async def _do_loop(self, argument: str) -> None:
        """``/loop [interval] [prompt]`` — a real schedule, fired by the daemon.

        ``schedule.create`` stores the prompt with ``every`` and the daemon's
        one-minute tick submits it as an ordinary turn, so the loop is real and
        survives this TUI. The interval defaults to ten minutes, which is what
        ``/loop /foo`` means when no interval is typed.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open to loop in", "warning")
            return
        typed = argument.strip()
        if not typed:
            self._say("usage: /loop [interval] <prompt>", "warning")
            return
        head, _, rest = typed.partition(" ")
        if _INTERVAL.match(head) and rest.strip():
            interval, prompt = head, rest.strip()
        else:
            interval, prompt = "10m", typed
        try:
            schedule = (
                await self.client.request(
                    "schedule.create",
                    {"session_id": session_id, "prompt": prompt, "every": interval},
                )
            )["schedule"]
        except Exception as exc:
            self._say(f"loop failed: {exc}", "error")
            return
        self._say(f"every {interval}: {prompt} ({schedule.get('id')})", "success")

    async def _do_doctor(self, _argument: str) -> None:
        """``/doctor`` — a real checkup: the runtime, the model, the files.

        Every field here is read from the daemon (``config.get``,
        ``session.get``, ``instructions.list``), so the answer names what is
        actually wired up. The one thing it cannot check is the endpoint
        itself — no probe of the provider is run — and it says so.
        """
        try:
            config = (await self.client.request("config.get", {}))["config"]
        except Exception as exc:
            self._say(f"doctor failed: {exc}", "error")
            return
        model = config.get("model") or {}
        session_id = current_session_id(self.app)
        checks = [f"agt {__version__}"]
        if self.app.state.connected:
            checks.append("daemon: connected")
        else:
            checks.append("daemon: NOT connected")
        checks.append(f"model: {model.get('name') or 'unset'}")
        if session_id:
            try:
                (
                    await self.client.request("session.get", {"session_id": session_id})
                )["session"]
                checks.append("session: ok")
            except Exception:
                checks.append("session: MISSING")
        try:
            files = (
                await self.client.request(
                    "instructions.list", {"session_id": session_id or None}
                )
            )["instructions"]
            checks.append(f"memory files: {len(files)}")
        except Exception:
            checks.append("memory files: unreadable")
        checks = await points.apply_async(DOCTOR, checks, actions=self)
        self._say(" · ".join(checks))

    async def _do_recap(self, argument: str) -> None:
        """``/recap`` — one line on what this session has been about (SESS-19).

        The line is composed by the daemon from the session's own item log, so
        every number in it is true and it cannot invent a summary: agt has no
        summariser, and a recap that read like a model's prose but was written
        by the client would be a fabrication. The command names what the line is
        (a description of the record) rather than letting a reader assume
        otherwise.
        """
        _ = argument
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("/recap needs an open session", "warning")
            return
        try:
            answer = await self.client.request("session.recap", {"session_id": session_id})
        except Exception as exc:
            self._say(f"could not recap the session: {exc}", "error")
            return
        line = str((answer or {}).get("line") or "")
        if not line:
            self._say("/recap came back empty", "warning")
            return
        self._say(f"{line} · {(answer or {}).get('note') or RECAP_NOTE!s}")

    async def _do_release_notes(self, _argument: str) -> None:
        """``/release-notes`` — the running version, and the changelog if installed."""
        candidates = [Path.cwd() / "CHANGELOG.md", Path(__file__).resolve().parents[3] / "CHANGELOG.md"]
        changelog = next((path for path in candidates if path.exists()), None)
        if changelog is None:
            self._say(f"agt {__version__} — no CHANGELOG.md found")
            return
        self._say(f"agt {__version__} — release notes: {changelog}")

    async def _do_init(self, _argument: str) -> None:
        """``/init`` — report whether the project already has its memory file."""
        for name in ("CLAUDE.md", "AGENTS.md"):
            target = Path.cwd() / name
            if target.exists():
                self._say(f"{name} found at {target}")
                return
        self._say("no CLAUDE.md or AGENTS.md here; guided setup is unavailable")

    async def _do_debug(self, argument: str) -> None:
        """``/debug`` — the facts needed to diagnose a session, in one line.

        Claude Code turns on debug logging; the notice row is agt's one channel,
        so the same facts are packed into one readable line. An argument narrows
        it to a single field (``version``, ``socket``, ``db``, ``model``,
        ``mode``, ``uptime``), which is also what makes the output testable.
        """
        status = self.app.state.runtime_status or {}
        try:
            config = (await self.client.request("config.get", {}))["config"]
        except Exception:
            config = {}
        runtime = config.get("runtime") or {}
        model = (config.get("model") or {}).get("name") or ""
        uptime = int(status.get("uptime_seconds") or 0)
        fields = {
            "version": f"agt {__version__}",
            "socket": str(runtime.get("socket_path") or self.app.socket_path),
            "db": str(runtime.get("database_path") or ""),
            "model": model or "—",
            "mode": str(self.app.state.mode),
            "uptime": f"up {_duration(uptime)}",
        }
        fields = points.apply(DEBUG, fields, actions=self)
        wanted = argument.strip().lower()
        if wanted:
            if wanted not in fields:
                self._say(f"debug: {' · '.join(fields)}")
                return
            self._say(fields[wanted])
            return
        self._say(
            " · ".join(
                fields[key]
                for key in dict.fromkeys(("version", "mode", "model", "socket", "db", "uptime", *fields))
                if key in fields
            )
        )

    async def _do_status(self, _argument: str) -> None:
        """``/status`` — the settings dialog, opened on its ``Status`` tab (CMD-05).

        Claude Code's ``/status`` is a dialog, not a line: four tabs
        (``Status · Config · Usage · Stats``), ``←/→ to switch`` and
        ``Esc to close``. Pushing a screen rather than navigating keeps the
        session and a running turn exactly as they were behind it (CMD-51).
        """
        await open_settings_dialog(self.app, "Status", current_session_id(self.app) or None)

    async def _do_cost(self, _argument: str) -> None:
        """Show estimated token usage without presenting an unknown price as $0."""
        session_id = current_session_id(self.app)
        try:
            usage = await self.client.request(
                "runtime.usage", {"session_id": session_id or None}
            )
        except Exception as exc:
            self._say(f"cost unavailable: {exc}", "error")
            return
        if usage.get("usage_status") == "unavailable":
            self._say("no usage recorded yet · monetary cost unavailable")
            return
        window = int(usage.get("context_window") or 0)
        percent = context_percent(int(usage["context_tokens"]), window)
        share = f" ({percent}%)" if percent is not None else ""
        self._say(
            f"Estimated usage: ≈{compact_token_count(usage['tokens_in'])} in"
            f" · {compact_token_count(usage['tokens_out'])} out"
            f" · context {compact_token_count(usage['context_tokens'])}{share}"
            " · monetary cost unavailable"
        )

    async def _do_usage(self, _argument: str) -> None:
        """``/usage`` — tokens against the configured context window.

        No agent reports what the endpoint billed, so every number is estimated
        from the stored text and rendered with ``≈``. The denominator is
        ``[model] context_window``, which is configured rather than reported,
        and the percentage is what the reference puts beside the token count.
        """
        session_id = current_session_id(self.app)
        try:
            usage = await self.client.request(
                "runtime.usage", {"session_id": session_id or None}
            )
        except Exception as exc:
            self._say(f"usage unavailable: {exc}", "error")
            return
        if usage.get("usage_status") == "unavailable":
            self._say("no usage recorded yet")
            return
        window = int(usage.get("context_window") or 0)
        percent = context_percent(int(usage["context_tokens"]), window)
        share = f" ({percent}%)" if percent is not None else ""
        self._say(
            f"≈{compact_token_count(usage['tokens_in'])} in"
            f" · {compact_token_count(usage['tokens_out'])} out"
            f" · context {compact_token_count(usage['context_tokens'])}{share}"
        )

    async def _do_btw(self, argument: str) -> None:
        """``/btw`` — a side answer that must not enter the conversation.

        agt has one channel to an agent and it persists every message into the
        session's conversation store, so there is no side conversation to have.
        The honest answer is to say what would happen and not send it.
        """
        if not argument.strip():
            self._say("btw needs a question", "warning")
            return
        self._say("btw is unavailable: agt records every message it sends to an agent")

    async def _do_restart(self, argument: str) -> None:
        """``/restart [confirm]`` — stop the daemon, on an explicit confirmation.

        agt runs the daemon as a plain process with no supervisor, so this is a
        stop, not a restart: nothing respawns it, and every agent running in it
        goes down with it. That is why the bare command refuses and only
        ``/restart confirm`` acts — the same rule as ``/compact``, because a
        command whose name promises something gentler must never be the single
        keystroke that ends the user's work.
        """
        if argument.strip().lower() not in {"confirm", "yes"}:
            self._say(
                "/restart stops the runtime and nothing restarts it; "
                "run /restart confirm to stop it anyway",
                "warning",
            )
            return
        try:
            await self.client.request("runtime.shutdown", {})
        except Exception as exc:
            self._say(f"restart failed: {exc}", "error")
            return
        self._say("runtime stopped; start it again with `agt daemon`", "warning")

    # ── helpers ──────────────────────────────────────────────────────────────

    async def _refresh_screen(self) -> None:
        refresh = getattr(self.app.screen, "refresh_data", None)
        if refresh is not None:
            await refresh()


#: What an unargumented ``/compact`` proposes to keep. Twenty messages is a few
#: turns, which is what the next request actually needs as context.
COMPACT_DEFAULT_KEEP = declare_limit("compact.keep", 20)


def _compact_keep(argument: str) -> int | None:
    """The count in ``/compact 20``; the default for no argument, ``None`` if bad.

    Accepting the number from the prompt is what makes the delete deliberate: a
    mistyped argument is refused rather than silently becoming the default,
    because the operation it gates cannot be undone.
    """
    typed = argument.strip()
    if not typed:
        return max(1, limit("compact.keep", COMPACT_DEFAULT_KEEP))
    try:
        keep = int(typed.split()[0])
    except (IndexError, ValueError):
        return None
    return keep if keep > 0 else None


#: ``150k``, ``1M``, ``150000`` — what a person types for a token window.
_TOKENS = re.compile(r"^(\d+(?:\.\d+)?)\s*([kKmM]?)$")


def _autocompact_argument(typed: str) -> str | int | None:
    """``auto`` / ``150k`` / ``150000`` → what the route takes; else ``None``.

    The suffix is interpreted *here*, in the client, because that is where the
    casual spelling enters: ``k`` is a thousand and ``M`` a million, as they are
    everywhere else a person writes a token count. The daemon still validates
    the resulting number — a window above the context window, or not positive,
    is refused there with a message naming the bound — so this function decides
    spelling only, never whether the value makes sense.
    """
    if typed.lower() == "auto":
        return "auto"
    match = _TOKENS.match(typed.replace(" ", ""))
    if match is None:
        return None
    amount = float(match.group(1))
    factor = {"k": 1_000, "m": 1_000_000}.get(match.group(2).lower(), 1)
    tokens = round(amount * factor)
    return tokens if tokens > 0 else None


def _describe_autocompact(setting: dict) -> str:
    """``auto (180k tokens of a 200k window)`` — the setting in one phrase.

    ``value`` is what is recorded and ``tokens`` what it resolves to, and both
    matter to a reader: ``auto`` alone does not say *when* compaction would run,
    and a bare token count does not say whether the user chose it or the config
    implied it. ``of a 200k window`` is dropped when the daemon reports no
    window, because a comparison against nothing is not information.
    """
    window = int(setting.get("ceiling") or 0)
    tokens = int(setting.get("tokens") or 0)
    tail = f" of a {_window_label(window)} window" if window else ""
    if setting.get("value") == "auto":
        return f"auto ({_window_label(tokens)} tokens{tail})"
    return f"{_window_label(tokens)} tokens{tail}"


def _name_autocompact(setting: dict) -> str:
    """``auto`` or ``150k tokens`` — the setting in the fewest true words.

    Used for the *previous* value in a change notice: repeating the old window
    there would bury the new one, and "was auto (180k tokens of a 200k window)"
    is a sentence nobody finishes.
    """
    if setting.get("value") == "auto":
        return "auto"
    return f"{_window_label(int(setting.get('tokens') or 0))} tokens"


def _change_hint(setting: dict) -> str:
    """What to type to change *this* setting.

    The hint is derived from what is in force so it does not go stale: a
    suggestion of ``150k`` when 150k is already the setting is not a change, so
    the two ends the command accepts are named instead.
    """
    if setting.get("value") == "auto":
        return "/autocompact 150k to change"
    return "/autocompact auto to go back to the model's window"


def _window_label(tokens: int) -> str:
    """A window in prose: ``200k``, ``1m``, ``900`` — Claude Code's lower case."""
    if tokens >= 1_000_000:
        return f"{tokens / 1_000_000:.2f}".rstrip("0").rstrip(".") + "m"
    if tokens >= 1_000:
        return f"{tokens / 1_000:.2f}".rstrip("0").rstrip(".") + "k"
    return str(tokens)


def _duration(seconds: int) -> str:
    """``4m 12s`` — compact elapsed time for the debug line."""
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"
