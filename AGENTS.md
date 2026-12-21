# agt — working agreement

`agt` is a Python agent runtime and Textual TUI. `claude-code-parity/` is the
research snapshot (copied from an earlier Go project, 2026-12-02). The current
work uses that research as the **specification** for parity in this repo.

## Current directive (owner decisions, 2026-12-04)

The user asked for **100% parity with Claude Code according to the docs in
`claude-code-parity/`, applied to this Python agt TUI**, with these rulings:

1. **Claude Code wins, port wholesale.** Claude Code beats the older
   OpenCode-literal directive. Delete OpenCode-specific chrome (the 52-command
   OC set and its verbatim descriptions, the OC picker/footer, the mascot
   landing screen) and replace it with the Claude Code equivalents.
2. **Clone Claude Code visually too.** Copy the salmon-style identity grammar
   literally *including* the `✻` marks, `❯`/`●`/`⎿` glyphs, footer wording and
   the Claude-flavoured strings. Only the binary name stays `agt`.
   (This overrides decision A1 in the docs, which kept agt branding.)
3. **Literally every traceability row** in
   `claude-code-parity/docs/tui/traceability.json` (~439 rows) is in scope,
   including P3 and the `n.a.` rows (which must carry a concrete justification).
4. **Implement the daemon too.** Rows that need new daemon methods get real
   implementations (`turn.submit`, permission modes, plan mode, monitors,
   hooks, MCP, skills, plugins, image input, …). No "unavailable" stub is a
   finished row.
5. **Real provider + tool loop.** Build a provider layer in the daemon:
   Anthropic-compatible HTTP (configurable base URL), streaming deltas, tool
   calls, usage reporting, and an in-daemon agent tool loop. Keep the existing
   SDK/process agent path working.
6. **Claude Code default keybindings, exactly.** Esc interrupts, Ctrl+C clears
   the draft then double-press exits, Ctrl+D double-press exits, Shift+Tab
   cycles permission modes, Ctrl+O detailed transcript, Ctrl+T todos,
   Ctrl+R history search, Ctrl+G `$EDITOR`, Alt+P model picker. Ctrl+P is
   history-previous, *not* a palette; there is no separate command palette
   (the `/` menu is the palette) except where CMD-50 requires one.
7. **Verification drives *agt's own* TUI — never Claude Code.** (Owner ruling
   2026-12-06, superseding the earlier blanket tmux ban.)
   * **RULE — tmux is for `agt` and nothing else.** The *only* thing to be
     driven in a tmux pane is `uv run agt` (and its own CLI subcommands). Do
     not run Claude Code, other agents, arbitrary shells or anything else
     under tmux; general commands stay in the ordinary shell tool.
   * The gate is `uv run agt` inside **tmux**: a real daemon, a real terminal,
     real keystrokes. Use it to confirm what a user actually sees before
     claiming a TUI row works — `run_test()` cannot catch a widget that is
     drawn but empty, or a popup whose data source resolved to nothing.
   * Keystrokes go to the pane with `tmux send-keys`, and the screen is read
     back with `tmux capture-pane -p` so an assertion can be made on it.
     Detach with `Ctrl-b d`; never leave a session attached to the user's
     terminal.
   * Textual `run_test()` and the pty harness remain the *cheap* gates and are
     what the test suite uses; tmux is the manual acceptance check on top.
   * Never run Claude Code itself. Expected text comes from
     `claude-code-parity/docs/cc-parity/captures/`.
   * Kill stale daemons (`pkill -f "agt daemon"`, then remove
     `/run/user/*/agt/agt.sock`) before a tmux run: a stale socket is the usual
     cause of "my change isn't showing".
   * **Named gate — the first exchange.** Type `hi`, press Enter, and read the
     screen back. A session must show the echoed prompt, the model's answer,
     and a closing line of the form `✻ Brewed for 2s · done 4:18 PM · 13
     tokens` (the verb is per-turn; the shape is the contract). This one screen
     catches the three failures that look identical to a user: a prompt sent to
     the inbox and never run as a turn, a transcript built from
     `session.messages` instead of `items`, and a closing line with no duration
     because the `turn_summary` item was read before it landed. The cheap form
     is `tests/tui/test_submit_gate.py` plus
     `tests/tui/test_tui.py::test_session_page_composer_submit_sends_message`;
     run the tmux form before claiming any composition-path row works.
8. **Test every row as it lands** — unit, `run_test` and pty tests — and name
   the tests in the matrix row's `tests` field.
9. **Branching: commit straight to `main`,** small commits, one per passing
   slice.
10. **Parallel subagents in git worktrees** on disjoint file sets; merge back
    to `main`. Serialise full test-suite runs (concurrent runs cause a
    fake spawn-timeout failure in `test_session_page_composer_submit_sends_message`).
11. **Sequencing: daemon first**, then the TUI rows it unblocks (the doc's
    WP order is the guide: WP1 modes/plan/grants → WP8 `-p` headless → WP2/3 →
    WP5 background/Monitor → the rest).
12. **The living parity matrix** is
    `claude-code-parity/docs/tui/traceability.json` (and its `.md` mirror).
    Rewrite statuses/impl/test columns for *this* Python repo and keep it
    current as work lands. The rest of `claude-code-parity/` is read-only
    research.
13. **Known divergences are written down, not remembered.** Where agt cannot or
    deliberately does not match Claude Code, the reason lives in
    [`docs/differences-from-cc.md`](./docs/differences-from-cc.md) — one entry
    per divergence, each saying what Claude Code does, what agt does, and why.
    The first entry is `auto` mode: it renders Claude Code's pill
    (`⏵⏵ auto mode on`) and **behaves exactly like `bypassPermissions`**,
    because agt has no classifier and will not pretend to have one. Read that
    file before claiming a mode, a prompt or a fallback is at parity.
14. **Versioning: always a patch bump.** Releases stay on the 0.1.x line
    (0.1.0 → 0.1.1 → 0.1.2): never a minor or major bump unless the owner
    explicitly says so.
15. **The full test suite runs on CI, never on this machine.** Locally run
    only the targeted files a change needs; `pytest tests` with the coverage
    gate belongs to GitHub Actions. A full local run wastes the machine and
    carries environment artefacts (TERM, NO_COLOR) that CI does not have.

## Ground rules for this repo

- The daemon is the only source of truth (ARCH-01..05). The TUI never reads
  the database; it speaks the IPC protocol.
- No fabricated state: missing metrics are omitted, not shown as zero;
  unimplemented features are listed dimmed with the capability named.
- Python 3.14.5+, Textual, Rich, pytest. `uvx ruff check src/ tests/` with the
  configured glyph allow-list, and `uvx ty check src/agt` for types (CI runs
  both). Pass generous timeouts: the suite is **not** the
  9 minutes this file used to claim. **Measured end to end on 2026-12-06**
  (8 cores, nothing else running): **2568 collected, 2553 passed, 7 skipped, 0
  failed, in 29m36s** — budget 45 minutes and never read a slow TUI file as a
  hang. It is much slower when something else runs concurrently: a suite started
  while a TUI/tmux check or a WASIX probe was going hung at 2% in a spawn
  timeout.
- Never let a test touch the real `~/.local/share/agt`: `tests/conftest.py`'s
  autouse `_never_touch_the_real_data_directory` puts `HOME`, `XDG_DATA_HOME`,
  `XDG_CONFIG_HOME` and `XDG_RUNTIME_DIR` in a temporary directory laid out like
  a real home. It exists because the suite once ran `logout()` against the live
  path and deleted a signed-in credential; `tests/unit/test_data_dir_isolation.py`
  pins the behaviour.
- Keep `docs/` prose in sync when behaviour changes.
