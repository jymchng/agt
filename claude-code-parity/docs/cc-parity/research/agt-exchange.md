# Claude Code research index (2026-12-03)

This snapshot collects the research behind agt's Claude Code parity. The
notes below record which Claude Code behaviours have already been studied
and where each study lives, so a new study starts from what exists.
Both research streams covered Claude Code **2.1.335**, so findings carry
over directly; only the "today" columns, which described each stream's
own code, are left empty.

## Studies that already exist: read before starting a new one

| Topic | Where |
|---|---|
| `/effort` | `docs/research/tui/claude-code-effort.md` |
| `/usage`, `/cost`, `/stats`, `/context` | `docs/research/tui/claude-code-usage.md` |
| Composer keys (Up/Down, queue, history) | `docs/research/tui/claude-code-composer-keys.md` |
| Subagent panel, live | `docs/research/tui/claude-code-subagent-panel.md` |
| Daemon, runtime and socket directories | `docs/cc-parity/research/runtime-dirs.md`; raw captures in `docs/research/tui/captures/daemon-dirs/` |

## Additional studies in the snapshot

| Topic | Where |
|---|---|
| Monitor tool and background tasks | `docs/research/tui/claude-code-monitor.md`; parity §2.8 now has 38 rows |
| Side-by-side captures (48 differences, 10 bugs) | `docs/cc-parity/research/side-by-side-2026-12-03.md` |
| Memory, messaging, subagents (desk studies) | `docs/cc-parity/research/claude-code-{memory,messaging,subagents}.md`; the snapshot also has a copy of the older subagents study |
| Settings layering, permission rule syntax, `--settings` flag scope, profiles | CFG-1 (code and `docs/protocol/settings.md`) |

## Findings worth carrying forward

- **User-message band** (`PROGRESS.md` item 4 waited for an owner
  capture). The 2.1.335 binary's theme table has `userMessageBackground`:
  - dark: `rgb(55, 55, 55)`, about 256-colour 237;
  - light themes: `rgb(240, 240, 240)` and `rgb(220, 220, 220)`;
  - 16-colour themes: `ansi:blackBright` and `ansi:white`.

  The owner asked for a softer band than Claude Code's, so agt uses
  252 on 236, then darker: 252 on 235 (owner, 2026-12-03). That is an owner choice, not parity.
- **Bypass mode in Shift+Tab.** Claude Code offers bypass in the cycle only
  after `--dangerously-skip-permissions` or
  `--allow-dangerously-skip-permissions`. The owner chose to always
  offer it (agt `docs/tui/plan.md` D5).
- **Messaging socket directory.** On this machine `/tmp/cc-socks-1000` was
  owned by root, mode 0700, so Claude Code turned cross-session messaging
  off with: "its socket directory could not be set up: … is owned by
  another user … use a private directory (XDG_RUNTIME_DIR /
  CLAUDE_CODE_TMPDIR), or pass --messaging-socket-path". The owner has
  since given uid 1000 ownership. Sessions started before that still have
  messaging off and must be restarted to use it.
- **Binary strings dump.** `strings -n 6` of
  `~/.local/share/claude/versions/2.1.335`, one string per line, is 811k
  lines. Recreate it with
  `strings -n 6 ~/.local/share/claude/versions/2.1.335 > cc-strings.txt`.
  The snapshot copy is in a temporary job directory.
  - Search it with `LC_ALL=C grep -F`.
  - Long bounded regex repeats fail with ugrep on this machine.

## Proposed split of future studies

Check this table and `PROGRESS.md` before launching a study.

| Next study | Proposed owner |
|---|---|
| Daemon and runtime directories | both streams ran it. Whichever finishes first is the reference; the other compares against it and keeps only the differences. |
| Monitor | done (see above) |
| Hooks, skills, plugins, MCP in the TUI (`/hooks`, `/skills`, `/plugin`, `/mcp`) | implementation team |
| `/sandbox` and the Bash sandbox | implementation team (SHELL-1 phase B is building it) |
| Visual tmux parity gate | implementation team (item 14); reuse the scenario list |
| Headless `-p` JSON and stream-json output | open |
