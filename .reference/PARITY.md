# OpenCode → agt feature parity plan

Source of truth: the **real OpenCode 2.4.3 TUI**, driven in tmux on 2025-12-04.
Raw captures are in `.reference/` (`oc-commands.txt` lists all 52 slash commands
enumerated by prefix-scanning the live slash menu).

Goal: **100 % feature parity** with OpenCode's TUI in agt.

Legend for **Status**
- `todo` — not started
- `wip` — someone is working on it now (see Owner)
- `done` — implemented, tested, committed
- `n/a` — genuinely not applicable to agt; the row still must be *answered*
  (a command that says so honestly) rather than silently dropped

Legend for **Backing**
- `real` — backed by agt's runtime (SQLite, IPC, git, subprocess supervisor)
- `report` — no backend exists; the command reports state honestly, never fakes it

---

## A. Chrome / layout (must look like OpenCode)

| # | Feature | OpenCode evidence | Status | Owner |
|---|---------|-------------------|--------|-------|
| A1 | Composer delimited by heavy `┃` bars, no full box border | `oc-conv2.txt` | done | chrome |
| A2 | Composer bottom edge `╹▀▀▀▀…` | `oc-conv2.txt` | done | chrome |
| A3 | Metadata line under prompt: `<mode> · <model> · <effort>` | `oc-conv2.txt` | done | chrome |
| A4 | Footer: left cwd, right hints (`shift+tab agents  ctrl+p commands`) | all captures | done | chrome |
| A5 | Version number bottom-right | all captures | done | chrome |
| A6 | Empty state: centered ASCII wordmark + hint | `oc-home.txt` | done | chrome |
| A7 | User messages echoed inside the same `┃` bars | `oc-conv2.txt` | done | chrome |
| A8 | Assistant metadata footer (`Build · model · 22.8s · 123.8 tok/s`) | `oc-conv2.txt` | done | chrome |
| A9 | Collapsed tool-run summary (`+ 6 commands, 7 thoughts`) | `oc-conv2.txt` | done | chrome |
| A10 | Running state: spinner, `esc interrupt`, 8-cell meter | `oc-running.txt` | done | chrome |
| A11 | Session title bar at top (` Title    +`) | `oc-conv2.txt` | done | chrome |
| A12 | Slash menu floats above composer in a `┃…┃` box | `oc-slash.txt` | done | chrome |
| A13 | Command palette: title + right-aligned `esc`, grouped sections | `oc-command-palette.txt` | done | chrome |

## B. Slash commands (all 52)

| # | Command | OpenCode description | Backing | Status | Owner |
|---|---------|----------------------|---------|--------|-------|
| B1 | `/agents` | Switch agent | real | done | commands |
| B2 | `/auth` | Connect an integration | report | done | parity |
| B3 | `/automation` | create/list/pause/resume/delete project automations | report | done | parity |
| B4 | `/btw` | One-shot answer without adding to the conversation | real | done | commands |
| B5 | `/cd` | Change working directory | real | done | commands |
| B6 | `/clear` | Clear session | real | done | commands |
| B7 | `/compact` | Compact session | real | done | parity |
| B8 | `/connect` | Connect an integration | report | done | parity |
| B9 | `/continue` | Switch session | real | done | commands |
| B10 | `/copy` | Copy last assistant message | real | done | parity |
| B11 | `/debug` | View debug info | real | done | commands |
| B12 | `/diff` | Open diff viewer | real | done | commands |
| B13 | `/editor` | Open editor | report | done | parity |
| B14 | `/effort` | Switch model variant | report | done | parity |
| B15 | `/exit` | Exit the app | real | done | parity |
| B16 | `/export` | Export session transcript | real | done | parity |
| B17 | `/fork` | Fork session | real | done | parity |
| B18 | `/goal` | keep working until objective met `[pause\|resume\|clear]` | real | done | parity |
| B19 | `/help` | Help | real | done | help |
| B20 | `/highlights` | Show release highlights | report | done | parity |
| B21 | `/init` | guided AGENTS.md setup | report | done | parity |
| B22 | `/login` | Connect an integration | report | done | parity |
| B23 | `/mcps` | MCP servers | report | done | parity |
| B24 | `/models` | Switch model | real | done | commands |
| B25 | `/new` | New session | real | done | — |
| B26 | `/open` | Open session or project | real | done | parity |
| B27 | `/pair` | Pair device | report | done | parity |
| B28 | `/plugins` | Plugins | report | done | parity |
| B29 | `/project` | Open session or project | real | done | parity |
| B30 | `/projects` | Open session or project | real | done | parity |
| B31 | `/q` | Exit the app | real | done | parity |
| B32 | `/quit` | Exit the app | real | done | parity |
| B33 | `/reload` | Reload configuration | real | done | parity |
| B34 | `/rename` | Rename session | real | done | parity |
| B35 | `/restart` | Restart service | real | done | parity |
| B36 | `/resume` | Switch session | real | done | parity |
| B37 | `/review` | review changes `[commit\|branch\|pr]`, default uncommitted | real | done | parity |
| B38 | `/sessions` | Switch session | real | done | — |
| B39 | `/settings` | Open settings | real | done | — |
| B40 | `/skills` | Skills | report | done | parity |
| B41 | `/stats` | Usage statistics | real | done | parity |
| B42 | `/status` | View status | real | done | commands |
| B43 | `/terminal` | New terminal | report | done | parity |
| B44 | `/themes` | Switch theme | real | done | parity |
| B45 | `/thinking` | Switch model variant | report | done | parity |
| B46 | `/timeline` | Jump to message | real | done | parity |
| B47 | `/undo` | Undo previous message | real | done | parity |
| B48 | `/update` | Update OpenCode | report | done | parity |
| B49 | `/usage` | View usage | real | done | parity |
| B50 | `/variants` | Switch model variant | report | done | parity |
| B51 | `/web` | Pair device | report | done | parity |
| B52 | `/worktrees` | Manage workspaces | real | done | parity |

### What the parity branch changed

`main` @ `b8ec83f` measured the set by introspecting handler bodies; the parity
branch then gave the last `report` rows a backend, so the table above is the
post-merge state. The rows that moved from `report` to `real`:

- `/compact` truncates the conversation store (`session.compact`, keeping the
  newest 20). It still is not model-side summarisation and the reply says
  "dropped", not "compacted".
- `/fork` copies a session and its transcript into an independently runnable one
  (`session.fork`) and opens it.
- `/goal` records the objective and its paused flag on the app. The bookkeeping
  is real; the autonomous loop is not, and the reply says "recorded".
- `/timeline` reports the prompt count and the last prompt, which is what a jump
  target is usually reaching for; the transcript has no message index to jump to.
- `/review` runs the real `git diff` for uncommitted work, a commit or a branch
  (`workspace.review`). `pr` still reports that there is no forge.
- `/reload` re-reads `config.toml` and names what needs a restart.
- `/copy` shells out to `pbcopy`/`wl-copy`/`xclip`/`xsel` and reports when none
  is installed.

`/undo` stays the message-level undo the commands workstream shipped, and
`/clear` stays a page action: the runtime transcript is the record a session is
rebuilt from, so neither truncates it wholesale.

## C. Global keys and overlays

| # | Feature | OpenCode evidence | Status | Owner |
|---|---------|-------------------|--------|-------|
| C1 | `ctrl+p` command palette (grouped, searchable) | `oc-command-palette.txt` | done | chrome |
| C2 | `shift+tab` agent/mode switch | `oc-agents.txt` | todo | — |
| C3 | `ctrl+x m` switch model | palette listing | todo | — |
| C4 | `ctrl+x s` status overlay | `oc-status.txt` | todo | — |
| C5 | `esc` interrupt a running turn | `oc-running.txt` | done | — |
| C6 | `tab` complete in slash menu | observed | done | — |
| C7 | `?` help page | (agt extension) | done | — |

## D. Runtime capabilities OpenCode has

| # | Feature | Status | Owner |
|---|---------|--------|-------|
| D1 | Sessions: new/switch/resume/fork/rename/export/timeline | done | parity |
| D2 | Model + variant (`/models`, `/effort`, `/thinking`, `/variants`) | done | parity |
| D3 | Themes (`/themes`) + light/dark toggle | done | parity |
| D4 | Worktrees/workspaces management (`/worktrees`) | done | parity |
| D5 | Diff viewer + review (`/diff`, `/review`) | done | parity |
| D6 | Usage/stats/tokens (`/usage`, `/stats`, token meter) | done | parity |
| D7 | Undo/compact/clear of conversation | done | parity |
| D8 | Clipboard copy (`/copy`) | done | parity |
| D9 | AGENTS.md / init / skills / plugins / MCP / integrations | n/a | parity |
| D10 | Goal loop (`/goal`) — note: agt already has a `/goal` in the shell | n/a | parity |

---

## How the work was split

- **chrome** worktree `.sxh-worktrees/oc-chrome` (branch `feat/opencode-chrome`) — section A + C1
- **commands** worktree `.sxh-worktrees/oc-commands` (branch `feat/opencode-commands`) — the first batch of B
- **parity** worktree `.sxh-worktrees/oc-parity` (branch `feat/opencode-parity`) — the remaining B and all of D

Branches are merged into `main` by the orchestrator after review, so the three
never collide on the same file.

## What "done" means for a command

`real` — the command performs the work against agt's own runtime (SQLite over
IPC, git, the theme registry, a clipboard helper) and the test asserts the
effect, not the message. `report` — no backend exists, so the command says what
is true in one short line and never pretends; `n/a` rows are the same, for a
capability agt deliberately does not have.

Every one of the 52 commands resolves, appears in the composer's menu and is
answered by `CommandActions`; none can fall through to an agent as chat.
