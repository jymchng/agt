# Wasmer feasibility experiment

On 2026-12-06, we examined whether agt's daemon and tools could run under
Wasmer/WASIX, with persistent workspace storage and a WebSocket gateway.
This is a feasibility check, not an agt deployment.

## Candidate packages

Wasmer's `python/python` supplies Python 3.13, which meets agt's Python 3.12+
requirement. Its newer build supports dynamic linking, relevant to Pydantic's
native extension. Candidate shell packages include `wasmer/bash`,
`wasmer/coreutils`, `wasmer/grep`, `wasmer/sed`, `wasmer/findutils`,
`wasmer/ripgrep`, `wasmer/fd`, and `curl/curl`. `wasmer/edgejs` is a candidate
runtime for a TypeScript gateway. agt's Read, Write, Edit, Glob, and Grep are
implemented in Python; shell utilities are for commands run through Bash.
Git and its worktree functionality still need a compatible executable and
testing. Wasmer's [Pi package](https://wasmer.io/wasmer/pi) is an example of
combining coding-agent command-line dependencies.

## Resources

Wasmer namespace `bnbchad90-experiments` has the display name `Experiments`;
the globally unique name `experiments` was unavailable. The
[`agt-experiment` app](https://wasmer.io/apps/bnbchad90-experiments/agt-experiment)
uses `wasmer/hello` as a placeholder, not agt. It has a `workspace` volume
mounted at `/data`, with S3 access enabled, and a managed PostgreSQL database.
The resources remain provisioned. Credentials are available through Wasmer's
CLI and are not recorded here.

agt currently uses SQLite, not PostgreSQL; using the provisioned PostgreSQL
database would require a persistence backend change. SQLite is useful for
local experiments, but Wasmer's [volume documentation](https://docs.wasmer.io/edge/learn/volumes/)
says its current shared volumes are not well suited to databases requiring a
single writer. A SQLite round trip on a local mount is not evidence that SQLite
locking or crash recovery works on an Edge volume.

## Local CLI checks

Using Wasmer CLI 7.5.0 and `wasmer run python/python` (reported Python
3.13.15), we observed:

| Check | Result |
| --- | --- |
| In-memory SQLite create, insert, select | Passed. |
| SQLite file in a host-mounted directory, read by a second invocation | Passed. This was a local mount, not the provisioned Edge volume. |
| Python subprocess running Python | Passed. |
| Shell subprocess with `--use wasmer/bash` | Passed: `printf shell-ok` returned successfully. |
| Unix-domain sockets | `socket.AF_UNIX` was absent. agt currently uses `asyncio.start_unix_server` and `open_unix_connection` for IPC, so this Python build cannot run its IPC unchanged. |
| Import agt dependencies in the stock Python package | `pydantic` was not installed. Installation and native-extension compatibility were not tested. |

### Loopback TCP follow-up

With Wasmer CLI 7.5.0, `python/python` 3.13.15, and `--net`, an asyncio
server bound to `127.0.0.1` and exchanged a newline-delimited JSON
`runtime.hello`-shaped request and correlated response with an asyncio client.
This succeeded both within one process and across two independently launched
local Wasmer processes. The test used a minimal mock server, not agt's real
protocol implementation or a deployed Edge app.

An attempted cross-process test using `asyncio.create_subprocess_exec` with
stdout and stderr pipes failed with `ValueError: Pipe transport is for
pipes/sockets only`. The earlier successful subprocess checks used synchronous
`subprocess.run`; they do not establish that agt's asynchronous subprocess
supervision works in WASIX. The independent-process TCP check used a host-side
controller to launch both Wasmer processes instead.

### Deployed Wasmer Edge follow-up

On 2026-12-06, a separate `agt-tcp-probe` HTTP app was deployed in the
Experiments namespace using Wasmer's Python 3.13 build. A request to the
deployed app ran an asyncio TCP client and a mock server in the same process.
Binding `127.0.0.1:0` failed with `OSError: [Errno 58] not supported`, while
binding the fixed address `127.0.0.1:18901` succeeded and exchanged the
newline-delimited request and correlated response. The app reported Python
3.13.15 and no `socket.AF_UNIX`.

The deployed probe also reproduced the async subprocess-pipe failure:
`ValueError: Pipe transport is for pipes/sockets only`. This is a separate gap
for agt's process supervision. The TCP result is limited to one process: it
does not establish cross-process connectivity on Edge, availability of a
particular fixed port under concurrency, or compatibility with agt's actual
daemon and authentication. The diagnostic app remains deployed at
https://agt-tcp-probe.wasmer.app.

### Real daemon and session attempt

A separate Wasmer Edge app, `agt-real-probe`, deployed a temporary copy of the
actual agt sources and dependencies. Its diagnostic HTTP handler starts the
real `Runtime` in-process with a temporary SQLite database, using an
experiment-only fixed-port TCP replacement for `IPCServer.start` and a matching
adapter for `RuntimeClient.connect`. This adapter has no TCP authentication and
is only a local diagnostic, not a production transport.

The real runtime started, and the real client completed `runtime.hello` over
loopback TCP. `session.create` then failed while starting the root agent:
`start_new_session is not supported on wasix`. After changing that flag only
in the temporary experiment copy, the same request failed with `cannot spawn
agent process: Pipe transport is for pipes/sockets only`. Daemon shutdown also
exceeded the probe's five-second timeout after these failures. No usable session
or model turn was created; a session database row alone would not demonstrate a
working agent. The repository's daemon and process supervisor were not changed.

Wasmer's build installed WASIX-compatible Pydantic and Textual wheels plus
aiosqlite and Rich; the real daemon imports and startup succeeded with those
dependencies. Further work needs a WASIX-compatible supervised process and
agent connection path, in addition to TCP transport, and must verify cleanup,
actual session creation, and a complete model turn. The diagnostic app remains
deployed at https://agt-real-probe.wasmer.app; each request reruns the probe with
an ephemeral database.

Wasmer's [Edge product page](https://wasmer.io/products/edge) advertises
incoming TCP, while its [deployment-mode documentation](https://docs.wasmer.io/edge/learn/deployment-modes/)
describes the TCP/UDP application API as alpha and asks users to contact
Wasmer for access; its [Edge introduction](https://docs.wasmer.io/edge/) also
says to request TCP/UDP enablement. These sources do not establish whether
this account has public TCP ingress enabled or how to configure it. Our
experiment tested a private loopback connection inside an HTTP app, not
incoming TCP through Wasmer's gateway. Public ingress, WebSockets, and
cross-instance networking require separate tests; the product claim does not
contradict the fixed-port loopback result or the process-supervision failures.

An external raw TCP check against the existing HTTP probe sent an NDJSON frame
to its hostname. Port 80 returned an HTTP 400 response from the gateway, port
443 closed the plaintext connection without a response, and port 18901 refused
the connection. The app's deployed configuration exposes `web_gateway`, not a
raw TCP ingress. These results test the existing HTTP deployment only; they do
not establish what an enabled TCP/UDP deployment can do. CLI 7.5.0 exposed no
TCP deployment option in `wasmer app create` or `wasmer deploy` help, and the
deployment-mode documentation says the TCP/UDP API requires access from Wasmer.

The Edge volume was listed with S3 enabled, and the managed PostgreSQL database
was listed by Wasmer. We did not test S3 reads or writes, database connections,
WebSockets, Git, model-provider networking, the full agt daemon, or persistence
across Edge app restarts. Wasmer Edge app instances are documented as ephemeral;
long-running turns and reconnects therefore need a lifecycle design as well as
the IPC change. See [Wasmer Edge apps](https://docs.wasmer.io/edge/learn/apps/).

## Recommendations

1. **Keep the daemon on a persistent Linux host for the first integration.**
   Put an authenticated TypeScript WebSocket gateway in front of it and use
   the existing daemon IPC to create sessions, submit turns, stream events,
   and handle permission requests. Keep the IPC socket private. This gives the
   gateway a working backend while the WASIX issues are investigated.
2. **Add an IPC transport suitable for WASIX before moving the daemon.** The
   tested Python package lacks Unix-domain sockets. Local loopback TCP and a
   fixed-port, same-process Edge exchange passed; evaluate this transport, or an
   in-process transport, preserving the existing framing, authentication, and
   authorization boundaries. Verify that the gateway and daemon can communicate
   in the same deployed environment; do not expose an unauthenticated daemon
   endpoint publicly.
3. **Separate workspace files from live session state.** Use the provisioned
   S3-enabled volume for workspace artifacts after testing file operations and
   Git behavior. Keep the SQLite database on storage with verified locking and
   durability and one active writer. For an autoscaled Edge deployment, assess
   a PostgreSQL persistence backend using the provisioned managed database;
   agt does not currently have one. S3 access does not make the volume a
   suitable SQLite database backend by itself.
4. **Build a small reproducible WASIX compatibility test before packaging the
   full app.** Install agt's pinned dependencies, verify native imports and
   SQLite, run the chosen IPC transport, exercise Bash and the required Git
   operations, and make a real outbound provider request. Follow with an agt
   turn that writes and reads a workspace file. Test the exact runtime and
   package versions intended for deployment.
5. **Test Edge lifecycle and client recovery explicitly.** Confirm volume and
   database access, WebSocket upgrade and reconnect behavior, and what happens
   to an active turn when an app instance stops. The daemon currently expects
   to remain running independently of its clients; ephemeral app instances need
   an explicit recovery or persistent-worker strategy before production use.

Do not treat the placeholder app, a local SQLite round trip, or package
availability as proof that the full agent runs on Wasmer Edge.

## Code-based implementation recommendations

The following plan follows the existing runtime rather than assuming a session
is just a database row. The intended first milestone is a real session and
provider-backed turn on Edge, with limitations reported explicitly.

### 1. Define and secure the transport

Introduce a transport configuration shared by `IPCServer`, `RuntimeClient`,
the CLI, and `AgentClient` ([server](../src/agt/ipc/server.py),
[client](../src/agt/ipc/client.py), [SDK](../src/agt/agents/sdk/client.py)).
Keep Unix sockets as the default. Add an explicitly selected TCP endpoint with
a configurable fixed loopback port for WASIX; propagate the endpoint to child
agents instead of relying solely on `AGT_SOCKET_PATH` in
[`AgentOrchestrator._build_spec`](../src/agt/agents/orchestrator.py).

TCP must have explicit authentication **before** it is usable outside a
controlled test. The current hello handshake accepts CLI/TUI client kinds and
agent registration checks supervisor records; local identity also relies on
Unix peer credentials when available
([authentication](../src/agt/ipc/authentication.py)). TCP does not supply
equivalent Unix peer credentials. Use a protected per-runtime credential for
clients and a separate, short-lived, per-process credential for agent
registration, scoped to the expected instance. Do not send secrets to the
browser or put them in URLs or logs. Design remote access through an
authenticated gateway; loopback alone is not a user authorization boundary.

Test framing, concurrent requests, connection loss, invalid credentials,
cross-process registration, port collisions, and the actual Edge deployment.
The present Edge result covers a fixed-port exchange within one process only.

### 2. Make process management a platform capability

[`ProcessSupervisor.spawn`](../src/agt/processes/supervisor.py) currently uses
`asyncio.create_subprocess_exec` with `start_new_session=True` and piped output.
Both assumptions failed in the Edge probe. Its termination path also targets
process groups with `killpg`; changing only the spawn flag would weaken or
break cancellation. Define a process backend that owns spawn, readiness, output,
exit monitoring, termination, and descendant cleanup. Preserve the existing
backend on normal hosts, and investigate a WASIX-specific backend against the
actual runtime APIs. A thread-backed synchronous subprocess implementation or
Wasmer SDK process API is a candidate to test, not yet a proven solution.

Do not silently discard output or claim a process is ready just because spawn
returned. The supervisor's registration, instance identity, heartbeats, and
restart semantics must remain observable. Test subprocess output on both
streams, startup failure, timeout, cancellation, child cleanup, and shutdown;
instrument the shutdown timeout first, since its exact cause is not yet known.

The [`Bash` runner](../src/agt/turns/tools.py) independently uses async pipes
and a new process session. Route shell execution through a compatible backend
too, including background commands and monitor processes. If a capability is
not implemented, report it as unavailable instead of starting a session that
appears to support it.

### 3. Preserve a real session and agent lifecycle

[`SessionManager.create`](../src/agt/sessions/manager.py) inserts a session,
then `spawn_root` creates and starts the root agent; the orchestrator waits for
registration before returning. The daemon's model/tool loop lives in
[`TurnEngine`](../src/agt/turns/engine.py), but session creation currently still
depends on the SDK process. An in-process root-agent backend could be explored
for WASIX, but it must implement equivalent identity, readiness, heartbeat,
inbox, cancellation, and recovery behavior. It must not be a fabricated ready
state, and the existing process-agent path must continue to work.

Session creation can leave persisted rows before a later spawn failure. Define
and test a clear failure policy: clean up or mark the session and agent failed,
expose the failure to clients, and ensure retries do not create misleading active
sessions. Then verify `session.create`, agent registration, `turn.submit`,
streamed items, completion, reconnect, and a second turn in the same session.
Use a deterministic provider fixture first, then a configured real provider.

### 4. Choose storage and lifecycle together

[`Database`](../src/agt/persistence/database.py) uses a single aiosqlite
connection, SQLite WAL, and a process-local write lock. A PostgreSQL migration
is more than changing a connection string: repositories, SQL dialect,
migrations, transactions, backup, and concurrent ownership need review. The
provisioned managed PostgreSQL instance is an experiment resource, not a
backend that agt can currently use.

For a narrow prototype, first test SQLite on storage that actually provides
the required locking and durability with exactly one daemon owner; the Edge
volume's S3 interface does not itself provide those guarantees. For scalable
Edge operation, design explicit ownership and recovery for sessions and turns
across instance stops, and test crash/restart behavior. The workspace volume
and live session database have different consistency requirements.

### 5. Acceptance sequence

Run the staged tests on the exact Wasmer Edge package and deployment settings:

1. Authenticated real IPC handshake over TCP, including rejection cases.
2. Real root-agent startup and registration, with supervised output and clean
   termination, then a session that can be listed and resumed.
3. One deterministic streamed turn with transcript items and a follow-up;
   repeat with the configured provider and record usage.
4. Workspace Read/Write and Bash execution, cancellation, permissions, and Git
   worktrees if Git is supplied. Exercise subagents and SDK processes too.
5. Disconnect, restart, and recovery tests on the selected persistent storage,
   including a mid-turn failure and concurrent client attempts.

Record which checks run locally versus on Edge. Retain the existing Linux
tests and run the project's normal TUI acceptance gate for any composition
path changes; the Wasmer HTTP probe does not replace it.
