# Where agt knowingly differs from Claude Code

Parity is the default: `claude-code-parity/docs/tui/traceability.json` is the
contract, and a row marked `done` is meant to behave the way the Claude Code
capture next to it behaves. This file records the handful of places where agt
**cannot or does not** match — where a row is `n.a.`, or where a name is carried
for compatibility while the behaviour underneath is deliberately different.

Every entry states three things: what Claude Code does, what agt does, and why.
If an entry stops being true, delete it — a stale justification is worse than
none, because it tells a reader to trust a gap that has been closed.

## Permission modes

### `auto` mode: the name is Claude Code's, the decision is not

**Claude Code.** `auto` is the hub's default permission mode. Each tool call is
shown to a *classifier* — a remote service — which judges whether the action is
safe. A call it judges safe runs silently; one it flags comes back to the human
as an ordinary approval prompt. If the classifier cannot be reached, the mode
degrades: the session refuses work it cannot check and says so
(`Auto mode can't check actions in this session`), rather than silently falling
back to asking. Its footer pill reads:

```
⏵⏵ auto mode on (shift+tab to cycle)
```

**agt.** `auto` exists as a *name* and renders exactly that pill, and Shift+Tab
cycles through it in Claude Code's measured order
(`auto → manual → accept edits → plan → auto`). But there is **no classifier**,
and therefore **no judgment**: `auto` behaves exactly like
`bypassPermissions` — every mutating call runs without asking, the protected-path
guard aside. Nothing is inspected, nothing is escalated, nothing degrades.

**Why.** The classifier is a remote, account-scoped service. agt's ground rules
are that the daemon is the only source of truth and that it works offline
(`ARCH-01`, `PERM-10`, `STANCE-12`): a permission decision that depends on a
network round-trip would make the answer to "may this run?" depend on something
outside the machine. Impersonating the classification locally would be worse than
not having it — a user who reads `auto mode on` would reasonably believe
something is checking, and nothing would be.

**What this means in practice.** Do not read agt's `auto` as a safety feature.
If you want approval prompts, use `manual` (the default). If you want agt to ask
before edits but not before reads, use `manual` with grants. `auto` is for a
session that must not stop and is expected to be watched.

The tests that pin this are
`tests/integration/test_daemon_parity_modes.py::test_auto_behaves_like_bypass`
and `tests/tui/test_footer_claude_code.py::test_auto_mode_draws_the_capture_s_footer`.

## Related rows

* `PERM-10` — `auto` used to be `n.a.` on the grounds that there was no
  classifier and so no auto mode. It is now implemented as the bypass-equivalent
  described above, and the row records that adaptation rather than the absence.
* `PERM-09` — Claude Code's shell prompt offers `Yes, and switch to auto mode`.
  agt does **not** draw that row: an option promising a classifier decision
  that never runs is worse than a missing one. `auto` stays reachable with
  Shift+Tab (`tests/tui/test_permission_actions.py::test_no_option_offers_auto_mode`).

## Leaving the session

### Exiting never offers to stop the work

**Claude Code.** Ctrl+C twice (or Ctrl+D twice, or `/exit`) on a session with
background shells, monitors or agents can open a choice: `Exit and stop tasks` /
`Move to background and exit` / `Stay` (`STANCE-02`, capture `cc/12`).

**agt.** There is no such dialog. Exit always detaches: the daemon keeps the
session, its turns, its shells, monitors and agents, and the TUI prints one line
naming the way back (`Resume this session with: agt --resume <id>`, with
`(still running)` while a turn is active).

**Why.** The work belongs to the daemon, not to the client that happens to be
attached: killing it on exit would make closing a terminal the one way to lose a
running agent, and agt's whole multi-client model says a session outlives every
client. A dialog whose only destructive option exists for the reference's
single-client case would add a way to lose work that agt does not need.

## Rendering

### One interactive renderer, plus a linear mode

**Claude Code.** Ships a classic inline renderer (output stays in the terminal's
scrollback) and a fullscreen alternate-screen renderer, selectable with
`/tui`.

**agt.** Has one interactive renderer, Textual fullscreen on the alternate
screen, plus a separate append-only linear mode for screen readers,
`TERM=dumb` and non-TTY output. There is no classic interactive renderer.

**Why.** Classic duplicates the transcript in scrollback on every resize and
reprint (the reason Claude Code itself made fullscreen the default), and agt's
transcript is daemon-owned and rebuilt, not appended. Linear mode covers the
cases classic exists for without a second layout engine to keep in sync
(`STANCE-15`, `TERM-02`).

## Instruction files

### Files outside the project: the same rule, a few details of agt

**The rule (both).** An `@import` in a project's instruction files (project,
local, rules) that leads outside the working directory, `@~/...` included, and a
link in a rules directory that does, load only after you approve them for that
project. agt asks once, when an interactive session opens; declining is
remembered. Without a terminal (`-p`, subagents, IPC clients) nothing is asked:
unapproved files are left out, `instructions.list` names them in `diagnostics`
and `-p` names them on stderr. Your own files (`~/.config/agt`,
`~/.claude/rules`) and their imports are not asked about. Network paths (`/net`,
`/Network`, `//server`) are never looked up. `/memory external` in agt asks
again.

**Project memory (agt).** `.agt/memory` belongs to the repository, so a link
there (the folder, `.agt` or a note) that leads outside follows the same rule
and the same answer. The answer is about reading: agt never writes a note, or an
agent's worktree, through a link that leaves the project.

**Links that are not checked (both).** A top-level instruction file that is
itself a link loads wherever it leads (except to the network), and linked skill
folders are followed. Claude Code's documentation says nothing about linked
agent definitions and prompt templates; agt follows them.

**agt only.** Rules have no `paths` field in agt, so a linked rule that has one
loads like any other once approved; Claude Code would leave it out. An `@import`
counts only on a line of its own.

## Subagents

### The tools of a subagent

**The rule (both).** `tools` in a definition is the whole list of what the agent
may use, `disallowedTools` is taken from it, and without `tools` the agent has
its parent's. A comma string, `[a, b]` and a `- a` list are the same. `*` is every
tool, `mcp__server` and `mcp__server__*` are those of a server, `Agent` is agt's
`Task`. `disallowedTools: Bash(rm *)` takes away all of `Bash`.

**agt.**

- Only whole tools can be given. `Bash(git *)` or `Agent(worker)` in `tools` gives
  nothing, and `agents.definitions` says so in `diagnostics`, as it does for a
  name that agt does not have.
- An empty `tools:` is no tools.
- The definition is read when the agent starts. Changing the file changes the next
  agent, not a running one, because an agent can often write to that file itself.
- An agent has at most the tools of the one that started it.
- `disallowedTools: Bash` takes `Monitor` too, which runs shell commands.
- `Task` accepts `general-purpose`, `Explore` and `Plan` without a definition, all
  with the parent's tools; Claude Code's `Explore` and `Plan` cannot edit. It does
  not use the definition's `model`; `agent.spawn` does.

**Why.** A limit that is not enforced must not look like one, and a limit that the
agent can rewrite is none.

## Queued prompts

### The queue hint is not retired after three uses

**Claude Code.** Shows `⎿ Queued · ctrl+x ctrl+s to send now` under a queued
prompt for the first few uses, then stops drawing it.

**agt.** Always shows it.

**Why.** The hint is the only place the two keys are named; retiring it leaves
a queued prompt with no visible way to edit or send it. `COMP-28` records the
adaptation, and the opt-in variants `COMP-36` (selection) and `COMP-37` (Enter
sends the queue) are not built.
