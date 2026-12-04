# 05 — Chrome and motion: launch, status, theming, notifications, animation, accessibility, updates

Source:, tag `rust-v0.172.0`, commit `3d86e43`. All evidence paths are repo-root-relative. Line numbers were read with `cat -n` / `sed -n` / `grep -n` during this study. Research was stopped early by the coordinator; see `## NOT COVERED` at the end.

## 1. Launch sequence and preflight

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| System reduced-motion probe | First step of `run_main`. Reads the OS "reduce motion" preference once (macOS NSWorkspace, Windows `SPI_GETCLIENTAREAANIMATION`, Linux portal `org.freedesktop.appearance reduced-motion`). Result is ANDed into `tui.animations`. | Automatic at launch; restart needed after changing the OS setting | :1116-1123; :1-83; :166-189 |
| CLI argument validation before terminal takeover | Rejects `--no-daemon` with `--remote`, and `--add-dir` with `--remote`, before any screen is drawn. | `--no-daemon`, `--remote`, `--add-dir` | :10-25 |
| Windows elevated-launch warning | On an elevated Windows launch, forces `no_daemon` and queues a startup warning. | Automatic (Windows) | :26-37 |
| First-login composer delay | Hides the provisional composer only when no credentials env var, no system config, no `auth.json` / `config.toml` / `environments.toml`, no daemon socket and no managed config exist. | Automatic | :21-74 |
| Startup presentation load | Loads client settings before session setup: alt-screen mode, transcript mode, status-line enabled (unset or non-empty list), welcome motion, keymap, paste-burst flag. | `--no-alt-screen`, `tui.alternate_screen`, `tui.status_line`, `tui.animations`, `tui.effects.welcome` | :36-92 |
| Provisional startup composer ("startup draft") | Composer is editable and bottom-anchored while config and app-server start. Placeholder "Ask Codex to do anything"; submit shows "Waiting for startup". | Automatic | :1-3; :46-47; :629-629; :130-130 |
| Unsent-draft recovery | If startup fails, the terminal is restored and the unsent draft text is printed once. | Automatic | :1-5; :1098-1098 |
| One-shot terminal startup probe | One write, one shared 250 ms deadline: kitty keyboard query `CSI ? u`, alternate-scroll mode `CSI ? 1007 $ p`, DA1 `CSI c`, cursor position `CSI 6 n`, OSC 10 and OSC 11 default colours, optional kitty-graphics pixel query, and `CSI > c` only over SSH without a multiplexer. Consumed bytes are replayed into crossterm so typed keys survive. | Automatic in `tui::init` (unix) | :1-12; :27-27; :77-84; :306-352; :505-560 |
| Keyboard enhancement policy | Pushes kitty flags DISAMBIGUATE_ESCAPE_CODES + REPORT_ALTERNATE_KEYS; adds REPORT_EVENT_TYPES except on Ghostty, iTerm2, and tmux without `csi-u`. Disabled on WSL when VS Code is detected or detection is inconclusive. | Env `CODEX_TUI_DISABLE_KEYBOARD_ENHANCEMENT` (1/true/yes, 0/false/no) | :22-22; :32-72; :213-267 |
| Screen-reader probe during startup | Runs while the startup draft is visible (details in section 9). | Automatic, once per user config | :392-392; :17-57 |
| OSS provider detection / selection | Detects LM Studio / Ollama; auto-selects or shows a selection screen. | Automatic for OSS launches | :443-455 |
| Announcement prewarm | Background fetch of the remote announcement tip, started at the top of `run_ratatui_app`. | Automatic | :1199-1199; :181-191 |
| Update prompt position | Release builds only. Runs before login, skipped when an initial prompt was passed on the CLI. "Update now" restores the terminal and exits with an update action. | Automatic; skipped with a non-empty CLI prompt | :1213-1237 |
| Login gate | Login screen shows only when the provider requires OpenAI auth and status is NotAuthenticated. Onboarding runs only when login (or trust) is needed. | Automatic | :1336-1357; :2552-2572 |
| Trust prompt runs after the session picker | The onboarding trust flag is hard-coded `false`; folder consent is a separate step after resume/fork selection resolves the real cwd. Skipped for the shared agents overview and for remote workspaces without an explicit cwd. | Automatic | :1328-1329; :1971-2006 |
| Verified call order inside `run_ratatui_app` | announcement prewarm (1199) → update prompt (1220) → login status (1336) → onboarding welcome+auth (1376) → resume picker (1757) → directory trust (1994) → gateway device login (2175) → GovCloud guidance (2231) → hooks review (2247). Model migration prompt runs later in app startup. Position of `tui::init` relative to these: Unverified (not traced). | Automatic | :1199-2262; :516-516 |

## 2. Onboarding screens

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Onboarding step model | Ordered steps `Welcome`, `Auth`, `GatewayDevice`, `TrustDirectory`, `GovCloudGuidance`; each reports Hidden / InProgress / Complete. Completed steps stay on screen above the active one. | Automatic | :71-97; :243-271 |
| Welcome header | Animated logo on a fixed 60x21 stage plus the line "Welcome to Codex, OpenAI's command-line coding agent". Logo is skipped when the viewport is under 64 columns or 41 rows. Unfocused terminal shows the faded pose. | Automatic; needs `tui.animations` and `tui.effects.welcome` | :28-31; :94-137; :155-159 |
| Replay welcome animation | Restarts the logo animation from the beginning. | `Ctrl+.` (also `Ctrl+Shift+.`) | :43-57; :35-41 |
| Onboarding fixed keys | Not remappable: Up/`k`, Down/`j`, `1`/`y`, `2`/`n`, `3`, `4`, Enter, Esc, `c` copy link, quit on `q` / Ctrl+C / Ctrl+D. | Keys as listed | :1-34 |
| Sign-in picker (primary) | Options: "Sign in with ChatGPT", "Sign in with Device Code" (only if ChatGPT login allowed), "Sign in another way" (only if API login allowed). Default highlight is ChatGPT, or "another way" when ChatGPT login is disallowed. | Up/Down, number keys, Enter | :110-118; :420-442; :598-642; :176-182 |
| Sign-in picker (alternative methods) | Second page: "Use an OpenAI API key", "Use Amazon Bedrock", "Use Google Cloud Vertex AI", custom provider ("Choose a saved configuration or create a new one"). Provider entries appear only when their wizard is enabled. | Select "Sign in another way" | :420-433; :643-676 |
| Picker heading variants | Heading changes: "Sign in another way", "Choose how you want to use Codex.", or the two-line ChatGPT / API key pitch. | Automatic | :551-569 |
| Provider setup wizard gating | Wizard shows only when login is required, feature enabled, provider is `openai`, API login allowed; local daemon supports Bedrock only; remote/cloud targets never. | Features `bedrock_setup_wizard` (Stable, default on), `gcp_setup_wizard` (Stable, default off), `gateway_setup_wizard` (Stable, default off) | :2574-2598; :2384-2399; :1377-1386 |
| Browser login screen | Shimmering "Finish signing in via your browser", auth URL, copy-link hint, headless hint pointing at Device Code, Esc to cancel. | Select ChatGPT; `c` copies link; Esc cancels | :718-770 |
| Copy-link feedback | Status strings: "Copying link…", "Copied link to clipboard", "Clipboard busy; try again", "Copy requested; check your clipboard". | `c` on the browser-login screen | :750-755; :29-29 |
| Animation freeze while auth text is copyable | Whole onboarding screen stops animating while login URL / code is shown, so terminal selection is not broken by redraws. | Automatic | :273-281 |
| Device-code login screen | "Preparing device code login" then the URL and one-time code with two numbered steps; code "expires in 15 minutes"; phishing warning line. | Select "Sign in with Device Code" | :85-146 |
| API key entry | Paste or type key; detects `OPENAI_API_KEY`; empty key rejected with "API key cannot be empty"; workspace can disable API login. | Select "Use an OpenAI API key"; Enter saves; Esc back | :126-126; :865-909; :937-937 |
| Quit-key suppression while typing | Printable quit key (`q`) is treated as text while an API-key field has text; Ctrl+C / Ctrl+D still quit. | Automatic | :441-441; :1016-1052 |
| Sign-in success screens | "✓ Signed in with your ChatGPT account" with "You're in control" / "Codex can make mistakes" notes and docs links; "✓ API key configured"; "✓ Amazon Bedrock configured" etc. | Automatic after login | :784-820; :844-846; :1292-1302 |
| Gateway OAuth / device login | Separate onboarding step for gateway sign-in ("Finish signing in to your gateway in the browser."); retry with Enter. | Automatic when a gateway provider needs sign-in | :1267-1286; :613-620; :2175-2175 |
| GovCloud guidance screen | One-time guidance screen; acknowledgement persisted. | Automatic; config `notice.hide_gov_cloud_guidance` | :2231-2246; :645-648 |
| Directory trust prompt: text | "Trust this folder? Codex can read, edit, and run files here…"; heading "Folder access" with the path; path centre-truncated when it does not fit. | Automatic for untrusted / unknown folders | :56-77; :166-188 |
| Directory trust prompt: options and default | Two options: "Trust and continue" and "Quit". Default highlight is Trust. Footer: Enter continue · Esc quit. | Up/`k`, Down/`j`, Enter, Esc | :80-141; :206-206; :102-113 |
| Trust needs explicit Enter | `1` / `y` only move the highlight; trust is granted only by Enter. `2` / `n` / `q` / Esc / Ctrl+C quit. Guards against terminal response bytes starting with `1`. | Keys as listed | :212-238; :910-910 |
| Trust prompt: git-root note | In a subdirectory of a git project, a yellow note says trust applies to the repository root and shows that path. | Automatic | :144-152; :190-197 |
| Trust prompt: restricted variants | For folders already saved as untrusted: "Open restricted" (config, hooks, exec policies stay disabled) or "Open existing task". Cancel label varies: "Quit", "Back to Agent Command Center", "Keep current directory". | Automatic | :61-69; :82-98 |
| Trust prompt: Windows sandbox hint | Footer reads "continue and create sandbox" when the Windows sandbox is not yet enabled. | Automatic (Windows) | :125-129; :160-175 |
| Trust re-check on resume | With a local daemon, both the current cwd and the resumed thread's saved cwd are checked; re-reads the thread after consent in case another client moved it. | Automatic | :36-152 |
| Startup hooks review | "Hooks need review" with "N hooks are new or changed." Options: "Review hooks", "Trust all and continue", "Continue without trusting (hooks won't run)". | Automatic when hooks are new or modified | :234-276; :2247-2262 |
| Model migration prompt | "Codex just got an upgrade. Introducing …" with a menu "Try new model" / "Use existing model"; some variants are acknowledge-only (Enter/Esc). Fallback mappings exist for retired slugs. | Automatic on startup; Up/Down, `1`, `2`, Enter, Esc | :49-62; :92-130; :323-339; :116-150; :313-373 |
| Working-directory prompt on resume/fork | When the session cwd differs from the current cwd: "Use session directory", "Use current directory", "Always use session directory", "Always use current directory". Esc picks session. | `1`-`4`, Up/Down, Enter, Esc; config `tui.resume_cwd` | :37-67; :225-254; :294-338; :1079-1082 |

## 3. Session header, startup warnings, tips, announcements

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Session header | Three display lines, no border: blank, `>_ OpenAI Codex (v<version>)`, then the dimmed directory (home shown as `~`, centre-truncated to width minus 5). Each line is ellipsis-truncated to width. | Automatic at session start | :44-50; :351-372; :381-405 |
| Header: model only in raw mode | Model and reasoning effort appear only in the raw/copy rendering (`model: … `, `directory: …`), not in the styled header. | Raw output mode | :407-426 |
| Header: YOLO marker | Extra line "permissions: YOLO mode" when approval policy is Never and the sandbox is disabled or unrestricted with network. | Automatic | :279-292; :395-400 |
| First-run help list | On the first session event: "To get started, describe a task or try one of these commands:" then `/init`, `/status`, `/permissions`, `/model`, `/review`. | Automatic; `tui.show_tooltips` | :216-250 |
| Per-session tip line | On later sessions, one line "Tip: …" rendered as Markdown under the header. Omitted in the fullscreen transcript view. | `tui.show_tooltips` (default true) | :251-258; :123-150; :120-129; :946-949 |
| "model changed" notice | Header shows requested vs used model when the server substituted a model. | Automatic | :259-266 |
| Tip pool | Tips come from `assets/tooltips.txt` (47 lines, `#` comments), plus a per-OS desktop-app tip, plus announcements of experimental features. | Automatic | :22-46; :1-12 |
| Tip selection policy | Remote announcement wins; otherwise 8-in-10 chance of the desktop-app tip; otherwise a random local tip. | Automatic | :49-70; :112-117 |
| Keymap-aware tips | `{key:context.action}` placeholders are replaced with the current binding; a tip is dropped if the action is unbound or invalid. | Automatic | :131-161 |
| Remote announcement tips | TOML fetched from GitHub raw with a 2000 ms timeout; entries filter on date range, version regex, target app `cli`, plan types and OS; last matching entry wins. Only the prewarmed cache is read. | Automatic; file `announcement_tip.toml` on `main` | :16-17; :193-210; :251-260; :279-299; announcement_tip.toml:1-17 |
| Turn tips | A random tip row during a turn: on the working row after 30 s, and after completed responses every 3rd turn, at most 2 per session. Row only draws when it fits the width. | Automatic | :1-13; :15-32 |
| Startup warnings cell | Startup diagnostics render no inline lines; they are retained in the transcript and counted by the footer warning notice. MCP failures carry per-server details and a "Sign-in required." suffix. | Automatic; view with `/warnings` | :10-18; :52-84; :7-63 |
| Startup warning sources | Invalid / missing theme, project config warning, daemon launch warning, system bwrap warning, Linux NFS SQLite permissions, MCP server startup failures. | Automatic | :2116-2124; :347-350; :989-993; :103-114; :66-96; :207-213 |
| In-transcript update notice | "✨ Update available! <current> -> <latest>" with the update command (or a link to installation options) and the release-notes URL. | Automatic when a newer version is cached | :21-59 |
| Server version notice | Informational notice when the connected app-server is older or a different build. | `tui.show_server_version_notice` (default true) | :22-44; :951-954 |

## 4. Empty-state / welcome animation

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Procedural logo animation | Not frame files: a 3D-lit morph between the OpenAI and Codex marks (SVG path data), rasterised to braille cells (U+2800 + dot bits) on a stage of at most 60x24 cells. | Onboarding welcome; fresh-conversation screen | :1-2; :235-287; :3-10; :13-15 |
| Timing | 50 ms frame interval; spin lasts 10.8 s (two rotations per 7.2 s loop); then settles. Focus / static fade is 400 ms with a smootherstep easing to 18% opacity. | Automatic | :32-34; :5-18 |
| Fresh-conversation blossom | New conversations show the settled, faded logo centred on screen with no animation scheduled. Hidden when motion is reduced, the composer has a draft, the stage would be under 14 rows, or it overlaps other content. | Automatic on an empty new thread | :193-233; :203-209 |
| Click to replay | Left click on the drawn logo (no modifiers) replays the spin from the settled pose, then fades back. | Mouse left click on the logo | :91-109 |
| Eligibility allowlist | Logo stays only while the transcript holds startup-metadata cells (session header, clear-screen header, session info, startup warnings, deprecation notice, update notice, session notice, server-version warning). Any other cell counts as activity. | Automatic | :8-29 |
| Lighting adapts to terminal colours | Light backgrounds reuse the terminal foreground as the key light; dark backgrounds use a fixed blue/cyan studio palette. Fallback bg (15,20,37) and fg (210,221,235) when the probe failed. | Automatic | :15-37; :236-246 |
| Colour-depth fallback for the logo | ANSI-256: colours quantised to 4 bits per channel and cached (4096 entries). ANSI-16 / unknown: default colour, with DIM below 50% opacity. | Automatic | :260-286 |

## 5. Working / status row

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Status row layout | One line above the composer: activity bullet, shimmering header (default "Working"), `(elapsed • esc to interrupt)`, optional ` · inline message`, optional hook status. Line is ellipsis-truncated to width. | Automatic while a turn runs | :1-7; :94-115; :225-293 |
| Elapsed timer format | `0s` … `59s`, `1m 00s` … `59m 59s`, `1h 00m 00s`. Timer is pause-aware and can show a phase clock without resetting turn time. | Automatic | :77-92; :8-57 |
| Interrupt hint | ` • <key> to interrupt` after the elapsed time; can be hidden or rebound. Default key Esc. | Esc (remappable) | :108-109; :177-183; :255-263 |
| Details lines | Up to 3 wrapped, dimmed detail lines under the header with prefix ` └ `; overflow truncated with an ellipsis. | Automatic | :47-48; :134-151; :189-214 |
| Hook status overflow | Hook activity joins the row if it fits; otherwise it moves to its own ` └ ` line. | Automatic | :272-284 |
| Standalone hook status row | When no turn owns a status row: `• <Message>` with shimmer. | Automatic | :13-32 |
| Background terminals summary | "N background terminal(s) running · /ps to view · /stop to close"; rendered dim, clipped to width, nothing under 4 columns. | Automatic; `/ps`, `/stop` | :50-66 |
| Status row redraw cadence | 32 ms while progress or shimmer animates; 1000 ms (clock tick only) when animations are off or the header is bidi text with progress off. | `tui.animations`, `tui.effects.progress`, `tui.effects.shimmer` | :301-320; :352-381 |
| Header shimmer restart | Changing the header text restarts its shimmer clock; repeating the same header keeps the phase. | Automatic | :126-132 |

## 6. Footer, hints and shortcut sheet

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Footer modes | `HistorySearch`, `QuitShortcutReminder`, `ShortcutOverlay(view)`, `EscHint`, `ComposerEmpty`, `ComposerHasDraft`. Typing resets transient modes to `ComposerEmpty`. | Automatic | :161-222 |
| Footer indent | Footer and status content start 2 columns in (`FOOTER_INDENT_COLS`). | n/a | :10-11; :239-246 |
| Shortcuts hint | "<key> for shortcuts" on an empty, focused composer with no popup. First hint dropped when space is short. | Default `?` (from keymap) | :316-329; :311-323 |
| Agents hint | "← for agents" on an empty composer when agent navigation is available; also appended to the status line as a suffix. | Left arrow | :317-325; :830-846 |
| Queue hint | "<key> to queue message" (short form "to queue") while a task runs and the composer has a draft. | Default Tab (from keymap) | :287-299 |
| Plan mode indicator | Magenta "Plan mode" with "(shift+tab to cycle)" when idle and typing is possible; cycle hint dropped first when narrow. | Shift+Tab | :135-159; :262-274 |
| Goal status indicator | Magenta label when not in Plan mode: "Pursuing goal (usage)", "Goal paused (/goal resume)", "Goal stalled…", "Goal hit usage limits…", "Goal unmet…", "Goal achieved…". | `/goal` | :554-586; :275-280 |
| IDE context indicator | Cyan "IDE context", shortened to "IDE" when narrow. | Automatic when IDE context is active | :281-286 |
| Shell mode indicator | Light-red "Shell mode" while the draft is a `!` shell command. | Type `!` | :3774-3782; :260-260 |
| Vim mode indicator | Vim mode span from the textarea, shown on the indicator side. | `/vim`, `tui.vim_mode_default` | :261-261; :1531-1533 |
| Context meter | "N% context left", or "<tokens> used" when the percentage is unknown, or "100% context left". Hidden when the status line is enabled, when hidden by state, in side conversations, or in shell mode. | Automatic | :929-947; :330-347 |
| Side-conversation label | Magenta bold "Side" plus parts; key hints for "to switch", "to close", "to archive", "for side" are styled as keys. | Automatic | :616-639; :300-307 |
| Active agent label | Agent name in secondary style when the status line is disabled; otherwise appended to the status line after ` · `. | Automatic | :308-315; :796-828 |
| Warning notice | "⚠ N warning(s) · <key> to view" at the trailing edge; degrades to "⚠ N · <key>" then "⚠ N". Budget is half the hint row, minimum 14 columns. Hidden during popups, flashes, searches and quit hints. | `/warnings` or its bound key | :20-30; :32-101 |
| Hint row collapse algorithm | Navigation/actions left, indicators right. Collapse order: drop Shortcuts, shorten Plan, Warning, IDE, Action, shorten Warning again, drop Agents. If a row still overflows it is refilled by priority: Action, Side, Shell, Vim, Plan, Goal, IDE, Warning, Context, SideNav, AgentName, Agents, Shortcuts. | Automatic by width | :1-6; :140-193 |
| Second hint row | A second row is requested only when an input mode (Shell, Vim, Plan) and a current action (queue, active side conversation) each fit alone but not together. | Automatic by width | :44-48; :102-124 |
| Hint separators and painting | Labels joined with ` · ` in secondary style; right group is right-aligned; lone context meter keeps one extra column of inset. | Automatic | :195-245 |
| When the passive row shows | Passive (status / context) content shows in `ComposerEmpty` always and in `ComposerHasDraft` only when no task runs; never during search, quit reminder, shortcut overlay or Esc hint. | Automatic | :848-860 |
| Quit reminder | "<key> again to quit" for 1 s. The double-press quit behaviour is compiled off (`DOUBLE_PRESS_QUIT_SHORTCUT_ENABLED = false`). | Ctrl+C / Ctrl+D | :908-912; :249-258 |
| Esc hint | "esc again to edit previous message" (or "esc esc to edit previous message") after the first Esc while idle. | Esc | :205-211; :914-927 |
| History-search prompt | Footer shows "reverse-i-search: ". | Default Ctrl+R (from keymap) | :756-758 |
| Voice hint item | First footer hint `voice` with label starting "● " renders a red dot (live microphone). | Voice mode | :888-906 |
| Footer flash | A temporary footer line with an expiry; owners schedule the redraw; replacing the draft clears it. | Internal API | :1-13; :393-400 |
| Shortcut sheet: toggle | Toggles between the base footer and the overlay; stays put during a quit reminder. Close hint "<key> / esc close". | Default `?`; Esc closes | :184-203; :327-340 |
| Shortcut sheet: groups | "Keyboard shortcuts" with groups Compose (Commands `/`, Mention files `@`, Shell command `!`, New line, Paste image, External editor, Search history, Edit last message), Session (Queue/Send message, Change mode, Less/More reasoning, Voice, Agents, Subagents, Inspect activity, Interrupt/Quit), Transcript (Open transcript, Find text, Scroll, Start selection, Top / latest). Built from the runtime keymap. | `?` | :122-207 |
| Shortcut sheet: keyboard view | Optional tenkeyless keyboard diagram highlighting keys with unmodified bindings; switch key is the first free of Tab, F1–F12. Falls back to the list ("Keyboard unavailable") when too narrow. | Tab or first free F-key | :1-4; :37-92; :225-325 |
| Shortcut sheet: layout and clipping | Groups flow into three, two or one column (4-column gap). Footer line "/keymap customize". When clipped: "… resize to see all". Paste shortcut shows Ctrl+Alt+V on WSL. | Automatic by size | :1-10; :125-129; :342-366 |
| Legacy single-line footer layout | `single_line_footer_layout` (queue / cycle-hint fallbacks) is compiled for tests only; production uses `passive_hints`. | n/a | :360-371; :24-24 |

## 7. Configurable status line

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Status line config | Ordered list of item ids rendered as the footer's contextual row. Unset means defaults; an empty list disables it. | `tui.status_line` (array of strings) | :1028-1033; :70-73 |
| Default items | `model-with-reasoning`, `current-dir`, `thread-name`. | Default | :483-483 |
| Item catalogue (31 ids) | `model` (alias `model-name`), `model-with-reasoning`, `reasoning`, `current-dir`, `project-name` (aliases `project`, `project-root`), `hostname`, `git-branch`, `pull-request-number`, `branch-changes`, `run-state` (alias `status`), `permissions`, `approval-mode` (alias `approval`), `context-remaining`, `context-used` (alias `context-usage`), `five-hour-limit`, `weekly-limit`, `codex-version`, `context-window-size`, `used-tokens`, `total-input-tokens`, `total-output-tokens`, `thread-credits`, `estimated-thread-cost`, `thread-id` (alias `session-id`), `fast-mode`, `daybreak`, `raw-output`, `thread-name`, `thread-title`, `workspace-headline`, `task-progress`, `profile`, `provider` (alias `model-provider`). | `tui.status_line` | :45-169 |
| Item availability rules | Descriptions state omission rules: git items omitted outside a repo, limits/context omitted when unknown, tokens omitted when zero, thread id omitted until the thread starts, credits/cost/headline Enterprise only. | Automatic | :180-241 |
| `/statusline` setup UI | Multi-select picker "Configure Status Line": toggle items, reorder (left/right per module doc), live preview, confirm persists items and colour flag, cancel restores. First rows: optional provider actions, then "Use theme colors". | `/statusline` | :1-8; :319-412; :131-131 |
| Theme-derived item colours | Each item maps to an accent class (model, path, branch, state, usage, limit, metadata, mode, thread, progress) resolved from syntax-theme scopes; fallback ANSI cyan / green / magenta. Thread name/title use the per-thread colour. | `tui.status_line_use_colors` (default true); "Use theme colors" row | :1038-1041; :28-109; :130-186 |
| Status line colour safety | ANSI-16 terminals replace RGB / indexed theme colours with the ANSI fallback; otherwise colours pass through the contrast helper. Control characters stripped from item text. | Automatic | :143-177 |
| Separator and PR link | Items joined with ` · `. The pull-request number is underlined and carries a hyperlink. | Automatic | :18-18; :178-182 |
| Narrow-width behaviour | Native line wraps across rows when more than one row is available; the last visible row (or a single row) is ellipsis-truncated. Unfocused rendering drops hyperlinks. | Automatic by width | :119-164; :166-200 |
| Custom status line provider (MCP) | The provider is an MCP tool advertising `_meta["openai/ui"].entrypoints[]` with `type: "statusline"` and a `ui://` resource URI. The TUI polls that resource and renders a UI tree. Not a shell command. | Feature `tui_extensions_statusline` (Experimental "Custom status line", default off); `tui.status_line_provider`; `/statusline` rows "Choose a status line provider" / "Create a custom status line" | :1191-1198; :68-75; :22-67; :1035-1036; :328-353 |
| Provider discovery and polling timings | Lookup timeout 5 s; inventory head start 2 s; at most 4 concurrent probes; reader waits / retries on a 1 s cadence. | Automatic | :28-36; :20-21; :1-1; :294-308 |
| Provider-facing snapshot | State handed to the provider has sections `account`, `app`, `config`, `thread` (TypeScript types exported in tests as `statusline.d.ts`). | Automatic | :23-40 |
| Status line metrics | Counter `codex.statusline.first_prompt` with mode `feature_off` / `custom` / `builtin`, honouring analytics consent. | Automatic | :52-87 |
| Effort-change status-line transition | When reasoning effort changes to Max or Ultra, the status line slides out, the letters `M A X` / `U L T R A` assemble, hold and fade, then the new line fades in. Skipped on ANSI-16 / unknown colour. | Reasoning effort change; `tui.animations` + `tui.effects.effort` | :1-12; :34-45 |

## 8. Terminal title and terminal status protocols

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Terminal title config | Ordered list of item ids written to the window/tab title. | `tui.terminal_title` (array of strings) | :1043-1050 |
| Default title items | `activity`, `thread-name`, `project-name`. | Default | :26-29 |
| Title item catalogue (25 ids) | `app-name`, `project-name` (alias `project`), `current-dir`, `activity` (alias `spinner`), `run-state` (alias `status`), `thread-name`, `thread-title` (alias `thread`), `git-branch`, `context-remaining`, `context-used` (alias `context-usage`), `five-hour-limit`, `weekly-limit`, `codex-version`, `used-tokens`, `total-input-tokens`, `total-output-tokens`, `thread-credits`, `estimated-thread-cost`, `thread-id` (alias `session-id`), `fast-mode`, `daybreak`, `model` (alias `model-name`), `model-with-reasoning`, `reasoning`, `task-progress`. | `tui.terminal_title` | :24-89; :91-140 |
| Title separators | Items joined with space-pipe-space, except a plain space on either side of the activity item. | Automatic | :178-193 |
| Title spinner | Braille frames `⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏` advancing every 100 ms while a task runs or MCP is starting. Prefixed with `●` while the microphone is listening. | `activity` item; `tui.animations` + `tui.effects.progress` | :31-36; :1048-1068; :1082-1095 |
| Action-required title | When blocked on the user the activity item becomes "[ ! ] Action Required", blinking with "[. ] Action Required" every 1 s. | Automatic; blink needs `tui.animations` + `tui.effects.title` | :38-43; :1097-1101; :22-23 |
| Task progress in title | "Tasks <total>" from the last `update_plan` snapshot. | `task-progress` item | :1115-1122 |
| `/title` setup UI | Multi-select picker "Configure Terminal Title" with ordering, live preview (applied to the real title while browsing), confirm, cancel restore. Works while disconnected. | `/title` | :250-301; :130-130 |
| Title write path | OSC 0 terminated with BEL. Text is sanitised (controls, bidi / invisible characters, whitespace runs) and capped at 240 chars. Under GNU Screen (`STY` set) the title is forced to printable ASCII. Previous title is not restored; clear writes an empty title. | Automatic | :1-21; :31-36; :67-109 |
| OSC 7501 lifecycle status | Emits `OSC 7501; state=<idle,working,blocked,done,error>:app=codex[:kind=permission,question,auth]`. Skipped on VTE older than 0.54. Cleared with `state=clear`. | Automatic | :1-6; :25-26; :92-134; :219-239; :248-272 |
| iTerm2 session status (OSC 21337) | Direct iTerm2 sessions (no multiplexer, no Screen) also get `status=Idle/Working/Waiting`, an indicator colour (#00d75f, #ff9500, #5f87ff) and bounded detail text. | Automatic in iTerm2 | :109-123; :230-234; :250-257 |

## 9. Theming and colour

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Syntax theme config | Kebab-case theme name; when set it overrides light/dark auto-detection. | `tui.theme` | :1052-1057 |
| Bundled themes (two_face) | 32 embedded themes: ansi, base16 (+ eighties-dark, mocha-dark, ocean-dark, ocean-light, 256), catppuccin (frappe, latte, macchiato, mocha), coldark (cold, dark), dark-neon, dracula, github, gruvbox (dark, light), inspired-github, 1337, monokai-extended (+ bright, light, origin), nord, one-half (dark, light), solarized (dark, light), sublime-snazzy, two-dark, zenburn. | `/theme` or `tui.theme` | :1-4; :160-194 |
| Bundled "model" themes | Six extra `.tmTheme` assets shipped in the binary: ada, babbage, curie, cushman, dali, davinci. A custom file with the same name takes precedence. | `/theme` or `tui.theme` | :7-28; :467-470 |
| Custom themes | Any valid `.tmTheme` under `$CODEX_HOME/themes/` is listed (suffix "(custom)") and loadable by file stem. | Drop a file in `$CODEX_HOME/themes/` | :200-206; :433-466; :341-345 |
| Adaptive default theme | Light terminal background selects `catppuccin-latte`; otherwise `catppuccin-mocha`. | Automatic when `tui.theme` is unset | :209-216 |
| Theme validation warnings | Unknown name: "Theme \"…\" not found. Using the default theme." Unparseable custom file gets its own warning. Both become startup warnings. | Automatic | :132-158; :2116-2124 |
| `/theme` picker | Searchable list "Select Syntax Theme" with live preview on cursor move, restore on cancel, persist on confirm. Preview is a diff snippet: side panel when at least 44 columns are available, otherwise a 4-line stacked snippet. | `/theme`; also `/config` → Theme | :1-20; :130-138; :312-410; :132-132 |
| Light/dark detection | Terminal default fg/bg come from OSC 10 / OSC 11 (startup probe, cached). A background is "light" when luma `0.299r+0.587g+0.114b` exceeds 128. | Automatic | :29-36; :105-138; :200-213; :1-5 |
| Colour depth detection | Levels TrueColor / Ansi256 / Ansi16 / Unknown from the `supports_color` crate. Windows Terminal (`WT_SESSION`, or detected name at Ansi16) is promoted to TrueColor unless `FORCE_COLOR` is set. | Env `FORCE_COLOR`, `WT_SESSION` | :6-21; :43-76 |
| Colour depth downgrade | TrueColor: RGB as is. Ansi256: nearest of xterm colours 16–255 by perceptual (Lab) distance. Ansi16 / Unknown: terminal default colour. | Automatic | :78-90; :231-234; :14-75 |
| UI accent | ChatGPT Blue 200 (99,168,248); a darker blue (28,100,200) on light backgrounds. A theme may override via the `codex.accent` scope on 256-colour or truecolor terminals. | Automatic; theme scope `codex.accent` | :21-30; :139-156 |
| Secondary text style | Uses a measured blend (60% fg over bg) instead of the terminal DIM attribute, then the contrast helper. | Automatic | :217-228 |
| Selection style | ChatGPT blue fill chosen by light/dark background; falls back to bold reverse video when the background is unknown or the fill cannot be resolved. | Automatic | :35-60 |
| Per-thread colours | Thread name colour is derived from the full thread id over accent colours scanned from the active syntax theme; recomputed when the theme changes. | Automatic | :1-4; :22-60 |
| NO_COLOR handling | `NO_COLOR` is not referenced anywhere in (grep). It is reported only by `codex doctor`. Any effect inside the TUI would come from the `supports_color` crate: Unverified (crate source not in this repo). | Env `NO_COLOR`, `--no-color` (doctor) | :1993-2012; :14-21 |

## 10. Animation and motion

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Master animation switch | Enables welcome screen, shimmer and spinners. | `tui.animations` (default true); `/config` → Effects → Animations | :930-933; :61-71 |
| Per-effect switches | `starfield`, `shimmer`, `welcome`, `effort`, `progress`, `title`; all default true and each also requires `tui.animations`. | `tui.effects.<name>` | :7-37; :938-940 |
| Motion mode abstraction | `MotionMode::{Animated, Reduced}`; callers must pick an explicit reduced-motion fallback (`Hidden` or `StaticBullet`). | Internal | :1-39 |
| Frame scheduler | Actor-style `FrameRequester` / scheduler coalesces redraw requests; draw notifications are clamped to 120 FPS (8.33 ms minimum interval). | Internal | :1-13; :1-31; :106-106 |
| Loading spinner glyph | 10 braille frames, 100 ms each; optional start delay; reduced motion shows a static `◌`. | Internal (`loading_glyph`) | :41-71 |
| Activity bullet | Truecolor terminals: shimmering `•`. Others: `•` / dim `◦` blinking every 600 ms. Reduced motion: hidden or a static dim `•`. | Status row, exec cells, MCP and search cells | :73-85; :101-115; :203-210 |
| Generic shimmer (`shimmer_text`) | Time-synchronised sweep from process start: period 2 s over text length plus 10 cells of padding each side; cosine band of half-width 5 cells; blends default fg toward default bg at up to 90% and sets BOLD. Non-truecolor fallback steps DIM / normal / BOLD. | Onboarding login banners, hook status, loading labels | :21-80; :87-99 |
| Status-header shimmer (`summary_shimmer`) | Separate algorithm: waits 600 ms, then a 1 s sweep every 4 s; band half-width is 10% of text width, minimum 3 columns; per-grapheme alpha 0.5–1.0 of fg over bg. Requires truecolor plus known fg/bg, else static dim text. | Working row header | :1-7; :26-66 |
| Bidi-safe motion | Text containing RTL or Arabic-Indic digits is never shimmered per cell; it renders as one dim span. | Automatic | :89-89; :38-42 |
| Onboarding shimmer cadence | Login banners request a frame every 100 ms while shimmering. | Automatic | :725-732; :98-102 |
| Effort "ignition" animation | One-shot composer animation when reasoning effort becomes Max or Ultra; random style Wave / Aurora / Pulse (never the same twice); 33 ms frames; durations 900–1600 ms by style and tier. Static on terminals without 256-colour or truecolor. | Reasoning effort change; `tui.effects.effort` | :1-11; :41-44; :63-93; :16-20 |
| Composer starfield | Brief braille "stars" fill blank composer cells for a new Astra task with an untouched prompt; 150 ms tick, 15 s idle timeout, 1 s fade. | `tui.effects.starfield`; `/config` → Effects → "Composer stars" | :1-11; :37-39; :18-18 |
| Streaming commit tick | Transcript commit animation ticks at the target frame interval (8.33 ms). | Automatic | :489-489 |

## 11. Notifications

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Notification events | `AgentTurnComplete`, `ExecApprovalRequested`, `EditApprovalRequested`, `ElicitationRequested`, `PlanModePrompt`, `AsyncQuestion`. | Automatic | :26-34; :240-240; :293-349; :51-51 |
| Notification text | Turn complete: first 200 graphemes of the response, whitespace-normalised, or "Agent turn complete". Others: "Approval requested: …", "Codex wants to edit <file or N files>", "Approval requested by <server>", "Plan mode prompt: …", "Question: …". | Automatic | :36-67; :98-131 |
| Event filter | `tui.notifications` is `true` / `false` or a list of type names: `agent-turn-complete`, `approval-requested`, `plan-mode-prompt`, `async-question`. | `tui.notifications` (default true) | :751-762; :69-96 |
| Coalescing and priority | One pending notification per frame; approval / question / plan prompts (priority 1) are not replaced by turn-complete (priority 0). Posted on the next draw. | Automatic | :5-23; :80-89 |
| Focus gating | Default: notify only while the terminal is unfocused; `always` notifies regardless. | `tui.notification_condition` = `unfocused` (default) or `always`; `/config` → "Notify when" | :785-793; :130-135; :1116-1125 |
| Method selection | `auto` picks OSC 9 on Ghostty, iTerm2, Kitty, Warp, WezTerm and BEL everywhere else. OSC 777 is only used when set explicitly. | `tui.notification_method` = `auto` (default), `osc9`, `osc777`, `bel` | :764-772; :20-34; :58-67 |
| OSC wire format | OSC 9: `ESC ] 9; body BEL`. OSC 777: `ESC ] 777; notify; Codex; body ST`. Control chars become spaces; `;` becomes a fullwidth semicolon for OSC 777; Ghostty body capped at 255 bytes with an ellipsis; wrapped in tmux DCS passthrough under tmux. | Automatic | :13-14; :29-37; :59-85 |
| BEL backend | Writes a single `\x07`; message text is discarded. | `tui.notification_method = "bel"` or auto fallback | :11-24 |
| Backend failure handling | A write error logs a warning and disables notifications for the rest of the process. | Automatic | :1127-1143 |
| Test notification | `/config` → "Test notification" sends one after 5 s, bypassing the focus filter. | `/config` | :358-364; :157-157; :6-14 |
| `/config` notification toggle | "Notifications" toggle; shown as unavailable when a custom event list is set in `config.toml`. | `/config` | :329-357 |
| External `notify` program | Top-level `notify = ["prog", "arg"]`: spawned after each completed turn with one extra argument, a JSON payload (`type: "agent-turn-complete"`). Independent of the TUI notification settings. | `notify` (top-level config) | :256-258; :806-827; :16-45 |
| Pet notifications | The terminal pet shows a state bubble: Running ("Thinking"), Waiting ("Needs input"), Review ("Ready"), Failed ("Blocked"), with lifetimes 3 min, 24 h, 7 days, 1 h. | Pet enabled | :41-44; :47-90 |

## 12. Accessibility

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Screen-reader detection | One-time probe with a 450 ms budget: macOS VoiceOver, Windows `SPI_GETSCREENREADER` or Narrator running in the same session, Linux AT-SPI `ScreenReaderEnabled` / `IsEnabled` or an Orca D-Bus name. | Automatic on first run with a user config file | :1-24; :111-185; :1-58 |
| What screen-reader mode changes | If a reader is detected and the user has not set `tui.animations`, it writes `tui.animations = false` to the user config. It always writes `tui.screen_reader_detection_done = true`, which skips future probes (either value skips). No other behaviour change was found in the files read. | `tui.screen_reader_detection_done`; set `tui.animations` to override | :33-99; :935-936; :181-188 |
| OS reduced-motion support | An OS "reduce motion" request disables everything governed by `tui.animations` for the session without changing persisted config. Linux probe has a 250 ms timeout. | OS accessibility setting | :1-20; :50-78; :189-189 |
| Reduced-motion fallbacks | Spinner becomes `◌`, activity bullet becomes hidden or a static `•`, shimmer becomes plain text, fresh-conversation logo is hidden. | `tui.animations = false` or OS setting | :60-62; :80-98; :205-212 |
| Minimum text contrast | Informative foregrounds are resolved against their real background with a 4.5 minimum contrast before palette reduction; ANSI colours owned by the terminal are left untouched. Cache capped at 512 entries. | Automatic | :1-33; :198-215 |
| Title sanitisation | Title text strips control and bidi / invisible formatting characters (Trojan-Source class) and collapses whitespace. | Automatic | :10-16; :124-140 |
| Clock format | Host 12 h / 24 h preference detected once; unknown keeps 12-hour output. | Automatic | :1-23 |
| Narrow-width guards | Shared display-width helpers and guards that return `None` when a fixed prefix leaves no content width, so callers render a prefix-only fallback. | Automatic | :1-24 |

## 13. Update flow

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Update check gating | Whole module is compiled only in release builds. Skipped when disabled in config or when the build is a source build (version 0.0.0). | `check_for_update_on_startup` (top-level, default true) | :1-30; :17-20; :551-551; :4521-4521 |
| Check cadence and caching | Cached in `$CODEX_HOME/version.json` (`latest_version`, `last_checked_at`, `dismissed_version`). If missing or older than 20 hours, a background refresh is spawned; this run uses the previously cached value, so a new release surfaces on the next launch. | Automatic | :32-58; :9-27 |
| Version sources | GitHub `releases/latest` (tag must start with `rust-v`); Homebrew installs use the cask API; npm / bun / pnpm / Vite+ installs additionally require the npm `latest` dist-tag to match and the version to have tarball and integrity metadata. Daemon-managed installs skip the check. | Automatic | :60-148; :1-15; :4-69 |
| Update prompt | Full-screen picker "Update available · <current> → <latest>" with "Release notes:" URL. Options: "Update now (runs `<command>`)", "Skip", "Skip until next version". Default highlight Update now. | Up/`k`, Down/`j`, `1`/`2`/`3`, Enter; Esc / Ctrl+C / Ctrl+D = Skip | :42-42; :104-156; :203-250 |
| Prompt preconditions | Shown only when a newer version is cached, it was not dismissed, and the install method maps to an update action. | Automatic | :50-60; :150-166 |
| "Skip until next version" | Persists `dismissed_version`; the prompt stays hidden until a different latest version appears. | Option 3 | :95-100; :29-48 |
| Per-install-method commands | npm: `npm install -g @openai/codex`; bun: `bun install -g @openai/codex`; Vite+: `vp install -g @openai/codex`; pnpm: `pnpm add -g @openai/codex`; brew: `brew upgrade --cask codex`; standalone Unix: `sh -c` fetching `https://chatgpt.com/codex/install.sh`; standalone Windows: PowerShell `irm https://chatgpt.com/codex/install.ps1`; daemon: `codex app-server daemon update`. Unknown install method: no action. | "Update now" (runs after the TUI exits) | :8-80; :192-206 |
| Release notes link | `https://github.com/openai/codex/releases/latest`, shown in the prompt and in the transcript notice. | n/a | :42-42; :57-59 |

## 14. `/config`, `/experimental`, `/keymap` (summary level)

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `/config` panel | Searchable catalogue of settings grouped by section. Entries seen: Theme, Effects, Tips, Status line colors, Status line display, Terminal title display, Notifications, Notify when, Test notification, Keyboard shortcuts, Start in Vim mode, Paste detection, Mouse scroll speed, Automatic recaps, Session picker layout, Resume directory, Model providers, Copy on select, Deselect after copy, Right-click paste, Collapse turn details. | `/config` | :1-4; :275-463; :97-97 |
| `/config` Effects sub-view | "Effects" view with two toggles: "Animations" and "Composer stars" (unavailable with reason "Turn on Animations to show Astra task stars" when animations are off). | `/config` → Effects | :41-119 |
| `/experimental` menu | Fetches server experimental features (pages of 100, at most 10 pages), shows checkboxes, saves through a config batch write. Copy notes that some features need a new task or server restart. | `/experimental` | :1-60; :80-129; :154-154 |
| `/keymap` picker | Three-step guided remap: choose action, choose replace / add / remove, capture a key, a two-stroke chord, or a leader-prefixed key. Writes `tui.keymap.<context>.<action>`. | `/keymap`; `tui.keymap` | :1-18; :1084-1089; :151-151 |

## 15. Pets and Daybreak

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Terminal pets | Ambient animated sprite drawn with a terminal image protocol near the composer. Built-in pets are downloaded on demand into a `$CODEX_HOME` cache; custom pets live at `$CODEX_HOME/pets/`. | `/pets` ("choose or hide the terminal pet"); `tui.pet`; `tui.pet_anchor` = `composer` (default) or `screen-bottom` | :1-14; :59-60; :1059-1069; :804-812; :133-133 |
| Built-in pet catalogue | Eight pets: Codex, Dewey, Fireball, Rocky, Seedy, Stacky, BSOD, Null Signal. Spritesheets are 8x9 frames of 192x208 px (WebP). | `/pets` | :10-74 |
| Pet image protocols | Kitty graphics, Kitty local-file (recent iTerm2), or Sixel. Unsupported in tmux and Zellij and on old iTerm2, each with an explanatory message. Kitty / WezTerm detected by env vars first. | Automatic | :31-35; :63-77; :119-169 |
| Pet asset download | CDN `https://persistent.oaistatic.com/codex/pets/v1`, cache dir `cache/tui-pets`, 60 s timeout, 4 MiB cap. | Automatic on selection | :27-31 |
| Pet picker | "Select Pet" / "Choose a pet to wake in the terminal."; searchable; first entry "Disable terminal pets". | `/pets` | :121-126; :151-151 |
| Pet motion gating | Pet frames stop advancing when animations are disabled; frame rate capped at 60 fps, 256 frames max. | `tui.animations` | :189-190; :212-213; :29-30 |
| Pets feature stage | No `Feature::` flag gates pets (grep of the features crate for a pet id returned nothing). Stage: Unverified beyond that absence. | n/a | :1-14 |
| Daybreak | An account-scoped cyber access program selected per turn. Requires the OpenAI provider with ChatGPT sign-in or a Daybreak-enabled API key, and a model whose catalogue entry lists the program. Errors tell the user to use `/daybreak` to turn it off. | `/daybreak` ("turn Daybreak on or off"); status / title item `daybreak` | :1-38; :40-104; :140-140; :145-146 |
| Daybreak feature stage | `Feature::CliDaybreak`, key `cli_daybreak`, Stable, default enabled. | `features.cli_daybreak` | :1644-1647 |

## Feature flags looked up

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `Feature::TuiExtensionsStatusLine` | Custom (MCP) status line. Experimental, default off; menu text "Restart the TUI, then use /statusline." | `features.tui_extensions_statusline` | :1191-1198 |
| `Feature::BedrockSetupWizard` | Bedrock onboarding wizard. Stable, default on. | `features.bedrock_setup_wizard` | :2384-2387 |
| `Feature::GcpSetupWizard` | Vertex AI onboarding wizard. Stable, default off. | `features.gcp_setup_wizard` | :2390-2393 |
| `Feature::GatewaySetupWizard` | Custom provider / gateway wizard. Stable, default off. | `features.gateway_setup_wizard` | :2396-2399 |
| `Feature::CliDaybreak` | Daybreak. Stable, default on. | `features.cli_daybreak` | :1644-1647 |
| `Feature::TuiWorkspace` | Stable, default on. | `features.tui_workspace` | :1179-1182 |
| `Feature::TuiMultiBackend` | Under development, default off. | `features.tui_multi_backend` | :1185-1188 |
| `Feature::CollaborationModes` | Stage `Removed`, `default_enabled: true` (Plan mode indicator still referenced 53 times in the TUI). | `features.collaboration_modes` | :2366-2369 |
| `Feature::FastMode` / `Feature::UltrafastMode` | Both Stable, default on. | `features.fast_mode`, `features.ultrafast_mode` | :2414-2423 |
| `Feature::Goals` | Stable, default on. | `features.goals` | :2318-2321 |
| `Feature::PreventIdleSleep` | Platform-conditional stage; experimental name "Prevent sleep while running". Default value: Unverified (line not read). | `features.prevent_idle_sleep` | :2456-2465 |

## Constants and timings

- `MIN_FRAME_INTERVAL` = 8_333_334 ns (120 FPS cap) — :13
- `TARGET_FRAME_INTERVAL` = `MIN_FRAME_INTERVAL` — :106
- `COMMIT_ANIMATION_TICK` = `TARGET_FRAME_INTERVAL` — :489
- Spinner `FRAME_DURATION` = 100 ms; `FRAMES` = `⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏` (10) — :58-59
- Reduced-motion spinner glyph = `◌` — :61
- Activity bullet blink half-period (non-truecolor) = 600 ms — :112
- Generic shimmer: `padding` = 10 cells; `sweep_seconds` = 2.0; `band_half_width` = 5.0; highlight blend factor 0.9 — :27-54
- Generic shimmer fallback thresholds: intensity < 0.2 DIM, < 0.6 normal, else BOLD — :71-80
- Summary shimmer: `START_DELAY` = 600 ms; `SWEEP_SECONDS` = 1.0; `INTERVAL_SECONDS` = 4.0 — :26-28
- Summary shimmer band half-width = max(10% of width, 3 cols); alpha = 0.5 + 0.5·intensity — :49-61
- Status row redraw = 32 ms animated, 1_000 ms clock-only — :306-314
- `STATUS_DETAILS_DEFAULT_MAX_LINES` = 3; `DETAILS_PREFIX` = ` └ ` — :47-48
- Empty-state `FRAME_INTERVAL` = 50 ms; `SETTLED_BLOSSOM` = 0.5 — :32-34
- Empty-state `STATIC_FADE` = 400 ms; `STATIC_OPACITY` = 0.18; `LOOP_SECONDS` = 7.2; `SPIN_DURATION` = 10_800 ms — :5-9
- Empty-state `MAX_COLUMNS` = 60; `MAX_ROWS` = 24; first-screen `STAGE_ROWS` = 21, `MIN_STAGE_ROWS` = 14 — :13-14; :201-202
- Welcome `MIN_ANIMATION_HEIGHT` = 41; `MIN_ANIMATION_WIDTH` = 64; `ANIMATION_WIDTH` = 60; `ANIMATION_HEIGHT` = 21 — :28-31
- Onboarding shimmer frame request = 100 ms — :728; :101
- `TERMINAL_TITLE_SPINNER_INTERVAL` = 100 ms; `TERMINAL_TITLE_ACTION_REQUIRED_INTERVAL` = 1 s — :36-39
- `MAX_TERMINAL_TITLE_CHARS` = 240 — :36
- `MIN_VTE_VERSION_WITH_SAFE_OSC` = 5400 — :26
- `QUIT_SHORTCUT_TIMEOUT` = 1 s; `DOUBLE_PRESS_QUIT_SHORTCUT_ENABLED` = false — :249-258
- `FOOTER_CONTEXT_GAP_COLS` = 1 — :91
- `LIVE_PREFIX_COLS` = 2; `FOOTER_INDENT_COLS` = 2 — :10-11
- Warning notice budget = max(available/2, 14) columns — :41-42
- Shortcut help `COLUMN_GAP` = 4 — :10
- `STATUS_LINE_SEPARATOR` = ` · `; saturation 85%; brightness 100% — :18-20
- Statusline provider `LOOKUP_TIMEOUT` = 5 s; `INVENTORY_HEAD_START` = 2 s; `MAX_CONCURRENT_PROBES` = 4 — :28; :20-21
- Statusline reader retry / deadline = 1 s — :294-308
- Effort ignition: `CHARGE` = 150 ms; `IGNITION_FRAME_TICK` = 33 ms; totals (Max, Ultra) Wave 1000/1300, Aurora 1300/1600, Pulse 900/1250 ms; `PROMPT_ACCENT_ALPHA` = 0.86 — :41-44; :83-93
- Effort ignition styles: `WAVE_HALF_WIDTH` = 9.0; `PULSE_HALF_WIDTH` = 4.5; `SPARK_START` = 900 ms; `SPARK_FRAME` = 100 ms; glyphs `· ✦ ✧` — :16-20
- Effort status line: `SCROLL_OUT` = 620 ms; `LABEL_ASSEMBLE` = 700 ms; `LABEL_HOLD` = 360 ms; `LABEL_FADE_OUT` = 340 ms; `STATUS_FADE_IN` = 480 ms; frame tick 33 ms — :34-45
- Composer starfield: `FRAME_TICK` = 150 ms; `IDLE_TIMEOUT` = 15 s; `IDLE_FADE` = 1 s; 8 braille dot glyphs — :37-39; :18
- Turn tips: `WORKING_DELAY` = 30 s; `COMPLETION_INTERVAL` = 3; `COMPLETION_LIMIT` = 2 — :11-13
- Announcement fetch timeout = 2000 ms — :255
- App-tip probability = 8/10 — :65
- `AGENT_NOTIFICATION_PREVIEW_GRAPHEMES` = 200; question summary cap 30 graphemes — :126-131
- `GHOSTTY_BODY_BYTES` = 255 — :14
- Test notification delay = 5 s — :157
- Terminal probe `DEFAULT_TIMEOUT` = 250 ms; `MAX_TERMINAL_PROBE_BYTES` = 1024; `MAX_STARTUP_PROBE_BYTES` = 64 KiB; `MAX_TERMINAL_CSI_BYTES` = 64 — :27; :69-71
- Screen-reader `DETECTION_TIMEOUT` = 450 ms — :17
- Linux reduced-motion portal timeout = 250 ms — :53
- Update check staleness = 20 hours — :38
- `MIN_TEXT_CONTRAST` = 4.5; `MAX_CACHED_FOREGROUNDS` = 512 — :18-19
- Light-background threshold: luma > 128 — :1-5
- Secondary text blend alpha = 0.6 — :222
- Theme picker `WIDE_PREVIEW_MIN_WIDTH` = 44; left inset 2; frame padding 1 — :130-136
- Startup draft: `STARTUP_EVENT_BATCH_SIZE` = 64; `STARTUP_PASTE_NEWLINE_TIMEOUT` = 120 ms — :46-47
- Pets: lifetimes Running 3 min, Failed 1 h, Waiting 24 h, Review 7 d; target height 75 px; composer gap 10 px; row height 15 px — :37-44
- Pets: `MAX_PET_FRAMES` = 256; `MAX_ANIMATION_FPS` = 60 — :29-30
- Pets download: timeout 60 s; max 4 MiB — :30-31
- Key chords: `CHORD_REVEAL_DELAY` = 350 ms; `KEY_CHORD_TIMEOUT` = 1 s — :31-32
- Plugin catalogue loading: delay 1 s, interval 100 ms — :65-66
- Realtime split-flap `FRAME_INTERVAL` = 45 ms; `MICROPHONE_METER_INTERVAL` = 100 ms — :20; :63
- Backtrack overlay animation tick = 50 ms — :470
- `WORKSPACE_HEADLINE_REFRESH_INTERVAL` = 5 min — :5

## Notes / surprises

- The "ASCII welcome animation" is not ASCII and has no frame files or variants. It is a procedural 3D-lit braille render of a morph between the OpenAI and Codex marks. holds only `inline_visualization`, `prompt_for_init_command.md`, `themes`, `tooltips.txt`.
- The session header is not a bordered card and does not show the model in styled output. A border helper exists in the same file (`with_border_with_inner_width`, session.rs:14-41) but the header does not use it.
- Startup warnings render zero inline lines. They surface as the footer notice "⚠ N warnings" and through `/warnings`.
- Double-press Ctrl+C quit is compiled off (`DOUBLE_PRESS_QUIT_SHORTCUT_ENABLED = false`) although the reminder text and timeout remain.
- `single_line_footer_layout`, the documented width-collapse logic in `footer.rs`, is `#[cfg(test)]` only. The live collapse logic is `chat_composer/passive_hints.rs`.
- There are two distinct shimmer algorithms: a continuous 2 s sweep (`shimmer.rs`) and a "1 s sweep every 4 s after a 600 ms delay" variant for the working header (`summary_shimmer.rs`).
- Notification auto-detection never selects OSC 777. Only five terminals get OSC 9; everything else, including VS Code, Windows Terminal, Alacritty and Apple Terminal, gets a bare BEL with no message text.
- A single notification write error disables notifications for the rest of the process.
- The custom status line is an MCP tool contract (`openai/ui` entrypoint of type `statusline`, `ui://` resource, polled), not an external shell command. It is Experimental and default off.
- The update check never blocks startup: the result of today's background check is only shown on the next launch.
- Screen-reader detection edits the user's `config.toml` (sets `tui.screen_reader_detection_done`, and `tui.animations = false` when a reader is found).
- `NO_COLOR` does not appear in.
- The directory-trust prompt deliberately ignores `1` / `y` as a confirm: only Enter grants trust, to stop stray terminal response bytes from granting it.
- `bedrock_setup_wizard` is Stable and default on, so first-run sign-in can offer Amazon Bedrock without any flag.
- `Feature::CollaborationModes` has stage `Removed` yet `default_enabled: true`.
- The terminal emits lifecycle state through OSC 7501 and, in iTerm2, OSC 21337, in addition to the title.
- The codebase references model slugs `gpt-6-sol`, `gpt-6-luna`, `gpt-6-astra` and reasoning tiers Max / Ultra with dedicated celebration animations.
- Windows Terminal is promoted to truecolor even when `supports_color` reports 16 colours, unless `FORCE_COLOR` is set.

## NOT COVERED

Reading was stopped by the coordinator before these were examined. Nothing below is verified.

- Voice mode: and `chatwidget/realtime.rs` were not read (only two interval constants and the footer voice dot were seen).
- Provider wizards in detail: `onboarding/bedrock.rs`, `onboarding/gcp.rs`, `onboarding/gateway.rs`, `onboarding/gateway_login.rs` fields, validation and screens.
- `device_login.rs` beyond its module line (`prefer_device_login` logic), and `local_chatgpt_auth.rs` (test-only module, not analysed).
- in depth: exact position of the model migration prompt, unarchive prompt, security setup prefetch, and `tui::init` relative to the other launch steps.
- Conditions that trigger the startup hooks review (`startup_hooks_review.rs` logic beyond its strings).
- Per-item value formatting for status line and title items (`chatwidget/status_surfaces.rs` body), the run-state vocabulary, invalid-item warnings, git branch lookup.
- `statusline_provider/inventory.rs`, `chatwidget/statusline_reader/resource.rs`, `chatwidget/statusline_state/{account`, and the `ui_tree` rendering used by extension status lines.
- `bottom_pane/shortcut_overlay/keyboard.rs` (diagram width and layout) and `key_hint.rs` (key label rendering, ASCII fallbacks).
- `bottom_pane/shortcut_hud.rs`, `bottom_pane/voice_strip.rs`, `bottom_pane/pending_input_preview.rs` (queued-message hints), `chat_composer/reconnect.rs`.
- `terminal-detection` crate: the full terminal name list and detection rules.
- `terminal_probe/windows.rs`, `terminal_probe/windows_replay.rs`, `terminal_probe/terminal_identity.rs`, `startup_replay.rs`.
- (style guide) and the remainder of `style.rs` (user message, plan, hover, table styles).
- Diff / highlight rendering beyond theme selection; `diff_scope_backgrounds`.
- Pets: `frames.rs`, `sixel.rs`, `preview.rs`, `model.rs` custom-pet schema, anchor placement maths.
- Daybreak UI: the `/daybreak` command handler and notices as rendered.
- `/config` remaining machinery (`toggle.rs`, `input.rs`, section names) and the `/experimental` and `/keymap` views beyond module docs and strings.
- `backend_banners` rendering and actions; `clock_format.rs` detection implementation.
- The resume picker shown at startup; `worktree_startup.rs`; `oss_selection.rs` screens.
- Value of `TRANSCRIPT_REFLOW_DEBOUNCE` and other resize timings.
- Whether `supports_color` honours `NO_COLOR` inside the TUI (crate source outside this repo).
- Default value and stage branches of `Feature::PreventIdleSleep`; any feature flags not listed in the table above.
- `tui.auto_recap`, `tui.alternate_screen` behaviour, and `[notice]` hide-keys other than `hide_gov_cloud_guidance`.
