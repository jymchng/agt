# Work in progress, 2026-12-07

`2026-12-07-settings-hooks.patch` is the full **uncommitted** diff at
`HEAD 8dbc60b`, saved so the work survives a lost worktree: the settings list
(CMD-02 / CMD-30 / CFG-02), `config.set` in the daemon, the `hooks` module
(EXT-01, not yet wired into the turn engine), the new TUI test file and the
reference captures. Apply with, from the repo root:

    git apply --binary docs/work-in-progress/2026-12-07-settings-hooks.patch

It is a *snapshot*, not a queue: once those changes are committed this file is
obsolete and should be deleted. Findings from the same session live in
`claude-code-parity/docs/cc-parity/research/ui-animation-deltas-2026-12-07.md`.
