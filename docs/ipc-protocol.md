# agt IPC Protocol (v1)

Transport: Unix domain socket (`$XDG_RUNTIME_DIR/agt/agt.sock`, else
`~/.local/share/agt/runtime/agt.sock`), mode `0600`. Framing: newline-delimited
JSON (NDJSON). Maximum frame size is `broker.max_message_size` (default
1 MiB) — larger frames produce an error frame and close the connection.
What the daemon sends keeps to it too: an answer that would be longer is a
`LIMIT_EXCEEDED` error, and an event has `{"too_large": <bytes>}` as its payload.

A loopback TCP transport exists for platforms with no Unix domain sockets —
the WASIX Python on Wasmer Edge has no `socket.AF_UNIX` at all. It is opt-in
(`[runtime] transport = "tcp"` with a fixed `tcp_port`), it binds loopback
only, and it is never unauthenticated: the daemon writes a fresh
`secrets.token_urlsafe(32)` to `auth_token_path` (default
`<database dir>/agt-ipc.token`, mode `0600`) on every start, and a
`runtime.hello` over TCP must carry that token in its payload. The token is
compared with `hmac.compare_digest`; a missing token and a wrong one get the
same refusal. Clients read the file (`RuntimeClient` does this when given the
endpoint), so the secret never travels in an environment variable, a URL or a
log. A Unix daemon expects no token and writes no file — a client cannot select
a weaker handshake than the daemon was configured for. The daemon reports the
endpoint it actually bound as `endpoint` in `runtime.status`
(`unix:<path>` or `tcp:<host>:<port>`).

Spawned agents learn the endpoint from `AGT_IPC_TRANSPORT`,
`AGT_IPC_ADDRESS` and `AGT_IPC_TOKEN_PATH` (see `agt.ipc.endpoint_env`); the
token itself is only ever the file those variables name.

Before binding, the socket directory is vetted exactly as Claude Code vets its
own (`claude-code-parity/docs/cc-parity/research/runtime-dirs.md` §2.3): the
leaf may not be a symlink, must be a directory and must be owned by the user;
every ancestor must be owned by the user or root and must not be group- or
world-writable unless it has the sticky bit. A directory the user owns with a
wider mode is tightened to `0700` rather than refused.

When the configured directory is refused, the daemon binds in
`<temp dir>/agt-socks-<uid>/agt-<sha256(requested path)[:8]>.sock` and logs the
reason at warning level. The hash keeps two configurations of one user from
sharing a socket — the role Claude Code's hashed daemon directory plays. A
client tries the configured path first and the fallback second
(`agt.config.paths.socket_candidates`), so a daemon that fell back is still
found. If the fallback is refused as well, startup fails with the path, owner
and mode of the offending directory named; it never binds somewhere another
user controls.

## Envelope

Every frame uses the same envelope (PRD 6.2):

```json
{
  "protocol_version": 1,
  "message_id": "msg_01H...",
  "correlation_id": "corr_01H...",
  "type": "turn.submit",
  "source": {"client_kind": "cli"},
  "target": {},
  "session_id": "session_01H...",
  "timestamp": "2026-12-03T10:00:00.000Z",
  "payload": {"prompt": "Implement the authentication middleware.", "source": "user"}
}
```

Rules:

- `protocol_version` must be `1`; anything else is rejected.
- Requests carry a `correlation_id`; the response echoes it.
- Responses use `type: "response"`; failures use `type: "error"` with
  `payload.code` / `payload.message` / optional `payload.details`.
- Server-initiated pushes: `event`, `broker.deliver`, `broker.message`,
  `pong`.

## Handshake

```json
→ {"type": "runtime.hello", "payload": {"client_kind": "tui|cli|agent",
   "agent_id": "...", "process_instance_id": "...", "capabilities": {}}}
← {"type": "response", "payload": {"runtime_id": "rt_...", "version": "0.1.0",
   "protocol_version": 1, "plugins": {"enabled": true, "active": 2},
   "client_kind": "...", "context": {...}}}
```

Agents must supply `agent_id` and `process_instance_id`. The runtime
validates the registration against supervisor records **and** the kernel
peer credentials (`SO_PEERCRED`), preventing identity impersonation. The
agent's connection is then bound to that identity: frames claiming another
`source.agent_id` are rejected (`AGENT_ID_MISMATCH`), and only the bound
connection may call `agent.complete` / `agent.fail` / `agent.progress` /
`agent.heartbeat` for its own agent id.

The process that registers must be the one the runtime started, or a child of it
(`agents.default_agent_command` may be a wrapper such as `uv run`).

The agent `context` payload contains: `agent_id`, `session_id`, `parent_id`,
`name`, `role`, `model`, `workspace_path`, `worktree_path`, `prompt`,
`inbox_queue`. Agents are automatically subscribed to their durable inbox
queue at hello.

## Who may call what

A `tui` or `cli` connection may call everything except what only an agent can
report. An agent's connection runs what a model decided, so it may not make the
user's decisions. A method that is in no class, a plugin's included, is refused
to agents (`FORBIDDEN`).

| Class | Methods |
| --- | --- |
| client only | everything not named below: among others `permission.*`, `grant.*`, `trust.*`, `question.*`, `session.mode.*`, `session.plan.*`, `session.shell`, `session.rewind`, `turn.*`, `items.*`, `config.*`, `plugins.*`, `workspace.*`, `model.*`, `runtime.status`, `runtime.shutdown`, `broker.status`, `queues`, `inspect` and `drain`; also `session.list`, `get` and `messages`, and `agent.output`, `interrupt`, `resume` and `terminate` |
| agent only | `agent.heartbeat`, `tool.execute` |
| own agent | `agent.complete`, `agent.fail`, `agent.progress`, by that agent alone. `agent.spawn` with its own `parent_id`; `task.progress`, `task.complete` and `task.fail` for a task assigned to it (clients: any) |
| own session | `events.history`, `session.peers`, `agent.list`, `task.list` with its own `session_id`; `agent.get`, `task.get`; `agent.message`, always as `agent_message` (clients: any) |
| both | `runtime.hello`, `runtime.capabilities`, `events.subscribe`, and the broker's shared queues and topics |

- An agent is pushed only the events of its own session.
- An inbox (`agent:<id>`) and its dead-letter queue are closed to other agents,
  for reading and writing; `agent.message` writes to one. An agent settles only
  deliveries made to its own connection and ends only its own subscriptions.
- Other queues and topics belong to no session: every agent can use them, so do
  not put anything in them that another session must not see.
- `tool.execute` takes a `sandbox_root` inside the agent's workspace or worktree.
  The permission request names it, and a directory that a link has replaced by
  the time the user answers is refused.
- `tool.execute` runs only what the agent's definition gives it. `exec` and
  `delete_file` need `Bash`, `read_file` needs `Read`, `list_files` needs `Glob`,
  `write_file` needs `Write` (`Edit` alone does not allow replacing a file).
- A connection made as an agent is closed when that agent's process ends, also
  when another process (a child left behind) holds it. A tool call that was
  waiting for the user then does not run, and its permission request is rejected
  by `agt`.

**What this does not protect against.** `client_kind` is what the connecting
process says it is. A process of the same user can say `cli`, and that includes a
process an agent started. The daemon does not try to tell: a process detached
with a double fork has no trace of who started it, and a user may well run `agt`
from a shell that an agent opened. The same process could also edit
`config.toml`, the database or your shell profile. Processes of one user are not
a security boundary; to have one, run agents in a sandbox or as another user.

The classes still matter. A connection that says it is an agent is held to it, so
a model that steers an SDK agent through the calls it has, a bug, or a
confused agent cannot approve its own request, and a sandboxed agent, which has
nothing but this connection, stays inside it. With the TCP transport the token
file admits a client of any kind, so do not hand it to a process you do not trust.

## Request catalogue

| Type | Payload | Result |
| --- | --- | --- |
| `runtime.status` | — | runtime counters and paths |
| `runtime.shutdown` | — | graceful shutdown (agents may checkpoint) |
| `events.subscribe` | `{patterns: ["agent.*"]}` | event stream push begins |
| `events.history` | filters + `after_seq`, `limit`, `page` | persisted events |
| `session.create` | `{name, prompt?, workspace_path?, model?}` | session |
| `session.list` / `get` / `rename` / `archive` / `resume` / `suspend` / `terminate` / `delete` | ids + flags | sessions |
| `session.messages` | `{session_id, agent_id?, limit?}` | the older `conversations` rows (inbox path only) |
| `turn.submit` | `{session_id, prompt, agent_id?, source?, queue?, model?, effort?, payload?, idempotency_key?, files?}` | the queued or running turn, plus `references` (its validated `files`); this is how a prompt is run. `files` is the structured half of an `@` mention (COMP-17): a list of workspace paths or `{path, kind}` rows. Each is re-validated against the session's workspace root (a path that escapes it is `WORKSPACE`/`PERMISSION_DENIED`, never silently read), and the canonical root-relative paths are stored on the turn and on its `user` item, then rendered into the model context — so the agent reads the file rather than guessing from its name. `files` on a session with no workspace is an error, not a no-op |
| `turn.list` / `get` / `cancel` / `take_back` / `queue` | session or turn ids | turns and queue state |
| `items.list` | `{session_id, after_seq?, limit?, include_hidden?}` | the typed conversation items a client renders |
| `items.hide` | `{session_id, after_seq}` | soft-hides items (rewind) |
| `session.mode` / `session.mode.set` / `session.mode.cycle` | `{session_id, mode?}` | permission mode |
| `session.autocompact` | `{session_id}` to read, `{session_id, value}` to set | the session's auto-compaction threshold (CMD-12): `{autocompact: {value, tokens, floor, ceiling, source}}`, plus `previous` on a set. `value` is what is recorded — `"auto"` or a token count — and `tokens` is what it resolves to (`auto` = the window × `[model] autocompact_threshold`, `source: "model"`; a number is `source: "session"`). `floor` is the smallest accepted value and `ceiling` the context window the daemon reports. A count above the window, or not positive, is refused (never clamped), and so is anything that is not `"auto"` or an integer. The value lives in `settings_values` under `session:<id>`, so it survives a restart; `auto` deletes the row rather than freezing today's fraction. **Setting the threshold does not trigger compaction**: the automatic trigger is SESS-10 and is not implemented |
| `model.get` | `{session_id?}` | what the next model request will use (`current` with its `source` per field), every model the daemon knows (`models`, with provider, context window and prices **only when known**), the saved default for new sessions, the effort levels, and what a change would cost this conversation (`conversation`: visible items and the last request's input/cached tokens) |
| `model.list` | — | the catalogue alone |
| `model.set` | `{session_id?, model?, effort?, scope?}` | the resolution it applied, `before`, which of the two `changed`, and the conversation size. `scope` is `session` (this session only) or `user` (the default for new sessions); both are stored by the daemon, so a client never edits a settings file. An unknown model is refused naming the ones the daemon knows; the change applies from the **next model request**, even mid-turn |
| `effort.set` | `{session_id?, effort, scope?}` | the same answer, restricted to the effort level (`low`…`max`, or `auto`) |
| `session.plan` / `session.plan.set` | `{session_id, plan?}` | plan state; both return `{plan: {content, approved, updated_at, path}, mode}`, where `path` is `<data dir>/plans/<session-id>.md` **only when that file exists**, else `null` (PLAN-02) |
| `session.plan.decide` | `{session_id, request_id?, choice?, approve?, feedback?, submit_feedback?}` | answers the plan approval permission request (PLAN-04). `choice` is `accept_edits` (→ `acceptEdits`) / `accept_manual` (→ `default`) / `feedback` / `clear_context`; a bare `approve` is accepted too. Returns `{plan, mode, approved, name, choice, request, turn}`. Client connections only: an agent connection is refused (`AuthorizationError`), because a model never approves its own plan |
| `session.rewind` / `session.checkpoints` | `{session_id, ...}` | rewind, checkpoints. A rewind (`dry_run`, the default, predicts it) answers with `skipped: [{path, reason}]`: files it leaves alone, because they lead outside the project, a link has taken their place, or they cannot be written |
| `session.usage` | `{session_id}` | two reports. `usage` is the session's token/cost aggregate (SESS-13). `context` (SESS-12) is what the *next* request carries: `model`, `window` and `window_source`, `used`, `pct`, `free`, `buffer` and `autocompact` (`{enabled, threshold, source, reason}` — `enabled` is `false` today because nothing in agt compacts automatically), a `categories` object of estimates (`system prompt`, `system tools`, `memory`, `messages` — a category with no content is `0` and the client omits its row), `memory_files` (the instruction and memory files that are really in the prompt, with their tokens), and `unaccounted`: a list of `{name, reason}` naming what this daemon cannot measure (MCP tools and instructions, skills, custom agents, deferred tools) so a client can render the gap instead of a zero |
| `grant.list` / `add` / `remove` | rule fields | permission grants |
| `todos.get` / `replace` / `update` | `{session_id, ...}` | the todo checklist |
| `question.pending` / `answer` | `{session_id}` / `{question_id, answer}` | model questions |
| `monitor.start` / `list` / `stop` | `{session_id, command?, ...}` | background monitors |
| `goal.get` / `set` / `clear` | `{session_id, ...}` | the session goal |
| `schedule.create` / `list` / `delete` / `pause` | schedule fields | scheduled turns |
| `trust.status` / `set` | `{path?, trusted?}` | workspace trust |
| `instructions.list` | `{session_id?}` | loaded instruction files |
| `instructions.external` | `{workspace_path?` or `session_id?}` | `{workspace_path, decision, files: [{written, target, source}]}`: the files outside the project that its instruction files name, and the user's answer (`pending`, `approved`, `declined`) |
| `instructions.external.decide` | the same and `approve` (bool) | records the answer for the project; the same report. Refused on an agent connection |
| `skills.list` / `skills.reload` | `{session_id?}` \| `{workspace?}` | the `SKILL.md` packages found on disk (CMD-37, EXT-04/05): `{skills: [{name, description, path, directory, source, when_to_use, argument_hint, user_invocable, model_invocable, tokens}], diagnostics, directories, workspace, reloaded, scans}`. `directories` is every path that was searched, in order, whether or not it exists — a client with no skills names them instead of saying "none". `diagnostics` reports a manifest that could not be read or parsed, and a name shadowed by a more specific source; nothing is silently dropped. `skills.list` may answer from the last scan of that workspace and `skills.reload` never does (`reloaded: true`, and `scans` counts them), which is what `/reload-skills` means |
| `agent.spawn` | `{session_id? , parent_id?, name, role?, model?}` | agent |
| `agent.list` / `get` | filters | agents (+process, children, context) |
| `agent.message` | `{target_agent_id, content}` | delivered to the durable inbox (agent-to-agent; it does **not** start a turn — a client's prompt uses `turn.submit`) |
| `agent.interrupt` / `resume` / `terminate` | `{agent_id}` | control |
| `agent.complete` / `fail` / `progress` / `heartbeat` | agent-bound | lifecycle |
| `agent.output` | `{agent_id, limit?}` | captured process output tail |
| `task.create` / `list` / `get` / `assign` / `progress` / `complete` / `fail` / `cancel` | task fields | tasks |
| `tool.execute` | `{tool, args}` (agents only) | structured tool result |
| `permission.pending` / `respond` | `{request_id, approve}` | approvals |
| `workspace.register` / `list` / `worktrees` / `status` / `diff` / `log` / `commit` / `merge` / `cleanup` | paths | workspace ops |
| `workspace.diff` | `{path, staged?}` | `{diff, files: [{path, untracked, binary}], staged, truncated, untracked_omitted, empty}`. `diff` is unified diff text: git's own `git diff` **plus a synthesised addition diff per untracked file** (STANCE-08: `git diff --no-index -- /dev/null <path>`, so `new file mode`, a `@@ -0,0 +1,N @@` hunk, every line `+`, `Binary files … differ` for a binary, real modes for an executable or symlink). `files[].untracked` is what lets a renderer badge such a file. `staged: true` is `git diff --cached` and lists the index, where an untracked file by definition is not, so nothing is synthesised for it. `truncated` says the text hit the 512 KB cap and `untracked_omitted` how many untracked files the 200-file cap left out |
| `workspace.files` | `{session_id, query?, limit?, include_dirs?, honour_gitignore?}` | the session's workspace listing behind the `@` menu (COMP-17): `{root, entries: [{path, kind, size?}], truncated, source, ignored}`, plus `reason` when the session has no workspace. Root-relative POSIX paths, files **and** directories (`kind: "dir"`), confined to the session's workspace root, capped at `limit` entries (default and maximum 5000) and 12 path segments. Inside a git repository the source is `git ls-files --cached --others --exclude-standard`, so `.gitignore` is honoured and tracked files are never hidden; outside one it is a bounded walk that applies the `.gitignore` files it meets. `honour_gitignore: false` (the setting) switches to the walk with ignore rules off. Symlinked directories are listed but never entered, so the listing cannot leave the workspace |
| `broker.publish` | `{queue? , topic?, payload, durable?, ...}` | publish result |
| `broker.create_queue` | `{queue, durable?, capacity?...}` | queue |
| `broker.subscribe_queue` / `unsubscribe_queue` | `{queue, consumer_tag?}` | consumer |
| `broker.subscribe_topic` / `unsubscribe_topic` | `{pattern}` / `{subscription_id}` | subscription |
| `broker.ack` / `nack` / `reject` | `{delivery_id, ...}` | delivery state |
| `broker.status` / `queues` / `inspect` / `drain` | — | broker introspection |
| `config.get` | — | effective configuration |
| `plugins.list` | — | the daemon's plugins: `{enabled, plugins: [{name, source, state, version, description, requires, priority, error, errors, kept}], problems, restart_required: [component]}` |
| `plugins.reload` | — (client connections only) | unloads and loads every plugin of the daemon; the `plugins.list` answer plus `{reloaded, message}` |
| `plugins.points` | — | `{points: [{name, kind, doc, declared, handlers: [plugin]}], registries: [{name, doc, entries: [{key, owners, present}]}], components: [{name, default, modules, owners}], patches: [{target, owners, applied}]}` |
| `ping` | — | `{server_time}` |

## Error codes

`UNAUTHORIZED`, `INVALID_MESSAGE`, `AGENT_ID_MISMATCH`, `FORBIDDEN`,
`NOT_FOUND`, `INVALID_STATE`, `LIMIT_EXCEEDED`, `BROKER`,
`BROKER_QUEUE_FULL`, `PERMISSION_DENIED`, `WORKSPACE`, `TIMEOUT`,
`INTERNAL`. Clients map them onto typed exceptions (see
`agt.exceptions` for the canonical set).

## Event stream

`events.subscribe` registers per-connection patterns (fnmatch-style,
`*` and `prefix.*`). Matching runtime events are pushed as `event` frames
carrying the persisted envelope (`event_id`, `event_type`, `seq`,
`session_id`, `agent_id`, `timestamp`, `payload`). Event delivery uses the
drop-oldest event buffer: a slow TUI never blocks the runtime nor other
clients.

## Heartbeats

Agents send `agent.heartbeat` every `agents.heartbeat_interval` seconds;
the supervisor treats `agents.heartbeat_timeout` silence as a disconnect
and applies the restart policy. TUI/CLI connections may `ping` anytime.
Unauthenticated connections are closed after 30 s.
