# agt requirements traceability matrix

One row per Claude Code feature: what the feature is, and whether agt has it.

Status: `done` implemented and tested · `partial` implemented with a stated limit ·
`gap` not implemented · `n.a.` not applicable to agt · `planned` not yet started.

This file is generated from `traceability.json` by `traceability.py`; edit the
JSON and run `.venv/bin/python claude-code-parity/docs/tui/traceability.py --write`.

## Summary

| Priority | done | partial | gap | planned | n.a. | total |
|---|---|---|---|---|---|---|
| all | 28 | 189 | 197 | 4 | 21 | 439 |

## 1.1 ARCH — cross-cutting rules

| ID | Feature | Status |
|---|---|---|
| ARCH-01 | `agt.tui.runtime_client.TuiRuntimeClient` wraps `agt.ipc.client.RuntimeClient`; every TUI request is a frame… — There is no WebSocket transport: `agt.ipc` speaks length-prefixed JSON frames over a Unix… | partial |
| ARCH-02 | Daemon-owned SQLite stores under `agt.persistence` (sessions, turns, items, permission requests, grants,… | done |
| ARCH-03 | `agt.ipc.authentication.AuthManager` binds each connection to one of the client kinds `tui/cli/agent`;… — There is no role matrix (observer/controller/approver/admin): every `tui` or `cli` client… | partial |
| ARCH-04 | `agt.runtime.usage` estimates tokens from stored text and marks `usage_status` `partial` or `unavailable`;… — Honest-omission is implemented for usage/cost/context. Missing pieces: there is no… | partial |
| ARCH-05 | One registry decides what exists: `agt.tui.commands.NAVIGATION`/`ACTIONS` plus `PALETTE_COMMANDS`, dispatched… — There is no capability gate (`runtime.capabilities` is not a route): unavailable commands… | partial |
| ARCH-06 | `agt.tui.app.AgtApp` is one Textual application: key handling in `Composer`/`_PromptArea` events, protocol… — Textual owns the loop, so input/notifications/timers/resize share one event loop; user… | partial |
| ARCH-07 | `TuiRuntimeClient._monitor` retries the connection every second and resubscribes with… — Missing: a cursor. The TUI never sends a sequence with its subscription, never calls… | partial |
| ARCH-08 | `TurnEngine.submit` and `TurnEngine.steer` accept `idempotency_key` and derive the turn id from `(session_id,… — Only turn submission and steering are keyed. Approvals (`permission.respond`), question… | partial |
| ARCH-09 | `agt.cli._spawn_daemon` starts `agt daemon` detached and `_wait_for_runtime` polls for the socket; `agt… — There is no `--no-autostart` flag and no reconnecting banner with a countdown: the footer… | partial |
| ARCH-10 | Not implemented: there is no frame-rate cap, no delta batching and no 'tick only while animating' rule.… | gap |
| ARCH-11 | Elapsed values come from daemon timestamps: `agt.tui.formatters.compact_duration` over… — The rule holds where a timestamp is available, but nothing estimates client-server skew… | partial |
| ARCH-12 | `agt.config.paths.runtime_dir()` resolves the socket directory: `$XDG_RUNTIME_DIR/agt`, else `<data… — Divergences from the row: no hash-of-data-directory subfolder, no `<temp dir>` fallback,… | partial |
| ARCH-13 | `agt.ipc.sockets.ensure_socket_directory` vets the directory before every bind, exactly as Claude Code does… | done |
| ARCH-14 | `agt.ipc.server` probes an existing socket path with `open_unix_connection` before binding: a live listener… — The stale-socket rule exists at the default path, but there is no 'connect to the… | partial |

## 1.2 LAUNCH — launch, onboarding, trust, exit

| ID | Feature | Status |
|---|---|---|
| LAUNCH-01 | `agt.cli.main` with no subcommand runs `cmd_attach`, which starts or finds the daemon and calls… — There is no positional prompt: `agt "<prompt>"` is not accepted (argparse rejects the… | partial |
| LAUNCH-02 | Not implemented: `agt` has no `-c/--continue` and no `-r/--resume` flag (the parser only knows `-p`,… | gap |
| LAUNCH-03 | `agt --name <name>` names the headless session it creates (`cmd_prompt` -> `run_headless(name=...)` ->… — The flag exists for `-p` runs only: it does not name an interactive session, and the… | partial |
| LAUNCH-04 | Not implemented: there is no `--fork-session` flag. Forking exists only as the TUI command `/fork… | gap |
| LAUNCH-05 | Not implemented: `TrustService` keeps workspace trust (`workspace_trust` rows plus… | gap |
| LAUNCH-06 | Not implemented: there is no listing of what trusting a folder would load (no pre-approved rules, hooks, MCP… | gap |
| LAUNCH-07 | Not implemented, and vacuous today: because nothing is trust-gated (LAUNCH-05), a headless run applies the… | gap |
| LAUNCH-08 | Not implemented: agt has no MCP client at all, so there are no project-declared servers to approve. `/mcps`… | gap |
| LAUNCH-09 | `agt --permission-mode <default/acceptEdits/plan/dontAsk/bypassPermissions>` sets `session.mode.set` on the… | done |
| LAUNCH-10 | Not implemented: there is no `--safe-mode`, `--bare` or `--restricted` flag, and no session or config switch… | gap |
| LAUNCH-11 | `agt.workspaces.worktrees.WorktreeManager.create_for_agent` creates a linked worktree and the runtime… — The launcher flag is missing: there is no `-w/--worktree` on `agt`, and `session.create`… | partial |
| LAUNCH-12 | No `--bg`: `agt.cli.build_parser` has no such flag. The closest paths are `agt -p "<prompt>"` (which runs a… | gap |
| LAUNCH-13 | `/exit` and `/quit` (and `/q`) call `AgtApp.exit()` without touching the runtime; Ctrl+C clears the draft and… — Missing: the exit line. Nothing prints `Resume this session with: agt --resume <id>`… | partial |
| LAUNCH-14 | Exit only detaches: `AgtApp.exit()` and `on_unmount` leave agents, processes and monitors to the daemon, and… — The exit line that would count what keeps running does not exist (LAUNCH-13), so the user… | partial |
| LAUNCH-15 | Daemon-side: `ProcessSupervisor` keeps process rows across a client exit and `Runtime.start` marks running… — The TUI has no explicit `interrupted`/`failed` row for daemon-lost work: the tasks page… | partial |
| LAUNCH-16 | No first-run onboarding. `agt attach`/`agt` go straight to `run_tui`, which builds `AgtApp(socket_path,… | gap |
| LAUNCH-17 | The home page draws Claude Code's two-line welcome header — `agt v<version>` then `<model> with <effort>… — It is the empty state, not a header printed once into a new transcript: the two lines… | partial |
| LAUNCH-18 | Not implemented: there is no second footer row for start-up/environment warnings and no tmux or… | gap |
| LAUNCH-19 | `agt` accepts `--model` (headless runs) and `--permission-mode`; the daemon's own `[model]` section supplies… — Missing flags: `--effort`, `--add-dir`, `--agent`,… | partial |
| LAUNCH-20 | One `agt` entry point (`agt.cli.build_parser`): no subcommand attaches the TUI, and `version`, `config`,… | done |
| LAUNCH-21 | Not implemented: the repository has no `install.sh`, no release workflow and no packaged binaries; `agt` is… | gap |
| LAUNCH-22 | `agt.config.loader.load_config` reads `agt.config.paths.config_file_path()` -… — Missing: `$AGT_CONFIG`, JSON config, API-key auto-detection… | partial |

## 1.3 TERM — terminal, renderer, scrolling, mouse, clipboard, tmux

| ID | Feature | Status |
|---|---|---|
| TERM-01 | `AgtApp` runs Textual's alternate-screen application; each page composes a fixed bottom dock (composer plus… — The transcript is not virtualised: every entry is re-rendered into one `Static` on each… | partial |
| TERM-02 | Does not apply to agt: there is one full-screen renderer (Textual's alternate screen). There is no classic… | n.a. |
| TERM-03 | Does not apply to agt: with a single renderer (TERM-02) there is nothing for `/tui classic/fullscreen` to… | n.a. |
| TERM-04 | Scrolling is Textual's (`VerticalScroll`): PgUp/PgDn, Ctrl+Home/Ctrl+End and the wheel.… | done |
| TERM-05 | Mouse reporting is on by Textual's driver: `LinuxDriver._enable_mouse_support` writes ``CSI ?1000h`` (buttons… | done |
| TERM-06 | Selection and copy work through Textual: a drag selects across widgets, `Screen.get_selected_text` returns… — Missing: click to expand a collapsed item, click to place the cursor, and Ctrl+click to… | partial |
| TERM-07 | `AgtApp._copy_with_fallback` tries the platform helper (`agt.tui.clipboard.copy_to_clipboard`:… | done |
| TERM-08 | Ctrl+O toggles `AgtApp.detailed_transcript`, which pages consult when drawing entries; the binding exists… — There is no navigable transcript screen: no `/` search with highlighting, no n/N, j/k,… | partial |
| TERM-09 | Not implemented: there is no sticky prompt header. The session page's top row is the session title rule… | gap |
| TERM-10 | Not implemented: there is no `/focus` command, no focus view and no persisted focus setting (the command… | gap |
| TERM-11 | Every page implements `on_resize` and redraws (`SessionPage.on_resize`, `Composer.on_resize`), widths are… — Missing: the `Terminal too small` guard - there is no minimum-size notice and no layout… | partial |
| TERM-12 | `Ctrl+L` is bound to `AgtApp.action_redraw` (`GLOBAL_BINDINGS`), which writes `agt.tui.terminal.FORCE_REDRAW`… | done |
| TERM-13 | Not implemented: agt never queries DEC mode 2026 and does not wrap paints in begin/end synchronised-output… | gap |
| TERM-14 | `agt.tui.terminal.set_title` builds ``OSC 0`` (control characters stripped) and… | done |
| TERM-15 | `AgtApp.watch_work` writes ``OSC 9;4;1`` (`agt.tui.terminal.progress_sequence`) while a turn runs and ``OSC… | done |
| TERM-16 | `agt.tui.components.notifications.notify_runtime_event` turns `agent.completed`, `agent.failed` and… — In-app toasts only: no bell, no OSC 9/777, no unfocused detection and no `none/bell/osc`… | partial |
| TERM-17 | The composer is a Textual `TextArea`, so a paste arrives as one text insertion and never runs bindings… — Bracketed paste is Textual's default, not something agt enables or tests; there is no… | partial |
| TERM-18 | `AgtApp.on_mount` writes `agt.tui.terminal.FOCUS_ON` (``CSI ?1004h``) and `restore_terminal` releases it;… — Missing: a focus arrival does not reload the theme (Textual owns the appearance), and the… | partial |
| TERM-19 | `agt.tui.components.composer.NEWLINE_KEYS` binds ``shift+enter``, ``alt+enter`` and ``ctrl+j`` to… — Missing: the app never enables the kitty keyboard protocol or ``modifyOtherKeys`` for… | partial |
| TERM-20 | Not implemented by agt: terminal restoration is Textual's (`App.run` restores the alternate screen and… | gap |
| TERM-21 | `Ctrl+Z` is bound to `AgtApp.action_suspend`, which calls `App.suspend()` in a worker, restores the terminal… | done |
| TERM-22 | `agt.tui.terminal.tmux_advice` reads ``$TMUX``/``$TERM`` and reports what is missing as a hint (``set -g… | done |
| TERM-23 | Nothing in agt depends on tmux: the TUI talks to `agt.ipc` over a Unix socket, the clipboard uses… | done |
| TERM-24 | Not implemented (opt-in `/tmux` managed mode). Impact: none for users who do not want it. Remaining:… | gap |
| TERM-25 | `Rich` renders every surface from `rich.text.Text` built in `agt.tui.transcript`, `agt.tui.pages.*` and… — There is no explicit sanitiser: nothing strips C0/C1, bidi or zero-width characters,… | partial |
| TERM-26 | Width handling uses `rich.cells.cell_len` for measurement and… — Cell width (CJK/emoji) is handled by Rich, but truncation is by Python string index in… | partial |

## 1.4 A11Y — accessibility and motion

| ID | Feature | Status |
|---|---|---|
| A11Y-01 | agt has no motion setting at all: there is no ``--motion``/``--reduced-motion`` flag… | gap |
| A11Y-02 | `agt.tui.theme.ASCII_GLYPHS` and `UNICODE_GLYPHS` are parallel `Glyphs` dataclasses and `Theme.with_glyphs()`… — Nothing selects it automatically: `resolve_theme` is defined in `agt/tui/theme.py` and… | partial |
| A11Y-03 | Only one piece exists: `StatusState.screen_reader` makes `agt.tui.statusline.StatusLine.render` emit… — There is no screen-reader mode: no ``--ax-screen-reader`` flag in `agt.cli`, no… | gap |
| A11Y-04 | Colour is never the only carrier: `agt.tui.transcript.tool_row` draws ``●``/``✗`` plus a verb, statuses in… — The ``no-color`` theme is reachable only by naming it (``/theme no-color`` or… | partial |
| A11Y-05 | Every page action has a key: `AgtApp.GLOBAL_BINDINGS` (escape, ctrl+c, ctrl+d, shift+tab, ctrl+o, ctrl+t,… — The help surface is not generated from the registries:… | partial |
| A11Y-06 | Narrow layouts are handled per surface rather than by wrapping: `StatusLine.render` drops segments from the… — There is no designed narrow mode: below 80 columns the help modal is a fixed 56-column… | partial |

## 1.5 COMP — composer

| ID | Feature | Status |
|---|---|---|
| COMP-01 | `agt.tui.components.composer._PromptArea._on_key` takes ``enter`` before Textual's `TextArea` can insert a… | done |
| COMP-02 | The prompt is a Textual `TextArea` (`#composer-input`), so editing comes from Textual's own bindings:… — This is Textual's editor, not Claude Code's Emacs layer: Alt+B/Alt+F/Alt+D are unbound,… | partial |
| COMP-03 | `agt/tui/composer_text.py::KillRing` keeps every kill (bounded at 60, repeats coalesced); `Composer.edit_key`… | done |
| COMP-04 | `Composer.DEFAULT_CSS` and `_redraw_frame` draw the OpenCode frame: a heavy ``┃`` gutter column, blank gutter… — The row describes Claude Code's two full-width rules around a ``❯ `` prompt; agt draws… | partial |
| COMP-05 | `Composer.history_up`/`history_down` (also bound to ``ctrl+p``/``ctrl+n`` on the Composer and… — History is per composer instance and lives only in memory: `Composer.history` is a plain… | partial |
| COMP-06 | `Composer.open_history_search` pushes `agt.tui.components.history_search.HistorySearch`, a modal with an… — It is a modal, not Claude Code's inline ``search prompts: <query>`` footer with the match… | partial |
| COMP-07 | `Composer.stash_or_restore` (bound to `ctrl+s` in `_PromptArea._on_key`; `ctrl+s` no longer submits) holds… | done |
| COMP-08 | `AgtApp.composer_interrupt` implements the Ctrl+C half: with text in the prompt it clears… — Esc on text does nothing (Claude Code shows ``esc again to clear`` with a 0.8 s window) —… | partial |
| COMP-09 | `agt/tui/composer_text.py::collapse_pasted` applies Claude Code's threshold (more than 800 characters or more… | done |
| COMP-10 | No image input at all: no ``[Image #N]`` chip, no attachment keys, no image bytes in a turn payload… | gap |
| COMP-11 | `agt/tui/composer_text.py::sanitize_pasted` strips zero-width characters, bidi embeddings/overrides/isolates,… | done |
| COMP-12 | `Composer.menu_row` draws Claude Code's shape: name, one space, description, padded to the frame — no box, no… — Still missing: the `↓ N more` footer for rows that do not fit (`#composer-menu` is capped… | partial |
| COMP-13 | Every command agt cannot back still exists and answers honestly rather than disappearing:… — The answers are notices, not dimmed rows in the ``/`` menu: `suggestions()` returns every… | partial |
| COMP-14 | A leading slash is always resolved by `agt.tui.commands.resolve_command` and never reaches the agent; an… — That wording is not Claude Code's ``No commands match "/x"`` and there is no ``did you… | partial |
| COMP-15 | ``/`` completion only fires while the prompt is a single token: `Composer.refresh_menu` returns early when… | gap |
| COMP-16 | No argument hint: after Tab, `Composer.complete_from_menu` inserts ``/name `` and the menu closes;… | gap |
| COMP-17 | ``@`` is not a file-completion trigger: in `SessionPage._send_message` an ``@name`` at the start of a prompt… | gap |
| COMP-18 | The composer's `@` popup has two sources, both in `agt.tui.mentions`: agent names (`agents_mention`, from the… — Agent-*definition* mentions (`.agt/agents` Markdown files) are still absent, because… | partial |
| COMP-19 | Shell mode is missing: ``!`` is an ordinary printable character in the prompt (`_PromptArea._on_key` has no… | gap |
| COMP-20 | Not applicable: Claude Code sends a leading `#` as an ordinary prompt (the quick-add was removed upstream),… | n.a. |
| COMP-21 | No emoji shortcodes: nothing in `agt/tui` maps ``:name:`` to an emoji, and there is no popup source for them… | gap |
| COMP-22 | ``?`` on an empty prompt opens a modal: `_PromptArea._on_key` intercepts ``question_mark`` when ``not… — The panel is Claude Code's *content*, not agt's: `HELP_BODY` is two hard-coded lines… | gap |
| COMP-23 | Ctrl+G opens the draft in ``$VISUAL``/``$EDITOR``: `AgtApp.action_edit_prompt` → `_edit_in_editor`, which… — The chord ``ctrl+x ctrl+e`` is not bound (no chord handling exists), the temp file is… | partial |
| COMP-24 | No prompt suggestions: `Composer` always shows the static ``PLACEHOLDER``, and nothing produces a greyed… | gap |
| COMP-25 | No spell check: the prompt is a plain `TextArea` with no external checker and no underline styling. | gap |
| COMP-26 | Not applicable: voice dictation is a claude.ai desktop/mobile feature (push-to-talk, speech to text in the… | n.a. |
| COMP-27 | No vim mode: there is no ``editor_mode`` key in `agt.config.models.UiSection`, no INSERT/NORMAL/VISUAL state… | gap |
| COMP-28 | The daemon can queue: `TurnEngine.submit` enqueues when a turn is running (`turn_store.enqueue`,… — The TUI knows nothing about the queue: there is no ``⎿ Queued · ctrl+x ctrl+s to send… | partial |
| COMP-29 | Daemon support exists: `TurnEngine.take_back` removes the newest queued turn and emits… — The composer never calls it: `Composer.history_up` is the only handler for Up, and on the… | partial |
| COMP-30 | Steering exists in the daemon: `TurnEngine.steer` parks the text in ``pending_inputs`` and emits… — Nothing in the TUI triggers it: there is no ``ctrl+x ctrl+s`` chord or Ctrl+Enter… | partial |
| COMP-31 | A prompt queued while a turn runs is delivered by the running turn at its next tool boundary:… — The delivery is a bare user message, not Claude Code's ``The user sent a new message… | partial |
| COMP-32 | Esc while a turn runs reaches the daemon: `AgtApp.composer_interrupt` → `request_interrupt` → `turn.cancel`… — Whether a turn is running is guessed from `AgtApp._turn_is_running`, which reads a… | partial |
| COMP-33 | Ctrl+C on an empty prompt arms exit: `action_quit_confirm` shows ``press ctrl+c again to exit (agents keep… — The wording and the window differ from Claude Code (``Press Ctrl-C again to exit``, 0.8… | partial |
| COMP-34 | The session page says whose it is in its own header row (`SessionPage.title_row`: `◆ <session name>`,… — The title is still *above* the transcript, not right-aligned in the composer's top rule —… | partial |
| COMP-35 | `agt.tui.statusline.StatusLine` composes the footer from state: the mode pill (``⏸ manual mode on``/``⏵⏵… — The hints are not fully state-driven: the ``hint`` field is a constant `SHORTCUTS_HINT`,… | partial |
| COMP-36 | No queued-message selection: `Composer.history_up` has one meaning, and there is no ``AGT_KB_COHESION_FIXES``… | gap |
| COMP-37 | No queue-only Enter and no opt-in flag: `Composer.submit` returns on empty text, so Enter on an empty… | gap |

## 1.6 CMD — slash commands and the command mechanism

| ID | Feature | Status |
|---|---|---|
| CMD-01 | `/help` is in `agt.tui.commands.ACTIONS` and `agt.tui.command_actions.CommandActions._do_help` calls… — It is not Claude Code's tabbed help: no `General · Commands · Custom commands` tabs, no… | partial |
| CMD-02 | `/clear` (and nothing else: `/new` is a separate action that navigates to the landing page) is… — It only hides what the page has already drawn: the runtime session, its conversation and… | partial |
| CMD-03 | `/exit`, `/quit` and `/q` all map to `CommandActions._do_exit`/`_do_quit`/`_do_q`, each calling… — Exit is a plain detach with no exit line naming the session and no STANCE-02 choice… | partial |
| CMD-04 | `/resume`, `/continue`, `/open`, `/project` and `/projects` all reach `CommandActions._do_continue`: without… — The destination is agt's sessions page (a `DataTable` with a name filter,… | partial |
| CMD-05 | `/status` is `CommandActions._do_status`, one line: it answers with `NO_MCP` (`"No MCP servers"`) on the… — There is no Status dialog and no data behind one: no `Version:`/`Session name:`/`Session… | gap |
| CMD-06 | `/models` (there is no `/model`) is `CommandActions._do_models`: `list_models` reads `runtime.models` and the… — No picker, no effort bar, no `s to use this session only · Enter to save`, and no switch… | gap |
| CMD-07 | `/effort`, `/thinking` and `/variants` all call `commands_data.switch_effort`, which answers `agt has no… — Effort is not session state in agt: `[model] effort` is a config string forwarded to the… | gap |
| CMD-08 | Not applicable: `/fast` toggles Anthropic's priority-serving mode, which is a property of the Anthropic… | n.a. |
| CMD-09 | There is no `/permissions` command in `agt.tui.commands.ACTIONS`; the nearest surface is the approvals page… — PERM-13's dialog (tabs `Allow · Ask · Deny · Workspace`, a search field, `Add a new… | partial |
| CMD-10 | `/plan` is not a command. Plan mode is entered with Shift+Tab (`AgtApp.cycle_permission_mode` ->… — There is no `/plan [description]` command, so a description cannot start a planning turn,… | partial |
| CMD-11 | `/compact [keep]` is `CommandActions._do_compact`: with no argument it previews (message count and what would… — Compaction is truncation, not summarisation: there is no model-side summary, no focus… | partial |
| CMD-12 | No `/autocompact`: `agt.tui.commands.ACTIONS` has no `autocompact` entry and there is no… | gap |
| CMD-13 | There is no `/context` command. A daemon route exists: `session.context` -> `agt.turns.usage.context_report`,… — Nothing in the TUI renders a context report: no `Context usage` block, no 20×10 glyph… | gap |
| CMD-14 | `/usage` (`CommandActions._do_usage`), `/stats` (`_do_stats`) and `/cost` (not registered) are separate… — There is no Usage/Stats settings dialog and no `/cost` alias: `/cost` is not in… | partial |
| CMD-15 | There is no `/rewind`, `/checkpoint` or `/undo` *to a checkpoint*: `/undo` (`CommandActions._do_undo`) calls… — The rewind *menu* is absent: no `Rewind` list of earlier prompts with `No code changes`,… | gap |
| CMD-16 | `/branch` is not a command. `/fork [name]` (`CommandActions._do_fork`) calls `session.fork`, which copies the… — There is no `/branch` name and no `Branched session "<name>". You're now in the new one… | partial |
| CMD-17 | `/fork [name]` (`CommandActions._do_fork`) copies the conversation into a new session and *navigates into… — It is a foreground copy, not a background one: the user ends up in the fork, and the fork… | partial |
| CMD-18 | No `/background` and no `/bg` in `agt.tui.commands.ACTIONS`, and no execution mode on the session. The… | gap |
| CMD-19 | `/rename [name]` (`CommandActions._do_rename`) uses `commands_data.rename_session` -> `session.rename` and… — There is no generated title (`Session renamed to: <name>` in Claude Code's wording is… | partial |
| CMD-20 | `/export [path]` (`CommandActions._do_export`) reads `session.get` and `session.messages`, then writes a… — The output is markdown, not text wrapped near 80 columns, and there is no dialog offering… | partial |
| CMD-21 | `/copy` (`CommandActions._do_copy`) reads `session.messages`, takes the last non-user message and copies its… — There is no `N` argument (the Nth-latest reply), no markdown-source extraction, no… | partial |
| CMD-22 | `/diff` (`CommandActions._do_diff`) resolves the session's workspace through `session.get` + `workspace.list`… — There is no `Uncommitted changes (git diff HEAD)` dialog, no `N files changed` header, no… | partial |
| CMD-23 | `/tasks` is not a command in `agt.tui.commands.ACTIONS`; the tasks view is the `tasks` page… — There is no `/tasks` or `/bashes` command, so it cannot be opened while a turn runs by… | partial |
| CMD-24 | `/agents` is a navigation command (`agt.tui.commands.NAVIGATION["agents"] == "agents"`) that opens… — There is no `/list-agents` or `/peers` command and no session-scoped agent overview: the… | partial |
| CMD-25 | `/subtask` does not exist in `agt.tui.commands.ACTIONS` and there is no handler for it. The model-side `Task`… | gap |
| CMD-26 | `/btw` is `CommandActions._do_btw`, which refuses explicitly: `btw is unavailable: agt records every message… — There is no side-query channel in the daemon (every provider call persists into the… | gap |
| CMD-27 | `/goal [pause/resume/clear/condition]` (`CommandActions._do_goal`) keeps the objective in… — The TUI command does not use the daemon: the objective lives on the app object, so it… | partial |
| CMD-28 | There is no `/loop` command. The daemon has `agt.schedules.service.ScheduleService` (`parse_cron`,… — No prompt is run now and then rescheduled, no `⎿ Scheduled <id> (Every minute, next run… | gap |
| CMD-29 | No `/recap` and no summary source: `agt.tui.commands.ACTIONS` has no `recap` entry, and nothing in… | gap |
| CMD-30 | There is no `/config` command. `config.get` and `config.reload` exist (`agt.runtime.api.ApiRouter`),… — No searchable settings list, no in-place toggles or enum cycling, no per-row storage… | gap |
| CMD-31 | `/theme` (`CommandActions._do_theme`) toggles dark<->light through `AgtApp.action_toggle_theme` (also F10).… — There is no `/theme` picker: no `Auto` row, no `New custom theme…`, no live preview, no… | gap |
| CMD-32 | No `/keybindings` command and no keybindings file: bindings are the Python literals `AgtApp.GLOBAL_BINDINGS`… — There is no `{context, bindings}` file under the config directory, no `$EDITOR` launch… | gap |
| CMD-33 | `/statusline` is not a command. The footer is `agt.tui.statusline.StatusLine`, fed by `StatusState` built in… — There is no `statusLine {type: command, …}` config section (`agt.config.models.AgtConfig`… | gap |
| CMD-34 | `/output-style` is not a command and no output style is applied: `AgtConfig` has no `output_style` key and… — EXT-12 has no implementation, so there is nothing for the command to open or set. | gap |
| CMD-35 | `/memory` is not a command. `/init` (`CommandActions._do_init`) only checks `Path.cwd()/AGENTS.md` and… — There is no memory viewer (MEM-11) and no `⎿ memory` listing UI; the instructions bundle… | partial |
| CMD-36 | `/hooks` is not a command. There is no hook runner in the daemon either: `agt` has no hooks module, no… | gap |
| CMD-37 | `/skills` is `CommandActions._do_skills`, which answers `No skills`; there is no `/reload-skills`.… — No skill loader, no `SKILL.md` frontmatter parsing, no reload route and no per-skill… | gap |
| CMD-38 | `/plugins` is `CommandActions._do_plugins`, which answers `No plugins`; there is no `/reload-plugins`. — No plugin manifest loader, no namespacing, no trust prompt, no scope handling and no… | gap |
| CMD-39 | `/mcps` is `CommandActions._do_mcps`, which answers `NO_MCP` (`"No MCP servers"`). — There is no MCP client in the daemon at all (no `mcp.*` routes, no transport), so there… | gap |
| CMD-40 | `/sandbox` is not a command. `agt.turns.tools` executes shell argv without a shell and rejects a missing… — No `Sandbox`/`Dependencies` tabs, no `◯ sandbox disabled (⏎ to configure)` description… | gap |
| CMD-41 | `/add-dir` is not a command. `/cd <path>` (`CommandActions._do_cd`) resolves the path, compares it with the… — Neither command changes anything: a session's workspace is bound at creation… | partial |
| CMD-42 | No `/scroll-speed` and no scroll multiplier: `agt.tui.commands.ACTIONS` has no entry, `AgtApp` has no wheel… | gap |
| CMD-43 | `/debug [field]` (`CommandActions._do_debug`) packs `version`, `mode`, `model`, `socket`, `db` and `uptime`… — No `/doctor` (no checks, no proposed fixes), no `/release-notes`, no `/feedback`/`/bug`… | partial |
| CMD-44 | No bundled skills or workflows: there is no skill loader (`agt/instructions` reads instruction files and… | gap |
| CMD-45 | Not applicable: these are Anthropic account, cloud and product commands (`/login`, `/logout`, `/upgrade`,… | n.a. |
| CMD-46 | `agt.tui.templates` reads `.agt/commands/*.md` (then `~/.config/agt/commands`), with subdirectories… | done |
| CMD-47 | There is no MCP client (CMD-39), so MCP prompts cannot become commands. EXT-11 delegates here and has nothing… | gap |
| CMD-48 | Skill stacking (`/a /b text`) is impossible because skills are not loaded at all (CMD-37). EXT-06 is… | gap |
| CMD-49 | An unknown `/name` is answered locally by `CommandActions.run` (`unknown command /<name> — type / to see the… — The wording is agt's, not Claude Code's `● Unknown command: /x`, and it is a notice row… | partial |
| CMD-50 | What exists is the `/` menu: `agt.tui.commands.suggestions` feeds both the composer's inline menu and… — None of the row's requirements hold. There is no *key* to open it: `GLOBAL_BINDINGS` has… | gap |
| CMD-51 | Command availability is not gated by turn state: `CommandActions.run` has no busy check, so every command… | gap |
| CMD-52 | Not applicable: agt's dialogs leave no transcript line. `HelpDialog`, `CommandPalette` and the pickers are… | n.a. |
| CMD-53 | There is one registry-shaped table pair, `agt.tui.commands.NAVIGATION` (8 listed page navigations) and… — The table holds name, one-line description and a resolve-only alias map. What is still… | partial |
| CMD-54 | `/back` (`CommandActions._do_back`) and `/approvals` (navigation to `agt.tui.pages.approvals.ApprovalsPage`)… — `/steer`, `/interrupt` and `/archive` are absent from `agt.tui.commands.ACTIONS`. `/back`… | partial |
| CMD-55 | No slider and no levels: `/effort` (`CommandActions._do_effort`) calls `commands_data.switch_effort`, which… | gap |
| CMD-56 | Not applicable: ultracode orchestrates dynamic workflows (a multi-agent script the model writes and runs),… | n.a. |

## 1.7 KEY — keybindings

| ID | Feature | Status |
|---|---|---|
| KEY-01 | `AgtApp.GLOBAL_BINDINGS` (`agt.tui.app`) binds Claude Code's global keys: `escape` interrupt,… — Behaviour gaps behind the keys: Esc does nothing on an idle draft (correct) but there is… | partial |
| KEY-02 | `shift+tab` is a global binding to `cycle_mode` -> `AgtApp.cycle_permission_mode`, which calls… — The footer updates from the daemon's answer and the pill glyph/text/colour come from… | partial |
| KEY-03 | `ctrl+o` is bound globally to `toggle_transcript` -> `AgtApp.action_toggle_transcript`, which flips… — There is no separate transcript screen to leave with Esc and no Ctrl+E show-all binding.… | partial |
| KEY-04 | `ctrl+t` is bound to `toggle_todos` -> `AgtApp.action_toggle_todos`, which asks `todos.get` for the session… — It reports rather than toggles: there is no checklist block above the composer, so… | partial |
| KEY-05 | `alt+p` is bound to `model_picker` -> `AgtApp.action_model_picker`, which falls back to `/models`. — No `alt+t` extended-thinking toggle: `[model] thinking_budget` is config-only and there… | gap |
| KEY-06 | `ctrl+b` is unbound. The daemon cannot promote a running foreground tool either: `agt.processes.Supervisor`… | gap |
| KEY-07 | There is no `ctrl+x` prefix chord at all — no prefix state, no pending-chord indicator and no timeout.… | gap |
| KEY-08 | Down from the composer does not reach a footer pill: there is no pill focus, no `N background tasks · enter… | gap |
| KEY-09 | Bindings exist per widget class (`AgtApp.GLOBAL_BINDINGS`, `Composer.BINDINGS`, `_PromptArea.BINDINGS`,… — There are no named contexts… | gap |
| KEY-10 | No two-stroke chords: `ctrl+x ctrl+s`, `ctrl+x ctrl+k`, `ctrl+x ctrl+e`, `ctrl+x enter` and `ctrl+x ctrl+b`… | gap |
| KEY-11 | There is no `command:<name>` binding form: a key cannot be bound to a slash command, because bindings are… | gap |
| KEY-12 | Reserved keys cannot be rebound because *nothing* can be rebound: there is no keybindings file (CFG-05) and… | gap |
| KEY-13 | Dialog keys exist per widget: `Picker` (the palette, sessions/model/theme lists) handles up/down/enter/escape… — No common dialog contract: there are no tabs (`Tab`/`Right`, `Shift+Tab`/`Left`), no… | partial |
| KEY-14 | One source for the `/` menu and the palette: `agt.tui.commands.PALETTE_COMMANDS` is derived from `NAVIGATION`… — The help modal is not generated from that registry — `HelpDialog` is two hard-coded lines… | partial |
| KEY-15 | No effort keys. `GLOBAL_BINDINGS` (`agt.tui.app`) and the composer's own bindings… | gap |
| KEY-16 | There is no vim mode: no NORMAL/INSERT modes, no count or operator state, no motions and no edge behaviour… | gap |

## 1.8 REND — conversation, tools, diffs, streaming, animation

| ID | Feature | Status |
|---|---|---|
| REND-01 | One bottom-anchored transcript column, no sidebar and no permanent panel: `agt.tui.pages.session.SessionPage`… — There is no dialogs-replace-the-composer mechanism (COMP-31): permission prompts are a… | partial |
| REND-02 | `agt.tui.transcript.user_band` draws the user message inside the composer's heavy `┃` gutter with a blank bar… — The grammar is OpenCode's, not Claude Code's: the user message is a `┃` band with no `❯ `… | partial |
| REND-03 | `agt.tui.markdown` renders the answer subset answers actually use: ATX headings (bold, dimmer with depth),… — No table renderer (it needs a column solver; misaligned output would be worse than… | partial |
| REND-04 | No syntax highlighting: there is no lexer, no cache and no toggle. `Ctrl+T` is bound to the todo report… | gap |
| REND-05 | Streaming reaches the TUI as `agt.events` envelopes and is applied by… — There is no open-item caret `▍`, no guaranteed one-frame close on… | partial |
| REND-06 | `agt.tui.components.tool_execution` renders one row per tool event: `_tool_line` builds `<glyph> Name(args)`… — The glyphs and strings are OpenCode's, not Claude Code's: no `⎿` hanging result marker,… | partial |
| REND-07 | `agt.tui.components.tool_execution._output_lines` caps a preview at six lines and `_detail_line` wraps the… — There is no `… +N lines (ctrl+o to expand)` string, no per-item Enter/click expansion, no… | partial |
| REND-08 | No diff renderer at all: no numbered lines, no added/removed backgrounds, no word-level emphasis and no… | gap |
| REND-09 | `agt.tui.transcript.summary_row(commands, thoughts)` collapses a run of tool calls into one muted line, `+ 6… — Only that one form exists: no `● Thinking for 7s, reading 2 files… (ctrl+o to expand)`… | partial |
| REND-10 | No live tail: a running command does not stream its output into the row, there is no `… +N lines (<elapsed> ·… | gap |
| REND-11 | `agt.tui.transcript` has no `∴` reasoning rows: `summary_row` counts `thoughts` but the text of a reasoning… | gap |
| REND-12 | No `Thought for Ns` line and no `reasoning` activity label with an elapsed ticker; the summary row's… | gap |
| REND-13 | `agt.tui.transcript.turn_summary` builds Claude Code's closing line: `✻ <verb> for <elapsed> · done <clock>`,… — Shell and monitor counts are still inputs `turn_summary` accepts but the session page… | partial |
| REND-14 | The running-turn footer is `agt.tui.statusline.StatusLine`: while a turn runs the mode pill is followed by… — The footer is not Claude Code's activity line: it carries no literal label (`waiting for… | partial |
| REND-15 | `AgtApp.detailed_transcript` (Ctrl+O) is passed to the pages, which ask for more rows from… — There is no dedicated detailed view: no right-aligned `HH:MM:SS <model>` stamp from… | partial |
| REND-16 | None of these tool lines exist: no `● Skill(<name>)`/`⎿ Loaded skill` (skills unimplemented), no `● Calling… | gap |
| REND-17 | Errors surface as `Notice` rows: `agt.tui.notice.Notice` carries severity and a `● ` marker,… — There is no distinction between provider errors, retries (attempt and delay),… | partial |
| REND-18 | One clock: `AgtApp` runs a single `set_interval(SPINNER_SECONDS, self._tick)` that advances `self._frame`,… — No blinking approval marker, no completion flash, no sweep, no static equivalent flag and… | partial |
| REND-19 | `agt.config.models.UiSection` carries `show_timestamps`, `timestamp_format`, `tool_output_verbosity` and… — There is no show-turn-duration key, no 12/24 h choice (only a strftime pattern), no… | partial |
| REND-20 | No side diff panel: `/diff` navigates to the workspace page and nothing opens automatically at ≥144 columns.… | gap |
| REND-21 | A link renders as `text (url)` and the span carries the URL as an OSC 8 target, so a supporting terminal… — No `owner/repo#123` linkification and no PR badge in the footer — `StatusState` has no… | partial |
| REND-22 | `Transcript.answer_width` caps prose at `MAX_ANSWER_WIDTH` (100) and falls back to the terminal width when… | done |
| REND-23 | The applied effort is shown where the daemon reports it. `agt.tui.pages.home._render_identity` draws `<model>… — Effort never appears in the running state, because it is always empty in practice:… | partial |

## 1.9 PERM — approvals, modes, rules

| ID | Feature | Status |
|---|---|---|
| PERM-01 | Requests exist: `agt.permissions.manager.PermissionManager.request` parks a future, emits… — There is no permission *prompt* in place of the composer: no title (`Bash command`/`Edit… | gap |
| PERM-02 | `ApprovalsPage.action_approve` (`y`) calls `permission.respond` with `approve=True`, which resolves the… — There is no `1. Yes` option list and no digit/Enter approve: the prompt is not a prompt… | partial |
| PERM-03 | `agt.sessions.parity.GrantService` persists "don't ask again" rules at `session`, `workspace` and `project`… — Nothing offers the scopes at decision time: there is no `Yes, and don't ask again for:… | partial |
| PERM-04 | `PermissionManager.respond(request_id, approve, note=..., by=...)` records a `note` and… — The UI has no comment field: `ApprovalsPage` sends `approve` only, with no `note`, so… | partial |
| PERM-05 | There is no amend-and-approve: a request carries `args` and the decision is a bare `approve`/`reject`, with… | gap |
| PERM-06 | Decisions are single-shot and durable enough for a second client: `PermissionManager.respond` rejects a… — There is no expiry by default: `PermissionManager` accepts a `request_timeout`, and when… | partial |
| PERM-07 | Modes are daemon session state: `agt.sessions.parity.ModeService` stores… — Mode changes are durable and broadcast, and policy is enforced in the daemon; what is… | partial |
| PERM-08 | `ModeService.cycle` advances `MODE_CYCLE = ("default", "acceptEdits", "plan", "bypassPermissions")` and… — The cycle order and the exclusion of `dontAsk` match. What is missing: the `(shift+tab to… | partial |
| PERM-09 | No approve-and-switch-mode option: the decision is a boolean, so a permission prompt cannot offer `Yes, and… | gap |
| PERM-10 | Not applicable: there is no classifier and therefore no auto mode to degrade.… | n.a. |
| PERM-11 | `PermissionManager` supports a three-valued policy table per category (`ALLOW`/`DENY`/`ASK` from… — There is no rule language: no `Tool(specifier)` parsing, no shell wildcards, no compound… | gap |
| PERM-12 | `GrantService.add(scope, pattern, kind)` writes a durable allow rule to SQLite (`permission.grant.add`),… — Nothing writes a grant from the client: there is no `don't ask again` control in the UI… | partial |
| PERM-13 | Data exists — `GrantService.list` for allow rules, `PermissionManager.list_pending`/`list_recent` for… — There is no `/permissions` dialog: no `Allow · Ask · Deny · Workspace` tabs, no `Recently… | gap |
| PERM-14 | `PermissionManager.list_recent(limit=100)` returns decided requests with their outcome, so the data for a… — No `Recently blocked` view: policy, hook and dontAsk denials are not recorded as requests… | gap |
| PERM-15 | `TurnEngine._authorize` has a `_is_protected(args)` check that keeps asking even in `bypassPermissions`, and… — There is no path policy: `.git` and the agt config are not singled out, `rm`/`rmdir` on… | gap |
| PERM-16 | `agt.turns.engine` resolves a sandbox root per session (`runtime._resolve_session_workspace(session_id)`) and… — One root only: there is no extra-root list, no `--add-dir`/`/add-dir` (CMD-41), no config… | partial |
| PERM-17 | No OS-level confinement: `agt.turns.tools._exec` runs argv with `subprocess` and no bubblewrap/seccomp, no… | gap |
| PERM-18 | Requests carry `agent_id`, `permission.pending` lists them across the daemon, and the approvals page shows an… — No `· from the <name> agent` attribution in a prompt (there is no prompt), no… | partial |
| PERM-19 | `agt.tui.components.notifications.notify_runtime_event` maps `permission.requested` to a warning notice (with… — No highlighted pending-approvals count in the status line (`StatusState` has no approvals… | partial |
| PERM-20 | `agt.turns.tools` confines every file tool to the session's sandbox root and `_validate_tool_path` rejects… — There is no dedicated daemon-state protection: nothing names the runtime directories, the… | partial |

## 1.10 PLAN — plan mode, questions, todo checklist

| ID | Feature | Status |
|---|---|---|
| PLAN-01 | Plan mode is daemon session state (`agt.sessions.parity.ModeService`, `is_plan`) enforced by… — There is no `/plan [description]` command and no default-mode config key, and read-only… | partial |
| PLAN-02 | No `Planning: <plan file path>` header above the composer and no plan path anywhere in the TUI: the plan is… | gap |
| PLAN-03 | The plan is daemon-owned: `TurnEngine._approve_plan` writes `{"content": plan, "approved": …, "updated_at":… — There is no plan file, no `ctrl+g to edit in <editor>` in an approval footer, no… | gap |
| PLAN-04 | The approval itself exists as a daemon request: `TurnEngine._approve_plan` emits `session.plan_proposed`,… — There is no dialog: no `Ready to code?`, no `Here is <assistant>'s plan:`, no markdown… | gap |
| PLAN-05 | A delegated child is a separate session created by `agt.agents.delegation.DelegationService.run`, and… — Children do not inherit the parent's mode automatically: `DelegationService.run` does not… | partial |
| PLAN-06 | The daemon holds the question durably: `agt.sessions.parity.QuestionService.ask` writes a `questions` row,… — There is no question dialog in the TUI: no `☐ <header>` chip, no numbered option rows… | partial |
| PLAN-07 | `QuestionService.ask` accepts a single question with options; nothing models several sub-questions in one… — No multi-question sequence, no `☐`-to-`☑` progression and no review step, and no UI to… | gap |
| PLAN-08 | Items and tool are real: `agt.sessions.parity.TodoService` (`replace`, `list`, `update_status`) persists… — The UI is missing: no checklist block above the composer, no `◻ <subject>` rows, no `N/M… | partial |

## 1.11 SESS — sessions, context, compaction, rewind, usage

| ID | Feature | Status |
|---|---|---|
| SESS-01 | Sessions are daemon rows (`agt.sessions.manager.SessionManager`) with their turns, items, permission… — Replay is a rebuild, not a replay: the page re-reads the current message rows rather than… | partial |
| SESS-02 | Several clients can attach to one session: `agt.ipc.server` accepts many connections, each subscribes to… — There are no roles: any connection may call any route (no editor/observer/approver split,… | partial |
| SESS-03 | The session list exists: `session.list` returns every session with id, name, status, agent count and… — It is not the `Resume session` picker: no `⌕ Search…` field with focus, no `15 seconds… | partial |
| SESS-04 | No new-session form. `/new` (`CommandActions._do_new`) only navigates to the landing page… | gap |
| SESS-05 | `session.fork` (`SessionManager.fork`) copies the session plus its conversation rows into a new session and… — There is no `/branch` command, no `--fork-session` flag and none of the wording… | partial |
| SESS-06 | `session.rewind` (`_rewind` -> `CheckpointService.restore` with `files_only` control) can put the… — There is no rewind *to a prompt* that also puts the prompt text back into the composer:… | partial |
| SESS-07 | The pieces behind a rewind menu exist: `CheckpointService.list(session_id)` returns the session's… — There is no `Rewind` menu: no Esc Esc window, no row per earlier prompt, no code-change… | gap |
| SESS-08 | `TurnEngine._snapshot_files` runs before each tool call and `CheckpointService.create`/`_snapshot` store the… — There is no conflict detection and no `force` flag (a restore overwrites whatever is… | partial |
| SESS-09 | `SessionManager.compact(session_id, keep=N, dry_run=...)` can truncate the newest N messages, which is the… — No `Summarize from here`/`Summarize up to here`: there is no model-side summarisation… | gap |
| SESS-10 | `[model] autocompact_threshold` (default 0.9) and `context_report`'s `buffer` computation exist, so the… — Nothing compacts automatically: no code path calls `SessionManager.compact` on a usage… | gap |
| SESS-11 | `/compact [keep]` (`CommandActions._do_compact`) previews when called with no argument and truncates with… — Compaction is truncation without a summary, so there is no focus-text argument, no… | partial |
| SESS-12 | A daemon report exists: `session.context` -> `agt.turns.usage.context_report` returns `window`, `used`,… — Nothing renders it: no `Context usage` block, no 20×10 grid, no per-category rows, no… | gap |
| SESS-13 | The aggregation is real: `agt.turns.usage.session_usage_report` sums `usage_records` over the session and its… — There is no Usage tab and no `Session` block: none of `Estimated cost:`, `Total duration… | partial |
| SESS-14 | Not applicable: the plan-limit bars are an Anthropic subscription display (5-hour window, weekly per-model… | n.a. |
| SESS-15 | Not applicable: waiting out a usage limit and resuming at the reset is an Anthropic subscription behaviour.… | n.a. |
| SESS-16 | Worktrees are real daemon machinery:… — Isolation is per *agent process*, not per session created from the TUI: there is no `-w`… | partial |
| SESS-17 | No `Resume this conversation?` notice: resuming reads the session and renders the transcript with no estimate… | gap |
| SESS-18 | Not applicable: Remote Control, cloud sessions, teleport, desktop/mobile hand-off and share links are… | n.a. |
| SESS-19 | No recap, and no attach-time summary: `/recap` is not in `agt.tui.commands.ACTIONS` and no code produces a… | gap |
| SESS-20 | No prompt-cache accounting: `agt.providers.base.Usage` carries the token fields the Anthropic/OpenAI adapters… | gap |
| SESS-21 | Within one TUI process the draft survives page switches because the composer is a widget of the session page… — There is no per-session draft store: leaving a session and coming back rebuilds the page,… | partial |
| SESS-22 | No cache-warm confirmation. Changing the model is `session.configure`-shaped only in the sense that `/models`… | gap |
| SESS-23 | No context-pressure notice: the footer's right side shows `ctx N%` only when the daemon reports both used… | gap |
| SESS-24 | `/stats` (`CommandActions._do_stats`) asks `runtime.stats` and prints `N sessions · N agents · N tasks · N… — No Stats tab: no heatmap, `Favorite model`, token totals, streaks, `Most active day`,… | partial |
| SESS-25 | No usage attribution: the daemon stores per-session usage but has no per-agent-type, skill, extension,… | gap |
| SESS-26 | No provider limit tracking: `agt.providers.anthropic._status_error` reads the HTTP status to mark an error… | gap |
| SESS-27 | Per-model rates exist in config — `[model] input_price`, `output_price`, `cache_read_price`,… — The rates are a flat per-model block in `config.toml`: no per-model table, no… | partial |

## 1.12 BG — background processes, Monitor, scheduling, goal

| ID | Feature | Status |
|---|---|---|
| BG-01 | `agt.processes.ProcessSupervisor` really can spawn, supervise, restart and kill managed processes (`spawn`,… — The model's Bash tool has no run-in-background flag: `agt.turns.tools._bash` uses… | gap |
| BG-02 | The footer draws background counts from real daemon state: `StatusState.shells`/`monitors` come from… — There is no `↓ to manage` prompt, no `N background tasks · ↓ to manage` combined pill… | partial |
| BG-03 | `agt.tui.pages.tasks.TasksPage` lists the daemon's tasks (`task.list`) in a `DataTable` with `enter` to… — It is agt's task table, not Claude Code's `Background` dialog: no `N background tasks`… | partial |
| BG-04 | `agt.tui.pages.task.TaskPage` shows one task's fields from `task.get` and can cancel it (`task.cancel`),… — There is no live output box: `ProcessSupervisor` has `output_tail(agent_id, limit)` but… | partial |
| BG-05 | No completion notice: nothing emits `● Background command "<description>" completed (exit code N)` into the… | gap |
| BG-06 | `ctrl+b` is unbound and there is no promotion path: a foreground shell call is an awaited `asyncio`… | gap |
| BG-07 | `_bash` clamps the requested timeout to `MAX_TIMEOUT`. — At the timeout the process is killed and the tool returns `Error: command timed out after… | gap |
| BG-08 | `ProcessSupervisor` keeps a bounded in-memory output buffer per process (`test_output_capture_bounded`) and… — That is a memory bound, not the row's output cap artifact: there is no 5 GB-style cap, no… | gap |
| BG-09 | Processes and monitors are database rows plus supervisor state in the daemon, so they outlive the client:… — There is no `interrupted` marking for work that could not be kept: nothing enumerates… | partial |
| BG-10 | `agt.monitors.manager.MonitorManager` is real: `start` inserts a durable `monitors` row (owner session,… — The model cannot start one in practice: `TurnEngine._execute_tool` passes… | partial |
| BG-11 | `MonitorManager._pump` honours a deadline: when `time.monotonic() >= deadline` it delivers the pending batch… — No default and no clamp: 5 min/30 min/10 min-headless bounds do not exist, the expiry… | partial |
| BG-12 | The monitor record is durable: the `monitors` table stores session, agent, `process_instance_id`,… — There is no `events_delivered` count column and no per-client display, and… | partial |
| BG-13 | `MonitorManager._pump` ends a monitor with a state and a reason: `expired` (deadline), `failed` (`script… — None of the four notice sentences is emitted as a transcript row: `_end` records state… | partial |
| BG-14 | `MonitorManager._pump` consumes only what the log reader returns as lines and never folds stderr into the… — The choice is not documented and not visible: `ProcessSupervisor` merges stdout and… | partial |
| BG-15 | `monitor.start` goes through no permission check of its own; the Monitor tool would inherit the shell rules… — There is no `Monitor` permission prompt (PERM-01 has no prompt at all), no `1. Yes`/`2.… | gap |
| BG-16 | No match pattern: `monitor.start` accepts `description`, `command`, `process_id`, `deadline`, `source` and… | gap |
| BG-17 | Monitors are counted in the footer: `StatusState.monitors` comes from… — No `1 monitor · ↓ to manage` prompt (BG-02), no monitors group in the tasks dialog… | partial |
| BG-18 | `MonitorManager.stop(monitor_id)` ends a monitor, `monitor.stop` exposes it, `task.cancel` cancels a task,… — `x` in the tasks page cancels tasks, not monitors or shells, and there is no stop-task… | partial |
| BG-19 | No WebSocket monitor source: `monitor.start` has a `source` field but nothing opens a socket, and no address… | gap |
| BG-20 | No plugin-declared monitors: there is no plugin loader (EXT-13), no `monitors.json` and no skill-triggered… | gap |
| BG-21 | No hooks at all (EXT-01), so a monitor event cannot fire one. | gap |
| BG-22 | The scheduler is real: `agt.schedules.service` parses cron and interval specs (`parse_cron`,… — There is no `/loop` command (CMD-28) and no model tool for schedules: `/loop [interval]… | partial |
| BG-23 | `ScheduleService.create` accepts a one-shot `when` spec (`_parse_when`), which is the primitive a… — There is no wake-up tool: `agt.turns.tools` has no `ScheduleWakeup` entry, so the model… | gap |
| BG-24 | Not applicable: cloud scheduled tasks and `/schedule` routines need a hosted control plane. agt runs one… | n.a. |
| BG-25 | The daemon has a real goal service:… — `/goal` (CMD-27) does not use it: the TUI command keeps its own `command_state["goals"]`… | partial |
| BG-26 | No goal indicator: the footer (`StatusLine.segments`) has no goal segment, no `◎ /goal active (<elapsed>)` or… | gap |

## 1.13 AGENT — subagents (child agents are child sessions)

| ID | Feature | Status |
|---|---|---|
| AGENT-01 | The `Task` model tool (`agt.turns.tools._task`) calls `agt.agents.delegation.DelegationService.run`, which… — No launch-time prompt (the spawn itself is never approved — the *child's* tool calls… | partial |
| AGENT-02 | `DelegationService.run(background=True)` creates the child and returns immediately without awaiting its turn,… — There is no Ctrl+B to background a foreground child (KEY-06 absent) and no in-place live… | partial |
| AGENT-03 | No spawn block is rendered: the `Task` tool call appears as a generic `<glyph> Task(...)` row from… | gap |
| AGENT-04 | `agt.agents.orchestrator.AgentOrchestrator.handle_agent_completed`/`handle_agent_failed` and… — No notice reaches the parent transcript: no `● Agent "<description>" finished ·… | gap |
| AGENT-05 | A child result does reach the parent model, as the `Task` tool's `ToolResult` content, and a background… — It is not a framed automated notification: there is no `<task_notification delegation_id… | gap |
| AGENT-06 | The hierarchy is queryable: `agent.list`, `Hierarchy.tree`/`render_ascii`, and the agents page draws it with… — There is no panel under the footer: no `● main` row, no per-child `◯ <type> [(+N)]… | gap |
| AGENT-07 | No panel focus model: Down from the composer does not enter an agent panel, there is no `❯` selection, no… | gap |
| AGENT-08 | A child is its own session, so it can be opened in the conversation view: the agents page's `enter` navigates… — There is no child view as described: no parent-breadcrumb rule, no `Message @<type>…`… | partial |
| AGENT-09 | `agt.tui.pages.agent.AgentPage` shows one agent's metadata and tree position from `agent.get`, with… — No stats line (`<type> · <elapsed> · <tokens> tokens · <N> tools · <model>`), no… | partial |
| AGENT-10 | No agent-definition loader: nothing reads Markdown-with-frontmatter agent files, there is no `.agt/agents/`… | gap |
| AGENT-11 | A child cannot leave a background shell running (BG-01), so the waiting state does not arise and nothing… | gap |
| AGENT-12 | Depth is modelled and visible in the tree: `Hierarchy.depth_of`, `count_descendants` and `tree` compute it,… — No `(+N)` live-descendant suffix in a panel (no panel), no `↳N` hub glyph (no hub) and no… | partial |
| AGENT-13 | `AgentOrchestrator.recover` walks agents after a daemon restart, re-registers the ones it can and avoids… — There is no resume action in any UI and no `interrupted` presentation: the agents page… | partial |
| AGENT-14 | Child usage is recorded per child: `usage_records` rows carry the child session's id, and… — No surface shows the per-child split: `/usage` prints one line from `runtime.usage` and… | partial |
| AGENT-15 | Worktree provisioning exists for agent processes… — A `Task`-spawned child does not get one — `DelegationService.run` creates a session… | gap |
| AGENT-16 | Not built and not scheduled: agent teams (a lead plus teammates with a shared task list) need a team id on… | planned |
| AGENT-17 | Not built: there is no workflow engine, no `/workflows`, `/batch` or `/deep-research` command and no dynamic… | planned |
| AGENT-18 | No `color` field: agent definitions do not exist (AGENT-10), `agt.sessions.models`/agents tables have no… | gap |
| AGENT-19 | No per-child effort. Nothing in the spawn path carries one: `AgentOrchestrator.spawn_subagent` and… | gap |

## 1.14 HUB — agent hub (all sessions)

| ID | Feature | Status |
|---|---|---|
| HUB-01 | `HubPage` (`agt.tui.pages.hub`, page name `hub`) is the fleet view: `/agents` with no argument opens it, and… | done |
| HUB-02 | No hub to leave to: no detach-and-select behaviour, no `came from` row marker, no `left <title> — still… | gap |
| HUB-03 | Sessions are grouped into `Pinned`, `Needs input`, `Ready for review`, `Working` and `Completed` in that… — Directory grouping (`Ctrl+S`) is not implemented: there is one grouping mode. | partial |
| HUB-04 | `counts_line` builds `N awaiting input · N working · N completed` in the hub's fixed order, naming only… — No terminal title (`N need you · agt`): the TUI does not set the window title. | partial |
| HUB-05 | `Hub.row_text` draws marker, state glyph, a fixed 27-cell name cut with an ellipsis, the activity column two… — No pull-request `#N` label yet — the column exists on `HubSession` (`pull`) but nothing… | partial |
| HUB-06 | No hub attach semantics: Enter on the sessions page opens the session page (which is real), but there is no… | gap |
| HUB-07 | `Space` toggles the peek panel, which shows the selected session's name, its activity and the keys that act… — The peek is a text panel, not a bordered frame, and it shows no transcript tail. | partial |
| HUB-08 | No peek reply. The daemon does have `turn.submit`, `turn_steer`-equivalent via `session.undo`/`turn.submit`… | gap |
| HUB-09 | No approve-from-peek keys (`a`/`s`/`r`/`c`/digits): decisions are made on the approvals page with `y`/`n`,… | gap |
| HUB-10 | The hub's input dispatches: `!cmd` starts a shell job, a short task is rejected with a reason, and anything… — No `@` target picker, no `/model`/`/effort`/`/fast` defaults, no `#123` PR targeting and… | partial |
| HUB-11 | The hub binds `Space` (peek), `Alt+↑`/`Alt+↓` (previous/next group), `Ctrl+T` (pin), `Ctrl+X` (stop/archive),… — No Tab agent-definition picker on an empty input, no file dispatch, no rename and no… | partial |
| HUB-12 | A group header folds and unfolds with the cursor plus `Enter` (`Hub.toggle_collapse`), and a folded header… — No `Alt+X` interrupt-then-archive ladder and no `Alt+X again to archive` notice. | partial |
| HUB-13 | A group header is itself a selectable row (`Hub.rows`), folding hides a group's rows while keeping the… — No `↳N` child marker, no Tab-expanded child rows and no `approval ×` marker — the hub… | partial |
| HUB-14 | The hint row carries `N need you` whenever a session is waiting, and `← for agents` for the first ten seconds… — The footer segment is on the hub's own hint row, not on the conversation footer; `← N… | partial |
| HUB-15 | One clock exists for the app (`AgtApp._tick` at `SPINNER_SECONDS`) and the layout is tested at many widths… — No hub animation: no 160 ms row spinner, no shared phase, no 5 s activity window, no… | gap |
| HUB-16 | Row geometry is width-driven and asserted at 60/80/100/120/160: the name column is fixed, the activity… | done |
| HUB-17 | The pieces to poll exist: `session.list`, `permission.pending` (whole-daemon), `runtime.status`,… — There is no hub poll loop and no cross-session feed: nothing polls every 2 s/10 s,… | gap |
| HUB-18 | Pinning is real (`Hub.toggle_pin` moves a session into `Pinned` above everything and unpins it again, keeping… — Pins and folds are client-local and not persisted; no manual reordering and no seen… | partial |
| HUB-19 | `!command` in the hub input dispatches a shell job through `process.start` instead of starting a session. — The job is not session-less: `process.start` still scopes it to a session record, and no… | partial |
| HUB-20 | An empty fleet draws `Nothing is running yet.` plus a one-line explanation of what dispatching a task does. — No `Idle` section, no fork mark and no activity line per row in the empty state. | partial |

## 1.15 MSG — messaging between agents and sessions

| ID | Feature | Status |
|---|---|---|
| MSG-01 | `AgentOrchestrator.send_to_agent` writes two durable records before answering the caller: a `conversations`… — The record is a conversation row, not a typed `agent_message` item: `inbound_message` is… | partial |
| MSG-02 | Only `agent.message {target_agent_id, content}` exists (`agt.runtime.api.ApiRouter._agent_message`); the… — There is no `session.send_message` (no addressee resolution, summary, kind,… | gap |
| MSG-03 | No tool-round boundary delivery. The inbox is a broker queue that only an agent process consumes:… | gap |
| MSG-04 | No `cancelled_by_user` state: `agent.terminate` only changes the agent row's status and stops its process,… | gap |
| MSG-05 | Message text is opaque: `send_to_agent` appends it to `conversations` verbatim, and the only way to approve… — The consent rule therefore holds by construction, but by accident rather than by design:… | partial |
| MSG-06 | No framing. A message becomes an ordinary `conversations` row and reaches the model as plain text with… | gap |
| MSG-07 | No escaping or neutralisation of framing tags anywhere: `send_to_agent` stores the content, and tool output… | gap |
| MSG-08 | `DelegationService.run` returns the child's final assistant text as the `Task` tool's result, and… — No `<task_notification …>` envelope: a foreground child's report is a tool result, and a… | gap |
| MSG-09 | `agt.agents.messaging.resolve_handle` resolves a handle in a fixed order — id, then exact name, then a unique… | done |
| MSG-10 | `ListAgents` is a real model tool (`BUILTIN_TOOLS`) listing every agent in the session with its handle, role,… | done |
| MSG-11 | `SendMessage` is a real model tool: `to`, `message`, `summary`, `in_reply_to` and `notify_when_idle`, with… | done |
| MSG-12 | `SendMessage` takes `in_reply_to` and `notify_when_idle` and both ride back in the result; `summary` labels… — The plumbing exists and is tested, but nothing yet *renders* a reply as a reply… | partial |
| MSG-13 | `agt.tui.mentions` is the mention source, and `Composer.refresh_menu` runs it on every keystroke:… | done |
| MSG-14 | No received-message line. The session page renders `session.messages` rows as plain user or agent prose… | gap |
| MSG-15 | No sent-message rows: `agent.message` is issued by the agent page's composer, not as a tool call, so there is… | gap |
| MSG-16 | Nothing shows waiting messages. A queued broker message is only visible through `broker.inspect`, which the… | gap |
| MSG-17 | Every composer path that a person types into submits a *turn*, not an inbox message: `SessionPage._deliver`,… — The relay case is still recorded as user text rather than a `client_relay` relation, so… | partial |
| MSG-18 | No hub and no peek: `agt.tui.pages.sessions.SessionsPage` is a flat table and the agents page groups by… | gap |
| MSG-19 | `SendMessage` accepts `notify_when_idle` and `Messenger.waiting_messages` reports a peer's queued depth. — No notice is ever delivered when the target goes idle: there is no watcher, no stored… | partial |
| MSG-20 | The broker enforces its own limits on every inbox (`agt.config.models.BrokerSection`): `max_message_size`… — These are transport guards, not messaging guards: there is no per-pair burst limit, no… | partial |
| MSG-21 | `commands.list` and the `SendMessage` tool give the model and the menu the same view, and `agt agents… — No `agt message send/list` and no `agt peers` subcommand yet. | partial |
| MSG-22 | Teams are not started. The schema has a slot for them — `sessions.team_id` exists (migration 0003) — but no… | planned |
| MSG-23 | Message hooks wait for the hook mechanism, which does not exist yet (EXT-01). | planned |
| MSG-24 | Not applicable: agt has no cross-session inbound gating because every session is equivalent and none is… | n.a. |
| MSG-25 | Not applicable: agt is single-daemon and single-machine — the broker lives inside the runtime process… | n.a. |

## 1.16 MEM — instruction files and memory

| ID | Feature | Status |
|---|---|---|
| MEM-01 | `agt.instructions.InstructionLoader.discover` walks `InstructionLoader._chain(workspace)` — the workspace and… — The order is not Claude Code's and not deterministic in the row's sense: the user files… | partial |
| MEM-02 | `InstructionLoader._expand_imports` expands a line that is exactly `@path` (`_INCLUDE = ^@([\w./~-]+)$`)… — Imports are not recorded with their importer, cycles are silent (a repeated path is… | partial |
| MEM-03 | On-demand activation does not exist: `paths:` frontmatter is not parsed (rules are loaded wholesale by… | gap |
| MEM-04 | Nothing to render: `instructions.loaded` is never emitted (MEM-03) and the TUI has no handler for it, so no… | gap |
| MEM-05 | None of the cleaning or limits exist: HTML comments are kept, there is no 4 MiB skip, no total instruction… | gap |
| MEM-06 | Instructions are system-prompt text only: `InstructionLoader.system_prompt` writes `# Instructions` / `##… — The delimiter is not a fence or a trust statement: the row asks for a delimited block… | partial |
| MEM-07 | Every turn rebuilds the bundle for its own session (`TurnEngine._build_request` →… — There are no forks or teammates to inherit anything (AGENT-16, MSG-22), and nothing sets… | partial |
| MEM-08 | Memory is files: `InstructionLoader.memory_files` reads `~/.config/agt/memory/MEMORY.md` (user) and… — There is no memory store in the daemon database: no entries, descriptions, types, scopes,… | gap |
| MEM-09 | There is no `memory` model tool. The tool set offered to the model is `BUILTIN_TOOLS` (Bash, Read, Write,… | gap |
| MEM-10 | No memory index in the row's form: the memory files are injected as whole bodies under `# Memory` (`## <path>… | gap |
| MEM-11 | No `/memory` dialog: `agt.tui.commands.ACTIONS` has no `memory` entry and `CommandActions` has no… | gap |
| MEM-12 | `/init` exists: `agt.tui.command_actions.CommandActions._do_init` reports whether `Path.cwd()/AGENTS.md`… — It is a status check, not a prompt template — there is no `instructions.init_prompt`, no… | partial |
| MEM-13 | None of the three lines can appear: nothing writes a memory (MEM-08), nothing recalls one, and the transcript… | gap |
| MEM-14 | No `/remember`: `agt.tui.commands.ACTIONS` has no `remember` entry, `CommandActions` has no `_do_remember`,… | gap |
| MEM-15 | No staleness checking: memory is opaque file text, so no path-like claim is extracted, verified against the… | gap |
| MEM-16 | Instructions and memory are rebuilt into the system prompt on every model call (`TurnEngine._build_request` →… — The rest of the row is missing: the compaction summary does not record `memories_changed`… | partial |
| MEM-17 | No memory viewer and no CLI: `agt.cli.build_parser` has no `memory` or `instructions` subcommand, the TUI has… | gap |
| MEM-18 | Memory text leaves the daemon only inside `InstructionLoader.system_prompt` for the session's own model… — There is no import from another tool's layout, so nothing can be automatic there. But the… | partial |

## 1.17 EXT — hooks, skills, custom commands, MCP, output styles, plugins, IDE

| ID | Feature | Status |
|---|---|---|
| EXT-01 | No hook runner at all: no hook settings section (`agt.config.models.AgtConfig` has runtime, broker, agents,… | gap |
| EXT-02 | No handler types because there is no hook mechanism (EXT-01): `http`, `prompt`, `agent`, `mcp_tool`, `async`… | gap |
| EXT-03 | No `/hooks` command and no hooks dialog: `agt.tui.commands.ACTIONS` has no `hooks` entry, and there is no… | gap |
| EXT-04 | The only trace is `InstructionLoader.system_prompt(..., skills=[...])`, which renders a `# Skills` list of… — That parameter is dead: `TurnEngine._build_request` calls `system_prompt` without it, and… | gap |
| EXT-05 | `/skills` exists only as a fixed negative answer (`CommandActions._do_skills` → `No skills`), and there is no… | gap |
| EXT-06 | No skills at all (EXT-04), so applying several at the start of one message has nothing to build on; the… | gap |
| EXT-07 | Custom command files are real: see CMD-46. `.agt/commands/<name>.md` with frontmatter and `$ARGUMENTS`… — No `dir:name` rule, and the source label appears only as the menu row's detail (no… | partial |
| EXT-08 | No MCP client: no stdio/HTTP/SSE transport, no server scopes, no OAuth, no `mcp__<server>__<tool>` naming, no… | gap |
| EXT-09 | `/mcp`/`/mcps` answer `No MCP servers` — a single notice, not a dialog, because there is no `mcp.list`, no… | gap |
| EXT-10 | Nothing MCP exists (EXT-08), so elicitation, channels, `list_changed` updates, deferred tool definitions and… | gap |
| EXT-11 | No MCP prompts and no invocable names: the command registry is in-code (EXT-07), so there is neither the… | gap |
| EXT-12 | No output styles: no built-ins, no `.agt/output-styles/<name>.md`, no `keep-coding-instructions`, no… | gap |
| EXT-13 | No plugin system: no manifest, no namespaced components, no per-scope enable/disable and no plugin paths.… | gap |
| EXT-14 | There is nothing to trust-prompt because nothing loads plugin code (EXT-13): no component list, no host list,… | gap |
| EXT-15 | No install, update, remove or marketplace, and no cached copy to delete: plugins are not a concept in agt… | gap |
| EXT-16 | No `/plugin` manager: `CommandActions._do_plugins` answers `No plugins`. There are no… | gap |
| EXT-17 | No `/reload-plugins` and no `extensions.reload`: the only reload is `config.reload`/`/reload` re-reading… | gap |
| EXT-18 | No `agt plugin validate` and no plugin validation: `agt.cli.build_parser` has no `plugin` subcommand, so… | gap |
| EXT-19 | No plugins and no `--plugin-dir`: `agt.cli.build_parser` defines `--config`, `-p/--print`, `--output-format`,… | gap |
| EXT-20 | No extension API and therefore no UI mods: the TUI's page set, transcript and footer are fixed in `agt.tui`… | gap |
| EXT-21 | Not applicable to agt: there is no IDE integration because agt's only client is its own TUI over the IPC… | n.a. |
| EXT-22 | Not applicable: the Chrome integration is an Anthropic browser-extension product that drives claude.ai from a… | n.a. |
| EXT-23 | No LSP tool: `agt.turns.tools.BUILTIN_TOOLS` is `Bash`, `Read`, `Write`, `Edit`, `Glob`, `Grep`, `TodoWrite`,… | gap |
| EXT-24 | No hook inputs exist, so no usage context in them (EXT-01). The data a hook would need is partly available —… | gap |

## 1.18 CFG — configuration, themes, keybinding file, status line

| ID | Feature | Status |
|---|---|---|
| CFG-01 | One TOML file validates into `agt.config.models.AgtConfig`: sections `runtime`, `broker`, `agents`, `model`,… — There is no scope layering — no managed/local/project/user/system files, no merge with… | partial |
| CFG-02 | `/config` does not exist as a command; the closest surfaces are the read-only settings page… — There is no `/config` in `agt.tui.commands.ACTIONS` and no `_do_config` handler, so no… | gap |
| CFG-03 | `agt.tui.theme` holds `BUILTIN_THEMES` — `dark`, `light`, `high-contrast`, `ansi`, `no-color` — each a… — Not the row: the built-ins are named agt's way (no "Auto (match terminal)" entry and no… | partial |
| CFG-04 | `/themes` switches by name and marks the active theme; `/theme` (F10) toggles dark/light. — There is no `/theme` **picker**: no rows, no live diff preview, no `New custom theme…`,… | gap |
| CFG-05 | No keybindings file: `GLOBAL_BINDINGS` and each widget's `BINDINGS` are Python class attributes, nothing… | gap |
| CFG-06 | No `/keybindings`: `agt.tui.commands.ACTIONS` has no such entry and no handler opens an editor for one. The… | gap |
| CFG-07 | No custom status line: `AgtConfig` has no `statusLine` key, nothing runs a command for one, and the footer is… | gap |
| CFG-08 | There is no status-line JSON document to populate, because no status-line command runs (CFG-07). The… | gap |
| CFG-09 | The footer is one Claude Code mode row plus a mute version row, both from `agt.tui.statusline.StatusLine`… — Faithful to what the daemon has, with differences: the pill never disappears at narrow… | partial |
| CFG-10 | Effort is stored per turn (`turns.effort`, `TurnStore.enqueue(effort=…)`, settable with `turn.submit… — Nothing consumes it: `TurnEngine._model_config` builds a `ModelConfig` that has no effort… | gap |
| CFG-11 | No profiles: `AgtConfig` has no profile concept, there are no profile files, no name rule, no `description`,… | gap |
| CFG-12 | No flag scope, no layered precedence (`managed > flag > local > project > user > system`), no union of lists,… | gap |
| CFG-13 | No per-session profile: `session.create` (`ApiRouter._session_create`) takes a name, prompt, workspace and… | gap |
| CFG-14 | No `profiles.list`/`get`/`save`/`delete` routes and no `profiles` capability: the router in… | gap |
| CFG-15 | No profile clients: `agt.cli.build_parser` has no `profile` subcommand and no… | gap |

## 1.19 HEAD — headless, CLI, SDK, models, providers

| ID | Feature | Status |
|---|---|---|
| HEAD-01 | `agt -p "<prompt>"` (`AGT.cli.cmd_prompt` → `agt.headless.run_headless`) reads the prompt from argv or stdin,… — Gaps against the row: `num_turns` is `--max-turns` (the requested count, not the turns… | partial |
| HEAD-02 | `run_headless(..., session_id=…)` continues an existing session, but no CLI flag reaches it. — The row's flags do not exist: `agt.cli.build_parser` defines `-p/--print`,… | gap |
| HEAD-03 | None of the flags exist: no `--json-schema`, no `--max-budget-usd`, no… | gap |
| HEAD-04 | `stream-json` emits `system` (`subtype: init`), `assistant` (partial text deltas from `turn.delta` and the… — The event vocabulary is agt's own, not a documented versioned set: there is no `status`,… | partial |
| HEAD-05 | Nothing decides an approval for the run: `PermissionManager.request` parks the future and the headless run… — The row's contract is not met: there is no `permission_denials` report, no documented… | partial |
| HEAD-06 | Print mode returns as soon as the turn is terminal and never waits for background work; processes, children… — The row's first half is deliberately not implemented (the reference decision was that… | partial |
| HEAD-07 | `agt.ipc.client.RuntimeClient` exposes `connect`, `request(type, payload)`, `on_push`, `subscribe_events`,… — The router's surface is smaller than the TUI's needs and much smaller than the Claude… | partial |
| HEAD-08 | No `agt doctor`: `agt.cli.build_parser` has no `doctor` subcommand and no code checks the daemon, versions,… | gap |
| HEAD-09 | No update, install, auth or purge subcommand. `/update` in the TUI answers `agt <version> — updating is not… | gap |
| HEAD-10 | No shell completions: nothing in `agt.cli` or the package emits a bash/zsh/fish completion script, and there… | gap |
| HEAD-11 | Logging goes to `~/.local/share/agt/agt.log` (`[runtime] log_file`) at `[runtime] log_level`, set up by… — There is no `--debug [filter]` and no `--debug-file <path>` flag. The design goal holds —… | partial |
| HEAD-12 | The daemon configures one provider at a time with `[model]`: `protocol` (`anthropic`, `openai`, `fake`),… | done |
| HEAD-13 | No model aliases, no plan/execute model split and no fallback model: `[model]` has one `name`,… | gap |
| HEAD-14 | Effort is a stored value in two places — `[model] effort` and `turns.effort` — and `runtime.status()` reports… — No effort reaches a model call: `ModelConfig` (and therefore `Request`) has no effort… | gap |
| HEAD-15 | No fast mode: no config key, no `/fast`, no provider parameter. | gap |
| HEAD-16 | No advisor model: a second reviewing model would need a second provider call per turn, and nothing in… | gap |
| HEAD-17 | No PR or CI integration: `/review pr` answers `no forge integration: agt cannot fetch a pull request`, and… | gap |
| HEAD-18 | No remote or cloud execution: every tool runs in the daemon's own process tree on this machine. | gap |
| HEAD-19 | Nothing is sent anywhere except the configured provider: the only outbound request is the provider call in… — The behaviour matches, but the row also asks the docs to state what leaves the machine,… | partial |
| HEAD-20 | `agt.cli.main` returns 0 on success, 1 on an `AgtError` or a `ConnectionError` (with a hint to start the… — Success/failure is distinct, but the finer codes are not: a failed turn, an unreachable… | partial |
| HEAD-21 | No thinking-limit advice: `TurnEngine` records the provider's `stop_reason` (`max_tokens` included) and… | gap |
| HEAD-22 | Per-request usage is recorded: `usage_records` (migration 0008) holds… — There is no metrics endpoint and no exporter: no `/metrics`, no Prometheus/OTLP output,… | gap |

## STANCE — stance differences from the reference

| ID | Feature | Status |
|---|---|---|
| STANCE-01 | Processes and monitors are daemon state: `agt.processes.supervisor.ProcessSupervisor` owns the process tree… — The row is about a *session* ending, and agt has no `--continue`/`--resume` flag… | partial |
| STANCE-02 | Leaving only detaches: `/exit`, `/q`, `/quit` call `app.exit()`, and Ctrl+C (draft empty) or Ctrl+D twice… — There is no `Exit and stop tasks` / `Move to background and exit` / `Stay` dialog. The… | partial |
| STANCE-03 | Several clients can attach to one daemon: `agt.broker.ClientRegistry` tracks them, state changes go through… — The transcript corruption the row warns about cannot happen because there is one writer… | partial |
| STANCE-04 | `MonitorManager._deliver` submits a turn for every batch of lines (`turn_engine.submit(...,… — agt has the reference's weakness, worse: there is no line filter — `monitor.start`/the… | gap |
| STANCE-05 | `MonitorManager._deliver` caps a batch at `MAX_LINES_PER_EVENT = 200` lines and appends `… +N more lines` to… — The daemon side avoids the reference's truncation-into-nothing. The UI side does not… | partial |
| STANCE-06 | Not applicable: agt has no keybindings file, so there is no reserved or invalid binding that could fail… | n.a. |
| STANCE-07 | Unavailable commands are answered, never silently dropped: `agt.tui.command_actions.CommandActions.run`… — They are not *listed*: `agt.tui.commands.ACTIONS` advertises commands (including `/pair`,… | partial |
| STANCE-08 | `/diff` navigates to the workspace page, which renders `workspace.diff`. — Untracked files are not synthesised. `workspace.diff` calls… | gap |
| STANCE-09 | Not applicable: there is no plugin system at all (EXT-13/EXT-15), so no `/plugin` detail can omit a component… | n.a. |
| STANCE-10 | Not applicable: there are no MCP prompts, so there is no menu label to disagree with the accepted name… | n.a. |
| STANCE-11 | Plan mode is enforced in the daemon with no model-based gate: `agt.sessions.parity.ModeService` stores the… — The classifier is avoided, which is the point of the row, but two halves are missing:… | partial |
| STANCE-12 | There is no auto mode and no classifier. `agt.sessions.parity.PERMISSION_MODES` is `default`, `acceptEdits`,… | done |
| STANCE-13 | `agt.sessions.parity.CheckpointService` records a checkpoint per turn (`TurnEngine._checkpoint`, called at… — Slash commands are not rows because `/name` never starts a turn at all (`CommandActions`… | partial |
| STANCE-14 | Not applicable: agt has no vim mode — no modal composer, no `-- INSERT --` rule labels, no `/vim` command and… | n.a. |
| STANCE-15 | The TUI is a Textual full-screen application (`AgtApp`), which runs on the alternate screen; there is no… — The weakness is avoided by having only one renderer, which is what the row asks, but… | partial |
