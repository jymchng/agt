"""What each slash command actually does, in one place.

:mod:`agt.tui.commands` owns the *vocabulary* — which commands exist and how a
prompt resolves into one. This module owns the *behaviour*: one handler per
command, called by :meth:`agt.tui.app.AgtApp.run_slash_command`, so a command is
settled here and can never fall through to an agent as chat.

The rule for every handler is the same: do the real thing when the runtime
supports it, and otherwise say plainly what is true. agt's runtime can list and
rename sessions, fork them, undo and compact their conversations, resume them,
review a workspace's changes, switch a theme, estimate token usage and copy a
message; it cannot change a live session's workspace, swap the model of a
running runtime, or hold a side conversation that is not recorded. Those
commands still exist — OpenCode lists them — and they answer with the state of
the world rather than pretending to act, because a silently successful no-op is
worse than an honest refusal.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

from agt import __version__
from agt.tui.clipboard import copy_to_clipboard
from agt.tui.commands import CommandInfo
from agt.tui.commands_data import (
    list_models,
    list_themes,
    rename_session,
    resume_session,
    switch_effort,
    switch_model,
    switch_theme,
)
from agt.tui.formatters import compact_token_count, context_percent

logger = logging.getLogger(__name__)

__all__ = ["CommandActions", "argument_of", "current_session_id"]

#: OpenCode's Status overlay reads ``No MCP servers``; agt has no MCP support at
#: all, so the same one line is the whole, honest answer.
NO_MCP = "No MCP servers"
#: Integrations, plugins and skills do not exist in agt; OpenCode names them in
#: its own menus, so the answer keeps its wording: nothing is configured.
NO_INTEGRATIONS = "No integrations configured"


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


class CommandActions:
    """Dispatch one resolved ``/command`` to real behaviour or an honest answer."""

    def __init__(self, app) -> None:
        self.app = app

    # ── plumbing ─────────────────────────────────────────────────────────────

    @property
    def client(self):
        return self.app.runtime

    def _say(self, message: str, severity: str = "info") -> None:
        """One notice line: the TUI's single channel for a command's result."""
        try:
            self.app.show_notice(severity, message)
        except Exception:
            logger.debug("notice skipped during teardown", exc_info=True)

    async def run(self, command: CommandInfo) -> None:
        """Run *command*; unknown names are answered, never forwarded."""
        handler = self._handler(command.name)
        if handler is None:
            self._say(f"unknown command /{command.name} — type / to see the commands", "warning")
            return
        try:
            await handler(command.argument)
        except Exception as exc:  # a command must never take the TUI down with it
            logger.debug("slash command /%s failed", command.name, exc_info=True)
            self._say(f"/{command.name}: {exc}", "error")

    def _handler(self, name: str):
        """``"/cd"`` → :meth:`_do_cd`; ``None`` when the command has no handler."""
        return getattr(self, f"_do_{name.replace('-', '_')}", None)

    def handles(self, name: str) -> bool:
        """Whether *name* is backed by a handler here (it wins over navigation)."""
        return self._handler(name) is not None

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

    async def _do_agents(self, argument: str) -> None:
        """``/agents`` — switch agent: the agents page, scoped to this session.

        OpenCode's ``/agents`` changes who answers the next message; agt's page
        is where an agent is inspected and addressed, so the command opens it
        with the session it was typed in as its filter.
        """
        session_id = current_session_id(self.app)
        if argument:
            row = await self._find_agent(argument, session_id)
            if row is None:
                self._say(f"no agent named {argument!r} in this session", "warning")
                return
            await self.app.navigator.navigate("agent", agent_id=row["id"])
            return
        await self.app.navigator.navigate("agents", session_id=session_id)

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

    async def _do_new(self, _argument: str) -> None:
        page, params = await self.app._landing_page()
        await self.app.navigator.navigate(page, **params)

    async def _do_worktrees(self, _argument: str) -> None:
        """``/worktrees`` — manage workspaces: the page that lists and diffs them."""
        await self.app.navigator.navigate("workspace")

    async def _do_exit(self, _argument: str) -> None:
        self.app.exit()

    async def _do_q(self, _argument: str) -> None:
        self.app.exit()

    async def _do_quit(self, _argument: str) -> None:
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
            session = (await self.client.request("session.get", {"session_id": session_id}))["session"]
            self._say(f"session name: {session['name']}")
            return
        result = await rename_session(self.client, session_id, argument)
        self._say(result["message"], "success" if result["ok"] else "warning")
        await self._refresh_screen()

    async def _do_continue(self, argument: str) -> None:
        """``/continue`` — switch session: the picker, or a named session.

        The picker itself is chrome; without an argument this opens the sessions
        page, which is agt's list of sessions. With an argument (an id, an id
        prefix or a name) it resumes that session and opens its page, which is
        the part of "switch session" that has a real backend.
        """
        if not argument:
            await self.app.navigator.navigate("sessions")
            return
        row = await self._find_session(argument)
        if row is None:
            self._say(f"no session matching {argument!r}", "warning")
            return
        result = await resume_session(self.client, row["id"])
        self._say(result["message"], "success")
        await self.app.navigator.navigate("session", session_id=row["id"])

    async def _do_resume(self, argument: str) -> None:
        await self._do_continue(argument)

    async def _do_open(self, argument: str) -> None:
        await self._do_continue(argument)

    async def _do_project(self, argument: str) -> None:
        await self._do_continue(argument)

    async def _do_projects(self, argument: str) -> None:
        await self._do_continue(argument)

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
        self._say("copied the last assistant message" if ok else message, "success" if ok else "warning")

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
        target = Path(argument).expanduser() if argument else Path.cwd() / f"agt-{session['name']}-{stamp}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"# {session['name']}", ""]
        for message in messages:
            role = "You" if message.get("role") == "user" else "Agent"
            lines.extend((f"**{role}**", "", str(message.get("content") or ""), ""))
        target.write_text("\n".join(lines), encoding="utf-8")
        self._say(f"exported to {target}", "success")

    async def _do_undo(self, _argument: str) -> None:
        """``/undo`` — delete the session's most recent message, for real."""
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open to undo", "warning")
            return
        result = await self.client.request("session.undo", {"session_id": session_id})
        if not result.get("deleted"):
            self._say("nothing to undo", "warning")
            return
        preview = " ".join(str(result.get("content") or "").split())
        if len(preview) > 60:
            preview = preview[:59].rstrip() + "…"
        whom = "your" if result.get("role") == "user" else "the agent's"
        self._say(f"undid {whom} last message{': ' + preview if preview else ''}")

    async def _do_compact(self, argument: str) -> None:
        """``/compact [keep]`` — drop older turns, but only on an explicit count.

        agt has no model-side summariser, so "compaction" here is truncation and
        the older turns are gone for good. OpenCode's ``/compact`` means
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

    async def _do_timeline(self, _argument: str) -> None:
        """``/timeline`` — the prompts in this session, as jump-target-ish facts.

        agt's transcript is one scrolling pane and not an index of messages, so
        there is no row to jump *to*. What is real is the list of prompts, so
        the answer gives their count and the last one — which is what a "jump to
        message" is usually reaching for.
        """
        session_id = current_session_id(self.app)
        if not session_id:
            self._say("no session open", "warning")
            return
        try:
            messages = (
                await self.client.request(
                    "session.messages", {"session_id": session_id, "limit": 1000}
                )
            ).get("messages") or []
        except Exception as exc:
            self._say(f"timeline failed: {exc}", "error")
            return
        prompts = [row for row in messages if row.get("role") == "user"]
        if not prompts:
            self._say("no messages yet")
            return
        last = str(prompts[-1].get("content") or "").splitlines()[0][:40]
        self._say(f"{len(prompts)} prompts; the last one: {last}")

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
            self._say(f"fork failed: {exc}", "error")
            return
        session = result["session"]
        self._say(f"forked to {session['name']}", "success")
        await self.app.navigator.navigate("session", session_id=session["id"])

    async def _do_goal(self, argument: str) -> None:
        """``/goal [pause|resume|clear]`` — record a standing objective here.

        agt's runtime has no autonomous "keep working until done" loop, so the
        loop is the part that cannot be real. The *bookkeeping* can: the
        objective and its paused flag are kept on the app so ``pause``,
        ``resume`` and ``clear`` behave as they read, and the reply says the
        objective is recorded rather than enforced.
        """
        goals: dict[str, str] = self.app.command_state.setdefault("goals", {})
        paused: set[str] = self.app.command_state.setdefault("paused_goals", set())
        key = current_session_id(self.app) or "default"
        typed = argument.strip()
        action = typed.split(" ", 1)[0].lower() if typed else ""
        if action in ("pause", "resume"):
            if key not in goals:
                self._say(f"no goal to {action}", "warning")
                return
            if action == "pause":
                paused.add(key)
                self._say(f"goal paused: {goals[key]}")
            else:
                paused.discard(key)
                self._say(f"goal resumed: {goals[key]}")
            return
        if action == "clear":
            removed = goals.pop(key, None)
            paused.discard(key)
            if removed:
                self._say(f"goal cleared: {removed}")
            else:
                self._say("no goal to clear", "warning")
            return
        if typed:
            goals[key] = typed
            paused.discard(key)
            self._say(f"goal recorded: {typed}", "success")
            return
        current = goals.get(key)
        if not current:
            self._say("no goal set; /goal <objective>")
            return
        self._say(f"goal ({'paused' if key in paused else 'active'}): {current}")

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

    async def _session_workspace_path(self, session_id: str) -> str:
        """The path of the workspace *session_id* was created in, or ``""``."""
        if not session_id:
            return ""
        try:
            session = (await self.client.request("session.get", {"session_id": session_id}))["session"]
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

    async def _do_review(self, argument: str) -> None:
        """``/review [commit|branch|pr]`` — the changes, from real git.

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
            self._say("usage: /review [commit|branch|pr]", "warning")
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
        self._say(f"{result['label']}: {len(result['files'])} file(s) changed; /diff opens the viewer")

    # ── model ────────────────────────────────────────────────────────────────

    async def _do_models(self, argument: str) -> None:
        """``/models`` — list the models in play, or report a switch attempt."""
        if argument:
            result = await switch_model(self.client, argument)
            self._say(result["message"], "success" if result["ok"] else "warning")
            return
        entries = await list_models(self.client)
        current = next((entry["name"] for entry in entries if entry["current"]), "")
        names = ", ".join(entry["name"] for entry in entries)
        if not entries:
            self._say("no model configured")
            return
        self._say(f"{current or '—'} · {names}" if len(entries) > 1 else f"{current}")

    async def _do_effort(self, argument: str) -> None:
        self._say(switch_effort(argument)["message"], "warning")

    async def _do_thinking(self, argument: str) -> None:
        self._say(switch_effort(argument)["message"], "warning")

    async def _do_variants(self, argument: str) -> None:
        self._say(switch_effort(argument)["message"], "warning")

    # ── themes ───────────────────────────────────────────────────────────────

    async def _do_theme(self, argument: str) -> None:
        """``/theme`` — agt's key-bound toggle (f10)."""
        self.app.action_toggle_theme()

    async def _do_themes(self, argument: str) -> None:
        """``/themes`` — switch theme by name, or name the active one."""
        if not argument:
            active = next((row["name"] for row in list_themes() if row["active"]), "")
            self._say(f"theme: {active}")
            return
        result = switch_theme(argument)
        self._say(result["message"], "success" if result["ok"] else "warning")
        if result["ok"]:
            try:
                from agt.tui.theme import current_theme

                self.app._apply_theme(current_theme())
            except Exception:
                logger.debug("could not apply the new theme to the app", exc_info=True)

    # ── side question and integrations ───────────────────────────────────────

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

    async def _do_connect(self, _argument: str) -> None:
        self._say(NO_INTEGRATIONS)

    async def _do_auth(self, _argument: str) -> None:
        self._say(NO_INTEGRATIONS)

    async def _do_login(self, _argument: str) -> None:
        self._say(NO_INTEGRATIONS)

    async def _do_mcps(self, _argument: str) -> None:
        self._say(NO_MCP)

    async def _do_plugins(self, _argument: str) -> None:
        self._say("No plugins")

    async def _do_skills(self, _argument: str) -> None:
        self._say("No skills")

    async def _do_automation(self, _argument: str) -> None:
        self._say("No automations")

    async def _do_pair(self, _argument: str) -> None:
        self._say("pairing is unavailable: agt has no device pairing")

    async def _do_web(self, _argument: str) -> None:
        self._say("pairing is unavailable: agt has no device pairing")

    async def _do_editor(self, _argument: str) -> None:
        self._say("editor is unavailable: agt does not launch an external editor")

    async def _do_terminal(self, _argument: str) -> None:
        self._say("terminal is unavailable: agt does not open one")

    async def _do_init(self, _argument: str) -> None:
        """``/init`` — report whether the project already has its AGENTS.md."""
        target = Path.cwd() / "AGENTS.md"
        if target.exists():
            self._say(f"AGENTS.md found at {target}")
            return
        self._say("no AGENTS.md here; guided setup is unavailable")

    async def _do_highlights(self, _argument: str) -> None:
        self._say("No release highlights")

    # ── state ────────────────────────────────────────────────────────────────

    async def _do_status(self, _argument: str) -> None:
        """``/status`` — OpenCode's Status overlay: the MCP servers agt has."""
        self._say(NO_MCP)

    async def _do_stats(self, _argument: str) -> None:
        """``/stats`` — the runtime's own counts, from the SQLite store.

        ``runtime.stats`` counts sessions, agents, tasks, messages and events
        directly, so this is real even though the token figures beside it are
        estimates; the usage line is added by ``/usage`` rather than repeated.
        """
        try:
            stats = await self.client.request("runtime.stats", {})
        except Exception as exc:
            self._say(f"stats failed: {exc}", "error")
            return
        self._say(
            f"{stats['sessions']} sessions · {stats['agents']} agents"
            f" · {stats['tasks']} tasks · {stats['messages']} messages"
            f" · {stats['events']} events"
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

    async def _do_debug(self, argument: str) -> None:
        """``/debug`` — the facts needed to diagnose a session, in one line.

        OpenCode opens a debug modal; the notice row is agt's one channel, so
        the same facts are packed into one readable line. An argument narrows it
        to a single field (``version``, ``socket``, ``db``, ``model``, ``mode``,
        ``uptime``), which is also what makes the output testable.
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
        wanted = argument.strip().lower()
        if wanted:
            if wanted not in fields:
                self._say(f"debug: {' · '.join(fields)}")
                return
            self._say(fields[wanted])
            return
        self._say(" · ".join(fields[key] for key in ("version", "mode", "model", "socket", "db", "uptime")))

    async def _do_update(self, _argument: str) -> None:
        """``/update`` — the running version; installing one is out of scope."""
        self._say(f"agt {__version__} — updating is not available")

    async def _do_reload(self, _argument: str) -> None:
        """``/reload`` — re-read config.toml and report what actually changed.

        Only the sections whose consumers read them per use can be applied under
        a live daemon; the socket, database and log paths were bound at startup.
        The runtime reports both lists, so the answer names what took effect
        instead of implying the whole file did.
        """
        try:
            result = await self.client.request("config.reload", {})
        except Exception as exc:
            self._say(f"reload failed: {exc}", "error")
            return
        if not result.get("reloaded"):
            self._say(result["message"], "warning")
            return
        message = result["message"]
        if result.get("restart_required"):
            message += f"; restart needed for {', '.join(result['restart_required'])}"
        self._say(message, "success")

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
COMPACT_DEFAULT_KEEP = 20


def _compact_keep(argument: str) -> int | None:
    """The count in ``/compact 20``; the default for no argument, ``None`` if bad.

    Accepting the number from the prompt is what makes the delete deliberate: a
    mistyped argument is refused rather than silently becoming the default,
    because the operation it gates cannot be undone.
    """
    typed = argument.strip()
    if not typed:
        return COMPACT_DEFAULT_KEEP
    try:
        keep = int(typed.split()[0])
    except (IndexError, ValueError):
        return None
    return keep if keep > 0 else None


def _duration(seconds: int) -> str:
    """``4m 12s`` — compact elapsed time for the debug line."""
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"
