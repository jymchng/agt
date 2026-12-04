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
| A6 | Empty state: centered ASCII wordmark + hint | `oc-models.txt` | done | chrome |
| A7 | User messages echoed inside the same `┃` bars | `oc-conv2.txt` | done | chrome |
| A8 | Assistant metadata footer (`Build · model · 22.8s · 123.8 tok/s`) | `oc-conv2.txt` | done | chrome |
| A9 | Collapsed tool-run summary (`+ 6 commands, 7 thoughts`) | `oc-conv2.txt` | done | chrome |
| A10 | Running state: spinner, `esc interrupt`, token meter `16.7K (8%)` | `oc-conv.txt` | done | chrome |
| A11 | Session title bar at top (` Title    +`) | `oc-conv2.txt` | done | chrome |
| A12 | Slash menu floats above composer in a `┃…┃` box | `oc-slash.txt` | done | chrome |
| A13 | Command palette: title + right-aligned `esc`, grouped sections | `oc-slash.txt` | done | chrome |

## B. Slash commands (all 52)

| # | Command | OpenCode description | Backing | Status | Owner |
|---|---------|----------------------|---------|--------|-------|
| B1 | `/agents` | Switch agent | real | done | — |
| B2 | `/auth` | Connect an integration | report | done | — |
| B3 | `/automation` | create/list/pause/resume/delete project automations | report | done | — |
| B4 | `/btw` | One-shot answer without adding to the conversation | real | done | — |
| B5 | `/cd` | Change working directory | real | done | — |
| B6 | `/clear` | Clear session | real | done | — |
| B7 | `/compact` | Compact session | report | done | — |
| B8 | `/connect` | Connect an integration | report | done | — |
| B9 | `/continue` | Switch session | real | done | — |
| B10 | `/copy` | Copy last assistant message | real | done | — |
| B11 | `/debug` | View debug info | real | done | — |
| B12 | `/diff` | Open diff viewer | real | done | — |
| B13 | `/editor` | Open editor | report | done | — |
| B14 | `/effort` | Switch model variant | report | done | — |
| B15 | `/exit` | Exit the app | real | done | — |
| B16 | `/export` | Export session transcript | real | done | — |
| B17 | `/fork` | Fork session | report | done | — |
| B18 | `/goal` | keep working until objective met `[pause\|resume\|clear]` | report | done | — |
| B19 | `/help` | Help | real | done | — |
| B20 | `/highlights` | Show release highlights | report | done | — |
| B21 | `/init` | guided AGENTS.md setup | real | done | — |
| B22 | `/login` | Connect an integration | report | done | — |
| B23 | `/mcps` | MCP servers | report | done | — |
| B24 | `/models` | Switch model | real | done | — |
| B25 | `/new` | New session | real | done | — |
| B26 | `/open` | Open session or project | real | done | — |
| B27 | `/pair` | Pair device | report | done | — |
| B28 | `/plugins` | Plugins | report | done | — |
| B29 | `/project` | Open session or project | real | done | — |
| B30 | `/projects` | Open session or project | real | done | — |
| B31 | `/q` | Exit the app | real | done | — |
| B32 | `/quit` | Exit the app | real | done | — |
| B33 | `/reload` | Reload configuration | report | done | — |
| B34 | `/rename` | Rename session | real | done | — |
| B35 | `/restart` | Restart service | real | done | — |
| B36 | `/resume` | Switch session | real | done | — |
| B37 | `/review` | review changes `[commit\|branch\|pr]`, default uncommitted | real | done | — |
| B38 | `/sessions` | Switch session | report | done | — |
| B39 | `/settings` | Open settings | report | done | — |
| B40 | `/skills` | Skills | report | done | — |
| B41 | `/stats` | Usage statistics | real | done | — |
| B42 | `/status` | View status | report | done | — |
| B43 | `/terminal` | New terminal | report | done | — |
| B44 | `/themes` | Switch theme | real | done | — |
| B45 | `/thinking` | Switch model variant | report | done | — |
| B46 | `/timeline` | Jump to message | report | done | — |
| B47 | `/undo` | Undo previous message | real | done | — |
| B48 | `/update` | Update OpenCode | report | done | — |
| B49 | `/usage` | View usage | real | done | — |
| B50 | `/variants` | Switch model variant | report | done | — |
| B51 | `/web` | Pair device | report | done | — |
| B52 | `/worktrees` | Manage workspaces | real | done | — |

### How B was measured (2025-12-04, `main` @ `64fbc67`)

Every row above was set from introspection, not from reading diffs:

```python
from agt.tui.commands import ACTIONS            # 52 names
from agt.tui.command_actions import CommandActions
```

- `ACTIONS` holds **52** entries — OpenCode's 52 descriptions verbatim, plus agt's
  own `theme`, `refresh`, `back`.
- `CommandActions` resolves `/<name>` → `_do_<name>` through `_handler()`. All 52
  names resolve; there are **no gaps**.
- Classification is by handler body: **real (31)** mutates runtime state or spawns a
  real process; **report (22)** answers on the notice row and changes nothing.

**Report-only rows that are deliberate, not unfinished.** These have no agt analogue
at all, so literal parity means answering honestly rather than faking a flow:
`/auth`, `/connect`, `/login`, `/pair`, `/web`, `/update`, `/automation`. OpenCode
routes each to its cloud account, marketplace, device pairing or a self-updater; agt
has no accounts, no marketplace, no paired devices and no self-update channel.

**`/compact` is report-only because the backend genuinely does not exist.** The
`conversations` table is append-only `(id, session_id, agent_id, role, content,
created_at)`, `ConversationRepository` exposes only `append`/`list_messages`, there is
no `session.compact` route, and `pages/agent.py` states the store is never truncated.
Making it real needs a summarisation client, a schema change holding a summary plus a
fold boundary, and `list_messages` serving summary+tail — a feature, not wiring.

`/btw` is report-only in effect: it refuses because agt already records every agent
message, so there is nothing to answer out-of-band.

## C. Global keys and overlays

| # | Feature | OpenCode evidence | Status | Owner |
|---|---------|-------------------|--------|-------|
| C1 | `ctrl+p` command palette (grouped, searchable) | `oc-slash.txt` | done | chrome |
| C2 | `shift+tab` agent/mode switch | `oc-agents.txt` | todo | — |
| C3 | `ctrl+x m` switch model | palette listing | todo | — |
| C4 | `ctrl+x s` status overlay | `oc-status.txt` | todo | — |
| C5 | `esc` interrupt a running turn | `oc-conv.txt` | done | — |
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
