# OpenCode TUI reference (captured from the real app, tmux, 110-120x34-40)

## Capture set (OpenCode 2.4.3, 110×34)

One fresh text capture per screen. PNGs rendered from the same `tmux capture-pane
-e` output live in [`../.references/`](../.references/).

| Screen | Text |
| --- | --- |
| Empty state | `oc-home.txt` |
| Slash menu | `oc-slash.txt` |
| Command palette | `oc-command-palette.txt` |
| Model picker | `oc-models.txt` |
| Theme picker | `oc-themes.txt` |
| Session picker | `oc-sessions.txt` |
| Status overlay | `oc-status.txt` |
| Help modal | `oc-help.txt` |
| Running turn | `oc-running.txt` |
| Settled turn | `oc-conversation.txt` |

Older variants (`oc-conv.txt`, `oc-conv2.txt`, `oc-new-session.txt`,
`oc-helppage.txt`, `oc-slash-full.txt`) are kept for comparison.

## Chrome grammar
- No full-width box borders on the composer. The prompt area is delimited by a
  heavy left/right bar pair: `┃` on both sides, and a `╹` + `▀▀▀▀` bottom edge:
      ┃
      ┃  Ask anything… "Fix broken tests"
      ┃  Build · DeepSeek V4.1 Flash Free Default / OpenCode · high
      ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
- Status footer row (bottom): left = cwd, right = hints:
      /tmp                                      shift+tab agents  ctrl+p commands
- Version in the bottom-right corner: `2.4.3`
- Centered ASCII wordmark at the top of the empty state:
      █▀▀█ █▀▀█ █▀▀█ █▀▀▄ █▀▀▀ █▀▀█ █▀▀█ █▀▀█   (with a `▄` above)
      /update to install v2.4.4
- While running: spinner line at bottom-left, `esc interrupt`, and a right-aligned
  token meter `16.7K (8%)`; dotted progress `⬝⬝⬝⬝⬝⬝⬝⬝`

## Conversation
- User message echoed inside the same `┃` bars as the composer.
- Assistant block, then a metadata footer line, dim:
      Build · DeepSeek V4.1 Flash Free · 22.8s · 123.8 tok/s
- Collapsed tool-run summary line: `+ 6 commands, 7 thoughts`
- Session title bar at the very top: ` One-line repo explanation     +`

## Overlays (centered modal, no heavy border, just a title + right-aligned esc)
- Command palette (ctrl+p): title "Search commands", right "esc".
  Groups: "Suggested", "VCS", "System". Rows are `label` + right-aligned binding,
  e.g. `Switch model   ctrl+x m`, `View status   ctrl+x s`.
- Slash menu: floats in a `┃ ... ┃` box ABOVE the composer. Rows:
  ` /agents       Switch agent`  (name padded, then description)
- Status (ctrl+x s): title "Status", body "No MCP servers".
- Agents (shift+tab): switches the mode/agent for the next message.

## Command set observed (implement these)
/agents /auth /automation /btw /cd /clear /connect /continue /debug /diff
/help /models /update ... (see oc-commands.txt for the full list)

## The picker pattern (identical across themes / models / sessions)
Every list dialog in OpenCode is the same component:
    <Title>                                    esc        <- title row, right-aligned esc
    <input line: "Search themes"/"Search models"/"Search sessions in <dir>">
    <group heading, e.g. Recent / Today / all projects>
    ▪ <selected row>                                          <- ▪ marks the cursor row
      <other rows...>
    <footer key hints, right-aligned, e.g. "connect integration ctrl+a   favorite ctrl+f">
For sessions the footer is: `all projects ctrl+a    delete ctrl+d   rename ctrl+r`
For models: `connect integration ctrl+a    favorite ctrl+f`
Themes show a colour swatch `▪` before the active theme name.
Layout: the dialog is centered, ~45 cols wide, floating over the dimmed transcript.

## Modal footer convention
Every modal ends with a right-aligned action footer, and dialogs with a primary
confirm show `ok enter` centered at the bottom:
    Help                                    esc/enter
    Press ctrl+p to see all available actions and commands in any context.
                                                              ok enter

## /help in OpenCode is deliberately tiny
It does not list keys; it points at ctrl+p. agt keeps a fuller help page (better),
but the palette itself should carry the weight: grouped, searchable, with the
footer hint row per group.

## Animations (captured 2026-02, opencode 2.4.3)

### The working meter (the only animation that matters)
While a turn runs, the row above the footer's bottom line is:

```
 ⬝⬝⬝■■■■■ esc interrupt                                    15.9K (8%)  ctrl+p commands
```

- Exactly **8 cells**, each `■` (filled) or `⬝` (empty).
- It is a **moving run of 5 lit cells travelling right, wrapping**: run length is
  stable at 5 (occasionally 2-6 is observed mid-redraw — a capture artifact, not a frame).
- Leading indent is one space, then the meter, then one space, then `esc interrupt`.
- Right side of the same line: token count `15.9K (8%)` and `ctrl+p commands`.
- It is a **marquee**, not a fill-meter: position advances, count stays ~constant.
- Frame interval ~100-150 ms.

### The braille spinner
On tool-call / sub-step lines, the classic 10-frame cycle, in this exact order:
```
⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏
```
Observed cycle: `⠇ ⠏ ⠙ ⠹ ⠸ ⠼ ⠴ ⠧ ⠇ ⠏ ⠋ ⠹ ...` — i.e. the standard order above,
~80-150 ms per frame.

### Composer box (not an animation, but it frames the above)
```
  ┃
  ┃  <typed text>
  ┃
  ┃  Build · <model> · high
  ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
```
- `┃` (heavy vertical) as the left gutter on every composer row.
- Bottom edge is `╹` followed by `▀` (upper block) for the full width.
- No right border, no top border. The `╹`/`▀` is the only horizontal rule.

### Tabs
With >1 session open, a tab strip sits on row 1:
```
   One-line repo explanation       Counting slowly to three      +
```
Three-space indent, three spaces between tabs, `+` at the end.
