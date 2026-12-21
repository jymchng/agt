<p align="center">
  <img src="brand/agt-mark.svg" alt="agt" width="112" height="112">
</p>

<h1 align="center">agt</h1>

<p align="center">
  <a href="https://github.com/example/agt/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/example/agt/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/example/agt/releases"><img alt="Version" src="https://img.shields.io/badge/version-0.1.1-bb9af7"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.14.5%2B-7aa2f7">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-9ece6a"></a>
  <a href="docs/tui-style-guide.md"><img alt="TUI: Textual" src="https://img.shields.io/badge/TUI-Textual-7dcfff"></a>
  <a href="https://docs.astral.sh/ruff/"><img alt="Lint: ruff" src="https://img.shields.io/badge/lint-ruff-e0af68"></a>
</p>

Autonomous coding-agent runtime and multi-session terminal UI, implemented
entirely in Python.

agt is both the agent runtime and its terminal control center: a durable
multi-session runtime (sessions, agents, processes, MPMC messaging,
persistence, workspaces, permissions) plus a polished Textual interface that
attaches to it over Unix Domain Sockets. Closing the TUI never stops your
agents; the runtime keeps running in the background.

## Features

- Multiple concurrent sessions with independent root agents
- Recursively nested subagents (configurable depth and concurrency)
- Independent agent processes with supervision and automatic recovery
- Built-in MPMC message broker over Unix Domain Sockets (queues,
  competing consumers, pub/sub, broadcast, request/response, durable
  delivery with ACK/NACK, retries, dead-letter queues, backpressure)
- Durable event history with replay and filtering
- Per-agent isolated Git worktrees within shared project workspaces
- Runtime-enforced permissions with allow/deny/ask policies
- Structured tool execution with streaming events
- A model picker (`Alt+P`, `/model`) and per-session effort levels that apply
  from the next model request, even mid-turn
- Multi-client TUI attachment (`agt` in several terminals, same runtime)
- Language-neutral agent protocol + Python SDK

## Install

Requires Python 3.14.5+ (the floor CinderX supports).

```bash
uv pip install -e ".[dev]"     # from a checkout
```

### Run it from a checkout (`uv run`, not `uvx`)

```bash
uv run agt          # this checkout: resolves src/agt through the project venv
uvx agt             # NOT this project — see below
```

`uvx` runs a **published package by name**, and the name `agt` on PyPI belongs to
an unrelated project (`agt` 0.6.4, "Modular composable chatbot development",
`github.com/ConversationalComponents/agent`). `uvx agt` therefore installs and
runs *that* package, which fails on import with a pydantic `OneTurnFollowup`
validation error. There is no way to fix that from this repo; use `uv run agt`
or `uvx --from . agt` to run this checkout.

`uv run agt` never touches the published package: it resolves the `agt` console
script from this project's own environment. Verify with
`uv run python -c "import agt; print(agt.__file__)"` — it must print a path under
`src/agt/`.

## Quickstart

```bash
agt                 # start a daemon if none is running, then open the TUI
agt daemon          # run the runtime standalone
agt attach          # attach another TUI to the same runtime
agt status          # inspect the runtime from any terminal
```

Run one prompt without the TUI, and pick the conversation back up later:

```bash
agt "explain the retry logic in broker/"   # same as: agt -p "<prompt>"
agt -c "and what about the backoff?"       # continue the latest session here
agt -r auth "add a test for it"            # resume a session by name or id
agt -p "summarise README" --output-format json
```

`-c`/`--continue` is scoped to the working directory, so it never resumes
another project's conversation; `-r`/`--resume` takes an id, a name or an id
prefix and refuses to guess when the match is ambiguous. Neither ever starts a
new session in place of the one you asked for.

Create a session from the CLI and watch it in the TUI:

```bash
agt sessions create --name auth --workspace ~/code/myproject \
                    --prompt "Explore the authentication module"
agt sessions list
```

Send messages to an agent directly:

```bash
agt agents list
# messages go through the same broker the agents use:
# @backend-agent Implement refresh token support   (from the Session page composer)
```

Stop the runtime (asks for confirmation when agents are active):

```bash
agt stop --yes
```

## Configuration

`~/.config/agt/config.toml` (see `agt config` for the effective file):

```toml
[runtime]
socket_path = "~/.local/share/agt/agt.sock"
database_path = "~/.local/share/agt/agt.db"
heartbeat_interval = 10
reconnect = true

[broker]
max_message_size = 1048576
default_visibility_timeout = 30
max_retries = 5
default_queue_capacity = 1000

[permissions]
shell = "ask"
file_write = "ask"
file_delete = "deny"
network = "ask"
git = "allow"
agent_spawn = "allow"
workspace_modify = "ask"
external = "ask"

[agents]
max_concurrent_agents = 20
max_hierarchy_depth = 10
default_restart_policy = "on_failure"

[workspaces]
default_isolated_worktrees = true
cleanup_completed_worktrees = false

[ui]
theme = "dark"
default_page = "home"
show_timestamps = true
tool_output_verbosity = "compact"

[model]
base_url = "http://localhost:4000"   # any OpenAI-compatible endpoint
name = "gpt-6-luna"                  # the model a new session starts with
available = ["gpt-6-luna", "opus-lite"]   # what `/model` may switch to
# context_window = 200000
# input_price = 4.0                  # USD per million tokens; stays "unpriced" when omitted
# output_price = 20.0
```

`/model` (or the `Alt+P` picker) switches at run time: Enter saves the pick as
the default for new sessions, `s` applies it to this session only, and the
change lands on the next model request even mid-turn. `/effort <level>` (or the
picker's `←`/`→` bar) sets the session's effort level; it is realised as the
request's extended-thinking budget, because neither wire protocol carries an
`effort` parameter. Both are stored by the daemon, never by editing this file.

## Writing an agent

Agents are independent OS processes speaking the public protocol — they do
not need agt's internals. In Python, use the SDK:

```python
import asyncio
from agt.agents.sdk import AgentClient

async def main():
    client = AgentClient()
    client.on_message("user_message", handle)
    await client.start()
    await client.run_forever()

async def handle(client, payload):
    await client.progress("thinking...")
    await client.complete("all done")

asyncio.run(main())
```

The deterministic reference agent is available at
`python -m agt.examples.echo_agent` and is used as the default agent
command for new sessions.

## Documentation

- [docs/architecture.md](docs/architecture.md) — components and boundaries
- [docs/headless-cli.md](docs/headless-cli.md) — headless prompts, sessions, and a tested workspace example
- [docs/wasmer-experiment.md](docs/wasmer-experiment.md) — Wasmer packages and runtime feasibility checks
- [docs/wasmer-deployment-guide.md](docs/wasmer-deployment-guide.md) — the step-by-step guide to deploying the daemon, sessions and turns on Wasmer Edge (checked by `experiments/wasmer-edge/verify_deploy.py`)
- [docs/wasmer-deployment.md](docs/wasmer-deployment.md) — the findings behind that guide: what was measured, and why each fix took its shape
- [docs/chatgpt-signin.md](docs/chatgpt-signin.md) — signing in with a ChatGPT subscription instead of an API key
- [docs/ipc-protocol.md](docs/ipc-protocol.md) — wire protocol reference
- [docs/broker.md](docs/broker.md) — MPMC broker semantics
- [docs/agent-sdk.md](docs/agent-sdk.md) — building agents
- [docs/persistence.md](docs/persistence.md) — database schema
- [docs/keyboard-shortcuts.md](docs/keyboard-shortcuts.md) — TUI keys

## Development

```bash
nox -s tests        # pytest with the >90% coverage gate
nox -s tests-fast   # pytest without the gate
nox -s lint         # ruff
```

### Test suite and coverage status (v0.1.0)

The suite ships 246 tests across units, broker integration over real Unix
sockets, process supervision against real subprocesses, runtime end-to-end
flows, daemon/CLI process tests and Textual pilot tests — all passing.

Measured coverage for this release is **78%** (branch coverage enabled;
`pytest --cov=src/agt` over the full suite). The PRD requires >90%, and CI
enforces that gate (`--cov-fail-under=90` in the `test` job), so the coverage
job currently fails by design until the remaining gaps are closed. The largest
uncovered areas are TUI page interaction internals (`transcript.py` 37%,
`approvals.py` 51%, `workspace.py` 57%), some supervisor/monitor branches and
the daemon's signal-driven paths. Contributions narrowing those are very
welcome; the tests must not be weakened or excluded to reach the target.

## License

MIT — see [LICENSE](LICENSE).
