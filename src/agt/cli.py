"""agt command line interface.

The CLI is a plain runtime client: it uses the identical IPC API as the TUI
and never touches the database directly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from agt import __version__
from agt.auth.flows import LOGINS
from agt.config import DEFAULT_CONFIG_TOML, load_config
from agt.config.paths import config_file_path, resolve_socket_path, socket_candidates
from agt.exceptions import AgtError, NotFoundError
from agt.ipc.client import RuntimeClient
from agt.plugins import NO_PLUGINS_ENV, bootstrap, points

CONNECT_TIMEOUT = 3.0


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
        return RuntimeClient(endpoint.address, endpoint=endpoint)
    # A daemon whose socket directory was refused binds in the per-uid fallback
    # instead, so look there too rather than reporting "no runtime" while one
    # is running (ARCH-13).
    return RuntimeClient(str(resolve_socket_path(config.runtime.socket_path)))


async def _with_client(config_path, handler):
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
        return await handler(client)
    finally:
        await client.close()


def _print_table(rows: list[dict], columns: list[str]) -> None:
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
            client = RuntimeClient(candidate)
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
        client = RuntimeClient(endpoint.address, endpoint=endpoint)
        try:
            await client.connect(client_kind="cli")
            await client.close()
            return True
        except Exception:
            await asyncio.sleep(0.2)
    return False


def _spawn_daemon(config_path: str | None) -> subprocess.Popen | None:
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
        print(DEFAULT_CONFIG_TOML)
        return 0
    path = args.config or config_file_path()
    if not Path(path).exists():
        print(f"# no configuration file at {path}; defaults in effect")
        print(DEFAULT_CONFIG_TOML)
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
        return 130


def cmd_models(args) -> int:
    """Print the models the signed-in plan may use, and which one is in effect.

    A subscription's catalogue belongs to the *account*, so the only honest
    source is the endpoint. Discovery failures are reported as such rather than
    papered over with a guessed list.
    """
    from agt.auth.credentials import AuthError, load_session
    from agt.config.loader import load_config
    from agt.providers.base import ProviderError
    from agt.providers.chatgpt import CodexCredential
    from agt.providers.codex_models import KNOWN_MODELS, discover, pick_default

    config = load_config(args.config)
    model = config.model
    try:
        session = load_session()
    except AuthError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if session is None:
        print(
            "no ChatGPT account is signed in. Run `agt login chatgpt` first.",
            file=sys.stderr,
        )
        return 1
    credential = CodexCredential(
        access_token=session.access_token, account_id=session.account_id
    )
    base = model.base_url.rstrip("/")
    try:
        available = discover(base, credential, timeout=model.timeout)
    except ProviderError as exc:  # pragma: no cover - discover does not raise
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if available is None:
        print("the catalogue could not be read; these are the measured defaults:", file=sys.stderr)
        available = list(KNOWN_MODELS)
    for slug in available:
        print(f"{'*' if slug == pick_default(model.name, available) else ' '} {slug}")
    if model.name not in available:
        print(
            f"\nconfigured model {model.name!r} is not offered by this plan;"
            f" agt will use {pick_default(model.name, available)!r}",
            file=sys.stderr,
        )
    return 0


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

    return asyncio.run(_with_client(args.config, handler))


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
        return 2
    prompt = args.prompt
    if prompt is None or prompt == "-":
        prompt = sys.stdin.read()
    prompt = (prompt or "").strip()
    if not prompt:
        print("error: -p needs a prompt (or pipe one on stdin)", file=sys.stderr)
        return 2

    if args.continue_session or args.resume_session is not None:
        try:
            config = load_config(args.config)
            endpoint = _endpoint(config)
            socket_path = str(resolve_socket_path(config.runtime.socket_path))
            if not _runtime_alive(socket_path, endpoint):
                where = endpoint.describe() if endpoint is not None else socket_path
                suffix = " and --no-start was given" if args.no_start else ""
                print(f"error: no runtime at {where}{suffix}; cannot resume without an existing session", file=sys.stderr)
                return 1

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
            return 1
        except SystemExit as exc:
            if isinstance(exc.code, int):
                return exc.code
            if exc.code:
                print(f"error: {exc.code}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    try:
        config = load_config(args.config)
        endpoint = _endpoint(config)
        socket_path = str(resolve_socket_path(config.runtime.socket_path))
        if not _runtime_alive(socket_path, endpoint):
            if args.no_start:
                where = endpoint.describe() if endpoint is not None else socket_path
                print(f"error: no runtime at {where} and --no-start was given", file=sys.stderr)
                return 1
            if _spawn_daemon(args.config) is None:
                return 1
            ready = (
                asyncio.run(_wait_for_endpoint(endpoint, 15.0))
                if endpoint is not None
                else asyncio.run(_wait_for_runtime(socket_path, 15.0))
            )
            if not ready:
                print("error: the runtime did not start in time", file=sys.stderr)
                return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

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
        return 0 if not result["is_error"] else 1

    try:
        return asyncio.run(_with_client(args.config, handler))
    except AgtError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        if exc.code == "WORKSPACE_TRUST_REQUIRED":
            workspace = (getattr(exc, "details", None) or {}).get("workspace_path")
            if workspace:
                print(f"workspace: {workspace}", file=sys.stderr)
            print("Open agt in this workspace and accept the trust prompt before retrying -p.", file=sys.stderr)
        return 1
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        if exc.code:
            print(f"error: {exc.code}", file=sys.stderr)
        return 1
    except TimeoutError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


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
        _print_table(rows, ["id", "name", "status", "root_agent", "created"])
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
        _print_table(rows, ["id", "name", "role", "status", "session"])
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
            _print_table(rows, ["name", "source", "model", "path", "description"])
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
        _print_table(rows, ["role", "at", "agent", "text"])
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
        _print_table(rows, ["name", "id", "role", "status", "session"])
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
        _print_table(rows, ["name", "durable", "pending", "capacity"])
        return 0

    return asyncio.run(_with_client(args.config, handler))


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


def build_parser() -> argparse.ArgumentParser:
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
        choices=["text", "json", "stream-json"],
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
    sub = parser.add_subparsers(dest="command")

    completion_p = sub.add_parser("completion", help="print a shell completion script")
    completion_p.add_argument("shell", choices=["bash", "zsh", "fish"], help="which shell")
    completion_p.set_defaults(func=cmd_completion)

    sub.add_parser("version", help="print version").set_defaults(func=cmd_version)
    sub.add_parser("config", help="print effective configuration").set_defaults(func=cmd_config)

    login_p = sub.add_parser(
        "login",
        help="sign in with a ChatGPT subscription (device code)",
        description=(
            "Sign in with the ChatGPT subscription you already pay for, so agt can reach "
            "the Responses API without an API key. Prints a short code and waits for you "
            "to approve it; the credential is stored under $XDG_DATA_HOME/agt with mode 0600."
        ),
    )
    login_p.add_argument(
        "provider",
        nargs="?",
        default="chatgpt",
        choices=list(LOGINS),
        help=f"who to sign in to: {', '.join(LOGINS)} (default: chatgpt)",
    )
    login_p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    login_p.set_defaults(func=cmd_login, login_command="start")

    logout_p = sub.add_parser("logout", help="remove the stored ChatGPT credential")
    logout_p.add_argument("provider", nargs="?", default="chatgpt", choices=list(LOGINS))
    logout_p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    logout_p.set_defaults(func=cmd_login, login_command="logout")

    auth_p = sub.add_parser("auth", help="show the ChatGPT sign-in state (no credential)")
    auth_p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    auth_p.set_defaults(func=cmd_login, login_command="status", provider="chatgpt")

    models_p = sub.add_parser(
        "models", help="list the models the signed-in ChatGPT plan may use"
    )
    models_p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    models_p.set_defaults(func=cmd_models)

    daemon_p = sub.add_parser("daemon", help="start the runtime daemon in this terminal")
    daemon_p.add_argument("--config", dest="config", default=argparse.SUPPRESS, help="config file path")
    daemon_p.set_defaults(func=cmd_daemon)

    attach_p = sub.add_parser("attach", help="attach a TUI client to the runtime")
    attach_p.add_argument("--config", dest="config", default=argparse.SUPPRESS, help="config file path")
    attach_p.add_argument("--no-start", action="store_true", help="never spawn a daemon")
    _add_display_flags(attach_p)
    attach_p.set_defaults(func=cmd_attach, no_start=False)

    status_p = sub.add_parser("status", help="print runtime status")
    status_p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    status_p.set_defaults(func=cmd_status)

    stop_p = sub.add_parser("stop", help="stop the runtime daemon gracefully")
    stop_p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    stop_p.add_argument("--yes", action="store_true", help="skip confirmation for active agents")
    stop_p.set_defaults(func=cmd_stop)

    sessions_p = sub.add_parser("sessions", help="manage sessions")
    sessions_sub = sessions_p.add_subparsers(dest="sessions_command", required=True)

    p = sessions_sub.add_parser("list")
    p.add_argument("--status", dest="statuses", nargs="*")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_sessions_list)

    p = sessions_sub.add_parser("create")
    p.add_argument("--name", required=True)
    p.add_argument("--prompt")
    p.add_argument("--workspace")
    p.add_argument("--model")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_sessions_create)

    p = sessions_sub.add_parser("inspect")
    p.add_argument("session_id")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_sessions_inspect)

    p = sessions_sub.add_parser("terminate")
    p.add_argument("session_id")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_sessions_terminate)

    agents_p = sub.add_parser("agents", help="manage agents")
    agents_sub = agents_p.add_subparsers(dest="agents_command", required=True)

    p = agents_sub.add_parser("list")
    p.add_argument("--session", dest="session")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_agents_list)

    p = agents_sub.add_parser("inspect")
    p.add_argument("agent_id")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_agents_inspect)

    p = agents_sub.add_parser("spawn", help="spawn a subagent, optionally from a definition")
    p.add_argument("parent_id", help="the agent to spawn under")
    p.add_argument("--name", required=True)
    p.add_argument("--role", dest="role")
    p.add_argument("--model", dest="model")
    p.add_argument(
        "--definition",
        dest="definition",
        help="a `.agt/agents/<name>.md` definition to run as",
    )
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_agents_spawn)

    p = agents_sub.add_parser("definitions", help="list the workspace's agent definitions")
    p.add_argument("--session", dest="session")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_agents_definitions)

    p = agents_sub.add_parser("terminate")
    p.add_argument("agent_id")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_agents_terminate)

    message_p = sub.add_parser("message", help="send and read agent messages")
    message_sub = message_p.add_subparsers(dest="message_command", required=True)
    p = message_sub.add_parser("send", help="send a message to an agent's inbox")
    p.add_argument("to", help="an agent name (see `agt peers`) or an agent id")
    p.add_argument("text", help="the message body")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_message_send)
    p = message_sub.add_parser("list", help="list a session's messages, oldest first")
    p.add_argument("session", help="the session id")
    p.add_argument("--limit", type=int, default=200, help="how many to read (max 1000)")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_message_list)

    peers_p = sub.add_parser("peers", help="list the live agents a message can reach")
    peers_p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    peers_p.set_defaults(func=cmd_peers)

    broker_p = sub.add_parser("broker", help="inspect the MPMC broker")
    broker_sub = broker_p.add_subparsers(dest="broker_command", required=True)
    p = broker_sub.add_parser("status")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_broker_status)
    p = broker_sub.add_parser("queues")
    p.add_argument("--config", dest="config", default=argparse.SUPPRESS)
    p.set_defaults(func=cmd_broker_queues)

    return parser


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
    for index, item in enumerate(head):
        if item == "--config" and index + 1 < len(head):
            config = head[index + 1]
        elif item.startswith("--config="):
            config = item.partition("=")[2]
    kept = [item for item in head if item != "--no-plugins"]
    return kept + argv[end:], config, len(kept) == len(head)


CLI_RUN = points.declare("cli.run", "around", "One whole `agt` invocation: call_next(argv) -> exit code.")


def main(argv: list[str] | None = None) -> int:
    argv, config_path, enabled = _plugin_flags(list(sys.argv[1:] if argv is None else argv))
    if not enabled:
        # The daemon and its agents are separate processes; they read this.
        os.environ[NO_PLUGINS_ENV] = "1"
    bootstrap(config_path, enabled=enabled)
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
        return cmd_prompt(args)
    if not hasattr(args, "func"):
        # Default behaviour: attach flow (start daemon if needed, run TUI).
        args.config = getattr(args, "config", None)
        args.no_start = False
        return cmd_attach(args)
    try:
        return args.func(args)
    except AgtError as exc:
        print(f"error [{exc.code}]: {exc}", file=sys.stderr)
        # ``details`` is where a refusal says what to do instead ("known agents:
        # …"). Printing only the message threw that away, so a wrong agent name
        # left the user with no list to choose from.
        if getattr(exc, "details", None):
            print(f"       {exc.details}", file=sys.stderr)
        return 1
    except ConnectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        print("hint: start the runtime with 'agt daemon' or run 'agt'", file=sys.stderr)
        return 1
    except SystemExit as exc:
        # ``_with_client`` has already printed which socket paths it tried and
        # the hint; ``main``'s contract is an exit *code*, so the status is
        # returned instead of unwinding as an exception.
        code = exc.code
        return code if isinstance(code, int) else 1


if __name__ == "__main__":
    raise SystemExit(main())
