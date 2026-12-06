# PROGRESS

State of work, written on **2026-12-06** at the owner's stop order.
All work — mine and every subagent's — is halted. Every working tree is
committed and clean; nothing is lost.

---

## What was delivered and finished

### ChatGPT subscription sign-in (device code) — **done, verified**

The last full slice. It lets `agt` talk to a paid ChatGPT plan over the
Responses API with no `api_key`, signing in with a device code.

Branch `chatgpt-device-login`, worktree `.sxh-worktrees/agt`:

| commit | what |
|---|---|
| `7525920` | `auth: sign in with a ChatGPT subscription, by device code` |
| `caa0025` | `chatgpt: show a refusal as the answer it is` |
| `38dc02c` | `config: document the chatgpt protocol where the protocol is chosen` |

New, 3,473 lines across 19 files: `src/agt/auth/` (`device`, `credentials`,
`refresh`, `source`, `login`, `http`), `src/agt/providers/chatgpt.py` (the
Responses client, streaming SSE reader, tool calls, usage),
`tools/responses_stub.py` (a scripted endpoint for tests),
`docs/chatgpt-signin.md`, and 77 unit tests.

**Verified, not assumed.** Beyond unit tests it was run end-to-end against a
real daemon: `agt auth` printed `signed in as stub@example.com · plan plus`,
the headless turn answered, the daemon's tool loop ran a `Bash` call and fed
`function_call_output` back on the second request, and the TUI in tmux showed
`chatgpt:gpt-5.1-codex` in the footer and `✻ Brewed for 31s · done 3:15 PM ·
4 tokens` as the closing line. The wire protocol itself was measured against
the live endpoints, not guessed (see `docs/chatgpt-signin.md`).

**Known limits, deliberately:** no revocation on logout (the device flow has
no revoke endpoint), one account at a time, the model catalogue is not
discovered, and only the Codex client id is wired — `dynamic_agent_client`
is refused with `invalid_client`.

### Before that

Wasmer transport work (paused): `40405e1` an opt-in loopback TCP IPC
transport, `b541536` a process-backend abstraction so WASIX can run agents
and shells, `61803df` giving every child the daemon's import path. Branch
`wasmer-transport`.

`docs/wasmer-experiment.md` is written and now linked from the README.

---

## What is in flight, and exactly where it stopped

### Session-spawns-session — **unfinished, checkpointed**

Branch `agent-sessions`, worktree `.sxh-worktrees/agent-sessions`, commit
`09c9e92` (message says WIP checkpoint, on purpose).

The request was: let a session create sessions. The daemon side landed —
`src/agt/sessions/spawn.py` with the full spawner, a `session.spawn` IPC
route, an SDK client method, CLI wiring, a `● Session(...)` transcript row, a
hierarchy depth guard, and the AGENT-01/AGENT-12 matrix rows. 29 new tests
(22 unit, 7 integration), plus updates to hierarchy, tool-result and tool
tests.

**The gate that did not run: the full test suite.** Targeted files all pass
and `ruff` is clean, but the whole-suite run was killed by the stop order. Do
not merge this as-is — run the full suite first.

### The WIP checkpoints

Because the stop order arrived with several worktrees mid-edit, everything
uncommitted was committed as a checkpoint so nothing is silently lost. These
are **not** verified slices; treat each as a place to resume, not a result:

| worktree | commit | contents |
|---|---|---|
| main workspace | `e1f44c5` | activity-summary wording, grapheme-safe truncation, `docs/wasmer-experiment.md`, `docs/claude-cloud-agents.md` |
| `agent-sessions` | `09c9e92` | session spawning (above) |
| `comp12-fuzzy` | `703b7a4` | fuzzy ranking, `/` menu |
| `parity-cmd37-finish` | `a769f53` | CMD-37 skills routes and tests |
| `skills` | `28ddeff` | skills registry, context dialog, summary verbs |
| `trace-gap` | `47702cf` | keybindings, app wiring |
| `trace-row` | `c218397` | formatter tests, traceability row |

`git status` is empty in the main workspace and in every worktree.

---

## Pre-existing test failures, not caused by this work

Six TUI tests were already failing from parallel slices before the
device-code work started. Verified unrelated (`git show 7525920 --
src/agt/cli.py` is 56 insertions, 0 deletions):

- `tests/tui/test_submit_gate.py` — 4 tests
- `tests/tui/test_summary_verbs.py::test_each_part_is_pluralised_on_its_own`
- `tests/tui/test_terminal.py::test_the_launch_path_passes_the_users_display_settings`

Note that the `summary_row` tests overlap directly with the main-workspace
checkpoint in `e1f44c5`, so that commit may well be the source of the
`test_summary_verbs` change of behaviour — check there first when resuming.

---

## Environment notes for whoever picks this up

- Run tests with `uv run --with pytest --with pydantic --with pytest-asyncio
  --with textual --with rich python -m pytest`. A bare `uv run pytest` in a
  fresh worktree fails with `ModuleNotFoundError: pydantic` because the
  worktree's `.venv` is not populated.
- Never `pkill -f "agt daemon"` or `pkill -f responses_stub.py` from inside
  the shell tool: the pattern matches the shell's own command line and kills
  the session. Kill by PID, or use the managed background-process facility.
- A stale `/run/user/*/agt/agt.sock` is the usual cause of "my change isn't
  showing" before a tmux acceptance run.
- The scratch directory `.scratch/` is git-ignored; the session-spawn subagent
  left `.scratch/spawn_smoke.py` there.

## Nothing is running

All subagents stopped. The e2e daemon on `/tmp/agtcg` was killed and its
socket removed, and the stub endpoint is gone. No tmux sessions are open. No
cron jobs were scheduled.
