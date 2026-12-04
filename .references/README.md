# OpenCode TUI screenshots

Visual counterpart to [`../.reference/`](../.reference/), which holds the raw text
captures. These are screenshots of the **real OpenCode 2.4.3 TUI**, taken in tmux
at 110×34 so the chrome in `.reference/PARITY.md` can be checked against what the
terminal actually draws.

Every screen is captured from a fresh OpenCode process in a never-used project
directory. OpenCode paints its lists over the current page, so reusing one session
would leave the previous screen's text bleeding through the next shot.

| Screenshot | What it shows | agt side |
| --- | --- | --- |
| `opencode-home.png` | Empty state: wordmark, composer frame, footer, version row | `HomePage`, `Composer` |
| `opencode-slash-menu.png` | `/` menu floating above the composer in a `┃ … ┃` box | `Composer` slash menu |
| `opencode-command-palette.png` | `ctrl+p` palette: search line, groups, key column | `CommandPalette` |
| `opencode-models.png` | `ctrl+x m`: model picker with `Recent` and provider groups | `Picker` (models) |
| `opencode-themes.png` | `ctrl+p` → `theme`: theme list with `▪` on the active row | `Picker` (themes) |
| `opencode-sessions.png` | `ctrl+x l`: session list with `Today`, delete/rename hints | `Picker` (sessions) |
| `opencode-status.png` | `ctrl+x s`: status dialog, empty MCP list | status overlay |
| `opencode-help.png` | Help modal: title, one-line body, `ok enter` footer | `HelpDialog` |
| `opencode-running.png` | Turn in flight: braille spinner, `esc interrupt`, 8-cell meter | `WorkingMeter` |
| `opencode-conversation.png` | Settled transcript: user bars, tool summary, metadata line | `Transcript` |

Each PNG has a `.txt` sidecar containing the same screen as plain text (the raw
`tmux capture-pane` output); the same captures are mirrored into
[`../.reference/`](../.reference/) as `oc-*.txt`. The PNGs are 1124×684: 110×34
cells at 10×20 px plus a 12 px matte.

## Regenerate

```console
python3 scripts/capture_references.py            # all ten screens
python3 scripts/capture_references.py home help  # a subset
```

The script needs `tmux`, `opencode` on `PATH` (or `$OPENCODE_BIN`), Pillow and
fontTools. It starts a throwaway git repository under `/tmp/agt-ref-<tag>/` for
each screen, so the footer path and `master` branch are real but disposable.
`OPENCODE_DISABLE_AUTOUPDATE=1` keeps the transient "update available" nag out of
the reference set.

Fonts default to DejaVu Sans Mono with a FreeMono fallback for braille and dotted
meter glyphs; override with `$CAPTURE_FONT` / `$CAPTURE_FALLBACK_FONT`. Block
glyphs (`▀ ▄ █ ╹ ┃`) are drawn as geometry so the composer edge does not depend on
the font's box-drawing coverage.
