# TUI style guide (agt)

The TUI's look follows the reference design: a quiet, rule-headed, narrative
interface where every surface shares one palette, one glyph set and one status
line. **Never** name a colour or a non-ASCII character directly — always go
through `agt.tui.theme`.

## The pieces you build with

```python
from agt.tui.theme import glyphs, palette, style, style as _s
from agt.tui.widgets import fit, rule_text, badge, kv_rows
from agt.tui.pages.base import PageBase, rule
from agt.tui.notice import Notice
from agt.tui.permission_prompt import prompt_rows   # a request as the approval prompt
```

- `style("muted")` → a Rich `Style`. Use `Text.append(..., style=style("muted"))`.
- `glyphs()` → `.bullet ●`, `.diamond ◆`, `.prompt ❯`, `.ok ✓`, `.fail ✗`,
  `.warn !`, `.info ·`, `.sep ·`, `.ellipsis …`, `.right →`, `.up ↑`,
  `.down ↓`, `.elbow └`, `.ring ◜…`, `.meter_full ▰`, `.meter_empty ▱`,
  `.effort_mark ◉`, `.reason ∴`. The `/context` grid has its own four cells —
  `.context_full ⛁`, `.context_part ⛀`, `.context_free ⛶`, `.context_buffer ⛝` —
  and the ASCII glyph set keeps four *distinct* characters for them, because a
  grid of `#` and `.` alone cannot show the boundary cell or the reserved band.
- `rule(title, width=w, note="3 total")` → `── sessions ──────────── 3 total ──`.
- `fit(text, width)` → truncates with `…`. `kv_rows([(label, value)], width)`
  → aligned label/value rows.
- Tokens: `text muted subtle frame accent user_bg success warning danger info
  agent diff_add diff_del diff_add_bg diff_del_bg diff_add_word_bg
  diff_del_word_bg`. Mode tokens: Safe→`success`, Plan→`info`,
  Yolo→`danger`.
- A diff (a `workspace.diff` reply, a tool result that is unified diff text) is
  never printed line by line: run it through `agt.tui.diff.render_diff(text,
  width)`, which numbers the lines, bands added/removed rows, emphasises changed
  words and bounds its syntax colour to comments and strings. Use
  `is_unified_diff(text)` to decide.
- An **untracked** file is a file git has never seen, so `git diff` reports
  nothing for it; `workspace.diff` synthesises its addition diff (git's own
  `diff --no-index -- /dev/null <path>`, with `new file mode`, a `@@ -0,0 +1,N @@`
  hunk, and `Binary files … differ` rather than bytes) and flags it in
  `files[].untracked`. A renderer draws that as
  `render_diff(text, width, untracked={"notes.txt"})` — the header row becomes
  `◆ notes.txt untracked` — and never infers the badge from a `new file mode`
  header, which a *staged* new file also has.
- `sanitize(text)` → the one sanitiser for daemon text (`agt.tui.sanitize`):
  it strips ESC/C1 sequences, bidi and zero-width characters, shows other
  control cells as `^G`, simulates `\r` and expands tabs. Every transcript
  entry, notice and footer fragment already passes through it, so **never**
  interpolate raw model, tool, process or hook text into a `Text` yourself —
  build a `Text` and let `Transcript`/`Notice` render it, or call `sanitize`
  for a new surface.

## Page contract

Every page subclasses `PageBase` and yields the shared chrome:

```python
def compose(self):
    yield from self.compose_base()      # the title rule, first
    with Vertical(id="<page>-body"):
        ...                            # the page's body
    yield from self.compose_dock()      # notice row + status line, last
```

`PageBase` gives you `self.client` (runtime), `self.store` (UIState),
`self.navigator`, `self.page_name`, `self.page_note` (the right-hand note on
the title rule), `self.show_notice(severity, message)`, `self.refresh_status()`,
`self._safe_notify(msg, severity)`. Update `self.page_note` then call
`self.on_resize()` (or re-`update` the title) so the rule reflects it.

Set `DEFAULT_CSS` with Textual theme variables only (`$background`, `$surface`,
`$panel`, `$text-muted`, `$accent`, `$primary`) — never hex colours. Tables get
`table.show_header = False` and `border: none`, `background: $background`.

## Row shapes

Table rows are Rich `Text` cells; the first column is a one-cell status marker
in the status's token:

```python
token = {"running": "success", "idle": "info", "failed": "danger"}.get(s, "muted")
marker = glyphs().bullet if token in ("success", "info") else glyphs().info
table.add_row(Text(marker, style=style(token)), name, Text(status, style=style(token)), key=id)
```

Detail sections use `kv_rows(...)` or a muted `label  value` Text. Empty states
are one muted sentence in the page's own voice — never `(no rows)`.

Hint rows under the content list the page's keys with the key in `accent` bold
and the verb in `muted`, separated by `glyphs().sep`.

### A running shell command (REND-10)

`agt.tui.live_tail` owns the live block, so no page builds it by hand:

```python
from agt.tui.live_tail import LiveTails, LiveTailTicker, BACKGROUND_KEY

self._live_tails = LiveTails()                     # one per session page
self._live_tails.absorb(envelope)                  # started / output / completed / failed
rows = self._live_tails.render(width, indent=2)    # [] when nothing runs
self._ticker = LiveTailTicker(self._redraw_transcript, active=lambda: self._live_tails.active)
self._ticker.attach(self)                          # on_mount: one tick per second
```

The block is the tool header (`● Bash(<command>)`, from the same
`transcript.tool_row` the finished call uses) and under it the last
`TAIL_LINES` output lines, then `… +N lines (<elapsed> · timeout <t>)`, then —
once the call has run 15 s — `(ctrl+b ctrl+b (twice) to run in background)`.
The elapsed time ticks because the page repaints once a second; the window's
height is fixed, so lines are truncated, never wrapped. When the call finishes
the block disappears and `Transcript.add_tool`'s three-line `⎿` preview takes
its place.

The key in the hint is `live_tail.BACKGROUND_KEY`, never a literal in a row:
inside tmux the prefix *is* Ctrl+B, which is why the hint prints it twice.

### The sticky prompt header (TERM-09)

`agt.tui.transcript.sticky_prompt_row(text, width=…)` builds the one dim row
that repeats the last prompt once it has scrolled out of the viewport:

```text
❯ what does this repo do?
```

It is `accent` for the caret and `subtle` for the words — the header is a note
about what was asked, not a second copy of the answer — and it is cut with `…`
rather than wrapped, because it is exactly one row and the composer must not
move as it appears.

Where it goes, and when, is `SessionPage`'s decision, and it needs two facts
that only the record can supply:

- **where the prompt's rows start.** `Transcript.render(width, marks=…)` fills
  `marks["last_prompt"]` with `(row_index, text)`, because counting rows from
  outside the renderer is guesswork once answers wrap and tool runs collapse;
- **whether that row is on screen.** Compared against the viewport's
  `scroll_y` *minus its top padding* — the conversation carries one padded row
  above the transcript, so a plain `row_index < scroll_y` reported row 0 as
  scrolled away and the header repeated a prompt sitting two rows below it
  (found live in tmux).

**Scrolls are messages.** Textual has no `Scroll` event, so
`agt.tui.scroll_view.ConversationScroll.watch_scroll_y` posts
`ConversationScroll.Scrolled` and the page answers it. This matters more than
the header: the page used to define `on_scroll`, which nothing ever called, so
both the header *and* TERM-04's auto-follow pill were dead in the real runtime
while their unit tests (which called the handler directly) passed. A TUI test
that invokes a handler proves the handler, never the wiring — scroll the real
widget in a test, and scroll a long transcript in tmux before believing either.

### The model's reasoning (REND-11, REND-12)

The reference splits reasoning across its two views, and so does agt — one
function per view, no page builds a row by hand.

**Detailed view (Ctrl+O):** `agt.tui.transcript.reasoning_rows` owns the row.

```python
from agt.tui.transcript import reasoning_rows

rows = reasoning_rows(thinking_text, width=width)
```

The anatomy is one `∴ <summary>` row, inset to the answer's column and drawn in
`subtle`, because reasoning is a note *about* the answer and must never
out-shout it. The summary is one row, collapsed to a single line and cut to the
measure with `…`: thinking arrives as a stream of deltas full of newlines, and a
wrapped paragraph of raw chain-of-thought is noise. `Transcript.add_reasoning`
is the model's entry point and `items.thinking_items` the item-log one — a
rebuild draws reasoning **where it happened**, interleaved with the speech, never
collected at the end of the turn (that would say the model reasoned after it
answered).

**Collapsed view:** reasoning is folded into the run's grouped line, not drawn
as a row — `Transcript.render` counts reasoning entries into the same counter a
collapsed tool run uses, so a turn reads `+ Thought for 8s, ran 1 command,
read 1 file`. That is Claude Code's own split: its detailed capture
(`12-transcript-view-ctrl-o.txt`) shows `∴ Reading project files` with no
duration, and its collapsed captures show `Thought for 8s, read 1 file` with no
`∴` row. Drawing both would put the same fact on screen twice.

The duration is the daemon's measurement of the reasoning span, carried on the
`thinking` item's `payload.duration_ms`; consecutive reasoning spans before a
run's line add up, because the reader wants the time the turn spent thinking.
A reasoning item with no duration still counts (`1 thought`) and says nothing
about time: no measurement is invented, never shown as `Thought for 0s`.

## Checks before you report

```
cd /root/python_projects/agt/agt-0.1.0
.venv/bin/python -m pytest tests/tui -x -q        # must pass
.venv/bin/python -c "import agt.tui.pages.<yours>"
```

Widget ids that tests query (keep them): `#sessions-table`, `#tasks-table`,
`#task-title`, `#approval-detail`, `#activity-table`, `#workspaces-table`,
`#settings-runtime`, `#settings-dialog-text`, `#agent-meta`, `#palette-input`,
`#palette-list`.

## The approval prompt

A permission request is drawn by `agt.tui.permission_prompt.prompt_rows(request,
width, ...)` — pure rows, no Textual import — and not hand-built by a page
(PERM-01). The anatomy is fixed: title (with `· from the <name> agent` for a
child), optional `Tip:`, the call's intent, a rule, the exact subject, a rule,
the reason, the question, `❯`-marked numbered options, then the agt line
(requester, risk, expiry, other clients) and `Esc to cancel · Tab to amend`.
Every subject wraps internally and is never truncated — the user is approving
that text — and anything the daemon does not report (`risk`, `expires_at`) is
omitted, never defaulted.
