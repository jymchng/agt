# agt Architecture

agt is an asynchronous, event-driven, actor-oriented modular monolith. Two
execution layers share one machine but never share a lifecycle:

```
agt
├── TUI clients (0..n)          Textual apps; disposable
│    └── IPC (Unix socket, versioned NDJSON)
├── CLI clients                 Same protocol, no DB access
└── Runtime daemon              Owns all state
     ├── Session Manager        Session lifecycle + persistence
     ├── Agent Manager          Agent records + validated transitions
     ├── Agent Orchestrator     Spawning, hierarchy, delegation, recovery
     ├── Process Supervisor     asyncio subprocesses, restarts, heartbeats
     ├── MPMC Broker            Queues, competing consumers, topics, DLQ
     ├── Event Bus (internal)   In-process pub/sub
     ├── Event Store (durable)  SQLite, monotonic sequence numbers
     ├── Task Manager           Dependencies, assignment, progress
     ├── Permission Manager     allow / deny / ask, persisted requests
     ├── Workspace Manager      Workspaces + per-agent Git worktrees
     └── Persistence            Single SQLite database, WAL
          └── Agent processes (independent OS processes)
```

## Core boundaries (enforced by imports and tests)

1. **The runtime does not depend on Textual or Rich.** `src/agt/tui` is the
   only module allowed to import Textual; the runtime's own logging uses the
   standard library.
2. **Everything speaks the same versioned protocol.** The TUI, the CLI and
   agent processes connect to the same socket. An agent's connection may call
   less: the user's decisions are refused to it (`ipc-protocol.md`).
3. **The runtime runs headless.** `agt daemon` needs no terminal; clients
   come and go freely.
4. **Agent processes are independent.** They only require a Unix socket and
   the wire protocol (see `ipc-protocol.md`). The Python SDK
   (`agent-sdk.md`) is a convenience, not a requirement. Agent processes
   never touch the runtime's SQLite file.
5. **Two messaging layers, two purposes.** The internal event bus
   coordinates in-process runtime components (bounded queues, drop-oldest
   for slow subscribers). The MPMC broker coordinates independent processes
   with durable at-least-once delivery. They never share state.

## Actor-oriented ownership

Every entity has exactly one owner and one lifecycle:

| Actor | Owner | Lifecycle boundary |
| --- | --- | --- |
| Session | SessionManager | create → active → terminal state |
| Agent | AgentManager | validated state machine (see below) |
| Process instance | ProcessSupervisor | spawn → register → exit/restart |

**Not every supervised process is an agent.** `ProcessSpec.kind` says what a
process is, and the kind decides how it is watched (BG-01):

| Kind | Registers over IPC? | Heartbeats? | Restarted? | Counted as a shell? |
| --- | --- | --- | --- | --- |
| `agent` | yes (readiness) | yes | per restart policy | no |
| `background_shell` | no | no | never (`restart_policy="never"`) | yes |
| `monitor` | no | no | never | no |

A `background_shell` is what the Bash tool spawns for `run_in_background`: it
runs once, its exit code is its answer, and it dies with the runtime
(`ProcessSupervisor.stop_all`). The liveness monitor skips it
(`ProcessInstance.heartbeats` is false), because a plain child's silence is not
a fault — killing it for "never registering" would kill exactly the work the
user asked to keep running. `ProcessSupervisor.background_shells(session_id)` is
the daemon's count of live shells, which is what `runtime.status()["background"]`
reports and what the footer's `1 shell · ↓ to manage` pill draws.| Queue consumer | Broker | subscribe → ack/nack → disconnect |
| Worktree | WorkspaceManager | create → ownership → release |

Agent status transitions are validated centrally
(`agt.agents.models.AGENT_TRANSITIONS`); any illegal transition raises
`StateTransitionError` before persistence or events.

## Data flow of a prompt

1. Client → `session.create` (or `agent.message`).
2. `SessionManager` persists the session, `AgentOrchestrator.spawn_root`
   creates the agent record, ensures the durable inbox queue
   `agent:<id>`, provisions a worktree (if configured), spawns the process
   and waits for IPC registration (`wait_ready`).
3. The prompt is appended to the conversation and published to the inbox.
4. The broker delivers the message to the agent's connection (at-least-once,
   acked by the SDK).
5. The agent reports progress / tool calls / completion through the same
   socket; every report is validated, persisted (events, conversation) and
   broadcast to subscribed clients.
6. Completion transitions the agent, notifies the parent, optionally merges
   worktree results, and completes the session when nothing else is open.

## Recovery

On daemon start: migrations run (with an integrity check), durable broker
messages are restored into queues, sessions are loaded, agents recorded as
mid-flight are transitioned through `interrupted → starting` and respawned
per their restart policy, and stale pid/socket files are reclaimed. The
event store's monotonic `seq` makes replay and TUI history cheap.

## Module map

| Package | Responsibility |
| --- | --- |
| `agt.runtime` | daemon entry, lifecycle assembly, API routing, tools |
| `agt.ipc` | framing, connections, server, client, auth |
| `agt.broker` | queues, router, consumers, acks, retries, DLQ |
| `agt.processes` | specs, instances, restart policies, supervisor |
| `agt.sessions`, `agt.agents`, `agt.tasks` | domain models + managers, plus the per-session services the parity rows need (permission mode, plan state, grants, todos, and `agt.sessions.model_service.ModelService` — the durable model/effort choice the turn engine reads before every model request) |
| `agt.permissions` | policy table, pending requests, approvals |
| `agt.workspaces` | Git adapter, worktrees, workspace registry |
| `agt.events` | bus, durable store, dispatcher |
| `agt.persistence` | database, migrations, repositories |
| `agt.config` | TOML loading, validation, path resolution |
| `agt.agents.sdk` | Python SDK for agent processes |
| `agt.tui` | Textual application, pages, components |
| `agt.cli` | argparse CLI over the runtime API |
