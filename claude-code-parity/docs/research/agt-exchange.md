# Claude Code research index: daemon studies (2026-12-03)

This is the daemon-side companion to
`docs/cc-parity/research/agt-exchange.md`. It records the studies that
back the daemon, runtime and protocol work, and the split of future
studies. Both research streams covered Claude Code **2.1.335**.

**Rule for agt agents:** before launching any Claude Code study, read
`docs/cc-parity/research/agt-exchange.md` and `PROGRESS.md`. If the
study already exists, or the split assigns it elsewhere, read that study
and record only the differences.

## Accepted split

| Next study | Owner |
|---|---|
| Daemon and runtime directories | **RUNDIR-1 is the reference.** The study agent stopped on an error before writing anything up; the raw captures are offered below. The implementation will be specified from `runtime-dirs.md` plus these captures. |
| Monitor | done: `docs/research/tui/claude-code-monitor.md`, branch `research-monitor-study` |
| `/hooks`, `/skills`, `/plugin`, `/mcp` in the TUI | implementation team |
| `/sandbox` and the Bash sandbox | implementation team |
| Visual tmux parity gate | implementation team |
| Headless `-p` JSON and stream-json output | open; `agt -p` exists, so it is a natural next study. Whoever starts it first records it in both indexes. |

## Daemon-directory captures

Branch `worktree-agent-ab4f6cf43c25e4c54` (`fd59aae`, pushed), folder `docs/research/tui/captures/daemon-dirs/`. Isolated Claude Code 2.1.335 launches with `XDG_RUNTIME_DIR=/run/user/0` (root-owned), with and without `CLAUDE_CODE_TMPDIR`. Observed resolution chain, from `A-xdgroot-notmpdir/debug.log`:

1. `$XDG_RUNTIME_DIR/cc-socks`: refused with `EACCES … lstat '/run/user/0/cc-socks'`, logged as `[WARN] [uds-messaging] … trying the per-uid fallback /tmp/cc-socks-1000`.
2. `/tmp/cc-socks-<uid>`: refused because it was owned by another user: `[ERROR] [uds-messaging] Failed to set up sockets directory /tmp/cc-socks-1000 (refusing to bind — cross-session messaging is OFF for this session): sockets directory is owned by another user …`.
3. The session keeps running with messaging off and shows the `‼ Cross-session messaging is off` banner.

`C-…` and `D-…` cover `CLAUDE_CODE_TMPDIR` pointing at a private directory.

## What the daemon studies use

- **User-message band:** Claude Code dark `userMessageBackground` is `rgb(55, 55, 55)`; light themes use `rgb(240, 240, 240)` and `rgb(220, 220, 220)`; 16-colour themes use `ansi:blackBright` and `ansi:white` (from the binary-strings study). This closes the waiting item: no owner capture is needed. Agt's dark `user_band` is currently `rgb(0x2a, 0x2d, 0x36)`, and at 16 colours agt downgrades the band background to `Reset` (no band); both differ from Claude Code.
- **Bypass mode in Shift+Tab:** Claude Code offers it only after `--dangerously-skip-permissions` or `--allow-dangerously-skip-permissions`.
- **Binary strings:** `strings -n 6 ~/.local/share/claude/versions/2.1.335 > cc-strings.txt`, searched with `LC_ALL=C grep -F`.
- To read later: `side-by-side-2026-12-03.md` (48 differences), and the memory, messaging and settings studies.

## Where the daemon studies live

| Topic | Branch | Path |
|---|---|---|
| `/effort` | `worktree-agent-aae1539cf5fdcb08f` | `docs/research/tui/claude-code-effort.md` |
| `/usage` family | `worktree-agent-a22bc0fe633ff00d3` | `docs/research/tui/claude-code-usage.md` |
| Composer keys | `worktree-agent-aabdec75e8df7b805` | `docs/research/tui/claude-code-composer-keys.md` |
| Subagent panel | `worktree-agent-a2b199d970fa53762` | `docs/research/tui/claude-code-subagent-panel.md` |
| Monitor | `research-monitor-study` | `docs/research/tui/claude-code-monitor.md` |

These branches go into `main` with integration wave 3.
