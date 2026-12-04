# Claude Code ↔ agt parity matrix

- Status: **complete for this study (2026-12-01).** One row per Claude Code feature found by the study; counts and work packages in §4.
- Inventory behind the rows: `docs/research/tui/claude-code-tui-features.md`
- Trials: `docs/tui/claude-code-hands-on-journal.md` (ids `T-…`)
- Web survey: `docs/research/tui/handoff/survey-sources.md` (ids `S#`)
- agt facts: `docs/research/tui/source-notes/agt-status-facts.md` (code read on `main`, 2026-12-01)

## 1. How to read this

**Evidence**: `T-…` = observed in a hands-on trial; `UX §n` / `Anim §n` = `docs/tui/ux-research.md` / `docs/tui/animation-research.md`; `Doc(slug)` = official page `https://code.claude.com/docs/en/<slug>` (digests in `docs/research/tui/handoff/`); `Help` = `claude --help`; `Claim(S#)` = blog or issue only, unverified.

**agt today** is judged against `main` (code, `docs/tui/design.md`, `docs/tui/keybindings.md`, `docs/api/implementation-status.md`, `prds/02-wave-plan.md`):

| Value | Meaning |
|---|---|
| `has` | exists on `main` and is wired |
| `partial` | exists with a stated limit, or the TUI half exists without the daemon half |
| `missing` | not on `main`. `(in flight)` = the wave plan lists an implementation agent working on it; it may merge before this matrix is read |
| `n.a.` | does not apply to agt's architecture or depends on Anthropic accounts or services |

**Needs**: `TUI` = client-only work; `Daemon: <capability>` = a named daemon or protocol capability (several clients share it); `CLI` = `agt-cli`.

**Priority**: P0 core interaction every user hits daily · P1 expected by Claude Code users, without which parity is visibly missing · P2 nice to have · P3 skip or later. The reason is in the last column of each row (short).

agt architecture facts that shape many rows: sessions, turns, approvals, processes and agents are daemon-owned and survive any client; every client uses the same protocol; the TUI is an alternate-screen application (no scrollback renderer); queued input is kept locally in the TUI (design §4); `@` lists the session's workspace through the daemon (`workspace.list_files`).

## 2. Matrix

### 2.1 Launch, trust, renderer

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Start in a conversation straight away (no home screen) | UX §1, Doc(agent-view) | | | P0 · core |
| Continue most recent / resume by id or name at launch (`-c`, `-r`) | Help, Doc(sessions) | | | P0 · daily use |
| Name a session at launch; `/rename` | Help, T-MISC-01 | | | P1 · common |
| Fork on resume (`--fork-session`), `/branch` | Help, T-EDIT-01 | | | P1 · common |
| Workspace trust dialog before loading project config | T-LAUNCH-01, UX §10.2 | | | P1 · security |
| Trust dialog enumerates pre-approved rules, hooks, MCP servers | T-LAUNCH-01 | | | P1 · security |
| Project MCP server approval dialog | T-MCP-01 | | | P2 · with MCP |
| Start in a permission mode (`--permission-mode`) | Help, Doc(permission-modes) | | | P1 · common |
| Safe mode / bare mode / restricted mode | Help, Doc(headless) | | | P2 · after extensions |
| Worktree session (`--worktree`) | Help, Doc(worktrees) | | | P2 · ties to subagent isolation |
| Background start (`--bg`) | Help, Doc(agent-view) | | | P2 · small |
| Exit prints the resume command | T-EXIT-01, UX §13.1 | | | P2 · convenience |
| Exit guard when background work runs ("stop tasks / move to background / stay") | T-MON-06 | | | P3 · design already safer |
| Continue notice for lost background work | T-MON-06 | | | P3 |
| Alternate-screen (fullscreen) renderer: fixed composer, virtual transcript | T-FS-01, Doc(fullscreen) | | | P0 · core |
| Classic inline renderer (scrollback-based) | UX §2 | | | P3 · design choice |
| `/tui` switch command | T-FS-01 | | | P3 |
| In-app scrolling (PgUp/PgDn, Ctrl+Home/End), auto-follow, jump to bottom | T-FS-01 | | | P0 · core |
| Mouse: wheel scroll | T-FS-01 | | | P0 |
| Mouse: click to expand a collapsed item, click to place cursor, select and copy | T-FS-01, Doc(fullscreen) | | | P1 · parity with fullscreen |
| Clipboard: OSC 52, native tool, tmux buffer; copy on select | Doc(fullscreen) | | | P1 · needed because the alt screen blocks native selection |
| Transcript mode with search (`/`, `n/N`), `{ }` prompt jumps, write to scrollback, open in `$EDITOR` | T-FS-01, Doc(fullscreen) | | | P1 · long sessions |
| Sticky header with the last prompt | Doc(fullscreen) | | | P2 |
| Focus view (`/focus`) | T-FS-01 | | | P2 |
| Side diff panel with per-turn sources (`/diff`) | T-EDIT-01, Doc(interactive-mode) | | | P1 · review loop |
| Resize handling, minimum size | UX §8.3, Anim §4.9 | | | P0 |
| Force redraw (Ctrl+L) | Doc(interactive-mode) | | | P2 |
| Synchronized output / flicker control | Claim(S15, S18) | | | P2 |
| Reduced motion, ASCII fallback | Anim §6 | | | P1 |
| Screen-reader mode (`--ax-screen-reader`) | Doc(accessibility) | | | P2 · accessibility |
| Terminal title, progress bar, notifications (bell, OSC) | Doc(terminal-config) | | | P2 |
| Colour themes: dark, light, colourblind, ANSI-only, custom files | T-THEME-01 | | | P1 · customisation is unreachable |

### 2.2 Composer

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Enter submits; Ctrl+J, Alt+Enter, `\`+Enter, Shift+Enter newline | UX §11.2 | | | P0 |
| Emacs editing keys, kill ring, undo | UX §7 | | | P0 |
| Kill and yank (Ctrl+K/U/W/Y); kill-ring cycle (Alt+Y) | Doc(interactive-mode) | | | P3 |
| Bounded composer height with internal scroll | UX §11.1 | | | P0 |
| History per workspace, Up/Down | UX §11.3 | | | P0 |
| Reverse history search (Ctrl+R) with scope cycling | T-COMPOSER-01 | | | P1 |
| Stash and restore draft (Ctrl+S) | T-COMPOSER-01 | | | P2 |
| Recover a cleared draft | Doc(interactive-mode) | | | P1 |
| Paste collapse to a placeholder; expand | T-COMPOSER-01 | | | P1 |
| Image paste as chips | Doc(interactive-mode) | | | P2 |
| Invisible-character stripping on paste | Doc(interactive-mode) | | | P2 |
| `/` command completion, two columns, descriptions | UX §11.5 | | | P0 |
| Unavailable commands shown with the reason | (agt design) | | | P0 |
| "Did you mean" for unknown commands | UX §11.5 | | | P1 |
| Mid-prompt `/` completion | Doc(interactive-mode) | | | P3 |
| Argument hint after Tab | T-MCP-02 | | | P3 |
| `@` file mention | T-COMPOSER-01 | | | P0 · daily use |
| `@` agent mention, `@` MCP resource | T-MCP-04 | | | P2 |
| `!` shell mode | T-BANG-01 | | | P1 · common |
| `#` memory shortcut | Claim(S50) | | | P3 |
| Emoji shortcodes | Doc(interactive-mode) | | | P3 |
| `?` shortcut panel | UX §7 | | | P1 |
| External editor (Ctrl+G, Ctrl+X Ctrl+E) | Doc(interactive-mode) | | | P1 · long prompts |
| Prompt suggestions | Doc(interactive-mode) | | | P3 |
| Spell check | Doc(interactive-mode) | | | P3 |
| Voice dictation | Doc(voice-dictation) | | | P3 |
| Vim editing mode | T-CFG-01 | | | P2 · loyal users |
| Queue while busy; list of queued input | UX §11.4 | | | P0 |
| Take back queued input | UX §11.4 | | | P1 |
| Send now / steer the running turn | Doc(interactive-mode) | | | P1 |
| Queue-only submit; mid-turn injection | Doc(keybindings) | | | P2 |
| Interrupt (Esc) | UX §7 | | | P0 |
| Double-press Ctrl+C to leave | UX §7 | | | P0 |
| Per-session prompt colour and name on the rule | T-MISC-01 | | | P3 |
| Footer hints that change with state | UX §12.1 | | | P1 |

### 2.3 Slash commands

agt's commands on `main` (design §7): `/help /sessions /resume /approvals /tasks /agents /new /clear /back /interrupt /cancel /steer /archive /fork /mode /background /foreground /attach /detach /history /unqueue /theme /status /config /refresh /stop /retry /exit`; `/permissions /plan` are registered but unavailable with the missing capability named; `/model /compact /context /usage /cost /diff` work when the server lists their methods. Rows below give Claude Code's command first.

| Command | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| `/help` | T-MISC-01 | | | P0 |
| `/clear` (`/new`, `/reset`) | UX §13.1 | | | P0 |
| `/exit` (`/quit`) | T-EXIT-01 | | | P0 |
| `/resume [session]` | UX §13.1 | | | P0 |
| `/status` | T-MISC-01 | | | P0 |
| `/model [name]` | T-MISC-01 | | | P0 · model choice is basic |
| `/effort [level]` | T-MISC-01 | | | P1 |
| `/fast` | Doc(fast-mode) | | | P3 |
| `/permissions` | T-PERM-01 | | | P1 |
| `/plan [text]` | T-PLAN-01 | | | P0 · core workflow |
| `/compact [focus]` | UX §1.6 | | | P1 |
| `/autocompact` | Doc(commands) | | | P2 |
| `/context [all]` | T-MEM-01 | | | P1 |
| `/usage` (`/cost`, `/stats`) | T-MISC-01 | | | P1 · cost visibility |
| `/rewind` (`/checkpoint`, `/undo`) | T-EDIT-01 | | | P1 |
| `/branch [name]` | T-EDIT-01 | | | P1 |
| `/fork [prompt]` (copy to a background session) | Doc(agent-view) | | | P2 |
| `/background` (`/bg`) | T-BG-01 | | | P1 |
| `/rename [name]` | T-MISC-01 | | | P1 |
| `/export [file]` | T-EDIT-01 | | | P2 |
| `/copy [N]` | Doc(commands) | | | P1 |
| `/diff` | T-EDIT-01 | | | P1 |
| `/tasks` (`/bashes`) | T-MON-02, T-MON-08 | | | P0 |
| `/agents`, `/list-agents` (`/peers`) | UX §9.4 | | | P1 |
| `/subtask <task>` | Doc(commands) | | | P2 |
| `/btw [question]` | T-EDIT-01 | | | P2 |
| `/goal [condition]` | T-GOAL-01 | | | P2 · see §3 |
| `/loop [interval] [prompt]` | T-LOOP-01 | | | P2 |
| `/recap` | Doc(interactive-mode) | | | P3 |
| `/config [key=value]` | T-CFG-01 | | | P1 |
| `/theme` | T-THEME-01 | | | P1 |
| `/keybindings` | T-KEY-01 | | | P1 |
| `/statusline` | T-STATUS-01 | | | P2 |
| `/output-style [style]` | T-STYLE-01 | | | P2 |
| `/memory`, `/init` | T-MEM-01 | | | P1 |
| `/hooks` | T-HOOK-02 | | | P2 |
| `/skills`, `/reload-skills` | T-MEM-01 | | | P1 |
| `/plugin`, `/reload-plugins` | T-PLUG-06 | | | P2 |
| `/mcp` | T-MCP-05 | | | P1 |
| `/sandbox` | T-MISC-01 | | | P2 |
| `/add-dir`, `/cd` | Doc(commands) | | | P2 |
| `/focus`, `/scroll-speed`, `/color`, `/terminal-setup`, `/tui` | T-FS-01, T-MISC-01 | | | P2–P3 |
| `/doctor`, `/debug`, `/feedback`, `/bug`, `/release-notes`, `/heapdump` | T-MISC-01 | | | P2 |
| `/code-review`, `/review`, `/security-review`, `/simplify`, `/batch`, `/run`, `/verify`, `/deep-research`, `/insights`, `/team-onboarding`, `/update-config`, `/fewer-permission-prompts`, `/workflows`, `/dataviz`, `/loop`-style bundled skills | T-CMD-01 | | | P3 · content, not UI |
| `/login`, `/logout`, `/upgrade`, `/usage-credits`, `/passes`, `/privacy-settings`, `/rate-limit-options`, `/mobile`, `/desktop`, `/remote-control`, `/teleport`, `/remote-env`, `/web-setup`, `/schedule`, `/autofix-pr`, `/ultrareview`, `/ship`, `/steward`, `/install-github-app`, `/install-slack-app`, `/chrome`, `/voice`, `/advisor`, `/artifacts`, `/design*`, `/slides`, `/motion`, `/whiteboard`, `/stickers`, `/radio`, `/powerup`, `/import`, `/setup-bedrock`, `/setup-vertex`, `/restart`, `/stop`, `/skill-doctor`, `/auto-mode-setup`, `/claude-*` | Doc(commands), T-MISC-01 | | | P3 |
| Custom command files with `$ARGUMENTS` | T-CMD-02 | | | P1 |
| MCP prompts as commands | T-MCP-02 | | | P3 |
| Skill stacking `/a /b text` | Doc(commands) | | | P3 |
| Unknown command handled locally | UX §11.5 | | | P0 |
| Command palette over all commands | (agt design) | | | P1 |
| Commands run while a turn is busy (`/status`, `/tasks`, `/usage`, `/model`) | Doc(interactive-mode) | | | P1 |
| Dialog dismissal leaves a transcript line | T-HOOK-02 | | | P3 |

### 2.4 Keybindings

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Submit / newline / editing / history / interrupt / quit defaults | UX §7 | | | P0 |
| Mode cycle (Shift+Tab) and footer indicator | T-MODE-02 | | | P0 · tied to modes |
| Detail view toggle (Ctrl+O) | UX §7 | | | P0 |
| Task list (Ctrl+T) | UX §7 | | | P1 |
| Model picker key (Alt+P), thinking toggle (Alt+T), fast (Alt+O) | Doc(keybindings) | | | P2 |
| Background the running command (Ctrl+B) | T-BG-02 | | | P1 |
| Stop all agents (Ctrl+X Ctrl+K ×2) | Doc(keybindings) | | | P2 |
| Footer navigation (Down to focus counters, Enter, `x` stop) | T-MON-02 | | | P1 |
| User keybindings file, hot reload, `null` unbind | T-KEY-01 | | | P1 |
| Named contexts (27) and `namespace:action` ids | Doc(keybindings) | | | P1 |
| Chords with a prefix | T-KEY-01 | | | P2 |
| Bind a key to a slash command (`command:<name>`) | T-KEY-01 | | | P2 |
| Reserved and invalid bindings are reported | T-KEY-01 | | | P2 |
| Dialog keys: tabs, list paging, `j/k`, number picks | UX §10.4 | | | P1 |
| Transcript-mode keys (search, jump prompts, page) | T-FS-01 | | | P1 |
| Selection and copy keys | Doc(keybindings) | | | P1 |
| Ctrl+Z suspend | Doc(interactive-mode) | | | P3 |
| Single help overlay generated from the registry | UX §7 | | | P1 |

### 2.5 Conversation rendering, tools, thinking

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Markdown: headings, lists, tables, quotes, links, code | UX §8.2 | | | P0 |
| Syntax highlighting in code and diffs | UX §8.2 | | | P1 |
| Streaming text with caret | Anim §4.6 | | | P0 |
| Tool call row: glyph, name, argument, state, duration | UX §9.1 | | | P0 |
| Three-line preview with `… +N lines` and expand | UX §9.1 | | | P0 |
| Numbered diffs with word-level emphasis | UX §9.1 | | | P0 |
| Grouping of reads and searches into one line | UX §9.2 | | | P1 |
| Live tail of a running command | UX §9.3 | | | P0 · long commands look hung |
| Reasoning summary line | UX §8.1 | | | P1 |
| Thinking time escalation wording | Anim §4.3 | | | P2 |
| Turn summary (duration, tokens, cost) | UX §8.1 | | | P1 |
| Detailed transcript with time and model stamps | UX §9.2 | | | P1 |
| Task checklist (todo list) | Doc(interactive-mode) | | | P1 · visible progress |
| AskUserQuestion dialog (options, free text, "chat about this") | T-PLAN-01 | | | P1 · plan mode depends on it |
| Skill load line, MCP call line, scheduled-task line | T-SKILL-01, T-MCP-03, T-LOOP-01 | | | P2 |
| Subagent line, backgrounded agent line, finished line | T-AGENT-01 | | | P1 |
| Agent list in the footer with "waiting on N shells" | T-BG-04 | | | P2 |
| `Loaded <rule file>` line when a rule applies | T-PLAN-01 | | | P3 |
| Hyperlinks (OSC 8), issue and PR links, PR badge | UX §8.2 | | | P3 |
| Session recap after absence | Doc(interactive-mode) | | | P3 |
| Animations: spinner, shimmer, blink, flash | Anim §2–§5 | | | P1 |
| Turn duration setting, tips setting, verbose output | T-CFG-01 | | | P3 |

### 2.6 Permissions, modes, plan

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Approval prompt: title, requester, subject, options, comment | UX §10, T-EDIT-01 | | | P0 |
| Approve once | UX §10 | | | P0 |
| Approve for session / workspace / project ("don't ask again") | T-BG-01 | | | P0 · prompt fatigue |
| Edit-before-approve, amend with Tab | UX §10.3 | | | P2 |
| Approval decided by another client | (agt design) | | | P0 |
| Permission modes: manual, accept edits, plan, auto, dontAsk, bypass | T-MODE-02 | | | P0 · core |
| Mode cycle key and footer indicator | T-MODE-02 | | | P0 |
| "Approve and switch mode" option in prompts | T-BG-01, T-EDIT-01 | | | P1 |
| Plan mode: read-only exploration, plan file, approval dialog | T-PLAN-01, UX §10.4 | | | P0 · core workflow |
| Plan stored as a file, editable in `$EDITOR` | T-PLAN-01 | | | P1 |
| Auto mode with a classifier | Doc(permission-modes) | | | P3 · gateway-hostile, risky |
| Rules allow / ask / deny, shell-aware matching, project scope | T-PERM-01 | | | P1 |
| "Don't ask again" writes a rule to project local settings | T-BG-01 | | | P1 |
| `/permissions` dialog with tabs and search | T-PERM-01 | | | P1 |
| Recently blocked list with retry | Doc(permission-modes) | | | P3 |
| Hook-based deny with message | T-HOOK-02 | | | P2 |
| Protected paths and critical-path removal prompts | Doc(permission-modes) | | | P1 · safety |
| Working directories (`--add-dir`, `additionalDirectories`) | Doc(permissions) | | | P2 |
| Sandbox: OS-level confinement, `/sandbox` | T-MISC-01 | | | P2 |
| Workspace trust record | T-LAUNCH-01 | | | P1 |
| Subagent attribution in prompts | T-BG-04 | | | P1 |
| Notification when approval is waiting | T-HOOK-01 | | | P1 |

### 2.7 Sessions, context, rewind

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Durable sessions that survive client exit; reattach | (agt design) | | | P0 |
| Multiple clients on one session | Doc(sessions) | | | P0 |
| Session picker: search, preview, rename, filters by branch/worktree/all projects | UX §13.1 | | | P0 |
| New-session form | (agt design) | | | P1 |
| Fork / branch | T-EDIT-01 | | | P1 |
| Rewind conversation to a prompt | T-EDIT-01 | | | P1 |
| Rewind file changes | T-EDIT-01 | | | P1 |
| Rewind menu actions incl. "summarize from/up to here" | T-EDIT-01 | | | P2 |
| Esc Esc opens the rewind menu | UX §13.1 | | | P1 |
| Automatic compaction, never deletes history | UX §14.10 | | | P1 |
| Manual compaction with focus text | UX §1.6 | | | P1 |
| Context usage grid and breakdown | T-MEM-01 | | | P1 |
| Usage dialog: cost, time, tokens, cache hit rate | T-MISC-01 | | | P1 |
| Rate-limit and plan-limit display | Doc(costs) | | | P3 |
| Usage-limit wait and auto-continue | Doc(interactive-mode) | | | P3 |
| Overview of all sessions grouped by state; peek and reply without attaching | Doc(agent-view) | | | P1 |
| Worktree isolation for background sessions | Doc(agent-view) | | | P2 |
| Resume dialog showing usage estimate for long sessions | Doc(sessions) | | | P3 |
| Remote Control, cloud sessions, teleport, desktop, mobile | Doc(remote-control) | | | P3 |
| Session export to text | T-EDIT-01 | | | P2 |
| Prompt cache indicator (warm/cold, TTL) | T-MISC-01 | | | P3 |
| Session name and colour in the prompt rule | T-MISC-01 | | | P3 |

### 2.8 Background work, Monitor, scheduling

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Model starts a background shell (`run_in_background`) | T-BG-01 | | | P0 |
| Footer counter of running shells/monitors; focus with Down | T-BG-01, T-MON-02 | | | P1 |
| List and detail view with live output; stop with `x` | T-MON-02 | | | P0 |
| Completion notice becomes an agent turn | T-BG-01 | | | P1 · long-task workflow |
| Move a running foreground command to the background (Ctrl+B) | T-BG-02 | | | P1 |
| Auto-background on timeout | Doc(interactive-mode) | | | P2 |
| Output cap and memory-pressure reaping | Doc(interactive-mode) | | | P2 |
| Background process survives the turn and the client | T-BG-03 | | | P0 |
| **Monitor**: each output line (batched) wakes the agent | T-MON-01, T-MON-04 | | | P1 · push instead of poll |
| Monitor deadline with expiry notice | T-MON-03 | | | P1 |
| Monitor record is durable (owner session, process, description, deadline, state) | T-MON-06 | | | P1 |
| Monitor end states: stream ended / script failed (exit N) / stopped by user / expired | T-MON-01, T-MON-05 | | | P1 |
| Monitor stdout only; stderr not delivered | T-MON-05 | | | P2 |
| Monitor permission follows shell rules (deny `Bash` removes Monitor) | T-MON-01, Doc(tools-reference) | | | P1 |
| Monitor events do not spam the model when told to stay silent | T-MON-02 | | | P2 · improvement over Claude Code |
| Monitor row in task list, footer count, turn summary "still running" | T-MON-01, T-MON-02 | | | P1 |
| Stop a monitor by user (`x`) or by the agent (`TaskStop`) | T-MON-02 | | | P1 |
| Monitor over WebSocket | Doc(tools-reference) | | | P3 |
| Plugin-declared monitors | T-PLUG-05 | | | P3 |
| Events fire a "prompt submitted" hook | T-MON-07 | | | P3 |
| Scheduled and recurring prompts (`/loop`, `CronCreate`) | T-LOOP-01 | | | P2 |
| Self-paced loop (`ScheduleWakeup`) | Doc(tools-reference) | | | P3 |
| Cloud scheduled tasks | Doc(scheduled-tasks) | | | P3 |
| `/goal`: evaluator checks a condition after every turn | T-GOAL-01 | | | P2 |
| Subagents: foreground and background, switcher, child transcript | T-AGENT-01 | | | P1 · owner requirement |
| Subagent file definitions (`.claude/agents/*.md`) | T-AGENT-01 | | | P1 |
| Subagent outlives its turn while it waits on a shell | T-BG-04 | | | P2 |
| Agent teams | Doc(agent-teams) | | | P3 |
| Workflows (`/workflows`, `/batch`, `/deep-research`) | Doc(workflows) | | | P3 |

### 2.9 Customisation and extension mechanisms

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| Instruction files: `CLAUDE.md` chain, rules with `paths:`, `@` imports, `AGENTS.md` fallback | T-PLAN-01, Doc(memory) | | | P1 · project context |
| Auto memory (Claude-written notes) | T-MEM-01 | | | P2 |
| User-level `~/.agt` instructions | Doc(memory) | | | P1 |
| Hooks: lifecycle events with command handlers that can block or add context | T-HOOK-01, T-HOOK-02 | | | P2 · power users, security surface |
| Hook handler types `http`, `prompt`, `agent`, `mcp_tool` | Doc(hooks) | | | P3 |
| Skills: `SKILL.md`, model-loaded by description, `/name` | T-SKILL-01 | | | P1 |
| Custom slash commands / prompt templates with `$ARGUMENTS` | T-CMD-02 | | | P1 |
| Custom subagents (frontmatter files) | T-AGENT-01 | | | P1 |
| MCP servers: tools, prompts, resources, approval, scopes, OAuth | T-MCP-01…05 | | | P1 · ecosystem |
| MCP elicitation, channels, `list_changed`, tool search | Doc(mcp) | | | P3 |
| Output styles | T-STYLE-01 | | | P2 |
| Status line command fed JSON | T-STATUS-01 | | | P2 |
| Themes as files (`base` + token overrides) | Doc(terminal-config) | | | P1 |
| Keybindings file | T-KEY-01 | | | P1 |
| Plugins: a directory bundling commands, skills, agents, hooks, MCP/LSP servers, monitors, output styles, themes | T-PLUG-04…07 | | | P2 · after skills, commands, hooks, MCP exist |
| Plugin install scopes user / project / local; marketplace file; add/remove | T-PLUG-04 | | | P3 |
| `/reload-plugins` without restart; plugin monitors start on reload | T-PLUG-05 | | | P3 |
| Plugin validator listing provided components and undeclared hosts | T-PLUG-01 | | | P3 |
| Session-only plugin (`--plugin-dir`) | Help | | | P3 |
| Mods: UI extensions (band above prompt, panes) with built-in guard | Doc(plugins/mods/*) | | | P3 |
| Plugin supply-chain controls (trust prompt, no auto-approve, allow-list) | Claim(S12–S14) | | | P1 when plugins land |
| Bundled skills (`/code-review`, `/simplify`, `/run`, …) | T-CMD-01 | | | P3 |
| Custom status line fields: model, context, cost, vim mode | T-STATUS-01 | | | P2 |
| IDE integration (`/ide`, selection context, diagnostics) | Doc(vs-code) | | | P3 |
| Chrome integration | Doc(chrome) | | | P3 |
| LSP code intelligence | Doc(tools-reference) | | | P3 |

### 2.10 Headless, SDK, platform surfaces

| Feature | Evidence | agt today | What agt needs | Pri · reason |
|---|---|---|---|---|
| One-shot prompt `claude -p "…"` with text / json / stream-json output | T-HEAD-01 | | | P0 · scripting and CI |
| Resume or continue in headless runs | Doc(headless) | | | P1 |
| Structured output (`--json-schema`), budget cap, tool allow-list flags | Doc(headless) | | | P2 |
| Stream events: init, status, hook, partial deltas, result with denials | T-HEAD-01 | | | P1 |
| Permission prompt tool for unattended runs | Doc(headless) | | | P2 |
| Print mode waits for background work at exit | Doc(headless) | | | P2 |
| SDK for external clients | Doc(headless) | | | P0 |
| Doctor (`claude doctor`) | Help | | | P2 |
| Update / install / auth / purge subcommands | Help | | | P3 |
| Shell completions | Help | | | P3 |
| Debug log, `--debug` flags | Help | | | P3 |
| Multiple model providers / gateway | T-MISC-01 | | | P0 |
| Model aliases, `opusplan`, fallback model | Doc(model-config) | | | P2 |
| Effort levels and `ultrathink` keyword | Doc(model-config) | | | P1 |
| Fast mode | Doc(fast-mode) | | | P3 |
| Advisor second model | Doc(advisor) | | | P3 |
| Git worktree creation per session | Doc(worktrees) | | | P2 |
| PR and CI integration (`/autofix-pr`, GitHub app) | Doc(github-actions) | | | P3 |
| Remote and cloud execution of tools | Doc(claude-code-on-the-web) | | | P3 |
| Telemetry opt-out, privacy | Doc(data-usage) | | | P3 |

## 3. Where agt is ahead of, or should differ from, Claude Code

These come from the trials and should not be copied.

| Claude Code behaviour | Evidence | agt stance |
|---|---|---|
| Background work dies with the session; `--continue` cannot re-arm a monitor | T-MON-06 | |
| Exit asks whether to stop tasks | T-MON-06 | |
| One session in two terminals corrupts the transcript | Doc(sessions) | |
| Every Monitor batch costs a model turn even when told to stay silent | T-MON-02 | |
| Monitor bursts collapse to the first line in the collapsed row and truncate near 200 lines | T-MON-04 | |
| Reserved or invalid key bindings fail silently | T-KEY-01 | |
| Unavailable commands are invisible or error out | T-CMD-01 | |
| `/diff` shows nothing for untracked files | T-EDIT-01 | |
| `/plugin` detail omits some component kinds; uninstall leaves a cache copy | T-PLUG-06, T-PLUG-07 | |
| `MCP` prompt label differs from the accepted command name | T-MCP-02 | |
| Plan mode needs a server-side classifier for subagent calls | T-PLAN-01 | |
| Auto mode depends on a server-side classifier | T-MODE-01 | |
| Rewind list includes slash commands as rows | T-EDIT-01 | |
| Vim NORMAL mode shows no indicator | T-CFG-01 | |
| Classic renderer duplicates scrollback on resize (Claude Code's reason for fullscreen) | Claim(S16, S17) | |

## 4. Summary

### 4.1 Counts

Rows in §2 (a row may stand for several commands or keys; the bundled-skill and account-command rows stand for about 80 commands):

| agt today | Rows | of which P0 | P1 | P2 | P3 |
|---|---|---|---|---|---|
| | 86 | 39 | 37 | 8 | 2 |
| | 73 | 7 | 40 | 19 | 7 |
| | 101 | 4 | 26 | 39 | 32 |
| | 18 | 0 | 0 | 0 | 18 |
| | **278** | **50** | **103** | **66** | **59** |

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
| **WP9 Agents** | model-facing delegate tool and `agent.delegate`; child result to parent; per-child usage; file-based agent definitions; agent hub screen (see `docs/tui/agent-hub-research.md`); steer honoured by the runner | Daemon + TUI | P1 |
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
