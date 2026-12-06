# Deploying agt on Wasmer Edge

This is the operating guide for running agt's real daemon — sessions, turns,
tools — as a Wasmer Edge app. It is written from what was **actually observed**
on Edge on 2026-12-06, not from what the platform claims. Where a check has not
been run, it says so.

The short version: the daemon now starts on Edge, authenticates a client over
TCP, creates a session whose root agent registers, runs the `Bash` tool, and
shuts down cleanly. A provider-backed turn reaches the provider layer and fails
only if no reachable provider is configured. Persistence across instances and
provider configuration on Edge are the two remaining gaps, both described below.

## 1. What was verified on Edge

The `agt-wasix-probe` app in the `bnbchad90-experiments` namespace runs the real
runtime from `src/agt` with a temporary SQLite database, in a child process
started by agt's own process backend. Its one request reported:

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

Each is now handled by code in this repository; sections 3 and 5 explain how.

Not verified on Edge, and not to be assumed:

- provider-backed turn end to end (no Edge-configured provider in the probe);
- SQLite on the S3-enabled Edge volume, and its single-writer behaviour;
- persistence across app restarts (Edge instances are ephemeral);
- WebSocket ingress, raw public TCP ingress;
- Git operations and worktree creation;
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
```

`tcp_host` is validated to loopback (`127.0.0.1`, `::1`, `localhost`). Do not
try to make the daemon listen publicly: the token is a local boundary, and the
daemon is not a public service. Public clients belong behind a gateway.

**Source layout**: agt's package must be importable in the image. The verified
layout puts it at `/app/src/agt` and relies on `agt.processes.backend` passing
its own import root to every child as `PYTHONPATH` (section 5).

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
own package root to `PYTHONPATH`, without duplicating an entry already there.
This is what turned `No module named 'agt'` into a registering agent.

**Status.** `runtime.status` reports `endpoint` (`tcp:host:port` or
`unix:path`) so a client can tell what the daemon actually bound.

## 6. Provider configuration

The probe's turn failed with:

```
request to http://localhost:4000/v1/messages failed:
<urlopen error [Errno 14] Connection refused>
```

That is a *configuration* result, not a transport failure: the turn reached the
provider layer. Egress works from Edge (`api.anthropic.com` answered 401), so a
reachable `base_url` plus a credential should complete a turn. Set them through
the deployment's environment or a secrets mechanism, never in the image or the
repository:

```sh
wasmer deploy ... --env-file production.env   # AGT_MODEL_* / provider key
```

Treat any key placed in an Edge app's environment as readable by that app and by
anyone who can edit the app. Use a scoped key with a spend limit.

**Deterministic first test.** Before wiring a real provider, point `base_url`
at a fixture that returns a fixed assistant message. That separates "the turn
loop works on Edge" from "the provider is reachable and authorised", which is
exactly the distinction the probe could not make.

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
   works. Then repeat with the real provider and record usage.
4. **Tools** — `session.shell` runs a read-only command, then a mutating one
   under `bypassPermissions`; a file written by `Bash` is readable afterwards.
5. **Lifecycle** — `runtime.shutdown` is clean; a restart against the same
   database lists the earlier session; a mid-turn instance stop is documented
   as lost or recovered, whichever is observed.

The probe in `/tmp/agt-wasix-probe` (source in this repository's history for
this branch) performs 1, 2, 4 and 5 in one request. It is a diagnostic, not a
product: it starts the runtime inside one process, writes nothing permanently,
and reports failures verbatim.

## 10. Known gaps

| Gap | Effect today |
| --- | --- |
| No Edge provider configured | `turn.submit` fails at the provider call |
| SQLite on the Edge volume untested | persistence across restarts unproven |
| No PostgreSQL backend | cannot use the managed database |
| No process groups on WASIX | a killed command's own children may survive |
| No public client path | needs an authenticated in-instance gateway |
| Ephemeral instances | a turn dies with its instance |

None of these is papered over in the code: an unavailable capability is reported
(dimmed in the UI, named in a warning) rather than shown as working.
