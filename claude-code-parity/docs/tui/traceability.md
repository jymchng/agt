# agt requirements traceability matrix

One row per Claude Code feature: what the feature is, and whether agt has it.

Status: `done` implemented and tested · `partial` implemented with a stated limit ·
`gap` not implemented · `n.a.` not applicable to agt · `planned` not yet started.

## Summary

| Priority | done | partial | gap | planned | n.a. | total |
|---|---|---|---|---|---|---|
| P0 | 51 | 29 | 0 | 0 | 0 | 80 |
| P1 | 120 | 54 | 2 | 5 | 1 | 182 |
| P2 | 43 | 36 | 11 | 10 | 3 | 103 |
| P3 | 8 | 11 | 20 | 14 | 21 | 74 |
| all | 222 | 130 | 33 | 29 | 25 | 439 |

## 1.1 ARCH — cross-cutting rules

| Feature | Status |
|---|---|
| agt talks to agt-daemon only through `pkg/client` over the public JSON-RPC protocol (Unix socket or WebSocket… | partial |
| Sessions, turns, items, approvals, permission modes, plan state, questions, processes, monitors, agents, mess… | done |
| The daemon authorises every protected operation: approve/deny, mode change, plan accept, question answer, pro… | done |
| No fabricated state. The TUI never shows usage, cost, token counts, completion, permission decisions, mode, a… | partial |
| Unimplemented means unavailable. When a daemon capability is missing (per `runtime.capabilities` methods/feat… | partial |
| Rendering is event driven. One central loop multiplexes terminal input, protocol notifications, timers, resiz… | done |
| Reconnect and replay. Opening a session loads the conversation, then subscribes from the cursor. A gap in dur… | partial |
| Every mutating request that the method allows (turn submit, approval, answer, message, dispatch) carries an i… | partial |
| If agt-daemon cannot be reached, the launcher either starts it (configurable) or prints an actionable error (… | partial |
| Performance budget. Streaming deltas arriving within 33 ms are applied and painted once (≤30 content paints/s… | done |
| All elapsed and age values come from daemon timestamps (`started_at`, `created_at`, wait start), never from w… | done |
| The daemon's socket lives in a runtime directory separate from persistent data: `$AGT_RUNTIME_DIR/<id>`, else… | done |
| A runtime directory is used only after it is verified: a real directory (not a symlink) owned by the current … | partial |
| Moving the socket does not strand a running daemon: a client that finds no live socket at the default path co… | done |

## 1.2 LAUNCH — launch, onboarding, trust, exit

| Feature | Status |
|---|---|
| Launching the TUI with no subcommand opens a conversation straight away in the current directory's workspace … | done |
| `-c/--continue` opens the most recent session of the cwd workspace. `-r/--resume [value]` with no value opens… | done |
| `-n/--name <name>` sets the session title at creation. The title appears in the prompt rule (COMP-34), the pi… | done |
| `--fork-session` combined with `-c`/`-r` opens a fork (new session id, copied history) instead of reusing the… | done |
| Workspace trust dialog. The first interactive launch in an untrusted workspace shows, before any project-scop… | done |
| The trust dialog lists what the folder pre-configures, from a read-only daemon listing of project policy: `⚠ … | done |
| Non-interactive runs (`-p`, non-TTY stdout) show no trust dialog. A workspace's trust-gated project config (p… | partial |
| Project MCP server approval. For each new project-declared MCP server, ask: `New MCP server found in this pro… | done |
| `--permission-mode <default\\ | done |
| Safe, bare and restricted modes. `--safe-mode` starts with every customisation disabled: instruction files, s… | partial |
| `-w/--worktree [name]` creates a git worktree workspace for the new session and opens the session there. | done |
| `--bg "<prompt>"` creates a background session, submits the prompt, prints the session id and exits without o… |  |
| Exit. `/exit`, `/quit`, Ctrl+D twice and Ctrl+C twice detach from the session, never stopping it, restore the… | partial |
| Exiting while processes, monitors or agents run never stops them and shows no "stop tasks" guard. The exit li… | partial |
| Reattaching (or `-c`) shows background work that is still running as running. When the daemon lost work (proc… | partial |
| First-run onboarding. With no TUI config yet, show a theme chooser (`Choose the text style that looks best wi… |  |
| Welcome header, printed once at the top of a new transcript: product and version; model with effort (CC: `<mo… | partial |
| A second footer row carries start-up and environment warnings, cut with `…`. Example: `tmux focus-events off … | partial |
| Other launch flags that map to agt: `--model`, `--effort`, `--add-dir`, `--agent <name>` (session runs as tha… | partial |
| One binary, Claude Code style. `agt` with no subcommand opens the TUI; `agt daemon\\ | done |
| Install with one command: `curl -fsSL https://raw.githubusercontent.com/jymchng/agt/main/install.sh \\ | done |
| A working first run. The daemon and the clients read `$AGT_CONFIG`, else `$XDG_CONFIG_HOME/agt/config.json`. … | done |

## 1.3 TERM — terminal, renderer, scrolling, mouse, clipboard, tmux

| Feature | Status |
|---|---|
| Alternate-screen fullscreen renderer: the composer and footer are fixed at the bottom, the transcript is virt… | done |
| Classic inline (scrollback) renderer. | n.a. |
| `/tui [classic\\ | n.a. |
| In-app scrolling: PgUp/PgDn by half a screen, Ctrl+Home/Ctrl+End, and the mouse wheel. Scrolling up pauses au… | done |
| Mouse reporting is on by default (SGR) and the wheel scrolls the transcript and lists. Config switches disabl… | partial |
| Clicks: a click on a collapsed item (tool result, `Thought for Ns` group, `Message from` line) toggles it; a … | partial |
| Selection and clipboard: in-app selection with copy-on-release (setting) and manual copy (Ctrl+Shift+C); Shif… | partial |
| Detailed transcript mode (Ctrl+O) is a navigable view: `/` search with highlighted matches, `n`/`N`, `j`/`k`,… | done |
| Sticky header: a dim one-line header shows the most recent prompt once it has scrolled out of view; clicking … | done |
| `/focus` toggles a focus view: last prompt, a one-line tool summary with diffstats (counting the subagents la… | done |
| Resize: re-layout and repaint on the next frame (CC repaints once, about 310 ms after a resize) with no overl… | done |
| Ctrl+L forces a full redraw. | done |
| Synchronized output: query DEC mode 2026 at start; when supported, wrap each paint in begin/end, otherwise pa… | partial |
| The terminal title names agt and the session title, and is restored on exit. In the hub the title is `N need … | partial |
| Terminal progress indicator (OSC 9;4) while a turn or agents run, with a setting to turn it off. | done |
| Desktop or bell notification when a turn finishes, or something waits on the user, while the terminal is unfo… | done |
| Bracketed paste is enabled, so a paste arrives as one event (including from tmux `paste-buffer -p`) and never… | done |
| Focus reporting (CSI ?1004) is enabled. Focus loss freezes decorative animation after 2 s and drives notifica… | done |
| Shift+Enter inserts a newline where the terminal can distinguish it (kitty keyboard protocol, tmux `extended-… | partial |
| Terminal restoration: raw mode, alternate screen, mouse, bracketed paste, focus reporting, keyboard-protocol … | done |
| Ctrl+Z suspends to the shell (SIGTSTP) with the terminal restored, and repaints fully on SIGCONT. Undo stays … | partial |
| tmux awareness: detect `$TMUX`, give hints only (focus-events, doubled Ctrl+B prefix in background hints, ext… | done |
| agt is fully usable without tmux. tmux is never a runtime dependency, and inside a user's tmux session nothin… | done |
| Optional managed tmux mode (explicit opt-in, `/tmux`): create and attach a dedicated tmux session; windows an… | gap |
| Untrusted text sanitiser. All model, tool, process, hook, MCP, message and memory text is rendered through on… | done |
| Wrapping, cursor placement and truncation are grapheme-cluster and display-width aware (CJK wide, emoji, ZWJ,… | done |

## 1.4 A11Y — accessibility and motion

| Feature | Status |
|---|---|
| Reduced motion (config key and env var, e.g. `AGT_REDUCED_MOTION`). Spinner, sweep, blink, flash and caret be… | done |
| ASCII fallback for every glyph (spinner `- \ \\ | done |
| Screen-reader mode (`--ax-screen-reader`, env var or user setting; project config cannot enable it). Linear l… | partial |
| Colour is never the only carrier of state: every status has a glyph or a word as well. `NO_COLOR` and monochr… | done |
| Every action is reachable from the keyboard and listed in the generated help (KEY-14). The mouse is optional. | partial |
| Narrow layouts are designed, not wrapped: one-column help, shortcut panel and lists below 80 columns. CC's th… | partial |

## 1.5 COMP — composer

| Feature | Status |
|---|---|
| Enter submits. `\` then Enter, Ctrl+J and Alt+Enter insert a newline. Shift+Enter inserts a newline where the… | done |
| Emacs editing: Left/Right, Home/End, Ctrl+A/Ctrl+E, word moves (Alt+B/Alt+F, Ctrl+Left/Right), Backspace/Dele… | done |
| Kill ring: Alt+Y straight after Ctrl+Y cycles earlier kills. Ctrl+U shows the toast `ctrl+y to paste deleted … | done |
| Layout: the `❯ ` prompt sits between two full-width rules; an empty idle composer is 3 rows including the rul… | partial |
| History. Up/Down (and Ctrl+P/Ctrl+N) first move the caret between the visual rows of the draft, wrapped rows … | done |
| Reverse search (Ctrl+R): the footer shows `search prompts: <query>` and the composer shows the current match.… | done |
| Stash (Ctrl+S): stores the draft with its cursor, pastes and input mode, and shows the right-aligned toast `d… | done |
| Clearing and recovery. Ctrl+C on text clears the draft. Esc on text shows `esc again to clear` (0.8 s window)… | done |
| Paste collapse: a bracketed paste over the threshold (CC documents more than 800 characters or more than 3 li… | done |
| Image paste (Ctrl+V; Alt+V on Windows) inserts an `[Image #N]` chip, with attachment keys: Right/Left move be… | gap |
| Zero-width, bidi-override and tag characters are stripped from pasted text, with a one-line notice. | done |
| `/` completion: a two-column popup under the composer, with the command name in a fixed-width column and its … | done |
| Unavailable commands appear in the `/` list dimmed, each with the missing capability as its reason (ARCH-05). | done |
| Unknown command while typing: `No commands match "/x"` under the composer, and a "did you mean" suggestion wh… | done |
| `/` completion in the middle of a prompt, with ghost text. | done |
| After Tab on a command that takes arguments, a dim argument hint follows the cursor (e.g. `[who]`). | done |
| `@` file mention: a fuzzy list of files and directories (marker `+`) from a daemon workspace listing, matchin… | partial |
| Other `@` targets: agent definitions (marker `*` with description; the mention runs or delegates to that agen… | partial |
| `!` shell mode: `!` on an empty composer changes the prompt glyph to `!` and the rule colour, and the footer … | partial |
| `#` memory quick-add. |  |
| `:name:` emoji shortcodes, with a popup after two characters. | done |
| `?` on an empty composer toggles a shortcut panel generated from the key registry. CC content: `! for shell m… | done |
| Ctrl+G (and the chord Ctrl+X Ctrl+E) opens the draft in `$VISUAL`/`$EDITOR` with the terminal restored. The s… | done |
| Prompt suggestions: a greyed example at session start and next-prompt ghost text after a response; Tab/Right … | gap |
| Spell check: misspellings underlined using a system checker; off by default. | gap |
| Voice dictation (`/voice`, Space push-to-talk). |  |
| Vim mode (config `editor_mode = vim`): INSERT, NORMAL and VISUAL modes with motions, operators and text objec… | done |
| Queue while busy: Enter during a running turn queues the message. Queued messages show under the running acti… | done |
| Take back queued input. Up on the first row of the composer moves **all** queued messages into the composer a… | done |
| Send now (Ctrl+X Ctrl+S, Ctrl+Enter) delivers the queued messages to the running turn at its next tool-round … | partial |
| Queue-only submit (Ctrl+X Enter) queues without ever interrupting. Mid-turn delivery: a prompt queued while t… | partial |
| Esc during a running turn cancels it through the daemon. A running tool row becomes `⎿ Interrupted · What sho… | partial |
| Ctrl+C on an empty composer shows `Press Ctrl-C again to exit` (0.8 s window) and a second press exits (detac… | partial |
| The session title is shown right-aligned in the composer's top rule. `/color <name\\ | done |
| Footer hints follow the state: idle and empty, `<mode> · ? for shortcuts`; running, `esc to interrupt` is add… | partial |
| Queued-message selection, an opt-in alternative to COMP-29 (Claude Code: environment variable `CLAUDE_CODE_KB… | done |
| Enter on an empty composer sends the queued messages to the running turn now (COMP-30), an opt-in (Claude Cod… | done |

## 1.6 CMD — slash commands and the command mechanism

| Feature | Status |
|---|---|
| `/help` (also F1) opens a dialog in place of the composer with tabs `General · Commands · Custom commands`. `… | partial |
| `/clear [name]` (aliases `/new`, `/reset`) starts a new session in the same workspace with empty context, cle… | done |
| `/exit` (`/quit`) detaches as in LAUNCH-13. | partial |
| `/resume [id\\ | done |
| `/status` opens the settings dialog on `Status` (tabs `Status · Config · Usage · Stats`, `←/→ to switch · Esc… | partial |
| `/model []model [effort]` switches directly. Without an argument it opens a picker over the daemon m… | partial |
| `/effort [level\\ | done |
| `/fast [on\\ |  |
| `/permissions` opens PERM-13. | done |
| `/plan [description]` enters plan mode (PLAN-01) and, with a description, starts a planning turn. | done |
| `/compact [instructions]` runs SESS-11. | done |
| `/autocompact [auto\\ |  |
| `/context [all]` opens SESS-12. | done |
| `/usage` opens the settings dialog (CMD-05) on its `Usage` tab (SESS-13). Hidden aliases, not listed in the `… | done |
| `/rewind` (aliases `/checkpoint`, `/undo`) opens SESS-07. | done |
| `/branch [name]` runs SESS-05. | done |
| `/fork [prompt]` copies the conversation into a new background session, optionally starting it with the promp… | done |
| `/background [prompt]` (`/bg`) sets the session's execution mode to background, optionally submits the prompt… |  |
| `/rename [name]` renames the session through the daemon, confirmed by `Session renamed to: <name>`. Without a… | partial |
| `/export [file]` writes the conversation as plain text wrapped near 80 columns. Without a file, a dialog offe… | done |
| `/copy [N]` copies the markdown source of the last (or Nth-latest) response to the clipboard (TERM-07). When … | partial |
| `/diff` opens the dialog `Uncommitted changes (git diff HEAD)` with `N files changed`, a file list with +/- c… | done |
| `/tasks` (`/bashes`) opens BG-03, even while a turn runs. | done |
| `/agents` opens the session's agent overview (the children of AGENT-06 with their state) plus the available a… | done |
| `/subtask <task>` starts a forked background child with the full conversation context; only its final result … | gap |
| `/btw [question]` answers a side question from the session context without adding to history. The overlay abo… | partial |
| `/goal [condition\\ | done |
| `/loop [interval] [prompt]` runs BG-22. | done |
| `/recap` prints a one-line summary of the session (SESS-19). |  |
| `/config [key=value …]` opens CFG-02, or sets keys directly. | done |
| `/theme` opens CFG-04. | done |
| `/keybindings` opens CFG-06. | done |
| `/statusline` sets up CFG-07 (CC drives this through the agent). | done |
| `/output-style [style]` runs EXT-12. | done |
| `/memory` opens MEM-11; `/init` runs MEM-12. | done |
| `/hooks` opens EXT-03. | done |
| `/skills` and `/reload-skills` run EXT-05. | done |
| `/plugin` and `/reload-plugins [--force]` run EXT-16/EXT-17. | done |
| `/mcp [reconnect\\ | done |
| `/sandbox` shows the execution backend and sandbox policy in tabs (CC: `Sandbox`, `Dependencies` with install… | partial |
| `/add-dir <path>` adds a working-directory root to the session; `/cd <path>` moves the session's working dire… | partial |
| `/scroll-speed` opens a dialog for the wheel scroll multiplier and wheel acceleration. (`/color` is COMP-34, … |  |
| Diagnostics commands. `/doctor` checks the daemon connection, versions, terminal capabilities and config vali… | partial |
| Bundled skills and workflows (`/code-review`, `/review`, `/security-review`, `/simplify`, `/batch`, `/run`, `… |  |
| Account, cloud and product commands: `/login`, `/logout`, `/upgrade`, `/usage-credits`, `/passes`, `/privacy-… |  |
| Custom command files are covered by EXT-07 (prompt templates with `$ARGUMENTS`). | partial |
| MCP prompts as commands are covered by EXT-11. | partial |
| Skill stacking (`/a /b text`, up to six skills at the start of one message) is covered by EXT-06. | gap |
| Submitting an unknown command prints `● Unknown command: /x` locally, without contacting the model or the dae… | partial |
| A command palette lists every command and action with its key binding, availability and reason, filtered fuzz… |  |
| `/status`, `/tasks`, `/usage` (with `/cost` and `/stats`), `/model`, `/effort` and `/autocompact` open while … | partial |
| Closing a dialog leaves a transcript line (`⎿ Help dialog dismissed`, `⎿ Resume cancelled`, `Kept model as …`… |  |
| Command registry. Each command declares name, aliases, description, argument hint, completion provider, handl… | partial |
| agt-specific overlays: `/sessions` (sessions browser with search, archived filter and states), `/approvals` (… | done |
| Effort slider (`/effort` without an argument): the supported levels on one bar (CC: `low medium high xhigh ma… |  |
| Ultracode: `/effort ultracode [on\\ |  |

## 1.7 KEY — keybindings

| Feature | Status |
|---|---|
| The default keymap includes every observed CC default from UX §7 (submit, newline, editing, history, interrup… | done |
| Shift+Tab cycles the permission mode and the footer indicator updates in one frame (PERM-08). | done |
| Ctrl+O toggles the detailed transcript from any context, and Esc also leaves it. In the detailed view the foo… | done |
| Ctrl+T toggles the todo checklist (PLAN-08), as CC's `app:toggleTodos`. Background work is reached with Down … | done |
| Alt+T toggles extended thinking (a daemon session setting; no effect on models that always think). Alt+P open… | gap |
| Ctrl+B (and Ctrl+X Ctrl+B) moves the running foreground tool or child agent to the background (BG-06). | partial |
| Ctrl+X Ctrl+K pressed twice within 3 s stops every running background child agent of the session. The first p… | partial |
| Footer navigation: Down on the last row of the composer, outside history, focuses the footer pill (`N backgro… | partial |
| Every binding belongs to a named context (Global, Chat/composer, Autocomplete, Confirmation, Tabs, Help, Tran… | partial |
| Two-stroke chords on a prefix (default Ctrl+X) carry Ctrl+X Ctrl+S, Ctrl+X Ctrl+K, Ctrl+X Ctrl+E, Ctrl+X Ente… | done |
| `command:<name>` bindings bind any slash command to a key (e.g. `alt+h` → `command:status`, chord `ctrl+x ctr… | done |
| Reserved keys (Ctrl+C, Ctrl+D, Ctrl+M, Ctrl+[, Ctrl+I, Ctrl+H, Caps Lock) and non-remappable text-editing and… | done |
| Dialog keys: Tab/Right and Shift+Tab/Left switch tabs; Up/Down, `j`/`k`, Ctrl+N/Ctrl+P, PgUp/PgDn and Home/En… | partial |
| One help source: `/help`, F1, the `?` panel and the palette are generated from one key/command registry, incl… | done |
| Effort keys. Composer (Chat context): Shift+Up, `Ctrl+X =` and `Ctrl+X Ctrl+=` raise the session effort one s… |  |
| Vim NORMAL mode at the edges of the draft: with no count or operator pending, `k` on the first logical line a… | done |

## 1.8 REND — conversation, tools, diffs, streaming, animation

| Feature | Status |
|---|---|
| Layout: one bottom-anchored transcript column with no sidebar and no permanent panel (the agent panel shows o… | done |
| Message layout: a user message starts with `❯ ` on a background band; an assistant message starts with a `● `… | done |
| Markdown: H1 bold+italic+underline without `#`; H2/H3 bold; bold/italic; inline code coloured without backtic… | done |
| Syntax highlighting in code blocks and diffs is computed off the render path and cached. It can be toggled in… | partial |
| Streaming: assistant text is rendered incrementally from daemon stream deltas, with stable scroll and a compo… | partial |
| Tool row grammar: a header `● Name(argument)` with the name in bold and a status-coloured bullet, and result … | partial |
| Previews: shell output shows its first three lines and then `… +N lines (ctrl+o to expand)`, and enormous out… | partial |
| Numbered diffs with dim line numbers: added lines on a dark green background with `+`, removed lines on a dar… | done |
| Grouping: consecutive reads, searches, read-only shell commands, memory reads and reasoning fold into one lin… | done |
| Live tail: a running command shows its latest output lines live, then `… +N lines (<elapsed> · timeout <t>)`,… | partial |
| Reasoning summaries appear as `∴ <summary>` lines in the detailed view and feed the grouped `Thought for Ns` … | done |
| Thinking duration: the grouped line reads `Thought for Ns`, and while reasoning the activity label is `reason… | done |
| Turn summary: a dim line after each turn with a literal verb, the duration and the wall-clock completion time… | partial |
| Activity line above the composer while a turn runs: a spinner, a literal label (`waiting for model`, `respond… | partial |
| The detailed transcript (Ctrl+O) expands every group and output, stamps each assistant message right-aligned … | done |
| Other tool lines: skill load `● Skill(<name>)` / `⎿ Loaded skill`; MCP call while running `● Calling <server>… | partial |
| Errors and warnings: provider errors, retries (with attempt and delay), context-limit and recoverable errors … | partial |
| Animation primitives: a spinner while a turn runs; a blinking marker on a running tool (steady while waiting … | partial |
| Display settings: show turn duration, time format (12/24 h), verbose output (full tool output by default), sh… | partial |
| Side diff panel: in wide terminals `/diff` can open a panel beside the conversation listing changed files and… | partial |
| Links render as OSC 8 hyperlinks (link text only), with a `text (url)` fallback when unsupported and an overr… | partial |
| A response-width cap setting wraps prose (not tables or code) at N columns, minimum 40, in wide terminals. | gap |
| Effort on screen, always the applied level: the spinner statistics add `thinking with <level> effort` while t… |  |

## 1.9 PERM — approvals, modes, rules

| Feature | Status |
|---|---|
| Approval prompt anatomy (replaces the composer), in order: (1) title `Bash command` / `Edit file` / `Create f… | done |
| Approve once (`1. Yes`, Enter or digit) approves the request through the daemon and the tool runs. | done |
| Grant scopes are offered by the daemon per request (once / session / workspace / project), never as client-in… | done |
| Comment: Tab turns the focused Yes/No into an inline field (`Yes, and tell <assistant> what to do next` / `No… | done |
| Edit before approve: amend the command or arguments, then approve the amended version. The daemon records bot… | gap |
| Decided elsewhere: when another client decides or the request expires, the prompt closes itself and says so (… | done |
| Permission modes are daemon session state, enforced by daemon policy, with a durable change event seen by eve… | done |
| Shift+Tab cycles `default → acceptEdits → plan → bypassPermissions → default`: bypass is always in the cycle … | done |
| Approve and switch mode: edit and create prompts offer `Yes, and switch to accept edits (auto-approve file ed… | done |
| Auto mode with a classifier, including the degraded-auto dialog `Auto mode can't check actions in this sessio… |  |
| Rules allow/ask/deny are evaluated deny, then ask, then allow; first match wins and a deny anywhere beats an … | done |
| "Don't ask again" makes the daemon persist the grant as a durable rule at the chosen scope (CC: a per-reposit… | done |
| `/permissions` dialog: tabs `Allow · Ask · Deny · Workspace` (plus `Recently blocked`, PERM-14), a search fie… | done |
| Recently blocked: a list of recent policy, hook and dontAsk denials with approve-and-retry. | partial |
| Protected and critical paths: writes to repository state (`.git`) and agt configuration always ask, in every … | partial |
| Working directories: file tools refuse paths outside the session's roots unless a root is added (`--add-dir`,… | partial |
| Sandbox: optional OS-level confinement of shell execution (Linux bubblewrap or seccomp, network proxy with do… | partial |
| Child attribution: a child agent's approval shows `· from the <name> agent` in the title and appears in the r… | done |
| Waiting approval signal: a highlighted pending-approvals count in the status line (with a key to open `/appro… | done |
| The model's tools cannot write the daemon's own state: the runtime directories and, in the data directory, th… | done |

## 1.10 PLAN — plan mode, questions, todo checklist

| Feature | Status |
|---|---|
| Plan mode is entered with Shift+Tab, `/plan [description]`, `--permission-mode plan` or a default-mode settin… | done |
| While planning, a header above the composer reads `Planning: <plan file path>` and the footer shows the plan … | done |
| The plan is a daemon-owned artifact (CC: `<generated-name>.md`). Ctrl+G opens it in `$EDITOR`… | done |
| Plan approval: when the model finishes planning, the dialog `Ready to code?` / `Here is <assistant>'s plan:` … | done |
| Children spawned while planning inherit the plan restrictions and are not stopped by a classifier prompt. In … | done |
| Question dialog (model "ask user" tool), replacing the composer: header chip `☐ <short header>`, the question… | done |
| A question with several sub-questions shows them in sequence, with the `☐` chip becoming checked as each is a… | done |
| Todo checklist: a daemon item kind plus a model tool keeps a list of items (subject, active form, status pend… | done |

## 1.11 SESS — sessions, context, compaction, rewind, usage

| Feature | Status |
|---|---|
| Sessions are durable daemon resources. Closing or killing the TUI never stops a session, its turn, approvals … | partial |
| Several clients can be attached to one session (editor, observer and approver roles). Each sees every user me… | partial |
| Session picker (`/resume`, `-r` without a value): title `Resume session`, a search field `⌕ Search…` with foc… | done |
| New-session form (`/new` in the hub, or the sessions overlay): workspace, title, model, effort, permission mo… |  |
| `/branch [name]` (and `--fork-session`) copies the conversation into a new session and switches into it, prin… | done |
| Rewind conversation: restoring to a prompt returns the model context to the point before that message and put… | done |
| Rewind menu. Esc Esc on an empty composer with no running turn (0.8 s window), or `/rewind`, opens `Rewind`: … | done |
| Rewind files: the daemon snapshots the pre-image of every file-tool write or edit, and restores it with confl… | done |
| `Summarize from here` and `Summarize up to here` compact a chosen range of the conversation (daemon ranged co… | done |
| Automatic compaction: the daemon compacts when context use crosses the session threshold (`/autocompact`, `--… | partial |
| `/compact [instructions]` runs a compaction now, with optional focus text, shows progress in the activity lin… | done |
| `/context [all]` prints a transcript block (not a dialog): header `Context usage`; a 20×10 glyph grid (`⛁` ce… | done |
| `/usage`, `Usage` tab, session block titled `Session`: two aligned columns, falling back to dim plain lines w… | partial |
| Plan-limit display: bars `Current session` (5-hour window), `Current week (all models)`, `Current week (Sonne… |  |
| Usage-limit wait with automatic continuation at reset. |  |
| Worktree isolation: a session (launch `-w`, the new-session form, hub dispatch, a child agent) can get its ow… | partial |
| Resuming a very long session shows a `Resume this conversation?`-style notice with the estimated context size… | gap |
| Remote Control, cloud sessions, teleport, desktop/mobile hand-off and share links. |  |
| Session recap: `/recap` prints a one-line summary. Reattaching shows no automatic recap by default, since rep… |  |
| Prompt-cache line in the `/usage` session block, main conversation only: `Prompt cache (main): N requests · X… | gap |
| Draft, cursor, scroll position, expansions and collapsed pastes are kept per session when the user switches s… | partial |
| Changing effort or model while the prompt cache is warm asks first: `Change effort level?` / `Switch model?` … |  |
| Context-pressure notice in the footer's notification area, shown only when context use is above the warning l… | gap |
| Stats tab (`/stats`, or ←/→ in the settings dialog): activity across all sessions the principal can see on th… | partial |
| Usage attribution in the `Usage` tab: `What's contributing to your usage?` with the subtitle that figures are… | gap |
| Provider-reported limits: when a provider or gateway reports rate-limit or spend-limit state (for example `x-… | gap |
| Price table: cost is computed by the daemon from per-model rates `input`, `output`, `cache_read`, `cache_writ… | partial |

## 1.12 BG — background processes, Monitor, scheduling, goal

| Feature | Status |
|---|---|
| The model's shell tool takes a run-in-background flag. The daemon starts a managed process owned by the sessi… | done |
| Footer counter: `N shell(s)` / `N monitor(s)` / `N background tasks · ↓ to manage` (shells, monitors and chil… | done |
| Tasks dialog (`/tasks`, `/bashes`, or Enter on the focused pill). Title `Background`, subtitle `N background … | done |
| Task detail view: title, kind (`shell`/`monitor`), `Status:`, `Runtime:`, `Script:`, exit code when finished,… | done |
| When a background process exits, the session transcript gets `● Background command "<description>" completed … | done |
| Ctrl+B (KEY-06) converts the running foreground shell tool into a managed background process without restarti… | partial |
| A foreground shell command that reaches its timeout moves to the background instead of being killed (CC exemp… | done |
| Each process has an output cap (CC: 5 GB). The idle-process reaping policy is explicit, configurable and logg… | partial |
| Background processes, monitors and their logs survive the turn, client detach, TUI exit and reattach (shown a… | done |
| Monitor tool: the model starts a command whose stdout lines become events. An event arriving while the sessio… | done |
| Monitor deadline: default 5 min and maximum 30 min (10 min headless). At expiry the event `● Monitor event: [… | done |
| The monitor record is durable: owner session, process, description, deadline, state and events-delivered coun… | done |
| Monitor end states each produce one notice: `● Monitor "<description>" stream ended` (exit 0); `● Monitor "<d… | done |
| Only stdout lines become monitor events. stderr is kept in the process log and is visible in the detail view … | done |
| Monitor permission follows the shell rules: the prompt is titled `Monitor` with the description, then the com… | partial |
| Monitor line filter: an optional match pattern, so non-matching lines are logged but start no turn (CC spends… | done |
| Monitors appear in the footer (`1 monitor · ↓ to manage`), the tasks dialog and the turn summary (`· 1 monito… | done |
| The user stops a monitor or process with `x` in the list or detail; the model stops one with a stop-task tool… | done |
| Monitor over a WebSocket source (text frames are events; private addresses denied). | gap |
| Plugin-declared monitors (`monitors.json`: name, command, description, optional `when`) start with the sessio… | gap |
| Every monitor event and background notice fires the prompt-submitted hook once (observed six hits for six eve… | gap |
| `/loop [interval] <prompt>` runs the prompt now and schedules it to recur through a daemon scheduler: `⎿ Sche… | partial |
| Self-paced loop: the model schedules its own next wake-up. | done |
| Cloud scheduled tasks (`/schedule`, routines). | n.a. |
| `/goal <condition>`: prints `⎿ Goal set: <condition>` and starts a turn at once. After every turn a small mod… | done |
| While a goal is active the footer shows `◎ /goal active (<elapsed>)` after the permission-mode indicator (and… | partial |

## 1.13 AGENT — subagents (child agents are child sessions)

| Feature | Status |
|---|---|
| A model-facing delegate tool spawns a child agent as a **child session** in the daemon, with description, age… | partial |
| Children start in the background by default and the parent's turn does not block. With an explicit await, the… | partial |
| Spawn block in the parent: `● Agent(<description>) <model>` then `⎿ Backgrounded agent (↓ to manage · ctrl+o … | done |
| Child notices in the parent. Completion: `● Agent "<description>" finished · <elapsed>`, plus tokens and tool… | partial |
| Child results reach the parent model as a labelled automated notification (MSG-08), never as user input, afte… | done |
| Agent panel under the footer, visible while any child of the viewed session is running or failed in the last … | partial |
| Panel keys while focused (Down from an empty composer moves focus into the panel): ↑/↓ move a `❯` selection m… | partial |
| Child view: Enter on a child opens that child session in the conversation view. The prompt rule shows the chi… | partial |
| Agent detail view (Enter on an agent row in the tasks dialog): title; stats `<type> · <elapsed> · <tokens> to… | partial |
| Agent definition files: Markdown with YAML frontmatter, with `name` and `description` required, and `tools`, … | partial |
| A child that leaves a background shell running stays alive and shows `waiting on 1 shell · <description> · si… | gap |
| Nesting is visible: `(+N)` live descendants in the panel, `↳N` depth in the hub. A spawn refused at the depth… | partial |
| After a daemon restart, a child shows `running` only if a worker holds its lease again; otherwise it shows `i… | done |
| Child usage is reported per child and rolled up to the root session (`/usage` attribution, hub cost). | done |
| A child with worktree isolation gets its own worktree; it is kept when dirty and removed when clean, and olde… | gap |
| Agent teams (a lead plus teammates with a shared task list). | planned |
| Workflows (`/workflows`, `/batch`, `/deep-research` dynamic workflows). | planned |
| A `color` field in an agent definition tints that agent's rows in the panel, tasks dialog and transcript. | gap |
| Subagent effort: an agent definition's `effort` frontmatter and the task tool's `effort` parameter (a named l… |  |

## 1.14 HUB — agent hub (all sessions)

| Feature | Status |
|---|---|
| Entry. `agt agents` (or `agt agents`) opens the hub as the first screen, optionally scoped by `--workspace <p… | done |
| Leaving to the hub detaches only: no hand-off, no new session id, no waiting for the current tool, nothing st… | done |
| Groups, in this order: `Pinned`; `Needs you` (waiting for approval or input; failed or interrupted and not ye… | partial |
| Counts line `2 need you · 3 running · 1 failed · 12 idle` (zeros omitted; `nothing running` when nothing is l… | done |
| Row layout: selection or came-from marker; state glyph (`▲` needs you, spinner running, dim `◇` queued, `✘` f… | done |
| Enter or Right on a row attaches: snapshot, then subscribe from the cursor, restoring the parked draft, scrol… | done |
| Peek (Space): a bordered panel above the footer, at most 40% of rows (under 24 rows it replaces the list), wi… | partial |
| Reply from the peek. To a running session it is a steer (the panel says `steering — the agent reads it at its… | done |
| Approve from the peek: with the reply input empty, `a` approve, `s` approve for session (only when offered), … | done |
| Dispatch input (focused when the hub opens). Placeholder `start a task — @ for agent or workspace, ! for a sh… | done |
| Hub keymap (scope `screen:agents`, all rebindable and listed in help): ↑/↓/PgUp/PgDn/Home/End; Alt+↑/↓ jump b… | done |
| Stop and remove. Alt+x first interrupts the turn and shows `Alt+x again to archive`; a second press within 2 … | partial |
| Children: a `↳N` marker on parent rows and Tab-expanded child rows in a tree (depth shown). A child's pending… | done |
| Attention routing: the conversation footer shows `← for agents` for 10 s after a session opens, then `← N nee… | done |
| Hub animation. One clock; row spinner at 160 ms per frame with one shared phase. Only rows with activity in t… | done |
| Sizes. 160x50: three-line header, workspace and cost columns. 120x40: reference layout. 80x24: counts and def… | done |
| Data. Until a daemon-wide feed exists, the hub polls `session.list` every 2 s while visible and focused, ever… | partial |
| Pins, manual order, group mode and seen markers are client-local first, then stored as per-principal daemon p… | gap |
| `!` in the hub dispatches a session-less shell job that appears as a row and in the tasks view. It is listed … | gap |
| A fork made from the hub (`/fork`) appears under `Idle` with the fork mark and activity `send a prompt to sta… | done |

## 1.15 MSG — messaging between agents and sessions

| Feature | Status |
|---|---|
| A message is a durable item of a new kind (`agent_message`) in the **recipient's** log. It records sender ses… | done |
| `message.send {from_session_id?, to, text, summary?, kind?, in_reply_to?, notify_when_idle?, idempotency_key}… | done |
| Delivery rules. A running recipient gets the message at the **next tool-round boundary**, in order and exactl… | partial |
| A child stopped by a **user** refuses agent messages (`refused: cancelled_by_user`) until a human sends it in… | done |
| Consent rule: a message is never the user's consent. It cannot decide an approval, answer a question dialog, … | done |
| Model framing: every provider adapter renders an `agent_message` as a non-user block, `<agent_message from_se… | done |
| Escaping: framing tags (`agent_message`, `task_notification`, harness-like tags) inside message text, child r… | done |
| Child completion reaches the parent model as `<task_notification delegation_id status="completed\\ | done |
| Addressing: every session has a canonical id and an optional unique `handle` (slug, falling back to a slug of… | done |
| Discovery: the model tool `list_agents` and the method `session.peers {session_id, scope}` return `self`, `pa… | done |
| Model tools `send_message` and `list_agents` are allowed by default without a prompt (policy can still deny t… | done |
| Replies carry `in_reply_to` and resolve `@reply` to the original sender. A reply to a child goes to the child… | done |
| In the composer, `@` completes session handles with a "will message" hint, and ambiguity opens a picker. | gap |
| Received-message line in the transcript: a dim `› Message from @<handle> · <summary or first line> (Ctrl+O to… | done |
| Sent-message lines under the send tool call: `⎿ Queued for @<handle> at its next tool round` / `⎿ Resumed @<h… | done |
| Waiting-to-be-delivered: the viewed session's queued messages (`message.list {delivery: queued}`) appear as g… | done |
| Typing into a child's view is **user input** to that child (a turn submit), not an agent message. A client pr… | done |
| Hub semantics: a session's peek shows `queued N · from <handle>` lines and a child summary block. A peek repl… | partial |
| `notify_when_idle`: a sender can request one idle notice from a recipient (children and teammates included). … | done |
| Guards (applied equally to every session, not a trust boundary): a text size cap; a per-recipient queue cap (… | done |
| CLI: `agt message send <to> <text>`, `agt message list <session>`, `agt peers`. | gap |
| Teams: sessions sharing a `team_id`; `protocol` messages (`shutdown_request`, `plan_approval_request/response… | planned |
| Message hooks (session receive and send events) are added with the hook mechanism. | planned |
| Inbound gating (`crossSessionInbound` accept/hold/refuse, held-message approval dialog, `dialogExpiry`, deliv… | n.a. |
| Cross-machine relay, hosted relay, `isolatePeerMachines`. | n.a. |

## 1.16 MEM — instruction files and memory

| Feature | Status |
|---|---|
| Instruction resolver (daemon, per turn, deterministic order shown to the user), in Claude Code 2.1.335's exac… | done |
| `@path` imports: outside code spans and fences, relative to the importing file, depth 4, cycles detected, eac… | done |
| On-demand instructions: nested `CLAUDE.md`/`AGENTS.md` files and rules with `paths:` globs activate when a to… | done |
| The transcript shows `⎿ Loaded <path>` when an on-demand file activates (CC: `⎿ Loaded… | gap |
| Cleaning and limits: HTML block comments stripped; files over 4 MiB skipped with a diagnostic; a total instru… | done |
| Repository instruction files and model-written memory are untrusted context, rendered in a delimited block. T… | done |
| Children, forks and teammates get the same instruction bundle and memory index as the main session; there is … | done |
| Agentic memory store in the daemon database: entries with name, description, type, body, scope (`user`, `proj… | n.a. |
| A `memory` model tool with commands `list`, `view`, `search`, `save`, `update`, `delete`, `link`/`unlink` and… | n.a. |
| Memory index injected after instructions, one line per entry: `- name (type, scope, age) — description`, plus… | n.a. |
| `/memory` dialog with three parts. Instructions: the resolved bundle as a tree with kind, source, import mark… | n.a. |
| `/init` is a prompt template: it asks the model to inspect the repository and write `AGENTS.md` (or `CLAUDE.m… | done |
| Transcript lines: `Saved memory: <name> (<scope>)`, `Recalled N memories`, and grouped forms such as `recalle… | partial |
| `/remember [type] <text>` saves a user-authored memory directly, showing near-duplicates first. This replaces… | done |
| Staleness: path-like claims in a memory are checked against the workspace (read-only, through the executor) w… | gap |
| Compaction never summarises instructions or the memory index; they are re-rendered every request. The compact… | partial |
| Memory viewer and CLI: a full-screen per-project viewer (tabs by scope, type filter, revision diff, "written … | partial |
| Privacy: memory content leaves the daemon only inside the model request of the session that uses it, and impo… | done |

## 1.17 EXT — hooks, skills, custom commands, MCP, output styles, plugins, IDE

| Feature | Status |
|---|---|
| Hook runner (daemon): events at session start/end, prompt submit, pre/post tool use, permission request and n… | partial |
| Hook handler types `http`, `prompt`, `agent`, `mcp_tool`; `async`; `onFailure`. | gap |
| `/hooks`: dialog `Hooks` with `N hooks on M events`; rows labelled `[User]`, `[Project]`, `[Plugin]` with mat… | done |
| Skills: `SKILL.md` per directory (`.agt/skills/`, with read for compatibility, plus … | partial |
| `/skills` lists skills with source, estimated context cost and usage; `/reload-skills` reloads them. | done |
| Up to six skills at the start of one message are applied together (`/a /b text`). | gap |
| Custom commands: `.agt/commands/<name>.md` (and for compatibility); a subdirectory become… | done |
| MCP client (daemon): stdio, HTTP and SSE transports; scopes user, project (after LAUNCH-08 approval), local a… | partial |
| `/mcp`: `MCP servers · N servers`, grouped by scope with source file (`Project MCPs (<path>)`), rows `✔ <name… | partial |
| MCP elicitation (a server asks the user for input), channels, live `list_changed` updates, deferred tool defi… | partial |
| MCP prompts are slash commands under one name: the menu label, the name Tab inserts and the name that runs ar… | done |
| Output styles: built-ins (CC: Default, Proactive, Concise, Explanatory, Learning) and custom `.agt/output-sty… | partial |
| Plugins: a package directory with a manifest bundling commands, skills, agents, hooks, MCP/LSP servers, monit… | partial |
| Plugin supply-chain controls, designed in from the start: before enabling, a trust prompt lists every compone… | partial |
| Plugin install scopes user/project/local and marketplace files; add, remove, update and uninstall are atomic … | gap |
| `/plugin` manager: tabs (Discover, Installed by scope, Marketplaces, Errors), a detail listing **every** comp… | partial |
| `/reload-plugins` applies changes without restart and reports `Reloaded: N plugin · N skills · N agents · N h… | partial |
| `agt plugin validate <path>` lists provided components and undeclared network hosts. | partial |
| `--plugin-dir <dir>` loads a plugin for one session without installing it. |  |
| UI mods (bands above the prompt, panes, toasts from plugin code). | gap |
| IDE integration (selection context, diagnostics, diff in the IDE). | n.a. |
| Chrome browser integration (`/chrome`, `--chrome`). |  |
| LSP code-intelligence tool. |  |
| Hook inputs carry usage context: `SessionStart` on resume or attach gives the context size (`context_tokens`)… | gap |

## 1.18 CFG — configuration, themes, keybinding file, status line

| Feature | Status |
|---|---|
| TUI-only settings (theme, keybindings, editor mode, mouse, motion, notifications, renderer options) live in a… | partial |
| `/config`: a searchable settings list. The search box has focus on open, typing filters, Esc clears, Down ent… | partial |
| Themes: built-ins Auto (match terminal), Dark, Light, Dark/Light colourblind-friendly and Dark/Light ANSI-onl… | done |
| `/theme` picker: rows Auto, Dark, Light, Dark/Light colourblind-friendly, Dark/Light ANSI colours only and `N… | partial |
| Keybindings file in the agt config directory: a list of `{context, bindings: {keystroke: action\\ | done |
| `/keybindings` opens the keybindings file in `$EDITOR` from inside the session, creating it from a commented … | done |
| Custom status line: config `statusLine {type: command, command, padding, refreshInterval}`. The command recei… | partial |
| Status line JSON carries real values only: `session_id`, `cwd`, `model {id, display_name}`, `effort.level`, `… | done |
| The built-in footer shows only what the daemon has: permission mode, hints, background counter, agents/attent… | done |
| Effort persistence, caps and precedence, resolved by the daemon. Saved default: settings `effortLevel`, and p… | partial |
| Profiles: a profile is a named settings file with the schema of `settings.json` (`model`, `effortLevel`, `per… | done |
| Flag scope: a session's active profile and the settings its client gave it (`--settings <file-or-json>`, reso… | done |
| Profile selection is per session: `session.create {profile?, settings?}` (approver connection), default from … | partial |
| Profile protocol, capability `profiles`: `profiles.list` (name, scope, description, path, valid or error, sha… | done |
| Profile clients: `agt profile list\\ | gap |

## 1.19 HEAD — headless, CLI, SDK, models, providers

| Feature | Status |
|---|---|
| `-p "<prompt>"` (or the prompt on stdin) runs non-interactively through the daemon and exits. Output formats:… | partial |
| Headless runs can continue or resume a session (`-p -c`, `-p -r <id>`). | done |
| Headless flags: `--json-schema` (structured output), a budget cap (`--max-budget-usd`), `--max-turns`, and to… |  |
| `stream-json` events: init (session id, model, tools, permission mode), status, hook started/response, API re… |  |
| Unattended permissions: in a headless run, a call needing approval is denied and reported (`permission_denial… | partial |
| At exit, print mode waits for its background shells, children, monitors and loop wake-ups, with a notice afte… | partial |
| The SDK (`pkg/client`) exposes every method and event the TUI uses, so another client can do anything the TUI… | partial |
| `agt doctor` checks the daemon, versions, config and terminal (CMD-43). |  |
| Update, install, auth and purge subcommands. |  |
| Shell completions for the CLI. |  |
| `--debug [filter]` and `--debug-file <path>` write a debug log, never to the TUI's terminal. |  |
| Several model providers (Anthropic API, OpenAI-compatible endpoints, gateways) are configured in the daemon. … | done |
| Model aliases, a plan/execute model split (the `opusplan` analogue) and a fallback model on overload, as daem… | partial |
| Effort per session and per turn (CMD-07). Levels come from the model's capability, each model with its own su… | done |
| Fast mode. |  |
| Advisor (a second model reviewing). |  |
| PR and CI integration (`/autofix-pr`, GitHub app, Slack app). |  |
| Remote and cloud execution of tools (web sessions). |  |
| Telemetry: nothing is sent by default, and the docs state what leaves the machine (model requests to the conf… |  |
| Headless exit codes: 0 on success and non-zero on failure. Distinct codes for permission-denied, cancelled an… | done |
| When a reply is cut because thinking used up the output limit, the error suggests lowering the effort (`Lower… |  |
| Usage metrics: the daemon exposes per-request token counts by type (input, output, cache read, cache write) a… | gap |

## STANCE

| Feature | Status |
|---|---|
| Monitors and background processes are daemon-owned. A client exit never stops them, and reattaching shows the… | done |
| Leaving a session (exit, Ctrl+C twice, hub) only detaches: there is no "stop tasks?" exit dialog. | done |
| Multi-client attach to one session is the design, and the clients converge (no corruption, no lost messages). | partial |
| Monitors offer a line filter so that no model turn is started without a match. | done |
| A monitor burst row shows a count (`+N lines`), and the full output stays in the process log. | done |
| Reserved or invalid key bindings are reported in the help overlay and the status log. | partial |
| Unavailable commands are listed dimmed with the missing capability, not hidden and not failing on use. | done |
| `/diff` shows untracked (new) files as additions with their content, badged `untracked`. | partial |
| `/plugin` detail lists every component kind (monitors and output styles included), and uninstall deletes the … | partial |
| An MCP prompt has one command name everywhere: menu label, Tab insertion and accepted name. | partial |
| Plan mode is enforced by the application (daemon policy), with no model-based gate on subagent calls. | done |
| No auto-mode classifier is built now. The mode cycle is `default → acceptEdits → plan`, and no prompt offers … | done |
| The rewind list holds only turns that carry a prompt or changed something; slash commands are not rows. | partial |
| Vim mode labels every mode, `NORMAL` included. | done |
| Alternate screen only; no classic inline renderer. | done |
