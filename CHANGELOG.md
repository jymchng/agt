# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/) and the
project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Plugins (`docs/plugins.md`): Python files in `~/.config/agt/plugins`, paths in
  `[plugins] paths` and installed packages can change anything in agt, through
  layered tables, replaceable components, extension points, and a reversible
  patch of any symbol. `agt --no-plugins` starts without them.
- `agt plugins list`, `points`, `reload` and `new <name>`, and
  example plugins in `examples/plugins/` with a cookbook.
- `agt models`, `agt login`, `agt logout`, `agt auth`, `/login` and `/logout`
  take the name of an account, for sign-ins that plugins add.

### Security

- An agent's connection to the daemon can no longer make the user's decisions:
  answer its own permission request, add a grant, change the mode, trust a
  workspace, change the configuration. Every method now says whether an agent may
  call it (`ipc.agent_access`), and one that does not say so is refused.
- An agent's connection must come from the process agt started for it, or a child
  of that. It gets only the events of its own session, cannot read or write
  another agent's inbox, and its tool calls stay in its workspace.
- Instruction files of a project load a file outside it (`@~/notes.md`, a link in a
  rules directory) only once you approve that for the project. `/memory external`
  asks again; `agt -p` names what it left out. Network paths are never looked up.
- A tool call from an agent process (`exec`, `write_file`, …) no longer runs
  after the user rejected it.
- A directory next to the workspace whose name starts with the workspace's
  (`/ws-evil` and `/ws`) no longer counts as inside it.
- `Grep` and `Glob` no longer follow symlinks to files outside the workspace.
- `tools` and `disallowedTools` of an agent definition now limit the agent. They
  had no effect before. A child never has more tools than its parent, the limits
  are read once, when the agent starts, and an entry that agt cannot enforce, such
  as `Bash(git *)`, gives no tool and is reported. The `Task` tool runs the
  definition that `subagent_type` names, and refuses a name that nobody defined.
- agt no longer writes through a link that leads out of the project: notes in
  `.agt/memory`, worktrees of agents, the default `/export` file, and a rewind,
  which names the files it left alone.
- A link in `.agt/memory` that leads outside needs the same approval as an import.
- A tool call an agent asked for no longer runs when it is approved after that
  agent was stopped, and its connection ends with its process.
- One client's odd request can no longer end the live updates of the others.
- The questions that open by themselves (trust, outside files) start on "no" and
  take no answer in their first half second.
- An invalid configuration value is not printed in the error any more: it may be a
  misplaced secret.

### Changed

- The configuration directory follows `XDG_CONFIG_HOME`, as documented.
- A session whose permission mode does not exist any more asks for everything
  instead of failing each turn.
- `@imports` in instruction files nest, up to four levels, and directories inside a
  rules directory are read too.

### Fixed

- The footer shows the model of the open session after resuming, switching or going
  back, and a fork keeps the model and effort of its session.
- A plugin that fails while the TUI starts is named and left out; the TUI opens
  without it.
- `agt` says so when it finds a daemon that runs with plugins and it was started
  with `--no-plugins`, or the other way round.
- A restarted agent process keeps its environment, directory and backend.
- The last lines of a short-lived process are no longer lost.
- A model that calls a tool that does not exist is told which tools it has; before,
  the whole turn failed.
- `Grep` finds files in a workspace below a dot-directory, where the worktrees of
  subagents are.

## [0.1.1] - 2026-12-21

### Added

- `/goal [condition|clear]` (CMD-27, BG-25, BG-26): a session goal the daemon
  keeps working toward. `/goal <condition>` records it and starts a turn; after
  every turn a tool-less evaluator judges the condition and queues a
  continuation until it is met or blocked (10 attempts). A failed judge is
  retried with exponential backoff and pauses the goal with the reason after
  three failures in a row. Bare `/goal` opens the Goal dialog (elapsed · turns ·
  tokens, state, condition, and the reason when paused); the footer shows
  `◎ /goal active (3m)` and breathes while the goal is active. The record
  survives restarts (`goals` table) and every attached client follows it.
- `/` command completion in the middle of a prompt, with ghost text (COMP-15).
  A slash that *opens a word* — at the start of the draft or just after a space —
  offers the commands, so `hi /st` suggests `/status`; accepting a row replaces
  only that word, leaving the rest of the prompt byte for byte. When exactly one
  command matches, the rest of it is drawn dim after the cursor and Enter, Tab or
  `→` accepts it. A slash inside a word (`src/agt`, `a/b`, `https://…`) still
  offers nothing: that is a path, not a command.
- The resume picker (SESS-03, CMD-04, LAUNCH-02): `/resume` and `agt -r` open a
  searchable list of sessions ordered by recency, scoped by workspace or
  worktree, with branch, model, live state, last outcome, goal phase, preview,
  rename and a preflight before resuming. Its rows come from one daemon join
  (`session.list`), not from the TUI guessing.
- Queued input (COMP-28/29/30): queued prompts are echoed above the working
  line (`⎿ Queued · ctrl+x ctrl+s to send now`), Up takes them back into the
  draft, and Ctrl+X Ctrl+S or Ctrl+Enter delivers them to the running turn.
  The daemon lists, takes back and delivers only the user's own queued prompts.
- Screen parity with Claude Code: the tabbed help dialog (CMD-01, F1), hidden
  aliases such as `/bashes` (CMD-23), the resume line printed on exit
  (CMD-03/LAUNCH-13), Claude Code's Ctrl+C/Ctrl+D exit strings and window
  (COMP-33), the composer growth cap as a share of the terminal (COMP-04),
  expand hints on collapsed runs and truncated output (REND-02/07),
  grapheme-aware truncation (TERM-26) and `Unknown command: /x` (CMD-49).
- The website is rebuilt in the Slush design language, with the documentation as
  part of the site (versioned snapshots under `/docs/<version>/<page>`, a version
  switcher and an on-this-page rail) and a persisted light/dark toggle. The agt
  mark is redesigned as a rounded-square app icon with the agent tree cut out,
  with adaptive, mono, colour and compact variants for light and dark surfaces.

### Changed

- The minimum supported Python is now **3.14.5**, the floor CinderX's wheels
  require; CI and the nox sessions run on 3.14.
- CI runs the test job in parallel (`pytest-xdist`), and enforces `ty` on
  `src/agt` beside Ruff.
- The composer module's own description no longer says it is "an OpenCode-shaped
  prompt delimited by heavy bars" with a fixed-column menu — neither has been
  true since the Claude Code frame landed. A docstring that describes behaviour
  the code does not have is worse than none: it is the design record.

### Fixed

- The goal loop never actually ran. The evaluator awaited a synchronous model
  lookup, so every judge call failed; and the continuation turn was queued from
  the finishing turn's `finally` block, where the session still counts as
  running, so it was never started. A queued turn could also be started twice.
  The judge now resolves the session's real model, the queue is drained when a
  turn truly finishes, and one task per turn row is guaranteed.
- `/cost` was resolved through the alias table before dispatch and silently ran
  `/usage`, losing its price line; it keeps its own handler again.
- `terminate_agent` could return while the process still read `stopping`: it now
  awaits the exit watcher's terminal status write.
- A queue read in flight during page teardown no longer touches a widget with no
  active app.

## [0.1.0] - 2026-12-03

### Fixed

- Slash commands typed in the composer were sent to the agent as chat text, so
  `/sessions` appeared in the transcript and never navigated. A leading `/name`
  is now resolved as a command before anything is sent, on both the session and
  the agent page; text with a slash elsewhere (`src/agt`) is still prose.
- An explicitly terminated process was recorded as failed when it died from the
  SIGTERM itself rather than exiting 0, which made the restart policy consider a
  deliberate stop a crash and made `test_graceful_termination_no_restart` flake.
  A stop the supervisor asked for is now classified as `explicit` however the
  process dies.

### Changed

- The composer placeholder said `@ for files`, which has never existed; `@`
  addresses an agent in the session, so it now says `@ for agents`.

### Removed

- The `sent to <agent id>` notice after submitting a message. The message
  already appears in the transcript, so the banner was noise; failures still
  notify.

### Added

- A help page (`/help`, or `?` on an empty prompt) replacing the one-line
  notice. It lists every page key, every composer key and every command,
  generated from `agt.tui.commands` so it cannot drift from what works, and it
  re-lays itself out at narrow widths instead of wrapping past the frame.
  The status line has always advertised `? shortcuts`; nothing was bound to it.
- `[model]` configuration section (`base_url`, `name`, `api_key`, `timeout`,
  `temperature`) as the single place a model endpoint is configured. The
  orchestrator forwards it to every spawned agent as `AGT_MODEL_BASE_URL`,
  `AGT_MODEL_API_KEY`, `AGT_MODEL_TIMEOUT` and `AGT_MODEL_TEMPERATURE`, and
  new root agents take their model from `[model] name`. The settings page
  shows the effective endpoint and model.
- The TUI opens a fresh session on launch and puts the cursor in that
  session's composer, so the first keystroke types into the prompt. Every
  navigation to a page that carries a composer focuses it; home, the agent
  hub, keeps its table focused.
- A slash-command menu in the composer (`/` lists, typing filters, `↑`/`↓`
  select, `tab` completes, `escape` closes), backed by one registry in
  `agt.tui.commands` that the command palette, `/help` and the menu all share.
- `@agent-name message` works from the agent page too, so the root can address a
  subagent without going back to the session page.

- Runtime daemon (`agt daemon`) with durable SQLite persistence, migrations,
  and recovery of sessions, agents, tasks and durable broker messages after
  restart (Phases 1, 4, 10).
- Unix Domain Socket IPC with versioned NDJSON protocol, peer-credential
  authentication, agent registration validation, heartbeats, bounded
  outbound buffering and slow-client protection (Phase 2).
- MPMC message broker: named/durable/ephemeral queues, competing consumers,
  publish/subscribe topics, broadcast, point-to-point, request/response,
  ACK/NACK/REJECT, visibility timeouts, retries, dead-letter queues,
  backpressure, duplicate detection (Phase 2).
- Process supervision: async spawning, incremental output capture with
  bounded buffers, registration-based readiness, heartbeats, restart
  policies (never / on_failure / always / on_disconnect) with exponential
  backoff and restart history (Phase 3).
- Session, agent, hierarchy and task domain managers with validated state
  machines; recursive subagent spawning with configurable depth and
  concurrency limits (Phases 4, 5).
- Permission manager with allow/deny/ask policies per operation category,
  persisted requests and approvals through the runtime API (Phase 4).
- Workspace management: workspace registration, per-agent Git worktree
  isolation, central ownership tracking, status/diff/log inspection,
  commit and merge with conflict reporting (Phase 7).
- Structured tool execution (`exec`, `read_file`, `list_files`,
  `write_file`, `delete_file`) with permission gating and streamed tool
  events; path-traversal protection (Phase 4/5).
- Python Agent SDK (`agt.agents.sdk.AgentClient`) over the language-neutral
  wire protocol, plus a deterministic reference agent
  (`python -m agt.examples.echo_agent`) (Phase 6).
- Multi-page Textual TUI: Home, Sessions, Session, Agents, Agent, Tasks,
  Task, Workspace, Approvals, Activity and Settings pages, composer with
  `@agent` addressing and slash commands, command palette, notifications
  (Phases 8, 9).
- CLI: `agt`, `agt attach`, `agt daemon`, `agt stop`, `agt status`,
  `agt sessions ...`, `agt agents ...`, `agt broker ...`, `agt config`,
  `agt version` (Phase 1).
- Documentation set: architecture, IPC protocol, broker semantics, agent
  SDK guide, persistence schema and keyboard shortcuts.
- Test suite covering units, broker integration, process supervision,
  runtime end-to-end flows and TUI navigation; CI workflow enforcing the
  >90% coverage gate.

[Unreleased]: https://github.com/agt/agt/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/agt/agt/releases/tag/v0.1.1
[0.1.0]: https://github.com/agt/agt/releases/tag/v0.1.0
