# UI and animation deltas: agt vs Claude Code, 2026-12-07

A like-for-like side-by-side run, taken because the owner reported that "UI and
animations don't align". Both TUIs were driven in tmux at the **same pane size
(100x32)** with the **same prompts**, in sibling git-initialised directories
(`/tmp/ccside/cc` and `/tmp/ccside/agt`, each with one file `a.txt`), on the
same model. Raw pane dumps live in
`claude-code-parity/docs/cc-parity/captures/live-2026-12-07/`.

Claude Code: v2.1.337. agt: `uv run agt` at `HEAD 8dbc60b` plus the
uncommitted settings/hooks work (which touches no render path).

## The runs

| prompt | Claude Code | agt |
| --- | --- | --- |
| `hi` | `● Hi! What can I help you with?` then `✻ Sautéed for 5s · done 3:32 AM` | `● Hi! What can I help you with?` then `✻ Cooked for 1s · done 3:32 AM · 13 tokens` |
| `run: sleep 6 && echo done` | `Ran 1 shell command`, `● done`, `✻ Cogitated for 12s · done 3:33 AM` | (turn partly denied) |
| `count slowly: run sleep 9 && echo ok` | `Thought for 7s, ran 1 shell command`, `● ok`, `✻ Sautéed for 20s` | `● Ran 1 command.`, `● Bash(sleep 8 && echo ok)`, `⎿ Running… (0s · timeout 2m)`, approval dialog, then `● ok`, `✻ Crunched for 24s · done 3:37 AM · 5 tokens` |

## Deltas, in the order a user meets them

### 1. No spinner in the running line — the mark is static (`✻`)

Claude Code's live line animates the *mark*, not the word: the glyph cycles
`✢ → ✶ → ✻ → * → · → ✽` about every 120 ms while the turn runs
(`agent-hub-research.md`: "the glyph cycles `✢ ✶ ✻ * · ✽`").

agt draws a fixed `✻` (`running.running_line` takes no frame). Captured
evidence: three agt captures 3 s apart all read `✻ Working… (15s)`, `(18s)` —
the mark never changed.

**Fix**: `running_line(..., frame=...)` selects from a 6-glyph cycle
`("✢", "✶", "✻", "*", "·", "✽")` (ASCII: `("*", "+", "x", "*", ".", "o")`),
fed by the app's existing animation clock (`app.state.frame`, already threaded
into the transcript as `Transcript.frame`).

### 2. Running-line counters: no `· tokens`, and no `↓` until the first delta

Claude Code: `✢ Burrowing… (7m 26s · ↓ 128.8k tokens · deep in thought)`,
`✻ Burrowing… (3s · ↓ 25 tokens)` — the token count appears with the *first*
streamed token, and the shape is `(<elapsed> · ↓ <n> tokens)`.

agt: `✻ Working… (15s)` — no token count at all in the capture, even though
the settled footer later claims `5 tokens`. agt counts streamed output words
(`session._turn_tokens += len(text.split())`), and only draws `↓ N tokens`
when `> 0`. Those are compatible; the capture missed the count because that
turn's text arrived in one chunk *after* the tool call. Fine — but **the
counter is not repainted while it changes**: `_paint_running_line` runs from
`_redraw_transcript`, which stream deltas throttle to one paint per
`STREAM_PAINT_SECONDS`. A long tool call leaves the line frozen.

**Fix**: repaint the running line on the animation tick too, so the clock and
the token count advance at the same cadence as the spinner.

### 3. No state suffix after the counters (`thinking`, `thought for 7s`)

Claude Code: `(33s · ↓ 292 tokens · thinking)`, `(39s · ↓ 436 tokens · thought
for 7s)`, `(7m 26s · ↓ 128.8k tokens · deep in thought)`. agt never adds a
third field.

**Fix**: draw `· thinking` while reasoning deltas arrive and nothing else is
happening, `· running 1 shell command` while a foreground Bash is in flight,
and `· thought for Ns` once the thinking block has ended.

### 4. Tool rows: agt's grammar matches the captures, so it stays

The live CC run drew this for a slow shell call:
```
● Waiting nine seconds and printing completion · 2s
  ⎿  $ sleep 9 && echo ok (3s)
```
and the compacted-run summary in the same session read `Thought for 7s, ran 1
shell command`.

agt drew:
```
● Bash(sleep 8 && echo ok)
    ⎿ Running… (0s · timeout 2m)
```

**Checked against the stored reference captures before changing anything, and
agt is right on the parts that matter**:

* `● Bash(<command>)` is what every stored capture shows
  (`captures/tui/16-edit-write-bash-results.txt`: `● Bash(make test)` over
  `⎿  python3 calc.py`; `captures/tui/20-bash-long-running.txt`:
  `● Bash(make slow)`), with **no** `· Ns` on the header. The `· 2s` form in
  the live run is a different render mode (a description instead of
  `Bash(<cmd>)`), not the transcript template.
* `⎿  $ <cmd> (<Ns>)` appears in **no** capture. Every `⎿` row under a `Bash`
  call carries the command's own output (`⎿  for i in 1 2 3 4 5 6 7 8; do …`)
  or `⎿  Running…`, and `⎿  Running… (3s)` is the only counted form.
* The gutter is right: the capture's bytes are `  ⎿ ` + NBSP + text, i.e. two
  columns in, the elbow, then one cell of gap — which is
  `tool_result.RESULT_INDENT`/`RESULT_GAP`.

So no change here. What *was* wrong is the running row underneath: agt's
`⎿ Running… (0s · timeout 2m)` never counted up because the timer only ran
from the live-tail ticker, which is fixed by delta 1/2's repaint change.

### 4b. `(ctrl+b ctrl+b (twice) to run in background)` — not ported

The live run showed that hint under a foreground shell call. No stored capture
has it, and agt already prints `Running in the background (↓ to manage)`
(`tool_result.background_line`) once a call *is* backgrounded. Adding a
key chord agt does not bind would be a hint that does nothing, so this stays
out until the key exists.

### 4c. `● Ran 1 shell command` sits at the block's inset, not column 0

In the live CC run the summary line is indented two columns (`  Ran 1 shell
command`); in the stored captures it is flush left in the transcript
(`captures/tui/messaging/19-live-agt-session-message-lines.txt`). agt keeps
column 0 with the `● ` mark, which is the stored majority.

### 5. Collapsed activity summary wording

Claude Code (every stored capture): `Ran 6 shell commands`,
`Thought for 7s, ran 1 shell command`, `Read 3 files`,
`Searched for 2 patterns, read 4 files`, joined with `", "` after the first
part (`research/tool-groups.md` §5).

AGT (before this slice): `● Ran 1 command.` — a trailing period, `command` for
a shell call, and agt's own clause order.

**Fix (landed)**: `summary_row` now emits `Ran 1 shell command` / `Ran 6 shell
commands`, puts the reasoning span first (`Thought for 7s, ran 1 shell
command`), orders the rest as reads → writes → thoughts → shell per the
reference's table, joins with `", "`, capitalises only the first clause, and
drops the closing period.

### 6. Closing line: verb vocabulary is a different set

The reference's finished-turn verbs, counted across every capture:
`Lassoed (20), Churned (20), Tidepooled (19), Cooked (18), Rustled (17),
Grepped (16), Combed (15), Sautéed (13), Crunched (11), Brewed (10), Baked
(10), Worked (9), Pruned (8), Bushwhacked (8), Stitched (7), Fiddled (7),
Scribbled (6), Beachcombed (6), Sleuthed (5), Cogitated (4), Soldered (3),
Dowsed (3), Chiselled (3), Charted, Calibrated`.

agt's set is `("Worked", "Cooked", "Cogitated", "Crunched", "Brewed", "Baked",
"Noodled")` — all real Claude Code verbs except `Noodled`, but it omits the
reference's most common ones (`Lassoed`, `Churned`, `Tidepooled`, `Rustled`,
`Grepped`, `Combed`, `Sautéed`).

**Fix**: adopt the reference's full vocabulary (plus `Noodled`, which the
owner's earlier captures used) and a participle for each, since the running
line speaks the same table via `running_verb()`.

### 7. `· done <time>` — present in both; `· N tokens` is agt-only

Claude Code's stock line is `✻ <Verb> for <dur> · done <h:mm AM>` and **never**
shows a token count. agt appends `· 13 tokens`. This one is the owner's own
named first-exchange contract (`AGENTS.md` ruling 7:
`✻ Brewed for 2s · done 4:18 PM · 13 tokens`), so it stays — recorded here as
a deliberate divergence, not a bug.

### 8. Footer never says `esc to interrupt`

Claude Code: `⏸ manual mode on (shift+tab to cycle) · esc to interrupt · ← 3
agents`, i.e. `esc to interrupt` while the turn runs.

AGT's captured footer during the whole run: `⏸ manual mode on · ? for
shortcuts … gpt-6-luna` — no interrupt hint. (The `(shift+tab to cycle)`
parenthetical after `manual mode on` is a **live-run difference that the stored
captures contradict**: eleven stored captures read `⏸ manual mode on · ? for
shortcuts` with no parenthetical, so `mode_segment`'s existing rule stands and
the live capture is the outlier — likely a newer build. Not ported.)

The cause is in the code: `statusline.INTERRUPT_HINT` only prints when
`StatusState.state` is one of `{"working","thinking","recovering"}`, and
`app._status()` sets `working` only from `runtime_status["agents"]["working"]`
or `self._driving`; the session page's `_turn_started` never fed it. A turn
submitted from the page therefore ran with an idle footer.

**Fix (this slice)**: `UIState.turn_running` is set by
`SessionPage._start_turn`/`_end_turn`; `app._status()` folds it into the
footer state, so the stop key is offered for exactly as long as the turn runs.
The same flag drives the animation clock, which is what lets the live line's
mark and counters advance.

### 9. The answer is drawn twice: partial `● Hi` then full `● Hi! …`

Seen in the very first capture: agt paints `● Hi` and a moment later the whole
sentence. Claude Code streams the same way, so a *streaming* partial render is
not itself wrong; what is wrong is that the partial is committed to the
transcript (the streamed entry is folded in) and then redrawn from the item
log, so a slow terminal can catch both states. Tracked here; the dedupe is in
`session._finish_stream`/`Transcript.finish_stream`.

### 10. No collapsed tool block before the tool row

Claude Code precedes the tool rows with the collapsed activity line
(`Ran 1 shell command`) even when the detail is shown; agt prints the tool row
first and the summary only after (in the settled state, `● Ran 1 command.`
sits *above* `● Bash(...)` — closer, but the summary is a separate bubble).

## Not a delta (checked, equal)

* The `❯` prompt band and its `❯ hi` echo.
* `● <answer>` at column 0 with prose at column 2.
* The composer box, placeholder and `⏸ manual mode on` pill grammar.
* `Ran 1 shell command` vs `Ran 1 command.` split-collapse behaviour.
