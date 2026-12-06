# Deploying agt on Wasmer Edge: the findings

This is the *findings* record for running agt's real daemon — sessions, turns,
tools — as a Wasmer Edge app: what was observed on 2026-12-06, on Edge and on
the WASIX Python runtime locally, and why each fix took the shape it did.

**For the step-by-step procedure, read
[wasmer-deployment-guide.md](wasmer-deployment-guide.md) instead.** That guide
is the operating document: it names the deployable files in
`experiments/wasmer-edge/`, gives the commands, and its claims are checked by
`experiments/wasmer-edge/verify_deploy.py`. This page keeps the measured detail
and the reasoning behind the code changes.

The short version: the daemon starts on WASIX — on Edge and locally — and a real
session runs a real provider-backed turn with a working tool call. Auth is a
credential *file* on disk (`AGT_CHATGPT_SESSION`), so a subscription account
signs in inside WASIX instead of only on the host. Persistence across instances
remains the one real gap, described in section 7.

## 1. What was verified

Two runs were made on 2026-12-06. The strictest one is **local WASIX**
(`wasmer run --volume <repo>:/app --net python/python`), which exercises the
repository's own code with no Edge-specific adapter; the Edge app run is kept
because it is the deployment path.

### 1a. Real session and turn, local WASIX

| Check | Result |
| --- | --- |
| Python and platform | `3.13.15`, `sys.platform == "wasix"`, cwd `/` |
| `HOME` / `Path.home()` | unset / `RuntimeError: Could not determine home directory.` |
| Dependencies from `/app/.wasix/site` | `pydantic 2.12.5`, `pydantic_core 2.41.5`, `aiosqlite 0.22.1`, `rich`, `textual 8.2.8+wasix.2` |
| Daemon start, `transport = "tcp"`, port `18913` | listening; token file written |
| `runtime.hello` with the token | authenticated (`protocol_version = 1`) |
| `session.create` with `workspace_path` | session + root agent created, workspace registered |
| `turn.submit` against the live ChatGPT endpoint | completed, `3268` input / `9` output tokens |
| Transcript | `user`, `assistant` = `WASIX-OK`, `turn_summary` |
| Second turn: `Read note.txt` | `tool_use Read` → `tool_result "1\twasix-file-ok"` |
| `runtime.shutdown` | clean (one `server wait_closed timed out` warning) |
| `git` | **absent** (`FileNotFoundError: 'git'`) — handled, see section 5 |

The tool result is the load-bearing line: a tool only runs once the session's
sandbox root resolves, so it proves the workspace registration, the session's
`workspace_id` and the process/IO path all work inside WASIX.

### 1b. Deployed Edge app (`agt-wasix-probe`)

The app in the `bnbchad90-experiments` namespace runs the real runtime from
`src/agt` with a temporary SQLite database, in a child process started by agt's
own process backend. Its one request reported:

| Check | Result |
| --- | --- |
| Python and platform | `3.13.15`, `sys.platform == "wasix"` |
| Unix domain sockets | **absent** (`socket.AF_UNIX` missing) |
| Process backend selected | `thread` |
| Daemon start, `transport = "tcp"`, port `18911` | started; bound `tcp:127.0.0.1:18911` |
| `runtime.hello` over TCP with the token | authenticated |
| Token required by the daemon | yes |
| `session.create` | session created |
| Root agent spawn and registration | `agent_status = running` (the SDK agent logged `started (session=…)`) |
| `turn.submit` | submitted; **failed at the provider call** |
| Provider reachability from Edge | `https://api.anthropic.com/v1/models` answered **401**, i.e. reachable; `example.com` answered 200 |
| `session.shell` (Bash tool path) | `edge-shell-ok`, exit code 0 — ran through the thread backend |
| `runtime.shutdown` | clean |
| Child process start/stop through the backend | exit code 0, output captured on stderr |

Failures that were reproduced and fixed to get there:

1. `start_new_session is not supported on wasix` when spawning the root agent.
2. `ValueError: Pipe transport is for pipes/sockets only` with asyncio pipes.
3. `ModuleNotFoundError: No module named 'agt'` in the spawned agent, because
   the app runs agt from `/app/src` rather than an installed package.
4. `RuntimeError: Could not determine home directory.` when loading
   instructions, skills and agent definitions (no `HOME` on WASIX).
5. `Error: cannot execute git: [Errno 44] No such file or directory: 'git'`
   during `session.create`, because the image ships no git binary.
6. `PersistenceError: Cannot operate on a closed database` during shutdown,
   because process exit handlers write status after termination.

Each is now handled by code in this repository; sections 3 and 5 explain how.

Not verified, and not to be assumed:

- SQLite on the S3-enabled Edge volume, and its single-writer behaviour;
- persistence across app restarts (Edge instances are ephemeral);
- WebSocket ingress, raw public TCP ingress;
- Git operations and worktree creation (there is no git binary on WASIX);
- the TUI (Edge serves HTTP; the TUI needs a terminal).

## 2. What the app needs

**Runtime**: Wasmer's `python/python` package (Python 3.13). It installs WASIX
wheels for `pydantic`, `textual`, `aiosqlite` and `rich`, and the daemon imports
and starts with them.

**Configuration**: TCP transport and a **fixed** loopback port. Port 0 is
refused by the platform and could not be discovered by a client anyway.

```toml
[runtime]
database_path = "/data/agt.db"
socket_path   = "/data/agt.sock"   # unused with tcp, kept for tools that read it
transport     = "tcp"
tcp_host      = "127.0.0.1"
tcp_port      = 18911
log_file      = "/data/agt.log"

[agents]
spawn_timeout = 60.0

[model]
name     = "your-model"
base_url = "https://your-provider.example/v1"
# api_key comes from the environment, never from the image
# A ChatGPT subscription account signs in by file path instead:
# AGT_CHATGPT_SESSION=/app/.wasix/run/chatgpt.json   (see section 6)
```

`tcp_host` is validated to loopback (`127.0.0.1`, `::1`, `localhost`). Do not
try to make the daemon listen publicly: the token is a local boundary, and the
daemon is not a public service. Public clients belong behind a gateway.

**Source layout**: agt's package must be importable in the image. The verified
layout puts it at `/app/src/agt` and relies on `agt.processes.backend` passing
its own import root — and its dependency directory — to every child as
`PYTHONPATH` (section 5).

## 3. The process backend

Every child the daemon starts — agent processes, `Bash`, monitors, `git` — goes
through `agt.processes.backend`:

| Backend | Mechanism | When |
| --- | --- | --- |
| `asyncio` | `asyncio.create_subprocess_exec`, pipes, `start_new_session=True` | default on a normal host |
| `thread` | `subprocess.Popen` (no new session), pipes pumped by daemon threads into `asyncio.StreamReader`s | WASIX, or when asyncio pipes fail |

Selection order: `AGT_PROCESS_BACKEND` if set; otherwise `thread` on WASIX and
`asyncio` everywhere else. If an asyncio spawn fails with the pipe-transport
message, the process switches to `thread` once and logs the reason.

Consequence to know about: a thread-backed child has **no process group of its
own**, so it shares the daemon's. The supervisor therefore refuses `killpg`
unless the backend created a group (`_signal_group`) and warns once:

```
process backend 'thread' has no process groups: termination signals the
direct child only, so a killed command's own children may survive
```

That warning is honest, not decorative: a killed shell's own children may
outlive it on Edge. If a deployment depends on reaping whole command trees, that
capability is currently unavailable on WASIX and must be reported as such.

## 4. Building the app

`app.yaml` (this is the shape that deployed successfully):

```yaml
kind: wasmer.io/App.v0
name: agt-edge
owner: your-namespace
package: .
annotations:
  anybuild.run/config:
    commands:
      start: python main.py
    name: out
    python_cross_platform: wasix_wasm32
    python_extra_index_url: https://python-registry.wasix.org/simple
    python_install_inputs:
    - requirements.txt
    python_main_file: main.py
  anybuild.run/provider: python
  anybuild.run/version: 0.34.0
```

`requirements.txt`:

```
textual>=0.80
rich>=13.7
pydantic>=2.7
aiosqlite>=0.20
```

Two build traps, both hit for real:

- **Do not ship a `pyproject.toml`** in the app directory. The remote builder
  runs `uv sync` and fails on `OSError: License file does not exist: LICENSE`
  for a project without that file. The requirements file is enough.
- The daemon is started by `main.py`, so it must be a long-lived process.
  `wasmer deploy` without `--no-wait` blocks until rollout; `--build-remote` is
  required when the manifest refers to a local package and there is no
  `wasmer.toml`.

Deploy:

```sh
wasmer deploy --non-interactive --no-wait \
  --owner <namespace> --dir . --build-remote
```

Redeploying the same `app.yaml` updates the existing app in place. The verified
app is at `https://agt-wasix-probe.wasmer.app`.

## 5. Things the code does for you

**Transport (`[runtime] transport = "tcp"`).** The daemon binds a fixed
loopback port instead of a Unix socket. On every start it writes a fresh
`secrets.token_urlsafe(32)` to `auth_token_path` (default
`<database dir>/agt-ipc.token`, mode `0600`) and requires that token in
`runtime.hello`. It is compared with `hmac.compare_digest`; a missing token and a
wrong one are refused identically. Clients (`RuntimeClient`, the CLI, the TUI)
read the file. The token never goes into an environment variable, a URL or a
log. A Unix-socket daemon writes no token file and expects none.

**Child environment.** `agt.ipc.endpoint_env` gives every spawned agent
`AGT_IPC_TRANSPORT`, `AGT_IPC_ADDRESS` and `AGT_IPC_TOKEN_PATH` — where the
credential *is*, never what it is.

**Import path.** `agt.processes.backend.child_environment()` adds the daemon's
own package root to `PYTHONPATH`, and every *other* extra `sys.path` entry the
daemon has — so a child finds both `/app/src` and the `--target` directory the
dependencies live in (`/app/.wasix/site`). Entry order is preserved. This is
what turned `No module named 'agt'` into a registering agent.

**No home directory.** WASIX sets no `HOME` and `Path.home()` raises
`RuntimeError: Could not determine home directory.`. `agt.config.paths` resolves
in order: the XDG variable (`XDG_DATA_HOME`, `XDG_CONFIG_HOME`,
`XDG_RUNTIME_DIR`), then the home-relative XDG default (`.local/share`,
`.config`), then a `tempfile` fallback, and exposes `home_or_none()` /
`expand_home()`. Instruction files, skills, memory and agent definitions skip
user-global locations when there is no home instead of aborting the turn, and
`write_memory` falls back to the data directory.

The fallback is spelled **home-relative**, not as the last path component: an
earlier version passed `share`, which resolved a normal host's data directory to
`~/share/agt` and hid every credential written before the change. That is why
the layout is pinned by tests with a home *and* without one — a platform fix that
moves a path on the platform it was not written for is worse than the crash it
fixes.

**Git is optional.** The WASIX image ships no `git`, and `session.create` asks
`GitAdapter.is_repository` only to decide whether to make a worktree.
`is_repository` answers `False` when there is no binary — the session is created
without a worktree instead of failing with
`cannot execute git: [Errno 44] No such file or directory: 'git'`. A command the
user actually asked for (`/diff`, `/status`) still raises `GitError`, because
answering "no changes" there would be a fabricated result. Worktrees are
therefore unavailable on WASIX unless a git binary is supplied in the image.

**Shutdown ordering.** Stopping a process *starts* work: its exit watcher wakes,
records the final status and emits the exit event, all through the database.
`ProcessSupervisor.drain()` settles those watchers and the fire-and-forget
status writes, and `Runtime.shutdown` calls it after `stop_all()` and before
`db.close()`; the measured symptom was
`PersistenceError: Cannot operate on a closed database` plus a
"Task exception was never retrieved" traceback.

**Status.** `runtime.status` reports `endpoint` (`tcp:host:port` or
`unix:path`) so a client can tell what the daemon actually bound.

### Installing the dependencies

PyPI serves no `wasip1`/cp313 `pydantic-core` wheel (checked across all 165
releases), so `pip install pydantic` cannot succeed in this image. Wasmer's own
index does serve one:

```sh
pip install --platform wasix_wasm32 --python-version 3.13 \
  --implementation cp --abi cp313 --only-binary :all: \
  --index-url https://python-registry.wasix.org/simple \
  --target /app/.wasix/site pydantic textual aiosqlite rich
```

`pydantic_core-2.41.5+wasix.2-…-wasix_wasm32.whl` ships
`_pydantic_core.cpython-313-wasm32-wasi.so`, matching the interpreter's
`EXT_SUFFIX`; the `+wasix.1` build is the threads variant. That directory then
has to be on `sys.path` (the daemon's `PYTHONPATH` forwarding hands it to every
child).

## 6. Provider and sign-in configuration

A provider-backed turn now completes on WASIX; what it needs is a reachable
`base_url` and a credential the process can read.

**A ChatGPT subscription account signs in by file path.** Put the credential
file somewhere the daemon can read it (mode `0600`) and name it:

```sh
AGT_CHATGPT_SESSION=/app/.wasix/run/chatgpt.json
```

That is a path, never the token itself: a token in an environment variable leaks
into `/proc`, into a child's environment and into any log that dumps one. The
variable is read by `agt.auth.credentials.session_path()`, so `agt auth`,
`agt models`, the daemon and every spawned child agree on where the account is
(children inherit the environment). Measured: with the variable set, a real turn
inside WASIX completed and the model answered.

Because a WASIX child inherits the parent's environment but `wasmer run -e
KEY=VALUE` failed to start the package at all (`Unable to get metadata`), set the
variable from the parent process (or in the app's `[env]`/`--env-file`), not by
passing `-e` on the CLI.

Model names must not be guessed: the plan-resolved catalogue is read from the
endpoint (it needs `client_version`), and a catalogue that cannot be read leaves
the configured name alone rather than replacing it with a guess. See
[chatgpt-signin.md](chatgpt-signin.md).

**A plain API-key provider** still works the usual way: `base_url` plus a key
from the deployment's environment or secrets mechanism, never in the image or
the repository:

```sh
wasmer deploy ... --env-file production.env   # AGT_MODEL_* / provider key
```

Treat any key placed in an Edge app's environment as readable by that app and by
anyone who can edit the app. Use a scoped key with a spend limit.

**Deterministic first test.** Before wiring a real provider, point `base_url`
at a fixture that returns a fixed assistant message. That separates "the turn
loop works on WASIX" from "the provider is reachable and authorised".

## 7. Storage and lifecycle

The verified probe used a temporary SQLite database and therefore proves
nothing about persistence. Read this before promising durable sessions:

- **Do not assume the Edge volume is a SQLite backend.** Wasmer documents its
  current shared volumes as unsuitable for databases that assume a single
  writer. Test locking and crash recovery on the actual volume before relying
  on it; a local-mount round trip is not evidence.
- **One daemon writer.** `Database` keeps one aiosqlite connection with WAL and
  a process-local write lock. Two instances sharing one database file is not a
  supported configuration.
- **Edge instances are ephemeral.** A turn in flight when an instance stops is
  lost unless the daemon is restarted against storage that survived. `runtime`
  recovery on start re-reads sessions and agents from the database, so a stable
  database is the whole recovery story.
- **PostgreSQL is not implemented.** The provisioned managed PostgreSQL instance
  cannot be used by agt today: it would need repositories, SQL dialect,
  migrations and transaction handling reviewed as a project, not a connection
  string.
- **Workspace files and session state have different needs.** Artefacts belong
  on the volume; the database needs storage with verified locking.

## 8. Serving clients

Edge apps are HTTP-facing. The daemon's IPC is loopback TCP with a token, which
is deliberately not reachable from outside the instance. To serve real clients:

1. Keep the daemon on loopback.
2. Put an authenticated gateway in the same instance (an HTTP/WebSocket handler
   that owns the token file and speaks the NDJSON protocol to `127.0.0.1`).
3. Authorise users at the gateway. Loopback is not a user boundary, and the
   token is a per-runtime secret for local processes, not a login.

Raw public TCP ingress is documented by Wasmer as an alpha API that requires
enablement; it has not been tested here. Do not expose the daemon directly even
if it becomes available.

## 9. Acceptance sequence

Run these in order on the exact image and deployment settings. Each step names
what "pass" means, and no step may be inferred from the previous one.

1. **Transport** — daemon starts with `transport = "tcp"`; a client completes
   `runtime.hello` with the token from the file; a wrong or missing token is
   refused with `UNAUTHORIZED`.
2. **Agent** — `session.create` returns only after the root agent registered;
   the supervisor reports it `running`, and its log line
   `agent … started (session=…)` appears in the captured output.
3. **Turn** — with a deterministic provider fixture, `turn.submit` completes,
   `items.list` shows the assistant item, and a second turn in the same session
   works. Then repeat with the real provider and record usage. **Done locally
   under WASIX** (3268/9 tokens, `WASIX-OK`); still to redo on a deployed Edge
   app with a configured provider.
4. **Tools** — a `Read`/`Bash` call inside the session's resolved workspace root
   returns the file's content (`tool_result "1\twasix-file-ok"`, measured
   locally under WASIX), then a mutating command under `bypassPermissions`.
5. **Lifecycle** — `runtime.shutdown` is clean, with no
   `Cannot operate on a closed database` in the log; a restart against the same
   database lists the earlier session; a mid-turn instance stop is documented as
   lost or recovered, whichever is observed.

The probe that performs 1, 2, 3, 4 and 5 in one run under WASIX is
`experiments/wasix-runtime/probe_runtime.py` (see its README). It is a
diagnostic, not a product: it starts the real runtime in-process over real TCP
IPC and writes only to its scratch directory.

## 10. Known gaps

| Gap | Effect today |
| --- | --- |
| Edge app not re-run since the WASIX fixes | a deployed Edge turn is verified only locally |
| SQLite on the Edge volume untested | persistence across restarts unproven |
| No PostgreSQL backend | cannot use the managed database |
| No process groups on WASIX | a killed command's own children may survive |
| No `git` binary on WASIX | no worktrees; `session.create` proceeds without one |
| No public client path | needs an authenticated in-instance gateway |
| Ephemeral instances | a turn dies with its instance |

None of these is papered over in the code: an unavailable capability is reported
(dimmed in the UI, named in a warning) rather than shown as working. The `git`
case is the clearest example — `is_repository` answers "no repository", while
`/diff` still raises rather than claiming a clean tree.
