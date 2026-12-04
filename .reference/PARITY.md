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
| A1 | Composer delimited by heavy `┃` bars, no full box border | `oc-conv2.txt` | wip | chrome |
| A2 | Composer bottom edge `╹▀▀▀▀…` | `oc-conv2.txt` | wip | chrome |
| A3 | Metadata line under prompt: `<mode> · <model> · <effort>` | `oc-conv2.txt` | wip | chrome |
| A4 | Footer: left cwd, right hints (`shift+tab agents  ctrl+p commands`) | all captures | wip | chrome |
| A5 | Version number bottom-right | all captures | wip | chrome |
| A6 | Empty state: centered ASCII wordmark + hint | `oc-models.txt` | wip | chrome |
| A7 | User messages echoed inside the same `┃` bars | `oc-conv2.txt` | wip | chrome |
| A8 | Assistant metadata footer (`Build · model · 22.8s · 123.8 tok/s`) | `oc-conv2.txt` | wip | chrome |
| A9 | Collapsed tool-run summary (`+ 6 commands, 7 thoughts`) | `oc-conv2.txt` | wip | chrome |
| A10 | Running state: spinner, `esc interrupt`, token meter `16.7K (8%)` | `oc-conv.txt` | wip | chrome |
| A11 | Session title bar at top (` Title    +`) | `oc-conv2.txt` | wip | chrome |
| A12 | Slash menu floats above composer in a `┃…┃` box | `oc-slash.txt` | wip | chrome |
| A13 | Command palette: title + right-aligned `esc`, grouped sections | `oc-slash.txt` | wip | chrome |

## B. Slash commands (all 52)

| # | Command | OpenCode description | Backing | Status | Owner |
|---|---------|----------------------|---------|--------|-------|
| B1 | `/agents` | Switch agent | real | wip | commands |
| B2 | `/auth` | Connect an integration | report | todo | — |
| B3 | `/automation` | create/list/pause/resume/delete project automations | report | todo | — |
| B4 | `/btw` | One-shot answer without adding to the conversation | real | wip | commands |
| B5 | `/cd` | Change working directory | real | wip | commands |
| B6 | `/clear` | Clear session | real | wip | commands |
| B7 | `/compact` | Compact session | real | todo | — |
| B8 | `/connect` | Connect an integration | report | todo | — |
| B9 | `/continue` | Switch session | real | wip | commands |
| B10 | `/copy` | Copy last assistant message | real | todo | — |
| B11 | `/debug` | View debug info | real | wip | commands |
| B12 | `/diff` | Open diff viewer | real | wip | commands |
| B13 | `/editor` | Open editor | report | todo | — |
| B14 | `/effort` | Switch model variant | report | todo | — |
| B15 | `/exit` | Exit the app | real | todo | — |
| B16 | `/export` | Export session transcript | real | todo | — |
| B17 | `/fork` | Fork session | real | todo | — |
| B18 | `/goal` | keep working until objective met `[pause\|resume\|clear]` | real | todo | — |
| B19 | `/help` | Help | real | done | help |
| B20 | `/highlights` | Show release highlights | report | todo | — |
| B21 | `/init` | guided AGENTS.md setup | report | todo | — |
| B22 | `/login` | Connect an integration | report | todo | — |
| B23 | `/mcps` | MCP servers | report | todo | — |
| B24 | `/models` | Switch model | real | wip | commands |
| B25 | `/new` | New session | real | done | — |
| B26 | `/open` | Open session or project | real | todo | — |
| B27 | `/pair` | Pair device | report | todo | — |
| B28 | `/plugins` | Plugins | report | todo | — |
| B29 | `/project` | Open session or project | real | todo | — |
| B30 | `/projects` | Open session or project | real | todo | — |
| B31 | `/q` | Exit the app | real | todo | — |
| B32 | `/quit` | Exit the app | real | todo | — |
| B33 | `/reload` | Reload configuration | real | todo | — |
| B34 | `/rename` | Rename session | real | todo | — |
| B35 | `/restart` | Restart service | real | todo | — |
| B36 | `/resume` | Switch session | real | todo | — |
| B37 | `/review` | review changes `[commit\|branch\|pr]`, default uncommitted | real | todo | — |
| B38 | `/sessions` | Switch session | real | done | — |
| B39 | `/settings` | Open settings | real | done | — |
| B40 | `/skills` | Skills | report | todo | — |
| B41 | `/stats` | Usage statistics | real | todo | — |
| B42 | `/status` | View status | real | wip | commands |
| B43 | `/terminal` | New terminal | report | todo | — |
| B44 | `/themes` | Switch theme | real | todo | — |
| B45 | `/thinking` | Switch model variant | report | todo | — |
| B46 | `/timeline` | Jump to message | real | todo | — |
| B47 | `/undo` | Undo previous message | real | todo | — |
| B48 | `/update` | Update OpenCode | report | todo | — |
| B49 | `/usage` | View usage | real | todo | — |
| B50 | `/variants` | Switch model variant | report | todo | — |
| B51 | `/web` | Pair device | report | todo | — |
| B52 | `/worktrees` | Manage workspaces | real | todo | — |

## C. Global keys and overlays

| # | Feature | OpenCode evidence | Status | Owner |
|---|---------|-------------------|--------|-------|
| C1 | `ctrl+p` command palette (grouped, searchable) | `oc-slash.txt` | wip | chrome |
| C2 | `shift+tab` agent/mode switch | `oc-agents.txt` | todo | — |
| C3 | `ctrl+x m` switch model | palette listing | todo | — |
| C4 | `ctrl+x s` status overlay | `oc-status.txt` | todo | — |
| C5 | `esc` interrupt a running turn | `oc-conv.txt` | todo | — |
| C6 | `tab` complete in slash menu | observed | done | — |
| C7 | `?` help page | (agt extension) | done | — |

## D. Runtime capabilities OpenCode has

| # | Feature | Status | Owner |
|---|---------|--------|-------|
| D1 | Sessions: new/switch/resume/fork/rename/export/timeline | todo | — |
| D2 | Model + variant (`/models`, `/effort`, `/thinking`, `/variants`) | todo | — |
| D3 | Themes (`/themes`) + light/dark toggle | todo | — |
| D4 | Worktrees/workspaces management (`/worktrees`) | todo | — |
| D5 | Diff viewer + review (`/diff`, `/review`) | todo | — |
| D6 | Usage/stats/tokens (`/usage`, `/stats`, token meter) | todo | — |
| D7 | Undo/compact/clear of conversation | todo | — |
| D8 | Clipboard copy (`/copy`) | todo | — |
| D9 | AGENTS.md / init / skills / plugins / MCP / integrations | todo | — |
| D10 | Goal loop (`/goal`) — note: agt already has a `/goal` in the shell | todo | — |

---

## How the work is split

- **chrome** worktree `.sxh-worktrees/oc-chrome` (branch `feat/opencode-chrome`) — section A + C1
- **commands** worktree `.sxh-worktrees/oc-commands` (branch `feat/opencode-commands`) — the first batch of B
- **parity** worktree `.sxh-worktrees/oc-parity` (branch `feat/opencode-parity`) — the remaining B and all of D

Branches are merged into `main` by the orchestrator after review, so the three
never collide on the same file.
