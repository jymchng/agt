# Screen parity: the agt TUI against Claude Code

The screen-shaped view of the parity matrix. `traceability.json` stays the
source of truth for each row (its `impl`, `notes` and `tests` fields); this file
groups the same rows by the screen they are drawn on, names the Claude Code
evidence for each, and says where the screen stands.

Status words:

* **matches** — the row is `done` in `traceability.json` and the tests it names
  prove it. Rows marked *matches (fixed)* were repaired in this audit; the test
  names are given.
* **still open** — the row is `partial`, `gap` or `planned`. The remaining
  difference is one line, and the full detail is in the row.
* **deliberate divergence** — Claude Code does something agt does not, on
  purpose. Each one has an entry in `docs/differences-from-cc.md` saying what
  Claude Code does, what agt does and why.

Evidence short forms: `tui/NN` and `cc/NN` are files under
`claude-code-parity/docs/cc-parity/captures/tui/` and `.../captures/claude-code/`;
`req X` is `research/requirements.md`; `design §n` is `research/tui-design.md`.

## Every screen

These are chrome rather than a page, so they are not repeated below.

| Row | Evidence | Status | Difference |
|---|---|---|---|
| KEY-01 | `req KEY-01`, `design §5` | still open | The Claude Code global keys are bound, but there is no key-override file, no context/priority resolution, no vim mode and no Esc-Esc window. |
| CMD-01 | `tui/23-help-dialog`, `tui/04-shortcuts-panel` | matches (fixed) | Tabbed help (`General · Commands · Custom commands`), arrow switching, generated key and command lists, `↓ N more`, `Esc` to close, F1 bound. Tests: `tests/tui/test_shortcuts.py::test_help_has_claude_code_s_three_tabs`, `::test_the_commands_tab_lists_every_slash_command`, `::test_the_commands_tab_scrolls_with_a_more_marker`, `::test_the_custom_commands_tab_shows_project_templates`, `::test_escape_closes_the_help_dialog`, `tests/tui/test_pages_coverage.py::test_help_opens_the_shortcut_panel`. |
| COMP-22 | `tui/04-shortcuts-panel` | matches | The `?` panel is the General tab's shortcut columns, from the one shortcut registry, two columns at 80+ and one below. |
| KEY-14 | `req KEY-14` | still open | Help is now registry-generated, but user key overrides and `unavailable` markers are not carried. |
| A11Y-05 | `req A11Y-05` | still open | Help comes from the registries now; keyboard-only selection/copy and click-to-expand are still missing. |

## Pages

### home (`src/agt/tui/pages/home.py`)

Evidence: `tui/03-welcome-120x40`, `tui/50-welcome-80x24`, `tui/51-welcome-60x20`.

| Row | Status | Difference |
|---|---|---|
| LAUNCH-17 | still open | Two header lines are drawn (`agt v<version>`, `<model> with <effort> effort · <provider>`), but the workspace path line is missing, and the lines live on the home page instead of being printed once into a new transcript. |

### session (`src/agt/tui/pages/session.py`)

Evidence: `tui/06-first-exchange`, `08-tool-group-running`, `11`–`23`, `25`,
`28`, `30`–`34`, `40`, `45`, `49`, `60`, `61`.

| Row | Status | Difference |
|---|---|---|
| ARCH-10 | matches | Streaming paints are capped at 30 a second. |
| TERM-01 | still open | The transcript is not virtualised: every entry is re-rendered into one `Static`. |
| TERM-04, TERM-09, TERM-10, TERM-11 | matches | Fullscreen renderer, sticky prompt, scrolling and the too-small guard. |
| COMP-04 | still open | The two-rule frame and the `max(3, rows/3)` growth cap are in place (`test_the_prompt_growth_cap_is_a_share_of_the_terminal`); the 2-column continuation indent and an exact 3-row idle assertion remain. |
| COMP-17, COMP-19, COMP-34 | matches | `@` file mentions, `!` shell mode and the session title. |
| COMP-28 | matches (fixed) | Queued prompts are echoed above the spinner with `⎿ Queued · ctrl+x ctrl+s to send now`, the empty prompt reads `Press up to edit queued messages`, Up takes the queue back and Ctrl+X Ctrl+S sends it now; the daemon lists, counts and returns only `source='user'` rows, and delivered daemon input is filtered out of the transcript. Tests: `tests/tui/test_queued_input.py` (10), `tests/unit/test_turn_queue.py` (5). |
| COMP-29 | still open | Up now moves every queued user prompt above the draft (oldest first, caret preserved). Remaining: `/unqueue` for a single entry and the notice for a message whose turn already started. |
| COMP-30 | still open | Ctrl+X Ctrl+S and Ctrl+Enter on an empty draft deliver the queue through `turn.send_now`; moving foreground work to the background on delivery is not implemented. |
| COMP-32 | still open | Interrupt state is guessed from an attribute nothing sets; the running tool row is not rewritten as interrupted and the prompt is not restored when nothing was produced. |
| COMP-33 | matches (fixed) | Ctrl+C/Ctrl+D use Claude Code's strings and 0.8 s window, and Ctrl+D deletes right when the prompt has text. Tests: `tests/tui/test_claude_code_keys.py::test_ctrl_c_clears_the_draft_before_arming_exit`, `::test_ctrl_c_twice_on_an_empty_draft_arms_the_exit`, `::test_ctrl_d_requires_a_second_press_to_exit`, `::test_ctrl_d_in_the_composer_deletes_with_text_and_arms_when_empty`. |
| CMD-02 | still open | `/clear` only hides the drawn history; the daemon session and its context are untouched. |
| KEY-03 | still open | Ctrl+O now really changes the transcript detail level; remaining is the row's own note (no search within the transcript). |
| REND-01 | still open | Dialogues do not replace the composer, and `/diff` navigates away instead of drawing above a usable composer. |
| REND-02 | still open | Grammar is Claude Code's (`❯` band, `●` answer, 2-column inset, blank between blocks) and the collapsed run now ends ` (ctrl+o to expand)` (`tests/tui/test_summary_verbs.py::test_the_expand_hint_is_dropped_when_there_is_nothing_to_expand`); a message from another client is still not marked. |
| REND-03 | still open | No table renderer, no images, no HTML. |
| REND-05, REND-08, REND-10, REND-18 | matches | Markdown, syntax highlighting, streaming and the animation rules. |
| REND-06 | still open | The full CC tool vocabulary is drawn and tested; a rejected edit still drops its diff, `interrupted` waits on COMP-32, and a long header is one truncated row rather than two with `…`. |
| REND-07 | still open | Truncated shell output now ends `… +N lines (ctrl+o to expand)` (`tests/tui/test_tool_result.py::test_a_truncated_shell_result_says_how_much_is_missing_and_the_key`); per-item expansion and fetch-on-demand remain. |
| REND-13 | still open | Turn summary counts are wired; the row's remaining detail is in `traceability.json`. |
| REND-14 | still open | The live activity row is pinned above the composer (not the transcript tail); hook progress rows are missing. |
| REND-17 | still open | Provider errors, retries, context-limit and recoverable errors are one notice, and there is no retry action. |
| PERM-01, PERM-02, PERM-03, PERM-04, PERM-09, PERM-12 | matches | The approval prompt replaces the composer and carries the full anatomy, including the amend/comment path. |
| PLAN-01 | still open | `/plan` exists as a handler, but there is no default-mode config key and read-only shell commands run silently in plan mode. |
| PLAN-02, PLAN-04 | matches | Questions and the plan approval dialog. |
| SESS-01 | still open | Replay is a rebuild from current message rows, not the durable event log, so in-flight and elided tool state cannot be restored. |
| BG-01, BG-26 | matches | Background pill and the goal segment. |
| MSG-17 | still open | A relayed client message is stored as user text, not a `client_relay` relation. |
| STANCE-15 | still open | One renderer avoids the duplication, but no test pins the resize/alternate-screen path. |

### sessions (`src/agt/tui/pages/sessions.py`)

Evidence: `tui/29-resume-picker`, `tui/52-resume-picker-with-sessions`.

| Row | Status | Difference |
|---|---|---|
| SESS-03 | still open | The `Resume session` picker now exists as `components/resume_picker.py` with search, workspace/worktree scope, recency order, per-row live state + outcome + model + goal, preview, rename and a checked resume; it is opened by `/resume` and `agt -r`. Remaining: `Ctrl+B` scopes by workspace rather than git branch, archived sessions have no filter, and attached clients are a count rather than per-client chips. |
| CMD-04 | matches (fixed) | `/resume` with no argument opens the picker; with an id/name/prefix it resumes directly. `agt -r [session]` uses the same screen (`""` opens it, a value resolves in the TUI). Tests: `tests/tui/test_commands.py::test_resume_opens_a_named_session`, `tests/tui/test_resume_picker.py::test_enter_resumes_the_selected_session`, `::test_the_launch_flag_opens_the_picker`, `::test_the_launch_flag_resolves_a_named_session`. |

### resume picker (`src/agt/tui/components/resume_picker.py`)

Evidence: `tui/29-resume-picker`, `tui/52-resume-picker-with-sessions`.

| Row | Status | Difference |
|---|---|---|
| SESS-03 | still open | Search (`⌕ Search…`, focused), two-line rows, empty state, Space preview, Ctrl+R rename, Ctrl+A/Ctrl+W scopes, Enter resume and Esc close are in. Ctrl+B is workspace scope, not branch; no archived filter; clients are counted. |
| CMD-04 | matches (fixed) | As above. |
| KEY-13 | still open | The picker has its own keys; there is no shared dialog key contract yet. |


### agents (`src/agt/tui/pages/agents.py`)

Evidence: `cc/agents-panel`, `tui/62`–`81`, `research/agents-panel-live.md`.

| Row | Status | Difference |
|---|---|---|
| CMD-24 | still open | No session-scoped agent overview with definitions and sources; the page shows every agent on the daemon. |
| AGENT-06 | still open | No agent panel rows with `waiting on N shell`, no 30 s linger for failed children. |

### agent (`src/agt/tui/pages/agent.py`)

Evidence: `tui/34-subagents-lifecycle`, `tui/36-subagent-transcript-view`, `tui/73-attached-view-finished-agent`.

| Row | Status | Difference |
|---|---|---|
| AGENT-08 | still open | No parent breadcrumb, no `Message @<type>…` placeholder, no staying sibling panel and no `/back` confirmation. |
| AGENT-09 | still open | No stats line, progress list, prompt block or `← back · x stop · f foreground · Enter/Space close` key row. |
| MSG-17 | still open | As on the session screen. |

### tasks (`src/agt/tui/pages/tasks.py`)

Evidence: `tui/35-tasks-dialog`.

| Row | Status | Difference |
|---|---|---|
| BG-03 | still open | agt's task table, not Claude Code's `Background` dialog: no `N background tasks` subtitle, no `Shells · Monitors · Background agents` grouping, no `Earlier in this session (N)` group, no empty state, no `f to foreground`. |
| CMD-23 | still open | `/tasks` and `/bashes` both open this page now (`tests/tui/test_commands.py::test_a_hidden_alias_opens_the_page_it_stands_for`); the target is still not BG-03. |
| KEY-13 | still open | No common dialog key contract (tabs, j/k, PgUp/PgDn, digits, Space toggle, per-dialog key row). |
| BG-18 | still open | `x` cancels tasks only, and there is no Stop Task tool for the model. |

### task (`src/agt/tui/pages/task.py`)

Evidence: `tui/30-background-task`, `tui/31-background-shell-detail`.

| Row | Status | Difference |
|---|---|---|
| BG-04 | still open | No live output box (`Showing N lines`, tailing), no kind/status/runtime/script/exit-code fields and no key row. |
| BG-08 | still open | No idle-process reaping policy. |
| KEY-13 | still open | As on the tasks page. |

### workspace (`src/agt/tui/pages/workspace.py`)

Evidence: `tui/53-diff-panel`.

| Row | Status | Difference |
|---|---|---|
| CMD-22 | still open | The row's remaining detail is in `traceability.json`. |
| REND-08 | matches | Diff rendering. |

### approvals (`src/agt/tui/pages/approvals.py`)

Evidence: `tui/13`–`19`, `43`, `44`, `46`.

| Row | Status | Difference |
|---|---|---|
| PERM-01 | matches | The same prompt anatomy as the session overlay (the approvals page is its list form). |
| CMD-09, CMD-54, KEY-13 | still open | See their rows; no common dialog key contract. |

### activity (`src/agt/tui/pages/activity.py`)

Evidence: `cc/05`, `cc/06`, `cc/09`, `cc/10`, `cc/11`.

No traceability row names the page directly. The monitor and process rows it
shows are `BG-05`/`BG-10` in the matrix; their status is in `traceability.json`.

### settings (`src/agt/tui/pages/settings.py`)

Evidence: `tui/25-status-dialog`, `tui/26-config-tab`, `tui/27-permissions-dialog`.

| Row | Status | Difference |
|---|---|---|
| CFG-02 | still open | `/config` edits the client settings (`tui.json`) only; daemon settings are not listed or edited. |
| CMD-30 | still open | The settings surface is agt's own, not Claude Code's `/config` flow. |

### hub (`src/agt/tui/pages/hub.py`)

Evidence: `tui/62`–`81`, `research/agent-hub-research.md`.

| Row | Status | Difference |
|---|---|---|
| HUB-01 | matches | The fleet view opens from `/agents` with no argument. |
| HUB-11 | still open | No Tab agent-definition picker, file dispatch, rename or attach-by-number. |
| MSG-17 | still open | As on the session screen. |

## Dialogs, overlays and prompts

### help (`src/agt/tui/components/help_dialog.py`)

See **CMD-01** under *Every screen*: fixed this pass.

### permission prompt (`permission_prompt.py`, `permission_prompt_widget.py`)

Evidence: `tui/13`–`19`, `32`, `43`, `44`, `46`, `74`.

| Row | Status | Difference |
|---|---|---|
| PERM-01, PERM-02, PERM-03, PERM-04 | matches | Title with agent attribution, optional tip, intent, dashed rules, exact subject (shell command / diff / new file / MCP / generic), reason, question, numbered options with `❯`, `Esc to cancel · Tab to amend`. |
| PERM-09 | matches | The option set is agt's, without the auto-mode row. |
| PERM-18 | still open | See the row. |

The missing `switch to auto mode` option and the `Tip: auto mode…` line are a
**deliberate divergence**, recorded in `docs/differences-from-cc.md` (`auto`
mode is a name for bypass; agt has no classifier).

### plan approval (`components/plan_dialog.py`, `plan_prompt.py`)

Evidence: `tui/47-plan-approval-dialog`.

| Row | Status | Difference |
|---|---|---|
| PLAN-04 | matches | The plan is fenced with the dashed rule and the numbered options are drawn. |

### model picker (`components/model_picker.py`)

Evidence: `tui/24-model-picker`.

| Row | Status | Difference |
|---|---|---|
| CMD-06 | matches | The picker over `model.list`, with effort on `←`/`→` and session-only `s`. |
| CMD-55 | still open | No separate slider screen and no per-model `(the default)` label. |
| KEY-05 | still open | No Alt+T thinking toggle (effort is changed in the picker or with `/effort`). |

### context (`components/context_dialog.py`)

Evidence: `tui/28-context-command`.

| Row | Status | Difference |
|---|---|---|
| CMD-13, SESS-12 | matches | The context grid and the `/context` command. |

### goal (`components/goal_dialog.py`)

| Row | Status | Difference |
|---|---|---|
| CMD-27 | matches | `/goal` opens the dialog. |

### scroll speed (`components/scroll_speed_dialog.py`)

No traceability row names the dialog directly; its behaviour is `TERM-06` in the
matrix. No Claude Code capture exists for it (the row is documented only).

### workspace trust (`components/workspace_trust.py`)

Evidence: `tui/02-trust-dialog`, `cc/01-trust-dialog-project-config`.

| Row | Status | Difference |
|---|---|---|
| LAUNCH-05 | still open | The dialog exists; the row's remaining detail (what trusting loads) is in `traceability.json`. |

### history search (`components/history_search.py`)

Evidence: `research/composer-keys.md`.

| Row | Status | Difference |
|---|---|---|
| COMP-05 | still open | History is per composer instance and in memory: it is lost on restart, has no draft restore and no `History N/M` label. |
| COMP-06 | still open | See the row. |
| KEY-09, KEY-13 | still open | No key-override file and no common dialog key contract. |

### command palette (`components/command_palette.py`)

Evidence: `tui/07-slash-menu-builtin` (`cc/07`), `req CMD-53`.

| Row | Status | Difference |
|---|---|---|
| CMD-50 | still open | The palette exists as agt's own surface; Claude Code has no separate palette, and the row's remaining detail is in `traceability.json`. |
| KEY-14 | still open | As above. |

### settings dialog (`pages/status.py`, opened by `/status`)

Evidence: `tui/25-status-dialog`.

| Row | Status | Difference |
|---|---|---|
| CMD-05 | matches | Version, session, cwd, provider, model, mode, settings sources, MCP servers and memory files in Claude Code's order, on the `Settings · Status · Config · Usage · Stats` tabs. |

### composer menu (`components/composer.py`)

Evidence: `tui/05-slash-suggestions`, `tui/41-slash-60x20`.

| Row | Status | Difference |
|---|---|---|
| COMP-12 | still open | Fuzzy ranking is missing (`str.startswith` only); the `↓ N more` footer and `❯` marker are done. |
| COMP-13 | still open | Unavailable commands are not drawn dimmed with a reason; every row has the same styling. |
| COMP-14 | matches | Enter accepts the highlighted row, and an exact match runs on the first Enter. |

## Recorded divergences

All of these are in `docs/differences-from-cc.md`:

* `auto` mode: Claude Code's pill and cycle position, bypass behaviour, no
  classifier (`PERM-10`, `PERM-08`, `STANCE-12`).
* The permission prompt's `switch to auto mode` row and auto-mode tip
  (`PERM-09`).
* Exit never offers `Exit and stop tasks` / `Move to background and exit` /
  `Stay`; it detaches and prints the resume line (`STANCE-02`, `CMD-03`).
* One interactive renderer (fullscreen) plus linear mode, instead of classic +
  fullscreen (`TERM-02`, `STANCE-15`).
