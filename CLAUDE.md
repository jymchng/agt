# CLAUDE.md

This repository's working agreement lives in [`AGENTS.md`](./AGENTS.md).
Read that file first: it records the owner's rulings for the Claude Code
parity programme (2026-12-04) and the ground rules for this repo.

Short version:

- **Parity target**: the docs in `claude-code-parity/` are the spec. Claude
  Code wins over the older OpenCode-literal directive; port wholesale,
  including visual identity (`✻`, `❯`, `●`, `⎿`, salmon grammar, CC strings),
  and keep only the binary name `agt`.
- **Scope**: literally every row of
  `claude-code-parity/docs/tui/traceability.json` (~439), P3 and `n.a.`
  included, each `n.a.` carrying a concrete justification.
- **Daemon too**: new daemon methods are implemented for real, including a
  provider layer (Anthropic-compatible HTTP, streaming, tool calls, usage) and
  an in-daemon agent tool loop; the existing SDK/process path keeps working.
- **Keys**: Claude Code defaults exactly (Esc interrupt, Ctrl+C clear→exit,
  Ctrl+D exit, Shift+Tab modes, Ctrl+O transcript, Ctrl+T todos, Ctrl+R
  search, Ctrl+G editor, Alt+P model; Ctrl+P is history-previous, not a
  palette).
- **Verification**: drive agt's own TUI. **RULE: tmux is used for `agt` only**
  — never Claude Code, never another agent, never a general command. The
  acceptance gate is `uv run agt` in **tmux** — `tmux send-keys` to type, `tmux capture-pane -p` to read the
  screen back — because only the real runtime shows what a user sees. Textual
  `run_test()` and the pty harness stay the cheap gates the test suite uses.
  Never run Claude Code. Expected text comes from
  `claude-code-parity/docs/cc-parity/captures/`. Kill stale daemons before a
  tmux run.
- **The first-exchange gate**: with a clean daemon, type `hi` + Enter in `uv
  run agt` and read the screen back. It must show the echoed prompt, the
  answer, and `✻ <Verb> for 2s · done 4:18 PM · 13 tokens`. One screen, three
  failures caught: a prompt queued to the inbox instead of submitted as a
  turn, a transcript read from `session.messages` instead of `items`, and a
  closing line missing its duration because the `turn_summary` item had not
  landed. Cheap form: `tests/tui/test_submit_gate.py`,
  `tests/tui/test_tui.py::test_session_page_composer_submit_sends_message`.
- **Tests**: every row lands with tests, and the row's `tests` field names
  them.
- **Git**: commit straight to `main`, one small commit per passing slice.
- **Parallelism**: subagents in git worktrees on disjoint files; run full test
  suites one at a time.
- **Sequencing**: daemon first (WP1 modes/plan/grants → WP8 headless → WP2/3 →
  WP5 background/Monitor → rest).
- **Living matrix**: `claude-code-parity/docs/tui/traceability.json` (+ `.md`)
  is rewritten for this Python repo and kept current. Everything else under
  `claude-code-parity/` is read-only research.
- **Known divergences**: [`docs/differences-from-cc.md`](./docs/differences-from-cc.md)
  records every place agt deliberately does not match Claude Code, with the
  reason. Read it before claiming parity for a mode or a prompt. It opens with
  `auto` mode, which draws Claude Code's `⏵⏵ auto mode on` pill and **behaves
  exactly like `bypassPermissions`** — agt has no classifier and does not
  pretend to have one.
