# Research snapshot

The daemon-side Claude Code 2.1.335 research, with paths mirroring the
repository. It also holds studies of other harnesses (2026-12-03
addition): the Codex and OpenCode architecture studies and their
comparison with agt (`docs/research/{codex,opencode}-architecture.md`,
`architectural-comparison.md`, `architectural-decisions.md`), and the
Codex, OpenCode and DeepSeek harness TUI studies
(`docs/research/tui/{codex,opencode,deepseek-harness}-tui-features.md`,
their source notes, handoffs and captures under
`docs/research/tui/captures/{codex,opencode}/`).

| Source | Commit | Content |
|---|---|---|
| `main` | 3a7a262 | UX research, parity matrix, older subagent, memory and messaging captures, `docs/research/agt-exchange.md` |
| integration wave 2 (`worktree-agent-aaa3567c50192b347`) | 1e898aa | Wins over `main` for shared files; the parity matrix here is the latest merged one |
| `worktree-agent-aae1539cf5fdcb08f` | 5425b7e | `/effort`: `docs/research/tui/claude-code-effort.md` |
| `worktree-agent-a22bc0fe633ff00d3` | 34751e1 | `/usage`, `/cost`, `/stats`, `/context`: `claude-code-usage.md` |
| `worktree-agent-aabdec75e8df7b805` | 70ad524 | Composer keys: `claude-code-composer-keys.md`, probe script |
| `worktree-agent-a2b199d970fa53762` | 9939bf0 | Subagent panel, live: `claude-code-subagent-panel.md`, `captures/subagents/` |
| `research-monitor-study` | 083e44b | Monitor tool: `claude-code-monitor.md` |
| `worktree-agent-ab4f6cf43c25e4c54` | fd59aae | Raw daemon and socket directory captures (`captures/daemon-dirs/`); no write-up, RUNDIR-1 is the reference |

Start with `docs/research/agt-exchange.md`, the daemon-side research
index, and `docs/tui/claude-code-parity.md`. Study branches are not yet
merged into `main` (integration wave 3); their parity rows are only in
each branch's own copy of the matrix, so the matrix here does not include
them.

Private machine paths appear in some captures and notes.
