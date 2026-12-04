# Claude Code ↔ agt parity matrix

- Status: **complete for this study (2026-12-01).** One row per Claude Code feature found by the study; counts and work packages in §4.
- Inventory behind the rows: 
- Trials: (ids `T-…`)
- Web survey: (ids `S#`)
- agt facts: (code read on `main`, 2026-12-01)

## 1. How to read this

**Evidence**: `T-…` = observed in a hands-on trial; `UX §n` / `Anim §n` = /; `Doc(slug)` = official page `https://code.claude.com/docs/en/<slug>` (digests in ); `Help` = `claude --help`; `Claim(S#)` = blog or issue only, unverified.

**Status** records whether agt has each feature:

| Value | Meaning |
|---|---|
| `done` | implemented and tested |
| `partial` | implemented with a stated limit |
| `gap` | not implemented |
| `n.a.` | not applicable to agt's architecture |
| `planned` | not yet started |

**Priority**: P0 core interaction every user hits daily · P1 expected by Claude Code users, without which parity is visibly missing · P2 nice to have · P3 skip or later. The reason is in the last column of each row (short).

agt architecture facts that shape many rows: sessions, turns, approvals, processes and agents are daemon-owned and survive any client; every client uses the same protocol; the TUI is an alternate-screen application (no scrollback renderer); queued input is kept locally in the TUI (design §4); `@` lists the session's workspace through the daemon (`workspace.list_files`).

## 2. Matrix

### 2.1 Launch, trust, renderer

| Feature | Status |
|---|---|
| Start in a conversation straight away (no home screen) |  |
| Continue most recent / resume by id or name at launch (`-c`, `-r`) |  |
| Name a session at launch; `/rename` |  |
| Fork on resume (`--fork-session`), `/branch` |  |
| Workspace trust dialog before loading project config |  |
| Trust dialog enumerates pre-approved rules, hooks, MCP servers |  |
| Project MCP server approval dialog |  |
| Start in a permission mode (`--permission-mode`) |  |
| Safe mode / bare mode / restricted mode |  |
| Worktree session (`--worktree`) |  |
| Background start (`--bg`) |  |
| Exit prints the resume command |  |
| Exit guard when background work runs ("stop tasks / move to background / stay") |  |
| Continue notice for lost background work |  |
| Alternate-screen (fullscreen) renderer: fixed composer, virtual transcript |  |
| Classic inline renderer (scrollback-based) |  |
| `/tui` switch command |  |
| In-app scrolling (PgUp/PgDn, Ctrl+Home/End), auto-follow, jump to bottom |  |
| Mouse: wheel scroll |  |
| Mouse: click to expand a collapsed item, click to place cursor, select and copy |  |
| Clipboard: OSC 52, native tool, tmux buffer; copy on select |  |
| Transcript mode with search (`/`, `n/N`), `{ }` prompt jumps, write to scrollback, open in `$EDITOR` |  |
| Sticky header with the last prompt |  |
| Focus view (`/focus`) |  |
| Side diff panel with per-turn sources (`/diff`) |  |
| Resize handling, minimum size |  |
| Force redraw (Ctrl+L) |  |
| Synchronized output / flicker control |  |
| Reduced motion, ASCII fallback |  |
| Screen-reader mode (`--ax-screen-reader`) |  |
| Terminal title, progress bar, notifications (bell, OSC) |  |
| Colour themes: dark, light, colourblind, ANSI-only, custom files |  |

### 2.2 Composer

| Feature | Status |
|---|---|
| Enter submits; Ctrl+J, Alt+Enter, `\`+Enter, Shift+Enter newline |  |
| Emacs editing keys, kill ring, undo |  |
| Kill and yank (Ctrl+K/U/W/Y); kill-ring cycle (Alt+Y) |  |
| Bounded composer height with internal scroll |  |
| History per workspace, Up/Down |  |
| Reverse history search (Ctrl+R) with scope cycling |  |
| Stash and restore draft (Ctrl+S) |  |
| Recover a cleared draft |  |
| Paste collapse to a placeholder; expand |  |
| Image paste as chips |  |
| Invisible-character stripping on paste |  |
| `/` command completion, two columns, descriptions |  |
| Unavailable commands shown with the reason |  |
| "Did you mean" for unknown commands |  |
| Mid-prompt `/` completion |  |
| Argument hint after Tab |  |
| `@` file mention |  |
| `@` agent mention, `@` MCP resource |  |
| `!` shell mode |  |
| `#` memory shortcut |  |
| Emoji shortcodes |  |
| `?` shortcut panel |  |
| External editor (Ctrl+G, Ctrl+X Ctrl+E) |  |
| Prompt suggestions |  |
| Spell check |  |
| Voice dictation |  |
| Vim editing mode |  |
| Queue while busy; list of queued input |  |
| Take back queued input |  |
| Send now / steer the running turn |  |
| Queue-only submit; mid-turn injection |  |
| Interrupt (Esc) |  |
| Double-press Ctrl+C to leave |  |
| Per-session prompt colour and name on the rule |  |
| Footer hints that change with state |  |

### 2.3 Slash commands

agt's commands on `main` (design §7): `/help /sessions /resume /approvals /tasks /agents /new /clear /back /interrupt /cancel /steer /archive /fork /mode /background /foreground /attach /detach /history /unqueue /theme /status /config /refresh /stop /retry /exit`; `/permissions /plan` are registered but unavailable with the missing capability named; `/model /compact /context /usage /cost /diff` work when the server lists their methods. Rows below give Claude Code's command first.

| Feature | Status |
|---|---|
| `/help` |  |
| `/clear` (`/new`, `/reset`) |  |
| `/exit` (`/quit`) |  |
| `/resume [session]` |  |
| `/status` |  |
| `/model [name]` |  |
| `/effort [level]` |  |
| `/fast` |  |
| `/permissions` |  |
| `/plan [text]` |  |
| `/compact [focus]` |  |
| `/autocompact` |  |
| `/context [all]` |  |
| `/usage` (`/cost`, `/stats`) |  |
| `/rewind` (`/checkpoint`, `/undo`) |  |
| `/branch [name]` |  |
| `/fork [prompt]` (copy to a background session) |  |
| `/background` (`/bg`) |  |
| `/rename [name]` |  |
| `/export [file]` |  |
| `/copy [N]` |  |
| `/diff` |  |
| `/tasks` (`/bashes`) |  |
| `/agents`, `/list-agents` (`/peers`) |  |
| `/subtask <task>` |  |
| `/btw [question]` |  |
| `/goal [condition]` |  |
| `/loop [interval] [prompt]` |  |
| `/recap` |  |
| `/config [key=value]` |  |
| `/theme` |  |
| `/keybindings` |  |
| `/statusline` |  |
| `/output-style [style]` |  |
| `/memory`, `/init` |  |
| `/hooks` |  |
| `/skills`, `/reload-skills` |  |
| `/plugin`, `/reload-plugins` |  |
| `/mcp` |  |
| `/sandbox` |  |
| `/add-dir`, `/cd` |  |
| `/focus`, `/scroll-speed`, `/color`, `/terminal-setup`, `/tui` |  |
| `/doctor`, `/debug`, `/feedback`, `/bug`, `/release-notes`, `/heapdump` |  |
| `/code-review`, `/review`, `/security-review`, `/simplify`, `/batch`, `/run`, `/verify`, `/deep-research`, `/insights`, `/team-onboarding`, `/update-config`, `/fewer-permission-prompts`, `/workflows`, `/dataviz`, `/loop`-style bundled skills |  |
| `/login`, `/logout`, `/upgrade`, `/usage-credits`, `/passes`, `/privacy-settings`, `/rate-limit-options`, `/mobile`, `/desktop`, `/remote-control`, `/teleport`, `/remote-env`, `/web-setup`, `/schedule`, `/autofix-pr`, `/ultrareview`, `/ship`, `/steward`, `/install-github-app`, `/install-slack-app`, `/chrome`, `/voice`, `/advisor`, `/artifacts`, `/design*`, `/slides`, `/motion`, `/whiteboard`, `/stickers`, `/radio`, `/powerup`, `/import`, `/setup-bedrock`, `/setup-vertex`, `/restart`, `/stop`, `/skill-doctor`, `/auto-mode-setup`, `/claude-*` |  |
| Custom command files with `$ARGUMENTS` |  |
| MCP prompts as commands |  |
| Skill stacking `/a /b text` |  |
| Unknown command handled locally |  |
| Command palette over all commands |  |
| Commands run while a turn is busy (`/status`, `/tasks`, `/usage`, `/model`) |  |
| Dialog dismissal leaves a transcript line |  |

### 2.4 Keybindings

| Feature | Status |
|---|---|
| Submit / newline / editing / history / interrupt / quit defaults |  |
| Mode cycle (Shift+Tab) and footer indicator |  |
| Detail view toggle (Ctrl+O) |  |
| Task list (Ctrl+T) |  |
| Model picker key (Alt+P), thinking toggle (Alt+T), fast (Alt+O) |  |
| Background the running command (Ctrl+B) |  |
| Stop all agents (Ctrl+X Ctrl+K ×2) |  |
| Footer navigation (Down to focus counters, Enter, `x` stop) |  |
| User keybindings file, hot reload, `null` unbind |  |
| Named contexts (27) and `namespace:action` ids |  |
| Chords with a prefix |  |
| Bind a key to a slash command (`command:<name>`) |  |
| Reserved and invalid bindings are reported |  |
| Dialog keys: tabs, list paging, `j/k`, number picks |  |
| Transcript-mode keys (search, jump prompts, page) |  |
| Selection and copy keys |  |
| Ctrl+Z suspend |  |
| Single help overlay generated from the registry |  |

### 2.5 Conversation rendering, tools, thinking

| Feature | Status |
|---|---|
| Markdown: headings, lists, tables, quotes, links, code |  |
| Syntax highlighting in code and diffs |  |
| Streaming text with caret |  |
| Tool call row: glyph, name, argument, state, duration |  |
| Three-line preview with `… +N lines` and expand |  |
| Numbered diffs with word-level emphasis |  |
| Grouping of reads and searches into one line |  |
| Live tail of a running command |  |
| Reasoning summary line |  |
| Thinking time escalation wording |  |
| Turn summary (duration, tokens, cost) |  |
| Detailed transcript with time and model stamps |  |
| Task checklist (todo list) |  |
| AskUserQuestion dialog (options, free text, "chat about this") |  |
| Skill load line, MCP call line, scheduled-task line |  |
| Subagent line, backgrounded agent line, finished line |  |
| Agent list in the footer with "waiting on N shells" |  |
| `Loaded <rule file>` line when a rule applies |  |
| Hyperlinks (OSC 8), issue and PR links, PR badge |  |
| Session recap after absence |  |
| Animations: spinner, shimmer, blink, flash |  |
| Turn duration setting, tips setting, verbose output |  |

### 2.6 Permissions, modes, plan

| Feature | Status |
|---|---|
| Approval prompt: title, requester, subject, options, comment |  |
| Approve once |  |
| Approve for session / workspace / project ("don't ask again") |  |
| Edit-before-approve, amend with Tab |  |
| Approval decided by another client |  |
| Permission modes: manual, accept edits, plan, auto, dontAsk, bypass |  |
| Mode cycle key and footer indicator |  |
| "Approve and switch mode" option in prompts |  |
| Plan mode: read-only exploration, plan file, approval dialog |  |
| Plan stored as a file, editable in `$EDITOR` |  |
| Auto mode with a classifier |  |
| Rules allow / ask / deny, shell-aware matching, project scope |  |
| "Don't ask again" writes a rule to project local settings |  |
| `/permissions` dialog with tabs and search |  |
| Recently blocked list with retry |  |
| Hook-based deny with message |  |
| Protected paths and critical-path removal prompts |  |
| Working directories (`--add-dir`, `additionalDirectories`) |  |
| Sandbox: OS-level confinement, `/sandbox` |  |
| Workspace trust record |  |
| Subagent attribution in prompts |  |
| Notification when approval is waiting |  |

### 2.7 Sessions, context, rewind

| Feature | Status |
|---|---|
| Durable sessions that survive client exit; reattach |  |
| Multiple clients on one session |  |
| Session picker: search, preview, rename, filters by branch/worktree/all projects |  |
| New-session form |  |
| Fork / branch |  |
| Rewind conversation to a prompt |  |
| Rewind file changes |  |
| Rewind menu actions incl. "summarize from/up to here" |  |
| Esc Esc opens the rewind menu |  |
| Automatic compaction, never deletes history |  |
| Manual compaction with focus text |  |
| Context usage grid and breakdown |  |
| Usage dialog: cost, time, tokens, cache hit rate |  |
| Rate-limit and plan-limit display |  |
| Usage-limit wait and auto-continue |  |
| Overview of all sessions grouped by state; peek and reply without attaching |  |
| Worktree isolation for background sessions |  |
| Resume dialog showing usage estimate for long sessions |  |
| Remote Control, cloud sessions, teleport, desktop, mobile |  |
| Session export to text |  |
| Prompt cache indicator (warm/cold, TTL) |  |
| Session name and colour in the prompt rule |  |

### 2.8 Background work, Monitor, scheduling

| Feature | Status |
|---|---|
| Model starts a background shell (`run_in_background`) |  |
| Footer counter of running shells/monitors; focus with Down |  |
| List and detail view with live output; stop with `x` |  |
| Completion notice becomes an agent turn |  |
| Move a running foreground command to the background (Ctrl+B) |  |
| Auto-background on timeout |  |
| Output cap and memory-pressure reaping |  |
| Background process survives the turn and the client |  |
| **Monitor**: each output line (batched) wakes the agent |  |
| Monitor deadline with expiry notice |  |
| Monitor record is durable (owner session, process, description, deadline, state) |  |
| Monitor end states: stream ended / script failed (exit N) / stopped by user / expired |  |
| Monitor stdout only; stderr not delivered |  |
| Monitor permission follows shell rules (deny `Bash` removes Monitor) |  |
| Monitor events do not spam the model when told to stay silent |  |
| Monitor row in task list, footer count, turn summary "still running" |  |
| Stop a monitor by user (`x`) or by the agent (`TaskStop`) |  |
| Monitor over WebSocket |  |
| Plugin-declared monitors |  |
| Events fire a "prompt submitted" hook |  |
| Scheduled and recurring prompts (`/loop`, `CronCreate`) |  |
| Self-paced loop (`ScheduleWakeup`) |  |
| Cloud scheduled tasks |  |
| `/goal`: evaluator checks a condition after every turn |  |
| Subagents: foreground and background, switcher, child transcript |  |
| Subagent file definitions (*.md`) |  |
| Subagent outlives its turn while it waits on a shell |  |
| Agent teams |  |
| Workflows (`/workflows`, `/batch`, `/deep-research`) |  |

### 2.9 Customisation and extension mechanisms

| Feature | Status |
|---|---|
| Instruction files: `CLAUDE.md` chain, rules with `paths:`, `@` imports, `AGENTS.md` fallback |  |
| Auto memory (Claude-written notes) |  |
| User-level instructions |  |
| Hooks: lifecycle events with command handlers that can block or add context |  |
| Hook handler types `http`, `prompt`, `agent`, `mcp_tool` |  |
| Skills: `SKILL.md`, model-loaded by description, `/name` |  |
| Custom slash commands / prompt templates with `$ARGUMENTS` |  |
| Custom subagents (frontmatter files) |  |
| MCP servers: tools, prompts, resources, approval, scopes, OAuth |  |
| MCP elicitation, channels, `list_changed`, tool search |  |
| Output styles |  |
| Status line command fed JSON |  |
| Themes as files (`base` + token overrides) |  |
| Keybindings file |  |
| Plugins: a directory bundling commands, skills, agents, hooks, MCP/LSP servers, monitors, output styles, themes |  |
| Plugin install scopes user / project / local; marketplace file; add/remove |  |
| `/reload-plugins` without restart; plugin monitors start on reload |  |
| Plugin validator listing provided components and undeclared hosts |  |
| Session-only plugin (`--plugin-dir`) |  |
| Mods: UI extensions (band above prompt, panes) with built-in guard |  |
| Plugin supply-chain controls (trust prompt, no auto-approve, allow-list) |  |
| Bundled skills (`/code-review`, `/simplify`, `/run`, …) |  |
| Custom status line fields: model, context, cost, vim mode |  |
| IDE integration (`/ide`, selection context, diagnostics) |  |
| Chrome integration |  |
| LSP code intelligence |  |

### 2.10 Headless, SDK, platform surfaces

| Feature | Status |
|---|---|
| One-shot prompt `claude -p "…"` with text / json / stream-json output |  |
| Resume or continue in headless runs |  |
| Structured output (`--json-schema`), budget cap, tool allow-list flags |  |
| Stream events: init, status, hook, partial deltas, result with denials |  |
| Permission prompt tool for unattended runs |  |
| Print mode waits for background work at exit |  |
| SDK for external clients |  |
| Doctor (`claude doctor`) |  |
| Update / install / auth / purge subcommands |  |
| Shell completions |  |
| Debug log, `--debug` flags |  |
| Multiple model providers / gateway |  |
| Model aliases, `opusplan`, fallback model |  |
| Effort levels and `ultrathink` keyword |  |
| Fast mode |  |
| Advisor second model |  |
| Git worktree creation per session |  |
| PR and CI integration (`/autofix-pr`, GitHub app) |  |
| Remote and cloud execution of tools |  |
| Telemetry opt-out, privacy |  |

## 3. Where agt is ahead of, or should differ from, Claude Code

These come from the trials and should not be copied.

| Feature | Status |
|---|---|
| Background work dies with the session; `--continue` cannot re-arm a monitor |  |
| Exit asks whether to stop tasks |  |
| One session in two terminals corrupts the transcript |  |
| Every Monitor batch costs a model turn even when told to stay silent |  |
| Monitor bursts collapse to the first line in the collapsed row and truncate near 200 lines |  |
| Reserved or invalid key bindings fail silently |  |
| Unavailable commands are invisible or error out |  |
| `/diff` shows nothing for untracked files |  |
| `/plugin` detail omits some component kinds; uninstall leaves a cache copy |  |
| `MCP` prompt label differs from the accepted command name |  |
| Plan mode needs a server-side classifier for subagent calls |  |
| Auto mode depends on a server-side classifier |  |
| Rewind list includes slash commands as rows |  |
| Vim NORMAL mode shows no indicator |  |
| Classic renderer duplicates scrollback on resize (Claude Code's reason for fullscreen) |  |

## 4. Summary

### 4.1 Counts

Rows in §2 (a row may stand for several commands or keys; the bundled-skill and account-command rows stand for about 80 commands):

| Status | Rows | of which P0 | P1 | P2 | P3 |
|---|---|---|---|---|---|
| `has` | 86 | 39 | 37 | 8 | 2 |
| `partial` | 73 | 7 | 40 | 19 | 7 |
| `missing` | 101 | 4 | 26 | 39 | 32 |
| `n.a.` | 18 | 0 | 0 | 0 | 18 |
| **all** | **278** | **50** | **103** | **66** | **59** |

The counts are recomputed from §2 after WP8 (`agt -p` and the launch flags), WP4 (the rewind rows of ADR 0021) and the WP2/WP3 TUI wiring (2026-12-02), which flipped `@`, `/model`, `/compact`, `/diff`, busy-time commands and the compaction rows to `has` and several others to `partial`; the one P2–P3 row is counted under P2. Reading: of 50 P0 rows agt has 39, and 11 are open (7 partial, 4 missing). Of 103 P1 rows agt has 37 and 66 are open. The strongest areas are transcript rendering, approval prompt, queue and steer, palette, themes, animation and durable detach and reattach. The weakest are approval modes and plan mode, context and model control, Monitor-style triggers, customisation (nothing reaches the TUI from a config file) and the whole extension family.

### 4.2 The 11 open P0 rows

| Row | Needed |
|---|---|
| Resume or continue at launch | resume by name (flags by id, `-c` and the picker exist, WP8) |
| Mouse wheel (opt-in today) | on by default or auto-detected |
| ~~`@` file mention (session paths only)~~ | done: `workspace.list_files` wired in the TUI |
| ~~`/model`~~ | done: `session.set_model`, `model.list` wired in the TUI |
| `/plan`, plan mode, permission modes, mode cycle key and indicator (5 rows) | approval modes and plan mode in the application |
| Approve for session or project | grant scopes on `permission.approve` |
| `/tasks` view, list with live output and stop | `process.logs`, stop wiring, TUI keys |
| Live tail of a running command | render `tool.execution.output` frames |
| Session picker preview and rename | TUI |

### 4.3 P0 and P1 gaps grouped into work packages

Order is by dependency and user value. "Daemon first" means the TUI row stays `unavailable` with the named reason until the capability exists (agt's rule against cosmetic toggles).

| Package | Contents (rows) | Side | Priority |
|---|---|---|---|
| **WP1 Approval modes, plan mode, grants** | permission modes; Shift+Tab cycle and footer indicator; "approve and switch mode"; plan mode enforced in the application with a plan item and approval dialog; plan file editable externally; `AskUserQuestion`-style question dialog; grant scopes on approve (`session`, `workspace`, `project`) and refusal reason; "don't ask again" persisted as a rule; read-only rule listing (`/permissions`); protected-path defaults; workspace trust record and dialog | Daemon first, then TUI | P0 |
| **WP2 Workspace services** | `workspace.list_files` for `@`; `workspace.diff/status` for `/diff` and a review panel (include untracked files); `!` user shell command whose output enters context; instruction-file chain (parent walk, user file, path rules, imports) with `/memory` listing and `/init` | Daemon + TUI | P0 (`@`), P1 |
| **WP3 Model, context, usage** | durable model and effort switch (`/model`, `/effort`); manual `session.compact` with focus text; context accounting (model window, categories) and `/context`; `session.usage`, pricing for cost, cache stats and `/usage` | Daemon + TUI | P0 (`/model`), P1 |
| **WP4 Rewind and branching** | ~~file snapshots and restore; conversation rewind; Esc Esc menu~~ (done, ADR 0021: `session.rewind`, four of the six actions); ranged compaction for "summarize from/up to"; `/branch` with fork point; `/rename`; `/export` | Daemon + TUI | P1 |
| **WP5 Background work and Monitor** | `process.logs` and stop wiring; tasks overlay with live output, stop and signal keys; footer focus; process-exit and output-line triggers that start or queue a turn; durable monitor record with deadline, expiry event, end states; batching with per-event cap; line filter; Monitor permission = shell permission; promote a running tool to the background (Ctrl+B) | Daemon + TUI | P0 (list, output, stop), P1 |
| **WP6 Transcript and composer ergonomics (TUI only)** | **done (2026-12-02):** click to expand; `/copy` with OSC 52; transcript search and prompt jumps; reverse-search scope cycling; per-workspace history with a host store; stash; external editor (Ctrl+G); vim mode; `?` shortcuts panel and state hints; mouse on by default; kill-ring cycle; `(ctrl+o to expand)` hints; detailed-view stamps; queue take-back with Up/Esc. **Open:** live tool-output tail already renders durable `tool.execution.output` (the `stream.notify` channel is daemon work, WP5); drag selection and copy on select; session picker preview and rename (`/rename` needs a `session.update` request in the client runner); resume dialogs; todo checklist (daemon item kind); `!` shell mode (daemon, WP2); `#` memory (n.a.) | TUI | P0 (tail, wheel, picker), P1 |
| **WP7 Customisation wiring** | pass `TuiConfig` from the config file to the TUI (`HOOK(tui-config)`); theme picker and theme files; keybindings file with hot reload and warnings; `/keybindings`; read-write `/config`; custom command files shared through the daemon; user status command | CLI + TUI (+ daemon for commands) | P1 |
| **WP8 Headless and launch flags** | `agt -p` with `--output-format text|json|stream-json`, `--model`, `--permission-mode`, `--resume/--continue`; open the TUI on a session; stream mapping; print mode waits for background work | CLI | P0 (`-p`, resume), P1 |
| **WP9 Agents** | model-facing delegate tool and `agent.delegate`; child result to parent; per-child usage; file-based agent definitions; agent hub screen (see ); steer honoured by the runner | Daemon + TUI | P1 |
| **WP10 Ecosystem** | skills registry and `/skills` (`agt-skills`); MCP client and `/mcp` with per-server approval (`agt-mcp`); instruction and plugin trust rules defined before plugins land | Daemon + TUI | P1 (skills, MCP); hooks, output styles, plugins P2 |

### 4.4 Daemon capabilities required

| Capability | Needed by | Status on main |
|---|---|---|
| Session approval mode and plan mode enforcement | WP1 | missing (in flight) |
| Grant scopes and refusal reason on `permission.approve`; rule listing | WP1 | missing; server rejects non-`once` |
| Question request and answer (`AskUserQuestion`) | WP1 | missing |
| Workspace trust record | WP1 | missing |
| `workspace.list_files`, `workspace.diff/status` | WP2 | has (daemon and TUI) |
| User shell command into session context | WP2 | missing |
| Instruction-file discovery chain and listing | WP2 | partial |
| Durable model and effort switch, `model.list` | WP3 | has (daemon and TUI) |
| `session.compact` and context accounting | WP3 | has (daemon and TUI); no per-category accounting |
| `session.usage`, pricing | WP3 | `session.usage` has (daemon and TUI); pricing depends on the configured price table |
| File snapshots and restore; conversation rewind | WP4 | has — `session.rewind`, `session.checkpoints.list`, `files.changed` (ADR 0021); `checkpoint.create` and `workspace.snapshot/restore` stay not yet |
| `process.logs`, `ProcessControl` backend for stop and signal | WP5 | not yet / partial |
| Event-triggered turns (process exit, output line) with batching | WP5 | missing |
| Durable monitor record with deadline | WP5 | missing |
| Promote a running tool execution to a managed process | WP5 | missing |
| Live tool output to the hub (`stream.notify`) | WP5, WP6 | missing (in flight) |
| Todo item kind and tool | WP6 | missing |
| Prompt-template (custom command) registry | WP7 | missing |
| `agent.delegate`, delegate tool, child result reporting | WP9 | not yet (in flight) |
| Skills registry, `skill.list`; MCP client | WP10 | missing (in flight) |
| Hook runner; scheduler (`/loop`); goal evaluator; output-style profile | P2 items | missing |
| Image input | P2 | server rejects |

### 4.5 Decisions the study suggests

1. Build WP1 and WP8 first: without modes and plan mode agt cannot match the default Claude Code workflow, and without `-p` it cannot be scripted. Both are daemon or CLI work that every client then shares.
2. WP5 is where agt can be better than Claude Code. The daemon already owns processes; adding the monitor record and triggers gives Monitor semantics that survive client exit and daemon restart, which Claude Code's do not (T-MON-06).
3. Do not build an auto-mode classifier; the first version of "auto" can be `accept_edits` plus rules.
4. Wire `TuiConfig` from the CLI before adding customisation features; otherwise WP7 rows are unreachable.
5. Define plugin trust (no auto-approval, undeclared hosts flagged, reversible install) before any plugin loader, using the weaknesses in `claude-code-tui-features.md` §4 and the supply-chain claims (S12 to S14).
