# Deploying agt on Wasmer: the guide

This is the operational guide for running agt's real daemon — sessions, turns,
tools — on Wasmer, first locally under WASIX and then as a Wasmer Edge app. It
is written from measured runs, not from platform documentation. Where a check
has not been run, section 9 says so in the gap table rather than implying it
passed.

The files it refers to are real, tracked, and checked by a script:

```
experiments/wasmer-edge/
  app.yaml           the Edge app manifest
  main.py            the app's entry point (prepares WASIX, starts the daemon)
  requirements.txt   the runtime dependencies the image installs
  config.toml        the daemon configuration, validated against AgtConfig
  verify_deploy.py   checks all of the above against the code
  README.md          the short version of this document
```

`uv run python experiments/wasmer-edge/verify_deploy.py` passes 30 checks and
fails loudly when a manifest entry, a config key or a start command stops
matching the code.

---

## 1. What runs, and what was measured

Two things have been verified end to end, and they are different claims:

| Claim | Evidence | Confidence |
| --- | --- | --- |
| A real agt session runs real turns and a real tool call **under WASIX** | `experiments/wasix-runtime/probe_runtime.py`, exit 0, 2026-12-06 | measured |
| ChatGPT-subscription auth works through agt's provider layer | `experiments/wasix-runtime/probe_chatgpt_host.py`, exit 0 | measured |
| The TUI composes a turn and draws the answer | tmux capture in `experiments/wasix-runtime/README.md` | measured |
| A **deployed Edge app** serves turns | Edge probe reached `turn.submit`, failed at the provider call | partial — see §9 |

The WASIX run is the load-bearing one:

```
runtime_started     endpoint=tcp:127.0.0.1:18913
ipc_hello           protocol_version=1
session_created     session_01M96F… root_agent_id=agent_01M96F…
turn_finished       status=completed input_tokens=3268 output_tokens=9
answer              WASIX-OK
item_kinds          [user, assistant, turn_summary, user, tool_use, tool_result, assistant, turn_summary]
tool                tool_use Read
tool                tool_result 1<TAB>wasix-file-ok
runtime_stopped
```

The `tool_result` line is what proves the platform works rather than merely
starts: a tool only runs once the session's sandbox root resolves, so it
exercises workspace registration, the session's `workspace_id`, the process
backend and the file-IO path in one line.

## 2. Before you start: the five WASIX differences

Everything else in this guide follows from these, and each one has already bitten
a run:

1. **No `HOME`.** `Path.home()` raises `RuntimeError: Could not determine home
   directory.` Anything resolving `~` has to be given a directory explicitly.
2. **No `socket.AF_UNIX`.** A unix-socket IPC daemon cannot bind at all. The
   transport must be TCP on loopback.
3. **No process groups.** `start_new_session=True` is refused, so the daemon
   selects the `thread` process backend. A killed command's own children may
   outlive it; that limitation is logged, not hidden.
4. **No `git` binary.** `session.create` proceeds without a worktree; a command
   the user actually asked for (`/diff`, `/status`) still raises rather than
   inventing a clean tree.
5. **An ephemeral filesystem.** Only the mounted volume survives a restart, so
   the database, the log and the IPC token must all live there.

## 3. The quickest real run: local WASIX

This is the fastest way to see a session work on Wasmer's runtime, with no
account with Wasmer required and no deploy.

```sh
# 1. WASIX wheels. PyPI serves no wasip1/cp313 pydantic-core in any release,
#    so the index has to be Wasmer's.
pip install --platform wasix_wasm32 --python-version 3.13 \
  --implementation cp --abi cp313 --only-binary :all: \
  --index-url https://python-registry.wasix.org/simple \
  --target "$PWD/.wasix/site" pydantic textual aiosqlite rich

# 2. A credential. Either convert an existing Codex login, or sign in on the
#    host first (the file is written mode 0600).
uv run python tools/import_codex_login.py   # from ~/.codex/auth.json
#   or:  uv run agt login chatgpt

# 3. Run the probe, mounting the repository at /app.
wasmer run --volume "$PWD:/app" --net python/python -- \
  /app/experiments/wasix-runtime/probe_runtime.py
```

The probe sets `AGT_CHATGPT_SESSION` and `XDG_DATA_HOME` to its own scratch
paths with `os.environ.setdefault`, so a host value is never silently
overridden. The pass condition is a `turn_finished` with
`status="completed"`, non-zero tokens, and a `tool_result` line. Nothing else
counts.

Two invocation traps, both real:

- `--dir .:/app` is deprecated; `--volume .:/app` fails canonicalisation — the
  volume argument needs an **absolute** path.
- `wasmer run -e KEY=VALUE` fails to start the package at all
  (`Unable to get metadata`). Set the variable in the parent process instead;
  a child started in-process inherits it normally.

## 4. The app's own entry point

`experiments/wasmer-edge/main.py` is what runs on Edge, and it is worth running
locally before deploying because it does four ordered things, in the only order
that works:

```sh
AGT_WASIX_ROOT=$PWD AGT_DATA_DIR=/tmp/agt-edge uv run python \
  experiments/wasmer-edge/main.py
```

It prints its own platform report first — that output is the first thing to read
when an Edge app is up but nothing works:

```
agt-wasix platform=wasix python=3.13.15
agt-wasix root=/app site=/app/.wasix/site data=/app/.wasix/data home=no
agt-wasix modules pydantic=yes aiosqlite=yes rich=yes textual=yes
agt-wasix account=present path=/app/.wasix/data/chatgpt.json
```

What each step exists for:

1. **`sys.path`** — dependencies go in *before* `/app/src`, so a vendored wasip1
   wheel beats whatever the runtime image ships for the same import name.
   Without this, the child agents die with `No module named 'agt'`.
2. **`XDG_DATA_HOME` / `XDG_RUNTIME_DIR`** — named at the volume. Nothing else
   makes the sessions outlive the instance.
3. **`AGT_CHATGPT_SESSION`** — the account as a **file path**. A token in an
   environment variable leaks into `/proc`, into every child's environment and
   into any log that dumps one.
4. **`AGT_PROCESS_BACKEND=thread`** — named rather than inferred, so a fallback
   is readable in the log instead of silent.

Every one is a `setdefault`: a value the caller supplies wins, so the same file
runs on a normal host with a different volume layout and is not edited between
environments.

## 5. Building and deploying

Deploy from `experiments/wasmer-edge/`:

```sh
wasmer deploy --non-interactive --no-wait \
  --owner <your-namespace> --dir experiments/wasmer-edge --build-remote
```

Set `owner:` in `app.yaml` to your namespace first, and `name:` to the app you
want. Redeploying the same manifest updates the app in place.

Three build traps, each one hit for real:

- **Ship no `pyproject.toml`.** The remote builder runs `uv sync` when it sees
  one and fails with `OSError: License file does not exist: LICENSE` for a
  project without that file. `requirements.txt` is enough. `verify_deploy.py`
  checks this.
- **`--build-remote` is required** when the manifest's package is a local
  directory and there is no `wasmer.toml`.
- **`wasmer deploy` blocks until rollout** unless you pass `--no-wait`; use
  `wasmer app logs -f <app>` to watch it come up.

The app's only process is the daemon. It must stay in the foreground: an app
whose start command exits is an app that restarts in a loop.

## 6. Configuration

`experiments/wasmer-edge/config.toml` is the whole surface, and every path in it
is on the volume:

```toml
[runtime]
database_path  = "/app/.wasix/data/agt.db"
log_file       = "/app/.wasix/data/agt.log"
transport      = "tcp"
tcp_host       = "127.0.0.1"
tcp_port       = 18911
auth_token_path = "/app/.wasix/data/agt-ipc.token"

[agents]
spawn_timeout = 60.0      # WASIX registration is slower than a host fork

[model]
protocol = "chatgpt"
base_url = "https://chatgpt.com/backend-api/codex"
name     = "gpt-6-luna"   # resolved against the plan's catalogue on first call
max_tokens = 4096
```

Two settings are not preferences:

- **`transport = "tcp"`.** There is no `AF_UNIX` on WASIX; a unix daemon cannot
  bind.
- **A fixed, non-zero `tcp_port`.** Port 0 is refused by the platform, and a
  client that has to discover a random port cannot find the daemon.

`tcp_host` is validated to loopback. Do not try to make the daemon listen
publicly: the bearer token is a local boundary between processes of one
instance, not a login. Public clients belong behind a gateway (§8).

### The token

On every start a TCP daemon writes a fresh `secrets.token_urlsafe(32)` to
`auth_token_path` with mode `0600`, and requires it in `runtime.hello`, compared
with `hmac.compare_digest`. A missing token and a wrong one are refused
identically. Clients (`RuntimeClient`, the CLI, the TUI) read the file. The token
is never in an environment variable, a URL or a log. Agents get only *where it
is*: `AGT_IPC_TRANSPORT`, `AGT_IPC_ADDRESS`, `AGT_IPC_TOKEN_PATH`.

## 7. Auth: a subscription account, by path

A ChatGPT subscription plan needs no `api_key`. The credential is a file, and
the deployment names it:

```sh
AGT_CHATGPT_SESSION=/app/.wasix/data/chatgpt.json
```

- It is a **path, never the token**. `agt.auth.credentials.session_path()` reads
  the variable, so `agt auth`, `agt models`, the daemon and every spawned child
  agree on where the account is.
- Keep it mode `0600` on the volume, and do not commit it.
- Verify it before blaming the platform:

  ```sh
  AGT_CHATGPT_SESSION=/app/.wasix/data/chatgpt.json uv run agt auth
  # signed in as you@example.com · plan plus · access token valid for 14301 min
  ```

- Do not guess model names. `agt models` prints what the plan actually serves,
  with `*` on the effective one; the catalogue is read from the endpoint because
  it needs `client_version`. A catalogue that cannot be read returns `None` and
  leaves the configured name alone.

For a plain API-key provider, keep `protocol` and `base_url` and supply the key
through the deployment's secrets (`--env-file`, or the app's environment
settings). Treat any key in an Edge app's environment as readable by that app and
by anyone who can edit it: use a scoped key with a spend limit.

## 8. Serving clients

Edge apps are HTTP-facing, and the daemon's IPC is loopback TCP with a token. It
is deliberately unreachable from outside its instance. To serve real users:

1. Keep the daemon on loopback.
2. Run an authenticated HTTP/WebSocket handler in the same instance. It owns the
   token file and speaks agt's NDJSON IPC to `127.0.0.1:<port>`.
3. Authorise users at that gateway. Loopback is not a user boundary.

Raw public TCP ingress is documented by Wasmer as an alpha API needing
enablement and has not been tested here. Do not expose the daemon directly even
if it becomes available.

## 9. Acceptance sequence

Run these in order, on the exact image you intend to ship. Each step names what
"pass" means, and no step may be inferred from the one before it.

| # | Check | Pass means | Status |
| --- | --- | --- | --- |
| 1 | Config and manifest | `verify_deploy.py` reports 30/30 | passes |
| 2 | Transport | daemon binds TCP; `runtime.hello` with the token succeeds; a wrong token is refused `UNAUTHORIZED` | measured under WASIX |
| 3 | Session | `session.create` returns after the root agent registered (`agent … started`) | measured under WASIX |
| 4 | Turn | with a deterministic provider fixture, `turn.submit` completes and `items.list` shows the assistant item; then repeat against the real provider and record usage | measured under WASIX (3268/9 tokens) |
| 5 | Tools | `Read`/`Bash` inside the session's resolved root returns content (`1\twasix-file-ok`), then a mutating command under `bypassPermissions` | measured under WASIX |
| 6 | Lifecycle | `runtime.shutdown` is clean, with no `Cannot operate on a closed database`; a restart against the same database lists the earlier session | shutdown measured; restart untested |

`experiments/wasix-runtime/probe_runtime.py` performs 2–6 in one run and prints
a `REPORT {...}` line. It is a diagnostic, not a product: it starts the real
runtime in-process over real TCP IPC and writes only to its scratch directory.

### Gaps, stated plainly

| Gap | Effect today |
| --- | --- |
| A deployed Edge turn against a real provider is not re-verified since the WASIX fixes | a deployed turn is proven only as far as the provider call |
| SQLite on the S3-backed Edge volume is untested | persistence across restarts is unproven; do not promise durable sessions |
| No PostgreSQL backend | the managed database cannot be used by agt today |
| No process groups on WASIX | a killed command's own children may survive |
| No `git` binary | no worktrees; `session.create` proceeds without one |
| No public client path | needs the authenticated in-instance gateway of §8 |
| Ephemeral instances | a turn in flight dies with its instance |

None of this is papered over in the code: an unavailable capability is reported
— dimmed in the UI, named in a warning, or raised — never shown as working. The
`git` case is the clearest: `is_repository` answers "no repository" so a session
can be created, while `/diff` still raises rather than claiming a clean tree.

## 10. Troubleshooting, from the failures actually seen

| Symptom | Cause | Fix |
| --- | --- | --- |
| `No module named 'agt'` in a spawned agent | the daemon's import root is not passed to children | `child_environment()` forwards the package root and every extra `sys.path` entry; the entry point puts the wheels first |
| `RuntimeError: Could not determine home directory.` | no `HOME` on WASIX | set `XDG_DATA_HOME`/`XDG_RUNTIME_DIR` (§4); discovery skips user-global files instead of failing the turn |
| `cannot execute git: [Errno 44]` on `session.create` | no git binary | handled: `is_repository` answers `False`, no worktree, session usable |
| `PersistenceError: Cannot operate on a closed database` at shutdown | exit handlers write status after the database closes | `ProcessSupervisor.drain()` settles them before `db.close()` |
| `start_new_session is not supported on wasix` | asyncio backend | the `thread` backend is selected on WASIX |
| `ValueError: Pipe transport is for pipes/sockets only` | asyncio pipes on WASIX | same: the thread backend |
| `The 'x' model is not supported when using Codex with a ChatGPT account` | a guessed model name | read the catalogue: `agt models`; agt resolves the configured name against the plan |
| The app is up but nothing works | platform difference | read the `agt-wasix …` lines from `main.py` first: they report platform, paths, imports and whether the account was found |
| A stale daemon answers with an old build | a socket/token from a previous run | kill the daemon **by PID** (`pkill -f "agt daemon"` matches the caller's own command line and kills the shell) and delete the stale token file |

## 11. Reference

- [`docs/wasmer-experiment.md`](wasmer-experiment.md) — the findings in prose,
  including each blocker and the fix that came out of it.
- [`docs/chatgpt-signin.md`](chatgpt-signin.md) — the device-code flow, the wire
  protocol, and why the credential is a file.
- [`experiments/wasix-runtime/README.md`](../experiments/wasix-runtime/README.md)
  — the probe, its measured output, and the TUI acceptance capture.
- [`experiments/wasmer-edge/README.md`](../experiments/wasmer-edge/README.md) —
  the deployable files and how to check them.
