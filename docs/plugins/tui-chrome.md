# Plugins: the chrome of the TUI

Colours, glyphs, the footer, the running line, notices and the formatters, all
in the TUI process. The rules of [tui-rendering.md](tui-rendering.md) hold here
too: a plugin that fails is recorded once and agt's own words are drawn.

## Tables

| Table | Key → value |
| --- | --- |
| `tui.themes` | theme name → `Theme`. `/theme`, the picker and `[ui] theme` all choose from it |
| `tui.theme.backgrounds` | theme name → `(r, g, b)`, what its panel tint is derived from |
| `tui.palette` | token → colour, or `fn(colour, theme) -> colour`, in every theme. A new name is a new token for `style()` |
| `tui.glyphs` | field of `Glyphs` → glyph (or tuple of frames), or `fn(glyph, theme)` |
| `tui.status.segments` | segment → `StatusSegment(order, render, side)` of the footer |
| `tui.status.modes` | permission mode → `(mark, words, token)`, *mark* being `go` or `pause` |
| `tui.mode.labels` | permission mode → its name in `/status` |
| `tui.status.tokens` | domain status (`running`, `failed`, …) → palette token |
| `tui.status.sources` | instruction file kind → its name in `/status` |
| `tui.spinners` | `turn` → frames of the running line. The tool, hub and compaction spinners are glyphs |
| `tui.verbs` | `Brewed` → `Brewing`: the verbs of a turn, finished and running |
| `tui.tips` | name → a tip shown under a long turn |
| `tui.notice.kinds` | severity → `NoticeKind(token, word, glyph, title_token)`; a new name is a new severity |
| `tui.notifications` | runtime event type → `Notification(build, preference, timeout)` |
| `tui.hub.states` | session state → `HubState(glyph, token, words, group)` in the agent hub |
| `tui.hub.groups` | title → `HubGroup(order, blurb)`. A session whose group is not here is shown under `Completed` |
| `tui.goal.states` | goal state → `GoalState(glyph, words, token)` in `/goal` |
| `tui.dialog.tabs` | tab of `/status` → `Section(order, fn(snapshot, width) -> rows)` |

Footer segments agt has: `mode` 0, `cycle_hint` 10, `interrupt` 20,
`transcript` 30, `goal` 40, `agents` 50, `tasks` 60, `manage_hint` 70, `hint` 80
on the left; `model` 0 on the right. When the row is too narrow the left side
gives up its highest orders first.

Two promises stand above a plugin: under `NO_COLOR` no colour is drawn, and on a
terminal limited to ASCII a glyph that is not ASCII is ignored.

## Components

| Component | Constructed as |
| --- | --- |
| `tui.status_line` | a subclass of `StatusLine(state)`, with `render(width) -> Text` |

## Points

| Point | Kind | Value and context |
| --- | --- | --- |
| `tui.text` | filter | a string about to be drawn; `where`: `footer`, `running`, `meter`, `tip`, `notice`, `dialog`, `rule` |
| `tui.notice` | filter | a `Notice` about to be drawn; `NONE` draws nothing |
| `tui.hub.sessions` | filter | the `HubSession`s of the hub; `rows`, what the daemon said of them. Set a session's `state` here |
| `tui.motion` | filter | the animation level as the TUI starts: `full`, `reduced` or `off` |
| `tui.table.styled` | event | `table`: a `DataTable` that was given agt's look |

## Parts and limits

In `tui.parts`, each with the signature of the function it stands for:
`format.tokens`, `format.duration`, `format.model`, `format.context_band`,
`format.cost`, `format.relative_time`, `format.size`, `format.goal_elapsed`,
`running.line`, `running.tokens`, `running.elapsed`, `running.tip`,
`running.tip_row`, `running.rows`, `turn.verb`, `turn.running_verb`,
`meter.cells`, `meter.usage`, `meter.row`, `status.second_row` (the blank row
under the footer), `status.sentence`, `dialog.tabs`, `dialog.footer`,
`dialog.features`, `rule`, `badge`, `kv`, `hub.counts`, `hub.group`, `hub.row`,
`goal.summary`, `follow.pill`, `minimum.notice`.

In `tui.limits`: `running.counters_after`, `running.tip_after`,
`running.tip_seconds`, `goal.breath_seconds`, `goal.breath_depth`,
`meter.context_cells`, `hub.name_width`, `follow.slack` (rows from the end that
still count as following), `minimum.columns` and `minimum.rows` (the smallest
terminal agt draws in), `session.paint_seconds` (between repaints of an answer),
`compact.keep` (messages a bare `/compact` keeps), `spellcheck.seconds`.

## Example

```python
"""A theme, the git branch in the footer, a spinner and two French words."""

import subprocess
from functools import lru_cache

from agt.tui.statusline import StatusSegment
from agt.tui.theme import load_theme

WORDS = {"? for shortcuts": "? pour les raccourcis", "esc to interrupt": "échap pour interrompre"}


@lru_cache  # the footer is drawn often: ask git once
def branch(cwd):
    found = subprocess.run(["git", "-C", cwd or ".", "branch", "--show-current"], capture_output=True, text=True)
    return found.stdout.strip()


def activate(api):
    api.registry("tui.themes").add("sunset", load_theme("dark").with_colors("sunset", accent="#ff8800"))
    api.registry("tui.glyphs").add("ok", "✔")
    api.registry("tui.status.segments").add(
        "branch", StatusSegment(5, lambda line: (f"on {branch(line.state.cwd)}", "info"))
    )
    api.registry("tui.spinners").add("turn", ("◐", "◓", "◑", "◒"))
    api.registry("tui.verbs").add("Pondered", "Pondering")
    api.registry("tui.parts").add("format.cost", lambda *args, **kwargs: "")
    api.filter("tui.text", lambda text, where, **_: WORDS.get(text, text))
```
