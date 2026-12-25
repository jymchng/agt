# Plugins: how the TUI draws rows

Everything between a session's items and the rows on screen. All of it runs in
the TUI process. Rendering is hot: a table nobody layered costs one dictionary
lookup, so do heavy work once and cache it in your plugin.

**A renderer that fails never costs a row.** When it raises or returns something
that is not rows, agt draws its own row instead and records the failure
against the plugin: once, with a count.

**Rows** are a list of `rich.text.Text`, one per terminal row. A string, or any
Rich renderable (`Panel`, `Table`, `Syntax`), alone or in a list, is laid out for
you.

## Tables

| Table | Key → value |
| --- | --- |
| `tui.rows` | entry kind (`user`, `agent`, `header`, `tool`, `reasoning`, `notice`, `plan`, or your own) → `fn(transcript, entry, width) -> rows` |
| `tui.tool.rows` | tool name, verb, or `*` → `fn(draw, tool, args, **fields) -> rows` |
| `tui.tool.verbs` | tool name → the verb shown (`edit_file` → `Update`) |
| `tui.tool.traits` | verb or tool name → `ToolTraits(bracket, diff, group, collapse)` |
| `tui.tool.groups` | clause of a collapsed run → `(word, noun for one, noun for several)` |
| `tui.tool.results` | tool name → `fn(ToolOutcome) -> str`, the words after `⎿` |
| `tui.item.kinds` | item kind → `fn(draw, transcript, item)`, which adds entries |
| `tui.focus.kinds` | entry kinds the focus view keeps |
| `tui.markdown.blocks` | block → `Block(match, render)`; a plugin's are tried before agt's |
| `tui.markdown.inline` | `bold`, `italic`, `code`, `strike`, `link` → `fn(text, url) -> (text, style)`; a new name → `Inline(pattern, render)` |
| `tui.markdown.fences` | fence tag or `*` → `fn(code, tag, *, width, indent) -> rows` |
| `tui.syntax.keywords`, `tui.syntax.comments`, `tui.syntax.aliases`, `tui.syntax.tokens` | the small lexer's vocabulary and token styles |
| `tui.syntax.highlighters` | language → `fn(line, language) -> [(text, token)]`, a whole lexer |
| `tui.diff.syntax` | file extension → `(comment markers, quote characters)` |
| `tui.sanitize.rules` | step → `fn(text, tabstop, report) -> text`, in order; new ones run last |
| `tui.context.sections` | block of `/context` → `Section(order, fn(report, width, *, expanded) -> rows)` |
| `tui.context.labels`, `tui.context.notes` | context category → its words |
| `tui.limits` | the numbers below |
| `tui.parts` | the row builders below, by name |

### A tool's own rows

```python
from agt.tui.transcript import ToolTraits

def activate(api):
    # Runs of tools collapse into one line; keep this one on screen.
    api.registry("tui.tool.traits").add("Weather", ToolTraits(collapse=False))

    def weather(draw, tool, args, *, details, **fields):
        head = draw(tool, args, **fields)[:1]           # agt's own "● Weather Oslo"
        return [*head, f"     {details['data']['sky']}"]

    api.registry("tui.tool.rows").add("Weather", weather)
```

`details` holds the recorded call: `input` (the arguments), `output` and `data`
(the result's structured data), sanitised. While a call runs, only `input` is
there, so read the others with `.get`. `fields` are `tool_row`'s: `ok`, `running`,
`awaiting`, `rejected`, `output`, `duration_ms`, `width`, and so on. The same
renderer draws the call in the transcript, on the agent page and above a running
command's live output.

### Markdown

```python
import re
from agt.tui.markdown import Inline

def activate(api):
    api.registry("tui.markdown.inline").add(
        "ticket", Inline(re.compile(r"\b[A-Z]+-\d+\b"), lambda m: (m[0], "bold cyan")))
    api.registry("tui.markdown.fences").add(
        "mermaid", lambda code, tag, *, width, indent: draw_graph(code, width))
```

A `Block`'s `match(lines, index)` returns `(lines consumed, data)` or `None`, so a
block may span lines (a table). An answer is re-rendered as it streams in: expect
half-finished input.

### Sanitising

`tui.sanitize.rules` is what keeps escape sequences in a model's or a program's
output away from the terminal. Removing `escapes`, `c1` or `c0` gives that up. A
rule that fails is replaced by agt's own.

## Limits

`api.registry("tui.limits").add("tool.output_rows", 20)`

| Name | agt's | What |
| --- | --- | --- |
| `user.max_lines`, `user.keep_lines` | 12, 4 | when a prompt is condensed, and to how much |
| `tool.output_rows`, `tool.diff_rows`, `tool.diff_context` | 6, 10, 3 | under a tool call |
| `tool.result_lines` | 4 | output lines kept from a recorded result |
| `tool.result_width`, `tool.diff_gutter` | 76, 5 | cells |
| `answer.max_width`, `answer.indent` | 100, 2 | cells; a width of 0 removes the cap |
| `live.tail_lines`, `live.hint_after`, `live.tick_seconds` | 2, 15, 1 | a running command |
| `diff.max_rows`, `diff.word_ratio` | 2000, 0.5 | `/diff` and edit prompts |
| `context.suggest_pct` | 60 | when `/context` suggests `/compact` |
| `sanitize.max_line_cells` | 10000 | where one line is cut |

## Parts

`tui.parts` holds the functions rows are assembled from, each with the signature
of agt's own (read it in the module named). Replace, wrap, or remove one:

```python
api.registry("tui.parts").wrap(
    "turn.verb", lambda old: lambda seconds, **kw: "Pondered")
```

| Module | Parts |
| --- | --- |
| `transcript` | `user.band`, `answer.rows`, `answer.metadata`, `reasoning.rows`, `notice.rows`, `sticky.prompt`, `queue.rows`, `row.gap`, `turn.summary`, `turn.verb`, `tool.verb`, `tool.summary`, `tool.result`, `tool.lead`, `tool.diff`, `tool.diff.line`, `tool.output`, `tool.elision`, `tool.duration`, `format.clock`, `format.turn_seconds` |
| `items` | `tool.target` |
| `tool_result` | `result.error`, `.waiting`, `.running`, `.background`, `.rejected`, `.monitor`, `.skill`, `.cron`, `.task`, `format.lines` |
| `live_tail` | `live.rows`, `live.running`, `live.hidden`, `live.hint`, `live.command`, `format.span` |
| `diff` | `diff.rows`, `diff.parse`, `diff.file`, `diff.header`, `diff.line`, `diff.note` |
| `markdown` | `markdown.rows` |
| `context_rows` | `context.grid`, `.sidebar`, `.share`, `.footer` |
| `background_shell` | `background.text`, `.pill`, `.focused_pill`, `.summary`, `.manage_hint` |
| `tool_execution` | `activity.line`, `.result`, `.error`, `.verb`, `.target` |

## Points

| Point | Kind | Value and context |
| --- | --- | --- |
| `tui.items` | filter | a session's items before they become entries (`transcript`) |
| `tui.transcript.entries` | filter | the entries a repaint draws (`transcript`); not the answer still streaming |
| `tui.row.lines` | filter | one entry's finished rows (`entry`, `width`, `transcript`) |
| `tui.sanitize.text` | filter | text after sanitising; must be idempotent |
| `tui.context.report` | filter | the report `/context` draws |

```python
@api.filter("tui.sanitize.text")
def redact(text, **context):
    return SECRET.sub("••••", text)
```

The open session is read and drawn again on `plugins.changed`.
