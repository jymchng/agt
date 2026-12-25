"""agt command line interface.

The CLI is a plain runtime client: it uses the identical IPC API as the TUI
and never touches the database directly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agt import __version__
from agt.auth.flows import LOGINS
from agt.config import default_config_toml, load_config
from agt.config.paths import config_file_path, resolve_socket_path, socket_candidates
from agt.exceptions import AgtError, NotFoundError
from agt.headless import FORMATS
from agt.ipc.client import RuntimeClient
from agt.plugins import NO_PLUGINS_ENV, bootstrap, build, plugins_differ, points, registry

CONNECT_TIMEOUT = 3.0

EXIT_CODES = registry(
    "cli.exit_codes",
    {"success": 0, "error": 1, "usage": 2, "interrupted": 130},
    "Outcome -> exit code. Also looked up: an error code (WORKSPACE_TRUST_REQUIRED) and how a headless turn"
    " ended (failed, cancelled); without an entry those are 'error'.",
)

COMMAND = points.declare(
    "cli.command", "around", "One command, the default one and -p included: call_next(args) -> exit code."
)
TABLE = points.declare(
    "cli.table",
    "around",
    "Print a table: (rows, columns, name=, records=). name is the command; records are the full rows behind it.",
)
JSON = points.declare("cli.json", "around", "Print a JSON answer: (data).")
SPAWN = points.declare("cli.spawn_daemon", "around", "Start a daemon in the background: (config_path) -> Popen or None.")
TUI = points.declare("cli.launch_tui", "around", "Run the TUI: (socket_path, config, motion=, ...) -> exit code.")


def exit_code(outcome: str) -> int:
    """The exit code of *outcome*; an unknown one is an error."""
    return EXIT_CODES.get(outcome, EXIT_CODES.get("error", 1))


# --------------------------------------------------------------------------- helpers
def _endpoint(config):
    """The endpoint ``[runtime]`` describes, or ``None`` for a Unix socket.

    ``None`` is not an error: it is the default transport, and keeping it
    distinct means every existing Unix-socket path stays exactly as it was.
    """
    from agt.ipc.transport import endpoint_from_config

    endpoint = endpoint_from_config(config.runtime)
    return None if endpoint.kind == "unix" else endpoint


def _client(config_path: str | None = None) -> RuntimeClient:
    config = load_config(config_path)
    endpoint = _endpoint(config)
    if endpoint is not None:
        # TCP: the token file beside the database is the credential, and the
        # address is the configured loopback port, not a socket path.
        return build("cli.client", RuntimeClient, endpoint.address, endpoint=endpoint)
    # A daemon whose socket directory was refused binds in the per-uid fallback
    # instead, so look there too rather than reporting "no runtime" while one
    # is running (ARCH-13).
    return build("cli.client", RuntimeClient, str(resolve_socket_path(config.runtime.socket_path)))


async def _with_client(config_path, handler, *, plugin_notice: bool = True):
    client = _client(config_path)
    try:
        await client.connect(client_kind="cli", capabilities={"tool": "cli"})
    except (ConnectionError, OSError) as exc:
        # Name every place that was tried: a daemon whose socket directory was
        # refused binds in the per-uid fallback under a hashed name, so the
        # configured path alone would misreport where it looked. A TCP endpoint
        # has exactly one address, and its credential is a file the user may
        # need to be told about.
        config = load_config(config_path)
        endpoint = _endpoint(config)
        if endpoint is not None:
            tried = endpoint.describe()
        else:
            tried = ", ".join(str(path) for path in socket_candidates(config.runtime.socket_path))
        print(f"error: {exc}", file=sys.stderr)
        print(f"       tried: {tried}", file=sys.stderr)
        print("hint: start the runtime with 'agt daemon' or run 'agt'", file=sys.stderr)
        raise SystemExit(1) from None
    try:
        difference = plugins_differ((getattr(client, "welcome", None) or {}).get("plugins")) if plugin_notice else ""
        if difference:
            print(f"note: {difference}", file=sys.stderr)
        return await handler(client)
    finally:
        await client.close()


def runtime_request(args, method: str, payload: dict | None = None) -> Any:
    """One request to the running daemon, for a command that needs no more than that."""

    async def handler(client: RuntimeClient):
        return await client.request(method, payload or {})

    return asyncio.run(_with_client(args.config, handler))


def _print_table(rows: list[dict], columns: list[str], *, name: str = "", records: Sequence[Any] = ()) -> None:
    points.call(TABLE, _write_table, rows, columns, name=name, records=records)


def _write_table(rows: list[dict], columns: list[str], *, name: str = "", records: Sequence[Any] = ()) -> None:
    if not rows:
        print("(no rows)")
        return
    widths = {
        col: max(len(col), *(len(str(row.get(col, ""))) for row in rows)) for col in columns
    }
    header = "  ".join(col.ljust(widths[col]) for col in columns)
    print(header)
    print("-" * len(header))
    for row in rows:
        print("  ".join(str(row.get(col, "")).ljust(widths[col]) for col in columns))


def _print_json(data) -> None:
    points.call(JSON, _write_json, data)


def _write_json(data) -> None:
    print(json.dumps(data, indent=2, default=str))


def _endpoint_alive(endpoint) -> bool:
    """Is something listening on a TCP endpoint? (Loopback probe, short timeout.)"""
    import socket

    try:
        with socket.create_connection((endpoint.host, endpoint.port), timeout=0.5):
            return True
    except OSError:
        return False


def _runtime_alive(socket_path: str, endpoint=None) -> bool:
    if endpoint is not None:
        return _endpoint_alive(endpoint)
    try:
        return Path(socket_path).exists()
    except OSError:
        return False


async def _wait_for_runtime(socket_path: str, timeout: float) -> bool:
    """Wait for a daemon the caller just spawned, whichever path it bound on.

    A daemon whose configured socket directory was refused binds in the per-uid
    fallback instead (`agt.ipc.sockets`), so waiting on the configured path
    alone would report "the runtime did not start in time" while it is running.
    Every candidate is tried on each poll, and the first live one wins.
    """
    deadline = time.monotonic() + timeout
    candidates = [str(path) for path in socket_candidates(socket_path)]
    while time.monotonic() < deadline:
        for candidate in candidates:
            if not Path(candidate).exists():
                continue
            client = build("cli.client", RuntimeClient, candidate)
            try:
                await client.connect(client_kind="cli")
                await client.close()
                return True
            except Exception:
                continue
        await asyncio.sleep(0.2)
    return False


async def _wait_for_endpoint(endpoint, timeout: float) -> bool:
    """Wait for a TCP daemon, whose readiness is a completed hello, not a file."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        client = build("cli.client", RuntimeClient, endpoint.address, endpoint=endpoint)
        try:
            await client.connect(client_kind="cli")
            await client.close()
            return True
        except Exception:
            await asyncio.sleep(0.2)
    return False


def _spawn_daemon(config_path: str | None) -> subprocess.Popen | None:
    return points.call(SPAWN, _start_daemon, config_path)


def _start_daemon(config_path: str | None) -> subprocess.Popen | None:
    """Start a detached daemon subprocess for the attach flow."""
    log_path = Path.home() / ".local" / "share" / "agt" / "daemon.out"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = log_path.open("ab")
    argv = [sys.executable, "-m", "agt", "daemon"]
    if config_path:
        argv += ["--config", config_path]
    creationflags = 0
    start_new_session = True
    return subprocess.Popen(
        argv,
        stdout=log_file,
        stderr=log_file,
        stdin=subprocess.DEVNULL,
        start_new_session=start_new_session,
        creationflags=creationflags,
        env={**os.environ},
    )


# --------------------------------------------------------------------------- commands
def cmd_completion(args) -> int:
    """Print a completion script for the shell on the command line (HEAD-10).

    The script is generated from the parser ``main`` just built, so a subcommand
    added tomorrow appears in the completion without a second list to maintain —
    and it goes to stdout, so ``agt completion bash > /etc/bash_completion.d/agt``
    is the whole installation.
    """
    from agt.completions import completion_script

    print(completion_script(args.shell, build_parser()), end="")
    return 0


def cmd_version(_args) -> int:
    print(f"agt {__version__}")
    return 0


def cmd_config(args) -> int:
    if getattr(args, "show_sample", False):
        print(default_config_toml())
        return 0
    path = args.config or config_file_path()
    if not Path(path).exists():
        print(f"# no configuration file at {path}; defaults in effect")
        print(default_config_toml())
        return 0
    print(Path(path).read_text())
    return 0


def cmd_daemon(args) -> int:
    from agt.runtime.daemon import main_daemon

    return main_daemon(args.config)


def cmd_login(args) -> int:
    from agt.auth.credentials import AuthError
    from agt.auth.http import TransportError

    # argparse checks a name that was typed, not the default, which a plugin
    # may have removed.
    provider = getattr(args, "provider", "chatgpt")
    flow = LOGINS.get(provider)
    if flow is None:
        print(f"error: cannot sign in to {provider!r}; known: {', '.join(LOGINS) or '(none)'}", file=sys.stderr)
        return 2
    action = getattr(args, "login_command", None) or "start"
    try:
        if action == "status":
            return 0 if flow.status() is not None else 1
        if action == "logout":
            flow.logout()
            return 0
        flow.login()
        return 0
    except AuthError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except TransportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nthe sign-in was cancelled; nothing was stored.", file=sys.stderr)
        return exit_code("interrupted")


def cmd_models(args) -> int:
    """Print the models each signed-in account may use, and which one is in effect."""
    from agt.auth.credentials import AuthError
    from agt.auth.flows import AccountModels
    from agt.auth.http import TransportError
    from agt.config.loader import load_config
    from agt.providers.base import ProviderError

    model = load_config(args.config).model
    wanted = getattr(args, "provider", None)
    flows = {name: LOGINS[name] for name in ([wanted] if wanted else LOGINS)}
    able = {name: flow.models for name, flow in flows.items() if flow.models is not None}
    if not able:
        print(f"error: {', '.join(flows) or 'agt'} cannot list models", file=sys.stderr)
        return exit_code("error")
    listed = False
    for name, ask in able.items():
        try:
            found = ask(model)
        except (AuthError, TransportError, ProviderError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            continue
        if not isinstance(found, AccountModels):
            found = AccountModels(list(found))
        listed = True
        for note in found.notes:
            print(note, file=sys.stderr)
        if len(able) > 1:
            print(f"{flows[name].title or name}:")
        in_use = found.in_use or model.name
        for slug in found.names:
            print(f"{'*' if slug == in_use else ' '} {slug}")
        # With several accounts the model may well belong to another one.
        if len(able) == 1 and model.name not in found.names:
            instead = f"; agt will use {in_use!r}" if in_use != model.name else ""
            print(f"\nconfigured model {model.name!r} is not offered by this plan{instead}", file=sys.stderr)
    return 0 if listed else exit_code("error")


def cmd_status(args) -> int:
    async def handler(client: RuntimeClient):
        status = await client.request("runtime.status", {})
        _print_json(status)
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_stop(args) -> int:
    async def handler(client: RuntimeClient):
        status = await client.request("runtime.status", {})
        active_agents = status.get("agents", {}).get("active", 0)
        if active_agents and not args.yes:
            if not sys.stdin.isatty():
                print(f"runtime has {active_agents} active agent(s); re-run with --yes to confirm")
                return 1
            answer = input(f"Stop runtime with {active_agents} active agent(s)? [y/N] ")
            if answer.strip().lower() not in {"y", "yes"}:
                print("aborted")
                return 1
        await client.request("runtime.shutdown", {})
        print("runtime shutdown requested")
        return 0

    return asyncio.run(_with_client(args.config, handler, plugin_notice=False))


def _launch_tui(socket_path: str, config=None, *, motion: str | None = None,
                glyphs_choice: str | None = None, endpoint=None,
                resume_session: str | None = None) -> int:
    """Start the TUI, passing the user's own display settings through.

    The TUI never reads configuration itself (the daemon owns state); the few
    *display* choices it needs — the theme, whether the terminal's progress
    indicator is wanted (TERM-15), how much may animate (A11Y-01) and which
    glyph set to draw (A11Y-02) — are handed over here.

    A flag wins over the file: ``--reduced-motion`` is the one-key answer for a
    user who wants motion off *now* rather than edited into config.toml, and
    the environment variable still cannot raise the level above what the flag
    or the file asked for.
    """
    return points.call(
        TUI,
        _run_tui,
        socket_path,
        config,
        motion=motion,
        glyphs_choice=glyphs_choice,
        endpoint=endpoint,
        resume_session=resume_session,
    )


def _run_tui(socket_path: str, config=None, *, motion: str | None = None,
             glyphs_choice: str | None = None, endpoint=None,
             resume_session: str | None = None) -> int:
    from agt.tui.app import run_tui

    # Imported beside the app, not at module import: ``agt --help`` must not pay
    # for Textual. The default is the TUI's own, so a config that says nothing
    # and a flag that says nothing cannot disagree.
    from agt.tui.scroll_speed import DEFAULT_SPEED

    theme = "dark"
    progress = True
    lowest_motion = "full"
    glyphs_setting = "auto"
    scroll_speed = DEFAULT_SPEED
    scroll_acceleration = True
    show_turn_duration = True
    syntax_highlighting = True
    prompt_suggestions = True
    spell_check = False
    checker = ""
    if config is not None:
        ui = getattr(config, "ui", None)
        theme = getattr(ui, "theme", theme) or theme
        progress = bool(getattr(ui, "progress", progress))
        lowest_motion = str(getattr(ui, "motion", lowest_motion) or lowest_motion)
        glyphs_setting = str(getattr(ui, "glyphs", glyphs_setting) or glyphs_setting)
        scroll_speed = int(getattr(ui, "scroll_speed", scroll_speed) or scroll_speed)
        scroll_acceleration = bool(getattr(ui, "scroll_acceleration", scroll_acceleration))
        show_turn_duration = bool(getattr(ui, "show_turn_duration", show_turn_duration))
        syntax_highlighting = bool(getattr(ui, "syntax_highlighting", syntax_highlighting))
        prompt_suggestions = bool(getattr(ui, "prompt_suggestions", prompt_suggestions))
        spell_check = bool(getattr(ui, "spell_check", spell_check))
        checker = str(getattr(ui, "checker", checker) or checker)
    if motion:
        lowest_motion = motion
    if glyphs_choice:
        glyphs_setting = glyphs_choice
    return run_tui(
        socket_path,
        endpoint=endpoint,
        theme_name=theme,
        progress=progress,
        motion=lowest_motion,
        glyphs_setting=glyphs_setting,
        scroll_speed=scroll_speed,
        scroll_acceleration=scroll_acceleration,
        show_turn_duration=show_turn_duration,
        syntax_highlighting=syntax_highlighting,
        prompt_suggestions=prompt_suggestions,
        spell_check=spell_check,
        checker=checker,
        resume_session=resume_session,
    )


def cmd_prompt(args) -> int:
    """``agt -p "<prompt>"``: one headless run, then exit.

    A daemon is started if one is not already listening (unless ``--no-start``),
    because the whole point of ``-p`` is that a caller can use it in a script
    without a TUI. Nothing is drawn and no trust dialog appears.
    """
    from agt.headless import run_headless

    if args.fork_session and not (args.continue_session or args.resume_session is not None):
        print("error: --fork-session requires --continue or --resume", file=sys.stderr)
        return exit_code("usage")
    prompt = args.prompt
    if prompt is None or prompt == "-":
        prompt = sys.stdin.read()
    prompt = (prompt or "").strip()
    if not prompt:
        print("error: -p needs a prompt (or pipe one on stdin)", file=sys.stderr)
        return exit_code("usage")

    if args.continue_session or args.resume_session is not None:
        try:
            config = load_config(args.config)
            endpoint = _endpoint(config)
            socket_path = str(resolve_socket_path(config.runtime.socket_path))
            if not _runtime_alive(socket_path, endpoint):
                where = endpoint.describe() if endpoint is not None else socket_path
                suffix = " and --no-start was given" if args.no_start else ""
                print(f"error: no runtime at {where}{suffix}; cannot resume without an existing session", file=sys.stderr)
                return exit_code("error")

            async def validate_source(client):
                return await _resume_target(client, args)

            selected = asyncio.run(_with_client(args.config, validate_source))
            if isinstance(selected, int):
                return selected
        except AgtError as exc:
            print(f"error [{exc.code}]: {exc}", file=sys.stderr)
            if exc.code == "WORKSPACE_TRUST_REQUIRED":
                workspace = (getattr(exc, "details", None) or {}).get("workspace_path")
                if workspace:
                    print(f"workspace: {workspace}", file=sys.stderr)
                print("Open agt in this workspace and accept the trust prompt before retrying -p.", file=sys.stderr)
            return exit_code(exc.code)
        except SystemExit as exc:
            if isinstance(exc.code, int):
                return exc.code
            if exc.code:
                print(f"error: {exc.code}", file=sys.stderr)
            return exit_code("error")
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return exit_code("error")

    try:
        config = load_config(args.config)
        endpoint = _endpoint(config)
        socket_path = str(resolve_socket_path(config.runtime.socket_path))
        if not _runtime_alive(socket_path, endpoint):
            if args.no_start:
                where = endpoint.describe() if endpoint is not None else socket_path
                print(f"error: no runtime at {where} and --no-start was given", file=sys.stderr)
                return exit_code("error")
            if _spawn_daemon(args.config) is None:
                return exit_code("error")
            ready = (
                asyncio.run(_wait_for_endpoint(endpoint, 15.0))
                if endpoint is not None
                else asyncio.run(_wait_for_runtime(socket_path, 15.0))
            )
            if not ready:
                print("error: the runtime did not start in time", file=sys.stderr)
                return exit_code("error")
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exit_code("error")

    async def handler(client: RuntimeClient):
        session_id = await _resume_target(client, args)
        if isinstance(session_id, int):
            return session_id
        if args.fork_session:
            session_id = await _fork_session(client, session_id)
            if isinstance(session_id, int):
                return session_id
        workspace_path = None if session_id is not None else args.workspace or str(Path.cwd())
        result = await run_headless(
            client,
            prompt,
            session_id=session_id,
            workspace_path=workspace_path,
            name=args.name or "headless",
            model=args.model,
            output_format=args.output_format,
            permission_mode=args.permission_mode,
            max_turns=args.max_turns,
            timeout=args.timeout,
        )
        await _note_external_imports(client, result.get("session_id"))
        if not result["is_error"]:
            return exit_code("success")
        # A plugin may have turned a success into an error by the flag alone.
        ended = result.get("subtype")
        return exit_code(ended if ended and ended != "success" else "error")

    try:
        return asyncio.run(_with_client(args.config, handler))
    except AgtError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        if exc.code == "WORKSPACE_TRUST_REQUIRED":
            workspace = (getattr(exc, "details", None) or {}).get("workspace_path")
            if workspace:
                print(f"workspace: {workspace}", file=sys.stderr)
            print("Open agt in this workspace and accept the trust prompt before retrying -p.", file=sys.stderr)
        return exit_code(exc.code)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        if exc.code:
            print(f"error: {exc.code}", file=sys.stderr)
        return exit_code("error")
    except TimeoutError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exit_code("error")
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exit_code("error")


async def _note_external_imports(client: RuntimeClient, session_id: str | None) -> None:
    """Say on stderr which instruction files ``-p`` left out for want of an answer."""
    try:
        report = await client.request("instructions.external", {"session_id": session_id})
        if report["decision"] != "pending":
            return
        for item in report["files"]:
            print(f"note: instructions not loaded, outside the project: {item['target']!r}", file=sys.stderr)
        if report["files"]:
            print("Open agt in this workspace to allow them.", file=sys.stderr)
    except Exception:  # an older daemon, or no workspace: a remark must not fail the run
        return


async def _fork_session(client: RuntimeClient, session_id: str | None) -> str | int:
    """Fork a selected session for ``--fork-session`` or return an exit code."""
    if session_id is None:
        print("error: --fork-session requires --continue or --resume", file=sys.stderr)
        return 2
    result = await client.request("session.fork", {"session_id": session_id})
    if not isinstance(result, dict):
        print("error: session.fork returned an invalid response", file=sys.stderr)
        return 1
    session = result.get("session")
    if not isinstance(session, dict) or not isinstance(session.get("id"), str) or not session["id"]:
        print("error: session.fork returned an invalid response", file=sys.stderr)
        return 1
    return session["id"]


async def _resume_target(client: RuntimeClient, args) -> str | int | None:
    """Which session ``-c``/``-r`` resume, or ``None`` for a fresh one.

    Returns an exit code instead of an id when the request cannot be honoured:
    a continuation that silently starts a new session would lose the very
    conversation the user asked to continue.
    """
    from agt.sessions.resume import ResumeError, resolve_continue, resolve_resume

    if not args.continue_session and args.resume_session is None:
        return None
    try:
        listed = await client.request("session.list", {})
    except Exception as exc:
        print(f"error: session.list failed: {exc}", file=sys.stderr)
        return 1
    if not isinstance(listed, dict) or not isinstance(listed.get("sessions"), list):
        print("error: session.list returned an invalid response", file=sys.stderr)
        return 1
    sessions = listed["sessions"]
    if any(not isinstance(row, dict) for row in sessions):
        print("error: session.list returned an invalid response", file=sys.stderr)
        return 1
    paths: dict[str, str] = {}
    workspace_filter = args.workspace or str(Path.cwd())
    if args.continue_session or args.workspace:
        # A session row carries a workspace *id*; ``-c`` is scoped by path, so
        # the id is resolved through the workspace list first.
        try:
            known = await client.request("workspace.list", {})
        except Exception as exc:
            print(f"error: workspace.list failed: {exc}", file=sys.stderr)
            return 1
        if not isinstance(known, dict) or not isinstance(known.get("workspaces"), list):
            print("error: workspace.list returned an invalid response", file=sys.stderr)
            return 1
        workspaces = known["workspaces"]
        if any(
            not isinstance(row, dict)
            or not isinstance(row.get("id"), str)
            or row["id"] != row["id"].strip()
            or not row["id"]
            or not isinstance(row.get("path"), str)
            or not row["path"].strip()
            for row in workspaces
        ):
            print("error: workspace.list returned an invalid response", file=sys.stderr)
            return 1
        paths = {row["id"]: row["path"] for row in workspaces}
        if len(paths) != len(workspaces):
            print("error: workspace.list returned an invalid response", file=sys.stderr)
            return 1
    try:
        if args.continue_session:
            return resolve_continue(sessions, workspace_filter, paths)
        candidates = sessions
        if args.workspace:
            from agt.sessions.resume import candidates_for_workspace

            candidates = candidates_for_workspace(sessions, workspace_filter, paths)
        return resolve_resume(candidates, args.resume_session)
    except ResumeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if not sessions:
            print("hint: run a prompt first, or drop -c/-r to start a new session", file=sys.stderr)
        return 1


def cmd_attach(args) -> int:
    """Attach a TUI to an existing runtime (or the default command's flow)."""
    config = load_config(args.config)
    socket_path = str(config.runtime.socket_path)
    endpoint = _endpoint(config)
    where = endpoint.describe() if endpoint is not None else socket_path

    async def probe():
        if endpoint is not None:
            return await _wait_for_endpoint(endpoint, timeout=1.0)
        return await _wait_for_runtime(socket_path, timeout=1.0)

    alive = asyncio.run(probe())
    if not alive:
        if args.no_start:
            print(f"no runtime at {where}; start one with 'agt daemon'")
            return 1
        print(f"starting runtime daemon at {where} ...")
        _spawn_daemon(args.config)
        ready = (
            asyncio.run(_wait_for_endpoint(endpoint, config.runtime.attach_timeout))
            if endpoint is not None
            else asyncio.run(_wait_for_runtime(socket_path, config.runtime.attach_timeout))
        )
        if not ready:
            print("runtime did not become ready in time; see ~/.local/share/agt/daemon.out")
            return 1
    # ``-r`` with no value is a request for the picker, not for "the most
    # recent": a user at a terminal is choosing, and the headless shortcut
    # (most recent) would silently open something they never saw. A value is
    # resolved inside the TUI, where a miss can stay on screen and say so.
    resume_session = getattr(args, "resume_session", None)
    if endpoint is not None:
        return _launch_tui(
            endpoint.address,
            config,
            motion=_motion_from_args(args),
            glyphs_choice=getattr(args, "glyphs", None),
            endpoint=endpoint,
            resume_session=resume_session,
        )
    socket_path = str(resolve_socket_path(socket_path))
    return _launch_tui(
        socket_path,
        config,
        motion=_motion_from_args(args),
        glyphs_choice=getattr(args, "glyphs", None),
        resume_session=resume_session,
    )


def cmd_sessions_list(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("session.list", {"statuses": args.statuses})
        rows = [
            {
                "id": s["id"],
                "name": s["name"],
                "status": s["status"],
                "root_agent": s.get("root_agent_id") or "-",
                "created": s.get("created_at", ""),
            }
            for s in result["sessions"]
        ]
        _print_table(rows, ["id", "name", "status", "root_agent", "created"], name="sessions list", records=result["sessions"])
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_sessions_create(args) -> int:
    async def handler(client: RuntimeClient):
        payload = {"name": args.name}
        if args.prompt:
            payload["prompt"] = args.prompt
        if args.workspace:
            payload["workspace_path"] = args.workspace
        if args.model:
            payload["model"] = args.model
        result = await client.request("session.create", payload)
        session = result["session"]
        print(f"created session {session['id']} ({session['name']})")
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_sessions_inspect(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("session.get", {"session_id": args.session_id})
        _print_json(result)
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_sessions_terminate(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("session.terminate", {"session_id": args.session_id})
        print(f"session {args.session_id} -> {result['session']['status']}")
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_agents_list(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("agent.list", {"session_id": args.session})
        rows = [
            {
                "id": a["id"],
                "name": a["name"],
                "role": a.get("role") or "-",
                "status": a["status"],
                "session": a["session_id"],
            }
            for a in result["agents"]
        ]
        _print_table(
            rows, ["id", "name", "role", "status", "session"], name="agents list", records=result["agents"]
        )
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_agents_spawn(args) -> int:
    async def handler(client: RuntimeClient):
        payload = {
            "parent_id": args.parent_id,
            "name": args.name,
            "role": args.role,
            "model": args.model,
        }
        if args.definition:
            payload["definition"] = args.definition
        result = await client.request("agent.spawn", payload)
        agent = result["agent"]
        print(f"spawned {agent['name']} ({agent['id']}) -> {agent['status']}")
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_agents_definitions(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("agents.definitions", {"session_id": args.session})
        rows = [
            {
                "name": row["name"],
                "source": row.get("source") or "-",
                "model": row.get("model") or "-",
                "path": row.get("path") or "-",
                "description": (row.get("description") or "")[:60],
            }
            for row in result.get("definitions") or []
        ]
        if rows:
            _print_table(
                rows,
                ["name", "source", "model", "path", "description"],
                name="agents definitions",
                records=result["definitions"],
            )
        else:
            print("no agent definitions under .agt/agents")
        for problem in result.get("diagnostics") or []:
            print(f"warning: {problem}")
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_message_send(args) -> int:
    """``agt message send <to> <text>`` — deliver to an agent's durable inbox.

    ``<to>`` is an agent name or id, because a name is what a user sees in
    ``agt peers`` and in the TUI; an id is accepted for a script that already
    has one. The message goes through the same ``agent.message`` route the
    TUI's own send uses, so it lands in the conversation and the inbox together
    rather than in a second, private channel.
    """

    async def handler(client: RuntimeClient):
        agent = await _resolve_agent(client, args.to)
        result = await client.request(
            "agent.message",
            {"target_agent_id": agent["id"], "content": args.text},
        )
        print(f"sent to {agent['name']} ({agent['id']}): {result['message_id']}")
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_message_list(args) -> int:
    """``agt message list <session>`` — the session's messages, oldest first."""

    async def handler(client: RuntimeClient):
        # Read the session first: an unknown id must say so rather than print an
        # empty table, which would claim the session exists and has no messages.
        session = await client.request("session.get", {"session_id": args.session})
        name = (session.get("session") or {}).get("name") or args.session
        result = await client.request(
            "session.messages",
            {"session_id": args.session, "limit": args.limit},
        )
        rows = [
            {
                "role": message.get("role") or "-",
                "at": message.get("created_at", ""),
                "agent": message.get("agent_id") or "-",
                "text": _one_line(message.get("content") or "", 70),
            }
            for message in result.get("messages") or []
        ]
        if not rows:
            print(f"{name} has no messages")
            return 0
        _print_table(rows, ["role", "at", "agent", "text"], name="message list", records=result["messages"])
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_peers(args) -> int:
    """``agt peers`` — every live agent, so a sender knows what it can name.

    Claude Code's ``/peers`` lists the agents a message can reach; the same list
    read from the CLI is what makes ``agt message send <name>`` usable in a
    script, where there is no menu to look at.
    """

    async def handler(client: RuntimeClient):
        result = await client.request("agent.list", {})
        rows = [
            {
                "id": agent["id"],
                "name": agent["name"],
                "role": agent.get("role") or "-",
                "status": agent["status"],
                "session": agent["session_id"],
            }
            for agent in result.get("agents") or []
        ]
        _print_table(
            rows, ["name", "id", "role", "status", "session"], name="peers", records=result.get("agents") or []
        )
        return 0

    return asyncio.run(_with_client(args.config, handler))


async def _resolve_agent(client: RuntimeClient, name_or_id: str) -> dict:
    """The agent *name_or_id* addresses, preferring an exact id.

    An id is unambiguous; a name is only unique within its session, so an
    ambiguous name is refused with the candidates rather than sent to whichever
    one happened to come first — a message delivered to the wrong agent is not
    something the sender can take back.
    """
    result = await client.request("agent.list", {})
    agents = result.get("agents") or []
    for agent in agents:
        if agent["id"] == name_or_id:
            return agent
    matches = [agent for agent in agents if agent["name"] == name_or_id]
    if not matches:
        known = ", ".join(sorted({agent["name"] for agent in agents})) or "none"
        raise NotFoundError(
            f"no agent named {name_or_id!r}",
            details=f"known agents: {known}",
        )
    if len(matches) > 1:
        sessions = ", ".join(f"{a['id']} ({a['session_id']})" for a in matches)
        raise NotFoundError(
            f"{len(matches)} agents are named {name_or_id!r}",
            details=f"pass an id instead: {sessions}",
        )
    return matches[0]


def _one_line(text: str, width: int) -> str:
    """*text* flattened to one row, cut at *width* — a table cell, not a body."""
    flat = " ".join(text.split())
    return flat if len(flat) <= width else flat[: width - 1] + "…"


def cmd_agents_inspect(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("agent.get", {"agent_id": args.agent_id})
        _print_json(result)
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_agents_terminate(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("agent.terminate", {"agent_id": args.agent_id})
        print(f"agent {args.agent_id} -> {result['agent']['status']}")
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_broker_status(args) -> int:
    async def handler(client: RuntimeClient):
        _print_json(await client.request("broker.status", {}))
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_broker_queues(args) -> int:
    async def handler(client: RuntimeClient):
        result = await client.request("broker.queues", {})
        rows = [
            {
                "name": q["name"],
                "durable": q["durable"],
                "pending": q["pending"],
                "capacity": q["capacity"],
            }
            for q in result["queues"]
        ]
        _print_table(
            rows, ["name", "durable", "pending", "capacity"], name="broker queues", records=result["queues"]
        )
        return 0

    return asyncio.run(_with_client(args.config, handler))


def cmd_plugins_list(args) -> int:
    from agt.plugins import host

    if args.json:
        _print_json(
            {
                "enabled": host.enabled,
                "plugins": [plugin.as_dict() for plugin in host.plugins.values()],
                "problems": host.problems,
            }
        )
        return 0
    if not host.enabled:
        print("plugins are off (--no-plugins or AGT_NO_PLUGINS)")
        return 0
    records = [plugin.as_dict() for plugin in host.plugins.values()]
    if records:
        rows = [{**record, "version": record["version"] or "-"} for record in records]
        _print_table(rows, ["name", "state", "version", "source", "description"], name="plugins list", records=records)
    else:
        print(f"no plugins in {_plugin_directory()}; `agt plugins new <name>` writes one")
    for line in _plugin_problems({"plugins": records, "problems": host.problems}):
        print(line)
    return 0


def cmd_plugins_reload(args) -> int:
    """Load every plugin of the running daemon again, and say what came of it.

    This process has just loaded the same files, so its own errors are shown
    too: a plugin may work in one of the two and fail in the other.
    """
    from agt.plugins import host
    from agt.plugins.host import kept_plugins

    daemon = runtime_request(args, "plugins.reload")
    here = {
        "enabled": host.enabled,
        "plugins": [plugin.as_dict() for plugin in host.plugins.values()],
        "problems": list(host.problems),
    }
    failed = not daemon["reloaded"] or any(row["state"] == "failed" for row in daemon["plugins"] + here["plugins"])
    if args.json:
        _print_json({"daemon": daemon, "cli": here})
        return exit_code("error" if failed else "success")
    print(f"daemon: {daemon['message']}")
    in_daemon, in_cli = _plugin_problems(daemon), _plugin_problems(here)
    for line in dict.fromkeys([*in_daemon, *in_cli]):
        only = "" if line in in_daemon and line in in_cli else " (daemon)" if line in in_daemon else " (command line)"
        print(f"{line}{only}")
    if kept := kept_plugins(daemon["plugins"]):
        print(kept)
    if daemon["restart_required"]:
        print(f"built when the daemon started, so restart it to change: {', '.join(daemon['restart_required'])}")
    return exit_code("error" if failed else "success")


def _plugin_problems(report: dict) -> list[str]:
    """What went wrong with the plugins of one process, a line each."""
    errors = [
        f"error: {row['name']}: {error}"
        for row in report["plugins"]
        for error in dict.fromkeys([row["error"], *row["errors"]])
        if error
    ]
    return [*errors, *(f"warning: {problem}" for problem in report["problems"])]


def cmd_plugins_points(args) -> int:
    """Every named seam and what plugins of this process did to them."""
    from agt.plugins.reference import collect, markdown

    found = collect()
    if args.json:
        _print_json(found)
        return 0
    if args.markdown:
        print(markdown(found), end="")
        for problem in found["skipped"]:
            print(f"error: not imported, so not on the page: {problem}", file=sys.stderr)
        return exit_code("error" if found["skipped"] else "success")

    def marked(name: str, owners: list[str]) -> str:
        """*name*, with whose it is when a plugin touched it."""
        others = ", ".join(owner for owner in owners if owner != "agt")
        return f"{name} ({others})" if others else name

    print("Points")
    for point in found["points"]:
        print(f"  {point['kind']:<6}  {point['name']}  {point['doc']}")
    print("\nRegistries")
    for table in found["registries"]:
        print(f"  {table['name']}  {table['doc']}")
        if table["keys"] and table["name"] != "components":
            print(f"    {', '.join(marked(key, owners) for key, owners in table['keys'].items())}")
    print("\nComponents")
    for part in found["components"]:
        print(f"  {marked(part['name'], part['owners'])}  {part['default']}")
    print("\nPatches")
    for patch in found["patches"]:
        state = "" if patch["applied"] else "  (its module is not loaded)"
        print(f"  {patch['target']}  {', '.join(patch['owners'])}{state}")
    if not found["patches"]:
        print("  (none)")
    for problem in found["skipped"]:
        print(f"warning: not imported: {problem}")
    return 0


PLUGIN_TEMPLATE = '''"""{name}: say here what it does."""

version = "0.1.0"


def activate(api):
    """Runs in every agt process. What is done through api is undone on unload."""

    # `agt {name}` is a command now.
    from agt.cli import Command

    api.registry("cli.commands").add("{name}", Command(hello, "say hello from {name}"))

    # `agt plugins points` lists everything else there is to change, for example:
    #
    # @api.around("cli.command")
    # def timed(call_next, args):
    #     return call_next(args)


def hello(args):
    print("hello from {name}")
    return 0
'''


def _plugin_directory() -> Path:
    """Where the host looks for the user's own plugins, whatever ``--config`` says."""
    return config_file_path().parent / "plugins"


def cmd_plugins_new(args) -> int:
    name = args.name
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
        print(f"error: {name!r} is not a plugin name; use a-z, 0-9, - and _", file=sys.stderr)
        return exit_code("usage")
    directory = _plugin_directory()
    path = directory / f"{name}.py"
    for taken in (path, directory / name):
        if taken.exists():
            print(f"error: {taken} already exists", file=sys.stderr)
            return exit_code("error")
    # The template adds a command of this name, which must not hide another.
    if name in COMMANDS:
        print(f"error: {name!r} is already an agt command; choose another name", file=sys.stderr)
        return exit_code("error")
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as out:
            out.write(PLUGIN_TEMPLATE.replace("{name}", name))
    except FileExistsError:
        print(f"error: {path} already exists", file=sys.stderr)
        return exit_code("error")
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exit_code("error")
    print(f"created {path}")
    print(f"try it: agt {name}")
    return 0


# --------------------------------------------------------------------------- parser
def _add_display_flags(parser: argparse.ArgumentParser) -> None:
    """The flags that change what the TUI draws, not what the daemon does.

    They live on the two TUI entry points (``agt attach`` and the default
    ``agt``), and each one overrides the same ``[ui]`` key in config.toml:
    these are the settings a user changes for *this* terminal, right now.
    """
    parser.add_argument(
        "--motion",
        choices=["full", "reduced", "off"],
        default=None,
        help="how much may animate: full, reduced (still marks, ticking elapsed) or off",
    )
    parser.add_argument(
        "--reduced-motion",
        dest="reduced_motion",
        action="store_true",
        default=False,
        help="shorthand for --motion reduced (A11Y-01)",
    )
    parser.add_argument(
        "--glyphs",
        choices=["auto", "unicode", "ascii"],
        default=None,
        help="glyph set: auto derives it from TERM and the locale (A11Y-02)",
    )


def _motion_from_args(args) -> str | None:
    """The motion level a flag asked for, or ``None`` to use the configuration."""
    if getattr(args, "reduced_motion", False):
        return "reduced"
    return getattr(args, "motion", None)


@dataclass(frozen=True)
class Command:
    """One subcommand. Its key in ``cli.commands`` is its path: ``"sessions list"``."""

    #: ``(args) -> exit code``. ``None`` makes a group that only holds subcommands.
    run: Callable[[argparse.Namespace], int] | None = None
    help: str = ""
    #: Adds the command's own arguments to its parser.
    arguments: Callable[[argparse.ArgumentParser], object] | None = None
    #: The text above the options in the command's own ``--help``.
    description: str = ""
    #: Attributes always set on ``args``.
    defaults: Mapping[str, Any] = field(default_factory=dict)
    #: Accept ``--config`` after the command as well as before it.
    config: bool = True


def _completion_arguments(p: argparse.ArgumentParser) -> None:
    from agt.completions import SHELLS

    p.add_argument("shell", choices=list(SHELLS), help="which shell")


def _login_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "provider",
        nargs="?",
        default="chatgpt",
        choices=list(LOGINS),
        help=f"who to sign in to: {', '.join(LOGINS)} (default: chatgpt)",
    )


def _logout_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("provider", nargs="?", default="chatgpt", choices=list(LOGINS))


def _models_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("provider", nargs="?", choices=list(LOGINS), help="only this account's (default: every account's)")


def _attach_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--no-start", action="store_true", help="never spawn a daemon")
    _add_display_flags(p)


def _stop_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--yes", action="store_true", help="skip confirmation for active agents")


def _session_create_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--name", required=True)
    p.add_argument("--prompt")
    p.add_argument("--workspace")
    p.add_argument("--model")


def _spawn_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("parent_id", help="the agent to spawn under")
    p.add_argument("--name", required=True)
    p.add_argument("--role", dest="role")
    p.add_argument("--model", dest="model")
    p.add_argument(
        "--definition",
        dest="definition",
        help="a `.agt/agents/<name>.md` definition to run as",
    )


def _message_send_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("to", help="an agent name (see `agt peers`) or an agent id")
    p.add_argument("text", help="the message body")


def _message_list_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("session", help="the session id")
    p.add_argument("--limit", type=int, default=200, help="how many to read (max 1000)")


def _json_flag(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="print JSON")


def _points_flags(p: argparse.ArgumentParser) -> None:
    formats = p.add_mutually_exclusive_group()
    formats.add_argument("--json", action="store_true", help="print JSON")
    formats.add_argument("--markdown", action="store_true", help="print docs/plugins/reference.md")


COMMANDS = registry(
    "cli.commands",
    {
        "completion": Command(cmd_completion, "print a shell completion script", _completion_arguments, config=False),
        "version": Command(cmd_version, "print version", config=False),
        "config": Command(cmd_config, "print effective configuration", config=False),
        "login": Command(
            cmd_login,
            "sign in with a ChatGPT subscription (device code)",
            _login_arguments,
            description=(
                "Sign in with the ChatGPT subscription you already pay for, so agt can reach "
                "the Responses API without an API key. Prints a short code and waits for you "
                "to approve it; the credential is stored under $XDG_DATA_HOME/agt with mode 0600."
            ),
            defaults={"login_command": "start"},
        ),
        "logout": Command(
            cmd_login, "remove a stored sign-in", _logout_arguments, defaults={"login_command": "logout"}
        ),
        "auth": Command(
            cmd_login,
            "show the sign-in state (no credential)",
            _logout_arguments,
            defaults={"login_command": "status"},
        ),
        "models": Command(cmd_models, "list the models the signed-in accounts may use", _models_arguments),
        "daemon": Command(cmd_daemon, "start the runtime daemon in this terminal"),
        "attach": Command(
            cmd_attach, "attach a TUI client to the runtime", _attach_arguments, defaults={"no_start": False}
        ),
        "status": Command(cmd_status, "print runtime status"),
        "stop": Command(cmd_stop, "stop the runtime daemon gracefully", _stop_arguments),
        "sessions": Command(help="manage sessions"),
        "sessions list": Command(
            cmd_sessions_list, arguments=lambda p: p.add_argument("--status", dest="statuses", nargs="*")
        ),
        "sessions create": Command(cmd_sessions_create, arguments=_session_create_arguments),
        "sessions inspect": Command(cmd_sessions_inspect, arguments=lambda p: p.add_argument("session_id")),
        "sessions terminate": Command(cmd_sessions_terminate, arguments=lambda p: p.add_argument("session_id")),
        "agents": Command(help="manage agents"),
        "agents list": Command(cmd_agents_list, arguments=lambda p: p.add_argument("--session", dest="session")),
        "agents inspect": Command(cmd_agents_inspect, arguments=lambda p: p.add_argument("agent_id")),
        "agents spawn": Command(
            cmd_agents_spawn, "spawn a subagent, optionally from a definition", _spawn_arguments
        ),
        "agents definitions": Command(
            cmd_agents_definitions,
            "list the workspace's agent definitions",
            lambda p: p.add_argument("--session", dest="session"),
        ),
        "agents terminate": Command(cmd_agents_terminate, arguments=lambda p: p.add_argument("agent_id")),
        "message": Command(help="send and read agent messages"),
        "message send": Command(cmd_message_send, "send a message to an agent's inbox", _message_send_arguments),
        "message list": Command(cmd_message_list, "list a session's messages, oldest first", _message_list_arguments),
        "peers": Command(cmd_peers, "list the live agents a message can reach"),
        "broker": Command(help="inspect the MPMC broker"),
        "broker status": Command(cmd_broker_status),
        "broker queues": Command(cmd_broker_queues),
        "plugins": Command(help="list, inspect, reload and create plugins"),
        "plugins list": Command(cmd_plugins_list, "the plugins found, their state and their errors", _json_flag),
        "plugins reload": Command(
            cmd_plugins_reload, "load the running daemon's plugins again, and show the errors", _json_flag
        ),
        "plugins points": Command(cmd_plugins_points, "everything a plugin can change by name", _points_flags),
        "plugins new": Command(
            cmd_plugins_new,
            "write a working plugin to start from",
            lambda p: p.add_argument("name", help="its name, which is also its file name"),
        ),
    },
    "Subcommand path -> Command. Help and shell completion follow it.",
)

PARSER = points.declare("cli.parser", "filter", "The finished argparse parser: add options, change defaults.")


def build_parser() -> argparse.ArgumentParser:
    parser = _global_options()
    _add_commands(parser)
    return points.apply(PARSER, parser)


def _global_options() -> argparse.ArgumentParser:
    """The parser with agt's own options and no subcommand yet."""
    parser = argparse.ArgumentParser(
        prog="agt",
        description="autonomous coding agent runtime and multi-session terminal UI",
    )
    parser.add_argument("--config", help="path to config.toml (default ~/.config/agt/config.toml)")
    # Read by ``_plugin_flags`` before the parser exists; declared for ``--help``.
    parser.add_argument("--no-plugins", action="store_true", help="run without any plugin (safe mode)")
    parser.add_argument(
        "-p",
        "--print",
        dest="prompt",
        nargs="?",
        const="-",
        default=None,
        metavar="PROMPT",
        help="run one prompt headlessly and print the answer (stdin if omitted)",
    )
    parser.add_argument(
        "--output-format",
        choices=list(FORMATS),
        default="text",
        help="headless output format (default: text)",
    )
    resume_group = parser.add_mutually_exclusive_group()
    resume_group.add_argument(
        "-c",
        "--continue",
        dest="continue_session",
        action="store_true",
        help="continue the most recent session in this directory",
    )
    resume_group.add_argument(
        "-r",
        "--resume",
        dest="resume_session",
        nargs="?",
        const="",
        default=None,
        metavar="SESSION",
        help="resume a session by id, name or id prefix (most recent if omitted)",
    )
    parser.add_argument(
        "--fork-session",
        action="store_true",
        help="fork the resumed session before running the prompt",
    )
    parser.add_argument("--workspace", help="workspace path for the headless session")
    parser.add_argument("--name", help="session name for a headless run")
    parser.add_argument("--model", help="model override")
    # The display flags also sit on the top level, so ``agt --reduced-motion``
    # works without naming the ``attach`` subcommand.
    _add_display_flags(parser)
    parser.add_argument(
        "--permission-mode",
        help="start the session in this permission mode (default, acceptEdits, plan, dontAsk, bypassPermissions)",
    )
    parser.add_argument("--max-turns", type=int, default=1, help="maximum turns for a headless run")
    parser.add_argument(
        "--timeout", type=float, default=900.0, help="headless run timeout in seconds"
    )
    parser.add_argument(
        "--no-start", action="store_true", help="never spawn a runtime for a headless run"
    )
    return parser


def _add_commands(root: argparse.ArgumentParser) -> None:
    """Turn ``cli.commands`` into subparsers, parents before children."""
    groups = {"": root.add_subparsers(dest="command")}

    def group(path: str) -> argparse._SubParsersAction:
        if path not in groups:
            parent, _, name = path.rpartition(" ")
            command = COMMANDS.get(path) or Command()
            parser = group(parent).add_parser(name, **_describe(command))
            groups[path] = parser.add_subparsers(
                dest=f"{path.replace(' ', '_').replace('-', '_')}_command", required=True
            )
        return groups[path]

    for path, command in COMMANDS.items():
        try:
            if command.run is None:
                group(path)
                continue
            # Tried on a parser of its own first: argparse cannot take back a
            # subcommand whose arguments turn out to be wrong.
            if COMMANDS.owners(path)[-1] != "agt":
                _configure(argparse.ArgumentParser(), command)
            parent, _, name = path.rpartition(" ")
            _configure(group(parent).add_parser(name, **_describe(command)), command)
        except Exception as exc:
            # One bad command must not take the command line with it.
            points.report(COMMANDS.owners(path)[-1], f"command {path!r}", exc)


def _describe(command: Command) -> dict:
    """``add_parser`` arguments; without ``help`` argparse leaves a command out of ``--help``."""
    return {
        **({"help": command.help} if command.help else {}),
        **({"description": command.description} if command.description else {}),
    }


def _configure(parser: argparse.ArgumentParser, command: Command) -> None:
    if command.config:
        parser.add_argument("--config", dest="config", default=argparse.SUPPRESS, help="config file path")
    if command.arguments is not None:
        command.arguments(parser)
    parser.set_defaults(func=_current(command.run), **command.defaults)


def _current(run):
    """The function now under *run*'s name here, so ``api.patch("agt.cli:cmd_…")`` reaches the table."""
    return globals().get(run.__name__, run) if getattr(run, "__module__", None) == __name__ else run


def _first_positional(argv: list[str], parser: argparse.ArgumentParser) -> str | None:
    """The first token that is neither a flag nor a flag's value.

    argparse cannot mix a top-level positional with subparsers, so
    ``agt "<prompt>"`` is recognised before parsing: the prompt is the first
    token that is not one of the known options and not the value of one.
    """
    takes_value = {
        name
        for action in parser._actions
        for name in action.option_strings
        if action.nargs != 0
    }
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            return argv[index + 1] if index + 1 < len(argv) else None
        if token.startswith("-") and token != "-":
            name = token.split("=", 1)[0]
            if name in takes_value and "=" not in token:
                index += 2
                continue
            index += 1
            continue
        return token
    return None


def _plugin_flags(argv: list[str]) -> tuple[list[str], str | None, bool]:
    """``--no-plugins`` and ``--config``, read before there is a parser.

    Plugins may change the parser itself, so they load first. ``--no-plugins``
    is taken out of *argv* (up to ``--``); everything else is left for argparse.
    """
    end = argv.index("--") if "--" in argv else len(argv)
    head = argv[:end]
    config: str | None = None
    def spells(item: str, option: str, shortest: str) -> bool:
        # argparse takes an unambiguous beginning of an option for the option.
        return item.startswith(shortest) and option.startswith(item)

    for index, item in enumerate(head):
        name, equals, value = item.partition("=")
        if spells(name, "--config", "--c"):
            if equals:
                config = value
            elif index + 1 < len(head):
                config = head[index + 1]
    kept = [item for item in head if not spells(item, "--no-plugins", "--no-p")]
    return kept + argv[end:], config, len(kept) == len(head)


def _process(argv: list[str]) -> str:
    """What this invocation will be to plugins (``api.process``), before there is a parser."""
    command = _first_positional(argv, _global_options())
    if command == "daemon":
        return "daemon"
    if command == "attach":
        return "tui"
    # ``agt`` alone opens the TUI; ``agt -p`` and ``agt --help`` do not.
    headless = any(re.match(r"-c?p|--pr|-h|--h", item) for item in argv)
    return "cli" if command is not None or headless else "tui"


CLI_RUN = points.declare("cli.run", "around", "One whole `agt` invocation: call_next(argv) -> exit code.")


def main(argv: list[str] | None = None) -> int:
    argv, config_path, enabled = _plugin_flags(list(sys.argv[1:] if argv is None else argv))
    if not enabled:
        # The daemon and its agents are separate processes; they read this.
        os.environ[NO_PLUGINS_ENV] = "1"
    bootstrap(config_path, enabled=enabled, process=_process(argv))
    return points.call(CLI_RUN, run, argv)


def run(argv: list[str]) -> int:
    parser = build_parser()
    # ``agt "<prompt>"`` is Claude Code's positional prompt (LAUNCH-01): when
    # the first positional is not a subcommand name, it is a prompt, exactly
    # as ``agt -p "<prompt>"``.
    suggestions = (
        parser._subparsers._group_actions[0].choices if parser._subparsers else {}
    ) or {}
    token = _first_positional(argv, parser)
    if token is not None and token not in suggestions:
        argv = [*argv[: argv.index(token)], "-p", " ".join(argv[argv.index(token):])]
    args = parser.parse_args(argv)
    if getattr(args, "prompt", None) is not None and not hasattr(args, "func"):
        return points.call(COMMAND, cmd_prompt, args)
    if not hasattr(args, "func"):
        # Default behaviour: attach flow (start daemon if needed, run TUI).
        args.config = getattr(args, "config", None)
        args.no_start = False
        return points.call(COMMAND, cmd_attach, args)
    try:
        return points.call(COMMAND, args.func, args)
    except AgtError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        # ``details`` is where a refusal says what to do instead ("known agents:
        # …"). Printing only the message threw that away, so a wrong agent name
        # left the user with no list to choose from.
        if getattr(exc, "details", None):
            print(f"       {exc.details}", file=sys.stderr)
        return exit_code(exc.code)
    except ConnectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        print("hint: start the runtime with 'agt daemon' or run 'agt'", file=sys.stderr)
        return exit_code("error")
    except SystemExit as exc:
        # ``_with_client`` has already printed which socket paths it tried and
        # the hint; ``main``'s contract is an exit *code*, so the status is
        # returned instead of unwinding as an exception.
        code = exc.code
        return code if isinstance(code, int) else 1


if __name__ == "__main__":
    raise SystemExit(main())
