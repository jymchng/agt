# PROGRESS

State of work, written on **2026-12-06**.

---

## The two goals, and where they stand

### 1. ChatGPT subscription sign-in — **done, verified**

`agt` talks to a paid ChatGPT plan over the Codex Responses API with no
`api_key`, signing in by device code, and the credential is a **file path**
(`AGT_CHATGPT_SESSION`), never a token in an environment variable.

Verified on 2026-12-06, three independent gates, each with its transcript:

| Gate | Evidence |
|---|---|
| Host provider probe | `experiments/wasix-runtime/probe_chatgpt_host.py` exit 0: plan catalogue read (8 models), turn answered `LIVE-HOST-OK` (31/9 tokens), `Read` tool call returned `1\tprobe-file-content` |
| Real TUI in tmux | `❯ hi` → `● Hi! What can I help you with?` → `✻ Baked for 2s · done 9:24 PM · 13 tokens`; then a tool call refused outside the workspace and read a file inside it |
| Inside a WASIX session | `AGT_CHATGPT_SESSION` credential read by the daemon, live turn completed with `WASIX-OK` |

The wire protocol was measured against the live endpoints, not guessed. The
model catalogue is **discovered from the account** (it needs `client_version`);
a catalogue that cannot be read returns `None` and the configured name is kept,
so an outage never rewrites a correct config. `agt models` prints what the plan
serves with `*` on the effective one.

**Known limits, deliberately:** no revocation on logout (the device flow has no
revoke endpoint), one account at a time, and only the Codex client id is wired —
`dynamic_agent_client` is refused with `invalid_client`.

`docs/chatgpt-signin.md` is the reference; `tools/import_codex_login.py`
converts an existing `~/.codex/auth.json`.

### 2. agt sessions on Wasmer — **done and verified under WASIX**

A real session runs real turns on Wasmer's WASIX Python runtime
(`wasmer run --volume <repo>:/app --net python/python`), using the repository's
own code: `Runtime`, the TCP IPC server, `session.create`, `turn.submit`, the
in-daemon turn engine, the provider layer and the tool loop.

`experiments/wasix-runtime/probe_runtime.py`, measured 2026-12-06:

```
runtime_started     endpoint=tcp:127.0.0.1:18913
ipc_hello           protocol_version=1
session_created     session_… root_agent_id=agent_…
turn_finished       status=completed input_tokens=3268 output_tokens=9
answer              WASIX-OK
second_turn_finished status=completed
tool                tool_use Read
tool                tool_result "1\twasix-file-ok"
runtime_stopped
```

The tool result is the load-bearing line: a tool only runs once the session's
sandbox root resolves, so it proves the workspace registration, the session's
`workspace_id` and the process/IO path all work inside WASIX.

Four blockers were hit at runtime and fixed at their cause:

| Failure | Fix |
|---|---|
| `No module named 'agt'` in a spawned child | `package_path_env()` forwards agt's root and every extra `sys.path` entry |
| `Could not determine home directory.` | `config/paths.py` resolves XDG → home → temp; discovery skips user-global files instead of failing a turn |
| `cannot execute git: [Errno 44]` on `session.create` | git is an optional capability: `is_repository` answers `False` (no worktree, session usable) while `/diff` still raises |
| `Cannot operate on a closed database` at shutdown | `ProcessSupervisor.drain()` settles exit watchers and status writes before `db.close()` |

The deployment itself is now files rather than prose. `experiments/wasmer-edge/`
holds the Edge app — `app.yaml`, `main.py` (the entry point that answers the five
WASIX differences in order), `requirements.txt`, `config.toml` — and
`verify_deploy.py`, which checks them against the code: the config through the
real `AgtConfig`, the transport against what WASIX can bind, every written path
under the volume, and that the entry point does not import `agt` before
`prepare()` puts it on `sys.path`. 30 checks, run as a test by
`tests/unit/test_wasmer_deployment.py` so the guide cannot rot.

- `docs/wasmer-deployment-guide.md` — the procedure (commands, files, acceptance
  sequence, troubleshooting from the failures actually seen).
- `docs/wasmer-deployment.md` — the findings, and why each fix took its shape.
- `docs/wasmer-experiment.md` — the feasibility record.

**One regression this work caused, and the fix:** giving the shared path helper
`share` instead of `.local/share` resolved the data directory to `~/share/agt`,
so credentials written earlier became invisible and `agt auth` said "not signed
in". Caught by the host probe asserting the account loads *before* it asserts
anything about a turn; fixed in `aee1723` and pinned by
`tests/unit/test_no_home_directory.py` in both directions.

---

## The test suite: measured green, and no longer destructive

Measured end to end on 2026-12-06 with nothing else running:

```
2568 collected, 2553 passed, 7 skipped, 0 failed — 29m36s (8 cores)
```

Getting to zero was a mix of real bugs and stale tests, and they are worth
separating because only the first group was ever going to be found by running
the suite:

| Failure | What it was |
| --- | --- |
| 4 in `test_codex_models.py` | tests that only passed on a machine with a real ChatGPT login; now a stub credential |
| 2 in `test_hub.py` | **real bug**: `fit_or_ellipsis` called `Text(text).divide` as an iterator; it is a method, so every over-long hub row raised `TypeError`. Now `rich.cells.split_graphemes`, which keeps combining accents attached to their base letter |
| 4 in `test_submit_gate.py` | **real bug**: `SessionPage._deliver` recorded the prompt on `self.composer`, and `query_one` raises `NoMatches` on a page that is not mounted — so submit died on a composer lookup. The `composer` property now answers `None` pre-mount |
| 4 wording assertions | stale since `deb2398` changed the summary to `Ran 1 command.` with the thought span last; `test_summary_verbs.py` already pinned the new format |
| 1 in `test_terminal.py` | a closed set of launch keys left behind by `endpoint`, `spell_check` and `checker`, which the launcher passes |

## Test isolation: a real credential was deleted, and it is fixed

The full suite ran `agt.auth.login.logout()` without an `XDG_DATA_HOME`
override, so it resolved `session_path()` to the live
`~/.local/share/agt/chatgpt.json` and unlinked it. Measured and reproduced: the
same call, with the sandbox override removed, deletes the file. The live
database and log were reachable the same way.

Two fixes, both pinned by tests:

- `tests/conftest.py` now has an autouse `_never_touch_the_real_data_directory`
  that puts `HOME`, `XDG_DATA_HOME`, `XDG_CONFIG_HOME` and `XDG_RUNTIME_DIR` in
  one temporary directory **laid out like a real machine** (`HOME/.local/share`
  *is* `XDG_DATA_HOME`, so `data_dir()` and `~` agree as they do outside a test).
- `tests/unit/test_data_dir_isolation.py` asserts every default path resolves
  inside the sandbox, and that `logout()` called the way the bug called it
  leaves the live file byte-for-byte identical. The real home is found through
  the passwd entry, since `HOME` is sandboxed while the test runs.

Four tests in `tests/unit/test_codex_models.py` also depended on a real login —
they passed only on a machine where someone had signed in. They now use a stub
credential; the assertion is about the model catalogue, not authentication.

---

## What is deliberately not done

**On Wasmer Edge:** the local WASIX run is not a deployed Edge app. Still
unverified there: SQLite on the S3 volume, persistence across restarts (Edge
instances are ephemeral), raw public TCP ingress, Git operations (no git binary
in the image — worktrees are unavailable), and the TUI (Edge serves HTTP; a WASIX
run has no terminal control). A deployed Edge turn needs a reachable provider
configured in the app; the local run needed only a credential path.

**Elsewhere in the repo, unchanged by this work:**

- Session-spawns-session (branch `agent-sessions`, commit `09c9e92`) is
  checkpointed, not merged: targeted tests and `ruff` pass but the full suite
  has not been run on it.
- Six TUI tests were failing from parallel slices before the device-code work
  (4 in `tests/tui/test_submit_gate.py`, plus one each in `test_summary_verbs.py`
  and `test_terminal.py`). The `summary_row` ones overlap the main-workspace
  checkpoint `e1f44c5` — check there first.

---

## Environment notes for whoever picks this up

- The full suite takes **~30 minutes**, not the ~9 minutes this file claimed.
  Measured end to end on 2026-12-06 (8 cores, nothing else running): 2568
  collected, 2553 passed, 7 skipped, **0 failed, in 29m36s**. Budget 45 minutes;
  a slow TUI file is not a hang. **Run it alone.**
  Starting it and then driving the TUI in tmux or running the WASIX probe
  concurrently makes `test_session_page_composer_submit_sends_message` hang in a
  spawn timeout; the symptom is a suite stuck at 2% with `ep_poll` in
  `/proc/<pid>/stack`. Kill the hung tree by PID (including stray
  `agt.examples.echo_agent` children) and re-run with nothing else going.
- Never `pkill -f "agt daemon"` or `pkill -f responses_stub.py` from inside the
  shell tool: the pattern matches the shell's own command line and kills the
  session. Kill by PID.
- A stale `/run/user/*/agt/agt.sock` is the usual cause of "my change isn't
  showing" before a tmux acceptance run.
- **tmux is for `agt` only** — `tmux send-keys` to type, `tmux capture-pane -p`
  to read the screen back, daemon killed by PID afterwards.
- `.wasix/` is git-ignored: it holds a live credential and ~500 MB of build
  scratch. The probes live in `experiments/wasix-runtime/` and are tracked.
- WASIX wheels come from `https://python-registry.wasix.org/simple`, not PyPI
  (PyPI has no `wasip1`/cp313 `pydantic-core` in any release).

## Nothing is running

No daemons, tmux sessions, subagents or cron jobs were left behind. The
subagents started during this work to audit the docs and hunt for remaining
no-`HOME` crash sites were cancelled by the owner before reporting; neither had
write access, so nothing from them is in the tree.
