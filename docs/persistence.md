# Persistence

All durable state lives in one SQLite database (default
`~/.local/share/agt/agt.db`), accessed exclusively by the runtime daemon
through `aiosqlite` on a single connection with WAL, `foreign_keys=ON`,
`synchronous=NORMAL` and a 5 s busy timeout. Writes are serialized through
an asyncio lock; reads run concurrently. Nothing blocks the event loop
(aiosqlite executes in its own thread).

## Migrations

`agt.persistence.migrations` holds ordered `(version, sql)` scripts applied
atomically and recorded in `schema_migrations`. Applying is idempotent; a
failed `PRAGMA integrity_check` aborts startup with an explicit error
pointing at backups (`Database.backup` uses `VACUUM INTO`).

Current migrations:

| Version | Contents |
| --- | --- |
| `0001_init` | sessions, agents, processes, tasks, events, conversations, workspaces, worktrees, permission_requests, broker_queues, broker_messages + indexes |
| `0002_session_execution_config` | `sessions.execution_config` column |

## Tables

| Table | Purpose | Key columns |
| --- | --- | --- |
| `sessions` | Session aggregates | id, name, status, root_agent_id, workspace_id, prompt, execution_config, permission_mode, plan_state (JSON: `content`, `approved`, `decision`, `updated_at`) |
| `agents` | Agent records and hierarchy | id, session_id (FK), parent_id (FK), name, role, status, model, worktree_id |
| `processes` | Process instance history | instance_id PK, agent_id, os_pid, status, argv, restart_count, last_heartbeat, exit_* |
| `tasks` | Tasks and dependencies | id PK, session_id (FK), agent_id, parent_task_id, status, progress, result, failure_reason, depends_on (JSON) |
| `events` | Append-only event log | seq (AUTOINCREMENT = global order), event_id UNIQUE, event_type, session_id, agent_id, payload |
| `conversations` | Chat history | session_id, agent_id, role, content |
| `workspaces` | Registered project roots | id PK, path UNIQUE |
| `worktrees` | Per-agent worktrees + ownership | id PK, workspace_id (FK), agent_id, path, branch, status |
| `permission_requests` | Approval audit trail | id PK, category, operation, args, status, resolved_at/by |
| `broker_queues` | Durable queue metadata | name PK, durable, capacity, visibility_timeout, max_retries |
| `broker_messages` | Durable messages + delivery state | (message_id, queue) PK, state, retries, max_retries, expire_at |

Indexes cover the hot paths: events by `(session_id, seq)`, `(event_type,
seq)`, `(agent_id, seq)`; agents by session/parent/status; tasks by
session/agent/status; broker messages by `(queue, state)`.

## State transitions

Status columns are only written through validated state machines
(`AGENT_TRANSITIONS`, `SESSION_TRANSITIONS`, `TASK_TRANSITIONS`). Illegal
transitions raise before any SQL runs, so the database never contains an
invalid history. Transactions wrap multi-statement state changes
(`Database.execute_many`).

## Event sourcing

The `events` table is the source of truth for what happened; the TUI's
Activity page and `events.history` read it with filters and pagination.
`seq` is globally monotonic (AUTOINCREMENT), which gives a stable total
order and cheap replay (`EventStore.replay(from_seq)`).

## Recovery

On daemon start: integrity check → migrations → broker queue restore
(pending + inflight rows re-enter in-memory queues) → session reload →
agent recovery (mid-flight agents respawn per policy). Completed, failed
and recoverable work are distinguished by the persisted status columns.

## Backups and corruption

- `Database.backup(path)` — `VACUUM INTO` for consistent hot backups.
- `Database.integrity_check()` — run automatically before migrations;
  corruption aborts startup with instructions instead of silently
  continuing.

## Source of truth

The runtime database is authoritative. TUI/CLI clients cache data for
rendering only (`agt.tui.state.UIState`); the database is never written by
anything except the daemon process.
