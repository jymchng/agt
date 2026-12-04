# 03 — Approvals, sandbox/permission modes, model switching, Plan, Review, Goal (Codex CLI TUI)

Source:, tag `rust-v0.172.0`, commit `3d86e43`. All paths are repo-root-relative. Line ranges were read with `sed -n`/`grep -n`/`cat -n` during this study. Rows marked `Unverified` state why. The study was stopped early; see `## NOT COVERED`.

## 1. Approval prompt anatomy (bottom-pane modal)

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Approval request kinds | One modal handles four kinds: `Exec`, `Permissions`, `ApplyPatch`, `McpElicitation` | Server request from agent | :74-79 |
| Server request routing | Command, file-change, MCP elicitation, permissions and user-input requests each map to a handler | App-server `ServerRequest` | :20-50 |
| Dynamic tool calls | Not supported in TUI: shows "Not available in TUI yet." (also for legacy ApplyPatchApproval / ExecCommandApproval requests) | `ServerRequest::DynamicToolCall` | :51-59; :181-181 |
| Shell command prompt: title | "Would you like to run the following command?" | Exec approval request | :276-286 |
| Shell command prompt: context | Optional `Thread:`, `Environment:`, `Reason:` (italic), `Permission rule:`, then `$ ` + bash-highlighted command. No cwd field in the request struct | Exec approval request | :82-93; :728-773 |
| Shell command options | Built from server `available_decisions`: "Yes, proceed" (`y`); "Yes, and don't ask again for commands that start with `<prefix>`" (`p`); "Yes, and don't ask again for this command in this session" (`a`); "No, continue without running it" (`d`); "No, and tell Codex what to do differently" (`Esc` or `n`) | Keys from `ApprovalKeymap` | :873-959; :2222-2238 |
| Default decisions when server omits list | Plain command: Accept, optional execpolicy-prefix amendment, Cancel. With extra permissions: Accept, Cancel. Network: Accept, AcceptForSession, optional allow-host amendment, Cancel | Fallback in TUI | :56-111 |
| Execpolicy prefix option hidden for multi-line prefixes | Option dropped when rendered prefix contains newline | n/a | :891-897 |
| Terminal stdin approval | Title "Would you like to send input to terminal {id}?"; header shows `Input: "<text>"` | Exec request with kind `WriteStdin` | :269-275; :759-761 |
| Network access prompt | Title "Do you want to approve network access to \"{host}\"?"; command lines hidden. Options: "Yes, just this once" (`y`); "Yes, and allow this host for this conversation" (`a`); "Yes, and allow this host in the future" (`p`); "No, and block this host in the future" (`d`); cancel | Exec request with `network_approval_context` | :277-285; :768-770; :882-946 |
| File change (apply_patch) prompt | Title "Would you like to make the following edits?". Header shows `Description:` (reason or "Apply proposed file edits") and one `Destination:` line per path. No inline diff in the modal | File-change approval request | :301-304; :11-73 |
| File change options | "Yes, proceed" (`y`); "Yes, and don't ask again for these files" (`a`); "No, and tell Codex what to do differently" (`Esc`/`n`) | Keys from `ApprovalKeymap` | :1056-1074 |
| Extra permissions request prompt | Title "Would you like to grant these permissions?"; header shows reason and `Permission rule:` such as `network; read...; write...; deny read...` | `request_permissions` tool | :297-300; :774-801; :961-1010 |
| Extra permissions options | "Yes, grant these permissions for this turn" (`y`); "Yes, grant for this turn with strict auto review" (`r`, hard-coded); "Yes, grant these permissions for this session" (`a`); "No, continue without permissions" (`d`; Esc removed from this option) | Keys | :1076-1108 |
| MCP elicitation (message-only fallback) | Title "{server} needs your approval."; header `Server:` + message. Options: "Yes, provide the requested info" (`y`); "No, but continue without it" (`n`); "Cancel this request" (`Esc`, `c`). Esc is always Cancel | MCP form elicitation that cannot be shown as a form | :305-314; :803-825; :1117-1149 |
| MCP tool-call approval form | Message-only elicitation tagged as tool call: options "Allow", "Allow for this session", "Always allow" (only when server advertises persist modes), "Cancel"; non-tool variant adds "Deny" | MCP elicitation with approval meta | :216-292 |
| MCP elicitation form fields | Fields are `Select` or `Text` (optionally secret); footer tips "to submit", "←/→ to navigate fields", "esc to cancel"; required-field validation message | MCP form elicitation | :118-126; :986-1007; :1167-1167 |
| MCP elicitation routing | URL elicitation opens app-link view; form goes to form view; unsupported kinds (`OpenAiForm`, `Url`,...) are auto-declined | n/a | :342-418 |
| Footer hint | "{Enter} to confirm / {Esc} to cancel"; adds "{o} to open thread" for requests from another thread | n/a | :673-697 |
| Fullscreen detail view | Opens pager overlay titled `P A T C H` (full diff summary), `E X E C`, `P E R M I S S I O N S` or `E L I C I T A T I O N` | `Ctrl+A` (also Ctrl+Shift+A) | :564-572; :3941-4003; :2223-2229 |
| Open source thread | Jumps to the agent thread that raised the approval | `o` (only when request has a thread label) | :574-582; :2230-2230 |
| Esc / Ctrl+C semantics | List cancel key is checked before option shortcuts. Sends Cancel (exec, patch, elicitation) or Deny (permissions) for the current request, then clears the whole queue | `Esc`, `Ctrl+C` | :522-558; :584-587; :618-621; :2201-2202 |
| "No, and tell Codex what to do differently" path | Maps to `Cancel` decision, which is `ReviewDecision::Abort`: agent stops until the user's next message | `Esc` / `n` | :852-871; :4645-4647 |
| Queueing multiple approvals | New requests are consumed by the open overlay and pushed to its queue; next shown after each decision; resolved-elsewhere requests are removed | n/a | :223-242; :514-520; :634-644 |
| Typing-idle delay before prompt | Approval modal waits until composer has been idle 1 s, so keystrokes do not hit the modal; delayed requests shown FIFO | Automatic | :251-251; :810-855; :2118-2153 |
| Deferral behind streaming output | Approval events are queued while an answer stream is being written, then flushed in order | Automatic | :828-851 |
| Terminal title / status while blocked | Overlay marks terminal title as "requires action"; program status kind is Permission or Question | Automatic | :126-136; :646-648 |
| Desktop notification on approval | Notifies with command / network host / changed paths | Automatic | :284-293; :336-339 |
| Customizable approval keys | Approval actions are remappable (`approval.approve`, `approval.approve_for_session`, `approval.approve_for_prefix`,...) | `/keymap`; TUI keymap config | :2460-2471; :312-316 |
| Debug test prompt | Injects a fake patch approval (debug builds only) | `/test-approval` | :83-83; :329-329; :631-661 |

## 2. Transcript trace lines after a decision

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Command decision trace | `✔ You approved codex to run <cmd> this time` / `... every time this session` / `... to always run commands that start with <prefix>`; `✗ You did not approve codex to run <cmd>`; `✗ You canceled the request to run <cmd>`. Snippet is first line, max 80 graphemes | After exec decision (current thread only) | :6-18; :46-265; :390-427 |
| Network decision trace | `✔ You approved codex network access to <target> this time`; persisted allow/deny variants ("persisted", "and saved that rule") | After network decision | :75-84; :131-159 |
| Permissions decision trace | Plain line: "You granted additional permissions", "... for this session", "... with strict auto review", or "You did not grant additional permissions" | After permissions decision | :453-466 |
| Patch decision trace | Overlay inserts no decision cell for patch approvals; the patch event cell is added when apply begins | n/a | :479-489; :11-13 |
| Elicitation decision trace | No transcript cell inserted by the overlay | n/a | :491-512 |

## 3. Approval policies, sandbox modes, CLI flags, config keys

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `AskForApproval` variants | `untrusted` (internal, for untrusted projects), `on-request` (default), `granular`, `never` | `approval_policy` config key | :1205-1228; :204-206 |
| `on-failure` | Not a separate policy: serde alias of `on-request` | `approval_policy = "on-failure"` | :1212-1215 |
| Granular policy fields | `sandbox_approval`, `rules`, `skill_approval`, `request_permissions`, `mcp_elicitations`; `false` auto-rejects that category | `approval_policy` granular table | :1217-1246 |
| `untrusted` rejected in config | Explicit `approval_policy = "untrusted"` returns a config error; policy is only derived from project trust | config | :4126-4144 |
| Default policy from project trust | Trusted project gives `on-request`; untrusted project gives `untrusted`; otherwise enum default | `projects."<path>".trust_level` | :4132-4144; :81-84 |
| `-a/--ask-for-approval` | CLI accepts only `on-request` and `never` | `-a`, `--ask-for-approval` | :69-71; :7-25 |
| Sandbox modes | `read-only` (default), `workspace-write`, `danger-full-access` | `sandbox_mode` config; `-s/--sandbox` | :104-114; :38-41; :11-27 |
| `SandboxPolicy` incl. external sandbox | Adds `external-sandbox` (full disk, network per setting) and `workspace-write` options: `writable_roots`, `network_access`, `exclude_tmpdir_env_var`, `exclude_slash_tmp` | `sandbox_workspace_write` config table | :1292-1340; :244-245; :1813-1825 |
| Named permission profiles | `default_permissions` selects a profile; names starting with `:` are built-in; others come from `[permissions]` | `default_permissions`, `[permissions]` | :247-254 |
| `--dangerously-bypass-approvals-and-sandbox` / `--yolo` | Forces `approval_policy=never` + `danger-full-access`; conflicts with `-a` | flag (alias `--yolo`) | :52-59; :2156-2165; :148-153 |
| `--approve-for-me` / `--not-so-yolo` | Sets `approvals_reviewer="auto_review"`, `approval_policy="on-request"`, `sandbox_mode="workspace-write"`; conflicts with `-s`, `--yolo`, `-a` | flag (hidden alias `--not-so-yolo`) | :43-50; :80-93; :152-152 |
| `--full-auto` | Not present: grep for `full-auto`/`full_auto` in `cli/src`,, `utils/cli/src` returned no hits | n/a | :9-77 |
| `--add-dir` | Extra writable directories; ignored with a warning when effective permissions do not allow extra writable roots | `--add-dir <DIR>` | :74-76; :7-42 |
| `--dangerously-bypass-hook-trust` | Runs hooks without persisted hook trust | flag | :61-64 |
| Resume keeps saved permissions unless overridden | Tracks whether approval policy, reviewer, profile, workspace roots were set by flags or session overrides | resume / fork | :8-44 |
| Execpolicy amendments | "Don't ask again for commands that start with" appends `prefix_rule(pattern=..., decision="allow")`; rule decisions are `allow`, `prompt`, `prompt-user`, `forbidden` | `p` in exec prompt | :65-79; :9-19 |
| `codex execpolicy` / `codex sandbox` subcommands | CLI subcommands exist (`execpolicy check`, `sandbox`) | CLI | :199-206; :522-522 |

## 4. `/permissions` popup and mode display

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `/permissions` | "choose what Codex is allowed to do"; usable during a running task; holds queued prompts while opening | `/permissions` | :19-19; :150-150; :286-286; :415-420 |
| Built-in presets | `read-only` "Read Only" (on-request + read-only profile); `auto` "Default" (on-request + workspace profile); `full-access` "Full Access" (never + sandbox disabled) | preset source | :28-61 |
| Popup rows (server profile catalog) | Order: "Ask for approval", "Approve for me" (if `guardian_approval` enabled), "Full Access", "Read Only", then custom configured profiles. Title "Update Model Permissions" | `/permissions` once a thread exists | :148-255; :19-34 |
| Popup rows (legacy path) | Before a thread exists: presets list; "Read Only" row is included only on Windows | `/permissions` pre-session | :36-182 |
| Row labels and descriptions | "Ask for approval", "Approve for me" ("Only ask for actions detected as potentially unsafe"); preset descriptions rewritten for the picker | n/a | :479-481; :8-19 |
| Disabled rows | Rows show a disabled reason when requirements forbid the policy/reviewer/profile | managed requirements | :84-95; :309-313 |
| Full access confirmation | "Enable full access?" with red caution text; options "Yes, continue anyway" ("Apply full access for this session") and "Cancel" (returns to permissions popup). Stronger copy for cyber-specialty models | Selecting Full Access | :340-365; :425-516 |
| "Don't ask again" for full access | Not offered: confirmation has only two rows. `notices.hide_full_access_warning` exists in config types, but grep found no use under | n/a | :494-509; :1135-1135 |
| Apply + confirmation message | Sends turn-context override and inserts "Permissions updated to {label}" | Selecting a row | :268-300; :282-282 |
| Reviewer persistence | Changing reviewer writes `approvals_reviewer` to config | Selecting Ask / Approve for me | :3289-3312 |
| Approval policy persistence | Unverified: handler seen only updating in-memory config; did not read the rest of the handler | n/a | :3219-3232 |
| Inline form | `/permissions <profile-id> [--approval-policy=<policy>] [--reviewer=user or auto_review]`; pseudo ids `:ask-for-approval`, `:approve-for-me` | `/permissions <args>` | :33-62; :53-74; :826-836 |
| Permission-mode cycling shortcuts | Cycle Read Only / Ask for approval / Approve for me (never Full Access); unbound by default; "No other permission modes are available." | `chat.next_permission_mode`, `chat.previous_permission_mode` (no default key) | :6-146; :1951-1952 |
| Concurrent change guard | "Wait for permissions to update before changing permissions." | n/a | :386-398 |
| Mode shown in status line | Optional status-line items `Permissions` ("Read Only", "Workspace", "Full Access", "Custom permissions", or profile id) and `ApprovalMode` ("Ask for approval", "Approve for me", or raw policy). Not in the default item set | `/statusline` | :1255-1296; :96-100; :200-201; :483-483 |
| Mode shown in `/status` | Status card has `Permissions` and `Collaboration mode` rows | `/status` | :862-862; :876-876 |
| Project trust prompt | "Trust this folder?..." with "Trust and continue" / "Quit" (or "Open restricted" variants); untrusted folders keep config, hooks and exec policies disabled; trust applies to Git repo root | Startup onboarding | :61-98; :144-149 |

## 5. Auto-review ("Approve for me" / guardian reviewer)

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Approvals reviewer | Routes escalated approvals to `user` (default) or `auto_review` (alias `guardian_subagent`): a prompted subagent that applies a risk-based decision | `approvals_reviewer` config; `--approve-for-me`; `/permissions` | :177-190; :208-215 |
| Feature gate | `Feature::GuardianApproval`, key `guardian_approval`, stage Stable, default enabled. `GuardianV2`/`GuardianV3` and others are UnderDevelopment, default off | `[features]` | :2215-2220; :2293-2310 |
| Auto-review policy config | `[auto_review]`: `timeout_ms` (default 90,000), `circuit_break_action`, `policy` (extra instructions) | `auto_review` table | :601-611 |
| In-progress status | Status header "Reviewing approval request" or "Reviewing N approval requests", with action detail; parallel reviews aggregated | Automatic | :99-125; :99-101 |
| Approved outcome | Silent: only footer status is cleared | Automatic | :154-157 |
| Denied outcome | Transcript: `✗ Request denied for codex to run <cmd>`, or "... to apply a patch touching...", "... to call MCP tool...", "... to access <target>" | Automatic | :206-253; :171-177; :282-312 |
| Timed-out outcome | Transcript: `✗ Review timed out before codex could run <cmd>` and variants | Automatic | :159-204; :202-229; :314-344 |
| Actor label | Guardian decisions are attributed to "Auto-reviewer" | n/a | :267-280 |
| `/approve` | "approve one retry of a recent auto-review denial": searchable list (Action / Rationale columns) of up to 10 recent denials; selecting records approval for one retry, which still goes through auto-review | `/approve` | :25-26; :155-155; :184-266; :7-37 |
| Strict auto review grant | Permissions prompt option grants for the turn with strict auto review | `r` in permissions prompt | :449-452; :1090-1096 |
| Cyber model default | Warning "Cyber models default to \"Approve for me\" for safety reasons."; requirements can force auto-review per model | Automatic | :3100-3104; :36-49 |

## 6. Sandbox setup prompts and related notices

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Windows sandbox enable prompt | Options "Set up default sandbox (requires Administrator permissions)" and "Use non-admin sandbox (higher risk if prompt injected)" | Selecting Ask for approval on Windows without sandbox | :16-131; :366-383 |
| Windows fallback prompt | "Couldn't set up your sandbox with Administrator permissions"; retry or use non-admin sandbox | After failed elevated setup | :141-265 |
| Windows setup status | "Setting up sandbox..." / "Input disabled until setup completes." | During setup | :294-308 |
| `/setup-default-sandbox` | "set up elevated agent sandbox"; Windows only, only in degraded (non-admin) mode | `/setup-default-sandbox` | :22-23; :153-153; :427-474 |
| Windows sandbox feature flags | `experimental_windows_sandbox` and `elevated_windows_sandbox`: stage Removed; `windows_sandbox_service`: UnderDevelopment, default off | `[features]` | :1607-1624 |
| Linux bubblewrap warning | Startup warning cell when system bwrap is a concern for the effective profile (message text not read) | Automatic at startup | :103-114 |
| Linux sandbox feature flag | `use_linux_sandbox_bwrap`: stage Removed | `[features]` | :1589-1594 |
| Security setup notice | Account-security reminder for ChatGPT-authenticated CLI; unrelated to sandboxing | Server-driven banner | :1-3; :1-2 |
| Safety recourse | Renders content-safety block explanations (bio / cyber domains); unrelated to approvals | Server metadata | :1-1; :53-98 |
| Related under-development flags | `exec_permission_approvals` and `request_permissions_tool`: UnderDevelopment, default off; `network_proxy`: Experimental; `tool_call_mcp_elicitation`: Stable, default on | `[features]`, `/experimental` | :1565-1570; :1583-1588; :1673-1679; :2371-2376 |

## 7. `request_user_input` and async questions

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Question overlay | Each question: pick one option and/or add notes; freeform-only questions allowed; last question submits all | `request_user_input` tool | :1-8 |
| Mode gating | Tool allowed in Plan mode only; `default_mode_request_user_input` is UnderDevelopment, default off | Collaboration mode | :700-702; :2191-2196 |
| Progress header | "Question i/N (k unanswered)" | n/a | :327-339 |
| "Other" option | When `is_other` and options exist, appends "None of the above" with notes hint | n/a | :65-66; :741-759 |
| Notes / free text | Placeholders "Add notes", "Type your answer (optional)"; secret questions render masked with `*` | `Tab` to add notes; typing jumps to notes | :58-62; :391-401 |
| Keys | Up/Down or k/j move option; Space select; digits select-and-advance; Enter submit/advance; Left/Right or h/l, Ctrl+P/Ctrl+N, PageUp/PageDown change question; Tab toggles notes; Esc clears notes; interrupt key interrupts turn | keys | :1203-1378 |
| Footer tips | "tab to add notes", "to submit answer" / "to submit all", "←/→ to navigate questions", "to interrupt" | n/a | :584-645 |
| Unanswered confirmation | "Submit with unanswered questions?" with "Proceed" / "Go back" | Submitting with gaps | :67-72; :971-979 |
| Auto-resolution | Non-blocking requests: 60 s hidden grace, then 60 s visible countdown "auto-resolves in...", then empty answer submitted | `is_blocking = false` | :73-74; :270-290; :314-324 |
| Queueing | Further requests are queued inside the open overlay | n/a | :1519-1525 |
| Transcript trace | "• Questions k/N answered" (+ "(interrupted)"), per-question answers, "(unanswered)" | After submit | :8-56; :907-908 |
| Notification | "Question requested" / "N questions requested" | Automatic | :458-474 |
| Async questions (inline) | Separate inline editor for questions attached to agent messages; arrival never steals focus; "Other (write an answer)"; skip key | `Ctrl+]` skip (`chat.skip_question`) | :1-3; :251-251; :161-161; :1955-1955 |
| Async reply display | Replies shown as "> question" + answer | n/a | :45-50 |

## 8. Plan mode and collaboration modes

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| Mode kinds | Only `Plan` and `Default`; `code`, `pair_programming`, `execute`, `custom` are serde aliases of `Default` | n/a | :674-698 |
| Feature gate | `collaboration_modes` stage Removed (default true); TUI `collaboration_modes_enabled` always returns true | n/a | :2365-2370; :462-464 |
| Mode discovery | Presets come from server `collaborationMode/list` (2 s timeout); missing discovery adds no presets | Startup | :1-1; :70-103 |
| `/plan` | "switch to Plan mode"; not available while a task runs; "Plan mode unavailable right now." if no preset | `/plan` | :44-44; :144-144; :274-274; :87-105 |
| `/plan <prompt>` | Switches to Plan mode and submits the prompt in the same step | `/plan <text>` | :986-1030 |
| Shift+Tab cycling | Cycles Plan / Default in preset order; only when no task is running and no popup is open; reserved (not remappable) binding | `Shift+Tab` | :352-366; :2969-2972; :744-756; :44-59 |
| Mode indicator | Footer shows magenta "Plan mode (shift+tab to cycle)"; Default mode shows no indicator | Automatic | :135-160; :681-689 |
| What Plan mode changes | Prompt template: non-mutating exploration only, prefer `request_user_input`, final plan wrapped in `<proposed_plan>`; `update_plan` errors in Plan mode | Mode template | :7-19; :96-108 |
| Plan-mode model/effort | Mode switch can change model/effort and prints "Model changed to... for Plan mode."; `plan_mode_reasoning_effort` overrides Plan effort | `plan_mode_reasoning_effort` config | :767-803; :415-415; :175-189 |
| Proposed plan rendering | "• Proposed Plan" cell with styled markdown body; streamed, then consolidated into one source-backed cell | `<proposed_plan>` in reply | :144-179; :1460-1465 |
| Plan acceptance prompt | After a Plan-mode turn that produced a plan: "Implement this plan?" with "Yes, implement this plan" (switch to Default, sends "Implement the plan."), "Yes, clear context and implement" (fresh thread; shows current context usage), "No, stay in Plan mode" | Automatic at turn end | :9-15; :22-106; :248-288; :841-844 |
| Prompt suppression | Not shown with queued follow-ups, open popups, or a pending rate-limit prompt | n/a | :252-270 |
| `update_plan` checklist cell | "• Updated Plan · k/N complete" with ✔ / □ steps (distinct from Plan mode) | `update_plan` tool | :235-345 |

## 9. `/model`, reasoning effort, service tiers, migration, nudges

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `/model` | "choose what model and reasoning effort to use"; available during a running task | `/model` | :15-15; :138-138; :283-283; :375-378 |
| Model list source | Cached catalog shown immediately, then refreshed from app-server (`FetchModels`); "Loading models…" when empty | n/a | :17-55; :2737-2741; :29-29 |
| First step: quick auto modes | "Select Model": `codex-auto-fast/balanced/thorough` presets plus "All models" row; skipped when no auto presets | `/model` | :108-226; :228-237 |
| Second step: reasoning level | "Select Reasoning Level for {model}"; levels from the model's `supported_reasoning_efforts`; default marked "(default)"; skipped if only one choice | After picking a model | :516-689 |
| Effort labels | None, Minimal, Low, Medium, High, Extra high, Max, Ultra, Persistent, custom | n/a | :764-777 |
| Advanced reasoning | "More reasoning…" opens Max / Ultra picker ("Advanced Reasoning", "⚠ Consumes usage limits faster"); Ultra warns about multi-agent concurrency | Reasoning popup | :691-755; :786-808 |
| Rate-limit warning on high effort | "⚠ {effort} reasoning effort can quickly consume Plus plan rate limits" for certain model prefixes | Reasoning popup | :535-541 |
| Persistence: default vs session | Enter saves as default (`model`, `model_reasoning_effort` written to config; "Model changed to..."); `s` applies for this session only ("... for this session only") | `Enter` / `s` in picker | :57-104; :22-87; :248-270; :87-104 |
| Inline form | `/model [<model>] [--reasoning=<level>] [--speed=<tier>]`; applies session-only; speed accepts `standard`, `flex`, or a model tier | `/model <args>` | :25-37; :80-116; :151-183 |
| Reasoning shortcuts | Step effort down/up through the model's advertised levels without persisting; never steps into Ultra; in Plan mode adjusts the Plan override | `Alt+,` / `Shift+Down` and `Alt+.` / `Shift+Up` | :1943-1950; :55-150 |
| Plan-mode reasoning scope prompt | In Plan mode, changing effort asks "Apply reasoning change": "Apply to Plan mode override" or "Apply to global default and Plan mode override" | Model picker in Plan mode | :175-177; :369-388; :3368-3394 |
| Custom base URL warning | Red warning when OpenAI base URL is overridden | Model picker header | :81-87 |
| Mid-turn behaviour | Picker opens during a task; cloud sessions show "Accepted for future turns:...". Exact application point for local sessions Unverified (not traced) | n/a | :64-74 |
| Service tiers / fast mode | Model `service_tiers` become dynamic slash commands (lower-cased tier name) that toggle the tier and persist `service_tier`; `fast_mode` and `ultrafast_mode` features Stable, default on | tier slash command; `chat.toggle_fast_mode` (unbound) | :1-159; :13-24; :106-123; :2413-2424; :1932-1932 |
| Model migration prompt | Full-screen prompt with "Try new model" / "Use existing model"; keys Up/Down/k/j, 1/2, Enter/Esc confirm, Ctrl+C/Ctrl+D exit; acknowledgement recorded in `notices.model_migrations` | Startup when model has an upgrade | :34-64; :323-340; :398-401; :3395-3400; :1143-1149 |
| Migration fallback mapping | Retired slugs mapped to replacements even when absent from the catalog; acceptance updates and persists model + default effort | Startup | :116-150; :219-244 |
| Rate-limit model nudge | At 90 % usage: "Approaching rate limits" with "Switch to {model}", "Keep current model", "Keep current model (never show again)" (persists `notices.hide_rate_limit_model_nudge`) | Automatic | :15-16; :409-419; :558-632; :1141-1141 |
| Reserve model restriction | While on Reserve, model arguments are rejected: "Use /model to adjust effort." | n/a | :123-128 |

## 10. Profiles and providers

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `--profile` (v2) | Layers `$CODEX_HOME/<name>.config.toml` on top of base user config | `-p`, `--profile <name>` | :34-36; :2081-2108 |
| Legacy `profile = "x"` | Rejected: "legacy `profile =...` config is no longer supported; use `--profile...`". `profile` / `profiles` keys still exist in the TOML struct | config | :3668-3668; :373-378 |
| `-m/--model` | Sets model for the session | `-m`, `--model` | :21-23 |
| `--oss` / `--local-provider` | Use a local open-source provider (`lmstudio` or `ollama`); also `oss_provider` config | `--oss`, `--local-provider`, `oss_provider` | :25-32; :587-587 |
| OSS provider picker | Auto-selects when exactly one of LM Studio / Ollama is running; otherwise full-screen "Select an open-source provider" (keys `l`, `o`, 1/2, arrows, Enter, Esc) | `--oss` with no resolved provider | :68-76; :144-177; :213-219; :300-320; :436-468 |
| Built-in provider ids | `openai`, `amazon-bedrock`, `amazon-bedrock-runtime`, `gcp`, `ollama`, `lmstudio` | `model_provider` config | :86-93; :755-756; :186-186 |
| Custom providers | `[model_providers.<id>]` with `name`, `base_url`, `env_key`, `auth`, `wire_api`, `query_params`, `http_headers`, retry/timeouts, etc. | `model_providers` config | :151-220; :343-343 |
| `wire_api` values | Only `responses`; `chat` is rejected with a removal error; legacy `ollama-chat` provider removed | `wire_api` | :112-123; :134-146 |
| Provider settings panel | "Model providers" list with details, "Edit configuration", "Create a custom provider or gateway"; choice is "Default for new chats" (running threads untouched) | `/config` then Model providers | :1-1; :37-37; :265-278; :340-343; :30-35 |
| Cloud provider setup wizards | Bedrock wizard feature Stable default on; GCP wizard feature Stable default off | Onboarding; `[features]` | :2384-2393; :1-1; :1-2 |

## 11. `/review`

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `/review` | "review my current changes and find issues"; blocked while a turn is pending/running or follow-ups are queued | `/review` | :31-31; :103-103; :147-154; :364-369 |
| Presets popup | "Select a review preset": "Review against a base branch (PR Style)", "Review uncommitted changes", "Review a commit", "Custom review instructions" | `/review` | :15-69 |
| Base branch picker | Searchable list of local branches; subtitle "Current branch:..." | Preset 1 | :71-102 |
| Commit picker | Searchable list of up to 100 recent commits (subject + sha search) | Preset 3 | :104-138 |
| Custom instructions | Text prompt "Custom review instructions" / "Type instructions and press Enter" | Preset 4; or `/review <instructions>` | :140-158; :1155-1159 |
| Review targets | `UncommittedChanges`, `BaseBranch`, `Commit`, `Custom` | protocol | :3927-3949 |
| Review mode banner | Accent line ">> Code review started: {hint} <<"; task marked running; token info saved | Entering review | :1337-1351; :346-351 |
| Exiting review | "<< Code review finished >>"; pre-review token info restored | Review item completed | :1353-1363; :95-104 |
| Restrictions during review | Steering unsupported: "Steer messages aren't supported during /review. Press Ctrl+C now to cancel the review."; commands not available during a task are blocked | `Ctrl+C` cancels | :319-331; :156-162 |
| Review model / CLI | `review_model` config key; `codex review` subcommand exists | config; CLI | :183-183; :161-161 |

## 12. `/goal`

| Feature | What it does | How invoked (key / command / flag / config key) | Evidence |
|---|---|---|---|
| `/goal` | "set or view the goal for a long-running task"; available during a task; gated by `Feature::Goals` (Stable, default on) | `/goal` | :46-46; :146-146; :303-303; :2317-2322 |
| Usage | "Usage: /goal [<objective>, clear, edit, pause, resume]" (pipe-separated in source) | `/goal...` | :5-5; :39-39 |
| Bare `/goal` | Shows summary: Status, Objective, Time used, Tokens used, optional Token budget, command hints | `/goal` | :385-399; :85-120 |
| Set objective | Sets goal Active; if a goal exists asks "Replace goal?" ("Replace current goal" / "Cancel"); confirmation "Goal {status}" + usage summary | `/goal <objective>` | :1031-1136; :196-219; :304-328 |
| Control subcommands | `clear`, `edit` (text prompt "Edit goal"), `pause`, `resume` | `/goal clear`, `/goal edit`, `/goal pause`, `/goal resume` | :1038-1085; :13-37 |
| Statuses | active, paused, stalled (Blocked), usage limited, limited by budget, complete | n/a | :33-42; :859-866 |
| Footer status indicator | Magenta "Pursuing goal (usage)", "Goal paused (/goal resume)", "Goal stalled (/goal resume)", "Goal hit usage limits (/goal resume)", "Goal unmet (...)", "Goal achieved (...)"; usage is tokens/budget or elapsed time; hidden while Plan indicator is shown | Automatic | :553-584; :45-104; :691-701 |
| Pause on interrupt | Interrupting a running goal turn sets the goal to Paused | `Esc` interrupt | :339-342; :821-832 |
| Resume prompt after thread resume | "Resume paused goal?" with "Resume goal" ("Mark it active and continue when idle") / "Leave paused" | Resuming a thread with a paused/stalled goal | :54-86; :39-72 |
| Large objectives | Objective limit 4,000 chars; oversized text and images are materialized as a goal file the agent is told to read | n/a | :4562-4570; :1-22 |
| Continuation engine | Unverified: TUI only sets status via app-server; auto-continue logic lives outside the TUI and was not read | n/a | :232-260 |

## Notes / surprises

- No `--full-auto` flag in this version. Its place is taken by `--approve-for-me` (hidden alias `--not-so-yolo`), which routes approvals to the auto-reviewer in a workspace-write sandbox.
- `-a/--ask-for-approval` accepts only `on-request` and `never`. `untrusted` is internal (derived from project trust) and an explicit config value is rejected. `on-failure` is only a serde alias of `on-request`.
- The file-change approval modal shows description and destination paths, not the diff. The diff is one keypress away (`Ctrl+A` fullscreen `P A T C H`).
- Exec approval header has no cwd line; the request struct carries no cwd.
- `Esc` in the approval modal cancels the current request and clears every queued approval, not just the current one.
- Approval modal is delayed until the composer has been idle for 1 s, to avoid stray keystrokes answering a prompt.
- Patch and MCP-elicitation decisions leave no decision trace line; exec, network and permissions decisions do.
- Full-access confirmation has no "don't ask again" row, although `notices.hide_full_access_warning` still exists in config types.
- `/permissions` has two code paths: a legacy preset list (pre-session; "Read Only" shown only on Windows) and a server-discovered permission-profile catalog.
- Permission-mode cycling shortcuts exist but have no default key binding. Shift+Tab is reserved for collaboration mode (Plan / Default) only.
- Only two collaboration modes remain; `code`, `pair_programming`, `execute`, `custom` deserialize to `Default`. The `collaboration_modes` feature flag is stage Removed and the TUI treats modes as always enabled.
- `request_user_input` is Plan-mode-only by default and can auto-resolve with an empty answer after 60 s + 60 s when non-blocking. A second, separate inline "async questions" surface exists.
- Model picker: Enter saves a default, `s` applies session-only; inline `/model <args>` is always session-only. Reasoning shortcuts never persist and refuse to step into Ultra.
- `wire_api = "chat"` is rejected; only `responses` is supported. Legacy `profile = "x"` config is rejected in favour of `--profile` with `<name>.config.toml`.
- There is no built-in `/fast` or `/approvals` command in the enum; service tiers appear as dynamic slash commands generated from the model's tier list.
- `/approve` does not open a generic approval list; it re-authorizes one retry of a recent auto-review denial (max 10 kept), and the retry is still auto-reviewed.
- Source contains unreleased-looking model names (`gpt-6-sol`, `gpt-6-luna`, `gpt-reserve`) and internal codenames (Astra, Luna Reserve, Daybreak) in model-picker code.

## NOT COVERED

The study was stopped before these items from the brief were read or fully traced:

- How `/review` output (findings) is rendered in the transcript; only the start/finish banners were verified.
- Which approval option is highlighted by default (initial list index in `ListSelectionView` not read).
- Exact mid-turn behaviour of a model/effort change for local (non-cloud) sessions.
- Whether an approval-policy change from `/permissions` is persisted to config (handler read only partially); persistence of permission-profile selection in `:163-300`.
- Goal continuation/auto-resume engine (server side) and token-budget setting UI.
- `app_server_approval_conversions.rs`, `service_tier_resolution.rs`, `chatwidget/settings.rs` beyond collaboration-mode parts, `chatwidget/model_popup_state.rs`, `chatwidget/luna_reserve_model.rs`.
- Provider editor field list and validation (, `fields.rs`, `write.rs`, `rpc.rs`); onboarding flows `bedrock.rs`, `gcp.rs`, `gateway.rs`, `gateway_login.rs` beyond their header comments.
- Windows sandbox prompt details beyond option labels (`windows_sandbox.rs` requirements logic, elevated setup flow); Linux bwrap warning message text.
- Granular approval policy: any TUI surface for editing it; custom `[permissions]` profile schema.
- Execpolicy rule file location and `codex execpolicy check` behaviour (only the amend API and decision enum were read).
- MCP tool-suggestion elicitation (connector install) and user-verification prompt flows.
- `bottom_pane/custom_prompt_view.rs` key handling; `/experimental` popup contents; `/presets` (quick dials) interplay with model selection.
- Footer rendering path for status-line permission/approval items (only the value helpers were verified).
