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
```

- `style("muted")` → a Rich `Style`. Use `Text.append(..., style=style("muted"))`.
- `glyphs()` → `.bullet ●`, `.diamond ◆`, `.prompt ❯`, `.ok ✓`, `.fail ✗`,
  `.warn !`, `.info ·`, `.sep ·`, `.ellipsis …`, `.right →`, `.up ↑`,
  `.down ↓`, `.elbow └`, `.ring ◜…`, `.meter_full ▰`, `.meter_empty ▱`.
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

## Checks before you report

```
cd /root/python_projects/agt/agt-0.1.0
.venv/bin/python -m pytest tests/tui -x -q        # must pass
.venv/bin/python -c "import agt.tui.pages.<yours>"
```

Widget ids that tests query (keep them): `#sessions-table`, `#tasks-table`,
`#task-title`, `#approval-detail`, `#activity-table`, `#workspaces-table`,
`#settings-runtime`, `#agent-meta`, `#palette-input`, `#palette-list`.
