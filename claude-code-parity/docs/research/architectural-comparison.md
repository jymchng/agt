# Architectural comparison: Codex, OpenCode, agt

Inputs: `codex-architecture.md` and `opencode-architecture.md` (snapshot 2026-12-01). The
Codex and OpenCode columns contain only **Verified** facts unless marked (I) Inferred or
(U) Unverified. The agt column is the **target design**; it is not implemented yet.

## 1. Similarities and differences

| Dimension | Codex | OpenCode | agt (target) |
|---|---|---|---|
| Implementation language | Rust (Apache-2.0) | TypeScript on Bun/Effect (MIT) | |
| Harness exposed as a server | `app-server`, long-lived process | `serve`/shared service, HTTP API | |
| First-party clients use the same API | Yes (IDE, desktop, web via worker, remote TUI) | Yes (TUI/desktop/web are clients (I)) | |
| Wire protocol | JSON-RPC without `jsonrpc` header; stdio JSONL, WS, Unix socket | REST + OpenAPI 3.1 (195 ops in V2); SSE events | |
| Schema / SDK generation | `generate-ts`, `generate-json-schema` per server version | OpenAPI document; generated client | |
| Capability negotiation | `initialize` with `capabilities` (`experimentalApi`, `optOutNotificationMethods`) | none seen in the docs read | |
| Core hierarchy | Thread / Turn / Item | Session / Message / Part (I; "turn" used for diffs) | |
| Item lifecycle | `item/started`, deltas, `item/completed` | `session.*` events incl. `session.text.delta`, `session.tool.called` | |
| Session lifetime vs connection | Thread persists; loaded thread unloads after no-subscriber grace period | Session persists; execution tied to "this server process" | |
| Live event delivery | Notifications to the connection that subscribed | V1 in-memory SSE; V2 `/api/event` "volatile by contract" | |
| Durable replay | Persisted items paged by `thread/items/list`; no event cursor seen (U) | V2 `GET .../log?after=<seq>&follow=true` (experimental) | |
| Approvals | Server-initiated JSON-RPC requests; decisions include accept-for-session and exec-policy amendments; replayed on reconnect for managed checkpoints | `ask` effect; `once`/`always`/`reject`; V1 pending map in memory, V2 cancelled on location reload | |
| Permission policy language | `AskForApproval` + `SandboxPolicy` + exec-policy prefix rules | `{action, resource, effect}` rules, last-match-wins, per-agent layering | |
| Sandbox | Dedicated crates (Linux, Windows, bwrap) | Not examined | |
| Process execution | In-process plus `exec-server` JSON-RPC subprocess server | `process-daemon` PTY service with single owner connection | |
| Child agents | `subagent`/spawned descendant threads exist (archive cascades to descendants) | Subagents are child sessions, run in background, report to parent | |
| Persistence | JSONL rollout files + SQLite metadata behind `ThreadStore` trait | V1 JSON files; V2 SQLite (I) | |
| Provider abstraction | Model provider crates, provider config via protocol | models.dev catalog, per-provider runtime packages, OpenAI-compatible | |
| Auth for remote clients | Capability token or signed bearer on WS; non-loopback unauthenticated by default during rollout | Pairing code to cookie/token; password env var (U, V1) | |
| Backpressure / overload | Bounded queues; `-32001` "Server overloaded; retry later" | V2 stream fails slow consumers | |
| Public wire crate isolation | `app-server-protocol` depends on internal crates | Shared `protocol`/`schema` packages (not examined) | |

## 2. Features to adopt

| Feature | From | How it lands in agt |
|---|---|---|
| Thread/Turn/Item with `started`/`delta`/`completed` item lifecycle; items are the source of truth | Codex | |
| `initialize` + `initialized` handshake with capabilities and notification opt-out | Codex | |
| Experimental gating by capability | Codex | |
| `turn/steer`, `turn/interrupt`, `thread/fork(lastTurnId)`, `thread/status/changed` with wait flags | Codex | |
| Approval decision vocabulary (accept, accept for session, decline, cancel) and proposed policy amendments | Codex | |
| Explicit overload and shutdown error codes | Codex | |
| Schema generation tied to the server version | Codex | |
| Execution server as a separate JSON-RPC process | Codex | |
| Prompt returns on enqueue; separate wait and interrupt | OpenCode | |
| Durable cursor-addressed log with `follow` | OpenCode V2 | |
| `{action, resource, effect}` rules, last-match-wins, deny-wins for multi-resource ops, saved approvals never override deny | OpenCode V2 | |
| Subagents as background child sessions that report to the parent | OpenCode V2 | |
| Pairing code for browser and mobile sign-in | OpenCode | |
| In-process embedding of the server for tests and SDK | OpenCode SDK | |
| One shared background service vs private standalone server | OpenCode | |
| Remote terminal client over WS/Unix socket | Codex | |

## 3. Limitations to avoid

| Limitation | Seen in | agt countermeasure |
|---|---|---|
| Ephemeral broadcast as the only delivery path; missed events are lost | OpenCode V1 `/event`, V2 `/api/event` | |
| Pending approvals held in memory, rejected on dispose or reload | OpenCode V1, V2 reload | |
| Execution lifetime tied to a server process or parent client process | OpenCode (`interrupt ... in this server process`), Codex stdio mode (I) | |
| Approval decision coupled to a live connection | Codex request/response model | |
| Unauthenticated network listener by default | Codex WS rollout | |
| User shell command that bypasses the sandbox and policy | Codex `thread/shellCommand` | |
| Public wire types coupled to internal crates | Codex `app-server-protocol` deps | |
| Two stores to reconcile (JSONL + SQLite) | Codex local store | |
| JSON-lite divergence from the standard | Codex | |
| Experimental durable log with no documented invalid-cursor behaviour | OpenCode V2 | |
| Whole-file JSON storage and ad-hoc migrations | OpenCode V1 | |
| Unbounded recursion of delegation | PRD risk; OpenCode `general` forbids sub-subagents | |

## 4. Where agt deliberately goes beyond both

1. Three independent lifecycles (session, runtime, attachment) with fenced leases.
2. Event append and state change in one transaction (no outbox lag between them).
3. Recovery rules per operation type; non-idempotent work marked for intervention, never re-run.
4. Child sessions with delegation records, budgets and depth limits.
5. Presence and multi-approver semantics for multiple simultaneous clients.

These are design intent. None is implemented, and none is claimed to exist upstream.
