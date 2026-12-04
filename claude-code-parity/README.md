# Claude Code parity research

This repository collects the research behind agt's parity with Claude
Code (version 2.1.335 unless stated):
- desk studies drawn from the binary's strings and `--help`;
- live tmux captures, redacted;
- requirement matrices and traceability.

| Path | What |
|---|---|
| `docs/cc-parity/` | The TUI-side research: studies in `research/` (effort, usage, composer keys §9 mid-turn delivery of queued prompts, tool groups, memory and instruction load order §7, runtime/socket dirs, messaging, subagents, the live agent panel, side-by-side). Plus captures, the hands-on journal and UX research. |
| `docs/tui/` | The plan, requirements (`research/requirements.md`) and traceability. Also holds the Claude Code parity matrix and UX research. |
| `docs/research/` | The daemon-side research: studies in `tui/` (effort, usage, composer keys, subagent panel, Monitor, memory, messaging, subagents, TUI features), captures and parity matrix. Also Codex, OpenCode and DeepSeek harness studies (architecture and TUI). |

Start with `docs/cc-parity/research/agt-exchange.md` and
`docs/research/agt-exchange.md`, the two research indexes. Together they
record the studies that exist and the proposed split of future studies.

## Changelog

- 2026-12-03 (agt main 38b48ac plus the tool-groups study):
  - Mid-turn delivery of queued prompts, from the binary (`composer-keys.md` §9). The drain happens after every tool batch; typed prompts only; the `queued_command` attachment text; what waits for the turn's end.
  - Collapsed tool groups (`tool-groups.md`): the `collapsed_read_search` fold, which calls collapse, and the exact summary wording.
  - Exact CLAUDE.md/rules load order (`claude-code-memory.md` §7).
  - Runtime and socket directories (`runtime-dirs.md`).
  - Refreshed requirements and traceability.
