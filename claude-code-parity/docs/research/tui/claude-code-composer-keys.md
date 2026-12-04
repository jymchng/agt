# Claude Code composer keys: Up, Down and related keys, with and without queued messages

- Status: desk study (documentation, changelog, issues, earlier captures) plus a code reading of
  agt's composer. No Claude Code session was started or touched for this document. Cells that
  need a hands-on observation are listed in section 6 with the probe that settles them
  (`scripts/research/probe-composer-keys.sh`, owner-run).
- Date: 2026-12-03. Claude Code versions: captures were taken on `2.1.333`; the documentation and
  changelog read here describe `2.1.335`. agt: integration wave 2 (`3de57f0`).
- Audience: the engineer who implements the composer behaviour. Every row has an ID (`U1`, `D3`,
  `E2`, ...) that tests and probes can cite.
- Companion files: [changelog extract](source-notes/claude-code-composer-keys-changelog-extract.md)
  (verbatim; 158 entries, some listed under two themes), [probe script](../../../scripts/research/probe-composer-keys.sh), parity
  rows in [`../../tui/claude-code-parity.md`](../../tui/claude-code-parity.md) section 2.2.

## 1. Evidence labels and sources

| Label | Meaning |
|---|---|
| **Observed** | Seen in a real Claude Code pane. Evidence is a capture in `docs/tui/research-captures/` (cited by number) or the UX study. |
| **Documented** | Stated by the official documentation (URL and section) or by the official changelog (version). The changelog is first-party release notes, so a bullet is Documented, but it describes a fix, not the whole behaviour. |
| **Claim** | A statement in a GitHub issue or comment (by users, or by a Claude Code maintainer in a comment). Not verified. |
| **Inferred** | Reasoned from the evidence above. Each has a reason. Treat as a hypothesis until a probe confirms it. |
| **Unknown** | Nothing found. A probe is named. |

Sources read (all fetched 2026-12-03):

- Changelog: <https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md> (newest
  version `2.1.335`), extract in [source-notes](source-notes/claude-code-composer-keys-changelog-extract.md).
- <https://code.claude.com/docs/en/interactive-mode.md>: "Keyboard shortcuts" table, "Vim editor
  mode", "Command history", "Queue messages while Claude works", "When Claude Code sends what you
  queued", "Take back what you queued".
- <https://code.claude.com/docs/en/keybindings.md>: Chat, History, Autocomplete, HistorySearch and
  Footer actions, reserved keys, vim interaction. Also `terminal-config.md` (paste cache) and
  `fullscreen.md` (nothing relevant beyond Ctrl+R in fullscreen).
- GitHub issues in `anthropics/claude-code`: #61600 (docs gap: edits to a recalled entry), #66379
  (docs gap: wrapped rows; a maintainer confirms the table row, 2026-08-17), #63670 and #62922
  (Up/Down skipped cursor movement on wrapped input before 2.1.169), #6275 (Up loses the draft,
  fixed by 2.1.20), #102146 (VS Code extension only: Up over a multi-line draft replaces it),
  #112617 (the transcript's `queue-operation` records `enqueue`, `popAll`, `remove`).
- Earlier evidence in this repository: `docs/tui/ux-research.md` sections 7, 11.3, 11.4 (captures
  `21-queued-input.txt`, `22-interrupt-then-queued-sent.txt`), `docs/research/tui/claude-code-tui-features.md`,
  `docs/tui/claude-code-hands-on-journal.md` (T-COMPOSER-01).

Not done, by rule: no agent attached to, or sent keys to, a live Claude Code session, and no
Claude Code was launched with another config (lessons-learned section 4).

## 2. The behaviour in twelve rules

Everything in the state table follows from these rules. Each is labelled.

1. **Rows, not lines.** Up and Down first move the cursor through *visual rows* (wrapped or
   hard-newline rows). History is reached only when the cursor is already on the first row (Up) or
   last row (Down). Documented (interactive-mode, Keyboard shortcuts; changelog 2.1.20, 2.1.169).
   The cursor keeps its column across short and blank rows. Documented (changelog 2.1.327).
2. **Queued take-back beats history.** While messages are queued, Up from the first row takes them
   back instead of walking history. Documented (same table row; "Take back what you queued").
3. **Take back takes everything.** All queued messages and commands leave the queue and are put in
   the input box, one per line, ahead of any text already typed. Enter queues the result again as
   one entry; clearing the box drops it. Documented ("Take back what you queued"). Observed for
   two messages with an empty composer (UX 11.4).
4. **Take back works with a draft.** The draft is not required to be empty. It stays, after the
   queued lines. Documented ("ahead of any text you had typed").
5. **Esc interrupts and the queue is sent.** Esc stops the turn; queued messages are then sent
   without further keys, and the draft is left alone. Documented (Esc row; "Press Esc to interrupt
   the turn without submitting your draft. Claude Code keeps what you queued and sends it right
   away"). Observed on 2.1.333 (capture `22`). Older versions pulled the queue back into the prompt
   on Esc (changelog 2.1.0, 2.1.69, 2.1.119, 2.1.295); that is no longer the documented path.
6. **Send now.** Ctrl+Enter or Ctrl+X Ctrl+S sends the queued messages at once and queues the draft
   behind them. Running shell commands, subagents and other background-able work move to the
   background and Claude reads the messages in the same turn; otherwise the turn is interrupted.
   Documented (interactive-mode "When Claude Code sends what you queued"; changelog 2.1.275, 2.1.281).
7. **Delivery.** A queued message reaches Claude when the current tool calls finish, inside the
   same turn; messages still queued when the turn ends go out in typing order without a key press.
   Commands and `!` shell commands wait for the end of the turn and run one at a time. Documented
   (same section). Several queued messages are joined with a newline, not run together
   (changelog 2.1.78); the changelog also says they "merged into one turn" (2.1.325, in VS Code) and
   are sent "merged into one turn" over stream-json (2.1.299). For the terminal composer this is
   Inferred; Observed as one block with two lines in capture `22`.
8. **History is not polluted by the queue.** A message is not in prompt history while it is queued
   (changelog 2.1.234); each message taken back is saved as its own history entry (interactive-mode,
   last paragraph of "Take back"; changelog 2.1.295).
9. **History walk is lossless.** The draft is kept while walking and returns after the newest
   entry (changelog 2.1.20). An edit made to a recalled entry stays attached to that entry while
   moving further up or down (changelog 2.1.149).
10. **Rule label.** While walking, the composer's top rule reads `History n/m`. Observed
    `History 26/26` after one Up on an empty composer (UX 11.3).
11. **Menus first.** With a completion menu open, Up/Down move its highlight (`autocomplete:previous`
    and `autocomplete:next`, Documented in keybindings). A recalled prompt does not open the
    `/` or `@` menu until it is edited (Inferred from changelog 2.1.268 and 2.1.300 `[VSCode]`).
12. **Ctrl+P and Ctrl+N are Up and Down.** Same table row. Documented. In footer focus they are
    `footer:up`/`footer:down`.

## 3. State table: Claude Code and agt today, cell by cell

Reading guide. "Row 1" is the first visual row. "Browsing" means a history entry is displayed. The
agt column states what the code does today, with `file:line` relative to
`crates/agt-tui/src/`; it was read from the code, not from the docs. `Δ` points at the
difference list in section 5; `=` means agt matches.

### 3.1 Up

| ID | Composer state | Queue | Cursor | Claude Code | Label and source | agt today | Δ |
|---|---|---|---|---|---|---|---|
| U1 | empty, not browsing | none | n/a | Recall the newest history entry of this directory (the current session's prompts first). The draft (empty) is kept. Top rule `History n/m`. | O UX 11.3 (`History 26/26`); D "Command history"; D changelog 2.1.72 (session first) | | 11, 21 |
| U2 | empty | 1 or more messages | n/a | Take back all queued messages: composer = entries in queue order joined by `\n`; queue emptied; the placeholder `Press up to edit queued messages` disappears. | O UX 11.4 (two messages); D "Take back what you queued" | | 1 |
| U3 | draft, single row | none | anywhere on the row | History: the draft is saved and the newest entry is shown. No step to the start of the line first. | D (Up/Down row: "Once the cursor is on the first or last visual row, pressing again navigates command history"); no-Home-step is I (docs list no such step) | | = |
| U4 | draft, 2+ rows | none | on row 2 or lower | Cursor moves up one visual row, column kept (goal column). | D Up/Down row; D changelog 2.1.169, 2.1.326, 2.1.327 | | 8, 9 |
| U5 | draft, 2+ rows | none | on row 1 | History (draft saved). | D Up/Down row | | = |
| U6 | draft (any) | 1+ messages | row 1 | Take back all queued entries; composer = queued entries (one per line), then the draft. Separator between the last queued entry and the draft is a newline (I: "one per line"). Cursor after: Unknown (probe Q2). | D "Take back"; I separator; U cursor | | 2 |
| U7 | draft, 2+ rows | 1+ messages | row 2 or lower | Cursor moves up; the queue is untouched until row 1. | D (take-back is "from the first row") | | = |
| U8 | empty | only `!` shell commands | n/a | Taken back only if the composer is empty and nothing else is queued; the composer switches to shell mode. Otherwise they stay queued with their `!` prefix. | D "Take back" paragraph 2; D changelog 2.1.234 | | 22 |
| U9 | browsing, unedited | none | row 1 | Older entry (consecutive duplicates are one entry). If the entry has several rows, the cursor moves through them first. | D "Command history", changelog 2.1.147 | | =, 13 |
| U10 | browsing, entry edited | none | row 1 | The edit stays attached to that entry. Up goes to the older entry; Down comes back to the edited text. | D changelog 2.1.149 | | 10 |
| U11 | browsing at the oldest entry | none | row 1 | Stays on the oldest entry. Whether the rule changes or the terminal bells: Unknown (probe H1). | U | | = (probe) |
| U12 | any | 1+ messages, composer browsing a history entry | row 1 | Take back wins over history (rule 2). Reaching this state needs a queue created after history was opened, which is rare. | I from the Up/Down row | | 2 |
| U13 | `/` or `@` menu open | any | any | Up moves the highlight to the previous row; at the top: Unknown (probe not needed, low value). | D keybindings `autocomplete:previous` (Up) | | = |
| U14 | recalled `/command` or text with `@` | any | any | The menu is **not** opened by a recall; it opens after an edit. A further Up continues to older entries. | I (changelog 2.1.268, 2.1.300 `[VSCode]`); probe H4 | | 12 |
| U15 | vim NORMAL | any | at the first row (docs: "beginning of input") | `k` and Up go to history when the cursor cannot move further. Whether queued take-back applies: Unknown (probe V2). | D "Vim editor mode" note; D changelog 2.1.20 | | 20 |
| U16 | agent panel or footer item focused | any | n/a | Up / Ctrl+P move up within the footer; at the top the selection is cleared and the composer has focus again. | D keybindings `footer:up` | | = |
| U17 | viewing a subagent or teammate | main has queued messages | any | Up recalls only the viewed agent's prompts; the main conversation's queue is never moved into its prompt box. | D changelog 2.1.172, 2.1.311, 2.1.326 | | 24 |
| U18 | empty, just after Ctrl+C or Esc Esc cleared a draft | none | n/a | Up restores that draft (pasted text and images included); after a send, Up steps back to it. Up to ten cleared drafts per session, discarded on exit. | D "Bring back a cleared draft"; D changelog 2.1.288, 2.1.292, 2.1.326 | | 16 |
| U19 | shell mode `!` | any | row 1 | Own command history (shell-mode history); Tab completes from it. | D changelog 2.1.139, 2.1.14 | | 22 |
| U20 | Ctrl+R search active (classic inline) | any | n/a | Unknown for the inline search. In the fullscreen search dialog, Up and Down move through the matches. | D "Reverse search with Ctrl+R"; U for inline (probe S1) | | 14 |
| U21 | `Ctrl+P` | as Up | as Up | Same as Up (rows first, then history, queue take-back first). | D Up/Down row | | 7 |
| U22 | `Alt+Up` | any | any | Not a composer key in Claude Code (`Alt+↑/↓` jumps groups in the agents view only). | D changelog 2.1.288 | | 1 |

### 3.2 Down

| ID | Composer state | Queue | Cursor | Claude Code | Label and source | agt today | Δ |
|---|---|---|---|---|---|---|---|
| D1 | empty, not browsing | none | n/a | With background work or agents listed in the footer: Down focuses the footer counter or switcher. Otherwise nothing. | O UX 7 key table ("Down, Composer, background work exists"); D changelog 2.1.84, 2.1.284, 2.1.314 | | = |
| D2 | empty | 1+ messages | n/a | Down has no queue function (the docs list only Up). Same as D1. | D by omission; I | | = |
| D3 | draft, 2+ rows | any | row 1 .. n-1 | Cursor moves down one visual row, goal column kept. | D Up/Down row | | 8, 9 |
| D4 | draft | any | last row, not browsing | Nothing (I). With a draft the footer is not focused (I: the footer rows say Down focuses the counter on an empty composer; behaviour with a draft in the middle of typing: probe M4). | I; U for footer with text | | = |
| D5 | browsing | any | last row | Next newer entry. Past the newest: the original draft is back and the `History n/m` rule disappears. Cursor position after the restore: Unknown (probe H2). | D changelog 2.1.20 (draft kept); O rule; U cursor | | 11, 13 |
| D6 | browsing, entry edited | any | last row | Edit stays attached (see U10). | D changelog 2.1.149 | | 10 |
| D7 | `/` or `@` menu open | any | any | Down moves to the next row. | D keybindings `autocomplete:next` | | = |
| D8 | vim NORMAL | any | at the end of input | `j` and Down go to newer history when the cursor cannot move further. | D "Vim editor mode" note | | 20 |
| D9 | `Ctrl+N` | as Down | as Down | Same as Down. | D Up/Down row | | 7 |

### 3.3 Queue lifecycle, Esc, send now

| ID | Situation | Claude Code | Label and source | agt today | Δ |
|---|---|---|---|---|---|
| E1 | Enter with a draft while a turn runs | The message is queued and listed in the conversation (gray) with `⎿ Queued · ctrl+x ctrl+s to send now`; the composer clears and its placeholder becomes `Press up to edit queued messages`. Commands such as `/model`, `/effort`, `/fast`, `/status` run at once instead. | O capture `21`; D "Queue messages while Claude works" | | 3, 17, 18 |
| E2 | Esc while a turn runs, queue non-empty (any draft) | Interrupts the turn; queued messages are sent next without another key; the draft is untouched. | O capture `22` (2.1.333); D Esc row and "Press Esc to interrupt..."; older: changelog 2.1.0, 2.1.69, 2.1.119, 2.1.295 pulled the queue back | | 4 |
| E3 | Esc in vim INSERT with a queue | Leaves INSERT only; a second Esc (in NORMAL) interrupts. | D keybindings "Escape in vim mode switches INSERT to NORMAL"; D changelog 2.1.119 | | 4 |
| E4 | Esc during a running turn with nothing produced yet | Interrupts and puts the prompt back into the composer; Up after an interrupt restores it and rewinds in one step. | O UX 7 key table; D changelog 2.1.73 | | 23 |
| E5 | Ctrl+Enter or Ctrl+X Ctrl+S | Send now: queued messages go first, the draft is queued behind them. Backgroundable work moves to the background; otherwise the turn is interrupted. If a `!` command is queued first the turn is interrupted. In shell mode it only queues. Ctrl+Enter arrives as Enter on terminals without extended keys; Ctrl+X Ctrl+S works everywhere. | D "When Claude Code sends what you queued", keybindings `chat:sendNow`; changelog 2.1.275, 2.1.281, 2.1.286, 2.1.309 | | 6 |
| E6 | Turn ends with 2+ messages queued, no key | Delivered in order without a key. Joined by a newline into one user message (I); mid-turn delivery after the current tool calls finish (D). | D "When Claude Code sends what you queued"; D changelog 2.1.78; O capture `22` (one block, two lines) | | 5 |
| E7 | History after queueing, delivery and take back | A queued message is not in history while queued; each message taken back becomes its own history entry; after delivery it is in history once. | D changelog 2.1.234, 2.1.295; D "Take back" last paragraph | | 17 |
| E8 | `/unqueue` | Not a Claude Code command; clearing the input box after a take back drops the entries. | D "Take back" | | = |

### 3.4 Other keys that interact with Up and Down

| ID | Key and state | Claude Code | Label and source | agt today | Δ |
|---|---|---|---|---|---|
| K1 | Esc, Esc with text (outside vim) | First Esc shows `esc again to clear`; the second clears the draft and saves it to history; Up recalls it. In vim, the rewind menu opens from NORMAL only. | O UX 7 key table; D Esc+Esc row | | 15 |
| K2 | Esc, Esc on an empty composer | Opens the rewind menu. | O UX 7; D | | = |
| K3 | Ctrl+C with text | Clears the draft (kept for Up). Empty: first press hints, second exits. | O UX 7; D | | 16 |
| K4 | Ctrl+S | With text: stash and clear. On an empty prompt: restore text, cursor, pasted content and input mode. Stash survives a submit while Claude works (2.1.69), a stashed `!` command returns in shell mode (2.1.280). Both present: Unknown. | O UX 11.3; D table, changelog 2.1.19, 2.1.69, 2.1.280 | | = |
| K5 | Ctrl+R (classic inline) | Query matches; Ctrl+R again: next older; Tab or Esc: accept the match and keep editing; Enter: accept and execute at once; Ctrl+C: cancel and restore the original input; Backspace on empty: cancel. Fullscreen: a dialog with a preview, Up/Down through matches, Ctrl+S scope, Enter or Tab place the match, Esc cancels. | D "Reverse search with Ctrl+R"; keybindings `historySearch:*`; O UX 11.3 (footer `search prompts: <query>`) | | 14 |
| K6 | Vim NORMAL `/` | Opens reverse history search like Ctrl+R. | D "Vim editor mode" | | 20 |
| K7 | Paste placeholders and images | A queued message keeps its images and pasted content; a taken-back or recalled placeholder is renumbered when accepted into the input; resubmitting a recalled prompt sends the full pasted text again. | D changelog 2.1.72, 2.1.105, 2.1.224, 2.1.288, 2.1.326; D "Command history" | | 19 |
| K8 | `←` on an empty prompt with something queued | Backgrounds the session when the queue can move; stays put with a notice when it holds commands. | D "Background a session with messages queued" | | 25 |

## 4. How a test should phrase the target behaviour

These are the acceptance criteria that the engineer can turn into unit tests (the editor and the
dispatch harness already allow both). Items marked (Unknown) wait for a probe; implement the
Inferred choice and name the probe in the test.

1. Queue `[a, b]`, composer empty, Up: composer text `a\nb`, queue empty, one history-free step.
2. Queue `[a, b]`, composer `c` with the cursor on row 1, Up: composer text `a\nb\nc`, queue empty.
   Cursor: (Unknown, probe Q2) default: end of the inserted queued block.
3. Queue `[a]`, composer `x\ny` with the cursor on row 2, Up: cursor moves to row 1; queue unchanged;
   a second Up takes the queue back.
4. Queue `[]`, composer `x\ny`, cursor on row 1, Up: history entry shown, `History n/m` rule on, Down
   from its last row restores `x\ny` and removes the rule.
5. A single logical line wider than the field, cursor on its last visual row, Up: cursor on the
   previous visual row, history untouched. After the first row, Up reaches history.
6. History walk with an edit: entries `[e1, e2]`, Up (shows e2), type `!`, Up (shows e1), Down
   (shows `e2!`), Down (shows the original draft).
7. A recalled `/model` does not open the completion menu; typing a character does; a second Up from
   the recalled command shows the older entry.
8. Esc with a running turn and queue `[a, b]` and draft `c`: the turn is interrupted, composer
   stays `c`, queue is delivered after the interrupt (one message `a\nb`, Inferred).
9. A queued message is absent from history until delivered or taken back; after Up it is present
   once per message.
10. `Ctrl+P` and `Ctrl+N` behave exactly like Up and Down in every case above.
11. In the Ctrl+R search: Enter submits the match, Tab or Esc keeps it for editing, Ctrl+C restores the
    original input.

## 5. Differences and recommended agt behaviour

Priority buckets are the matrix's: P0 core, P1 common, P2 nice, P3 rare.

| # | Difference | Cells | Recommended agt behaviour | Pri |
|---|---|---|---|---|
| 1 | Take back pulls only the newest queued input (`pop_back`); older inputs stay queued. Alt+Up has the same limit and refuses when a draft exists. | U2, U22 | | P1 |
| 2 | Take back is possible only with an empty composer. Claude Code takes back from the first row with a draft present and puts the queued text ahead of the draft. | U6, U12 | | P1 |
| 3 | The composer placeholder stays `Message agt, ...` while inputs are queued. | E1 | | P2 |
| 4 | Esc moves every queued input back into the composer (after the draft) and interrupts; nothing is sent. Claude Code 2.1.333 and the docs interrupt, keep the queue and send it; the draft is untouched. | E2, E3 | | P1 |
| 5 | Queued inputs run as one turn each, after the turn; no delivery inside the running turn. Claude Code delivers when the tool calls finish and merges all queued messages (newline-joined) into one message. | E6 | | P2 |
| 6 | Send now (`Ctrl+Enter`, `Alt+S`) steers the draft, or only the first queued input. | E5 | | P2 |
| 7 | `Ctrl+P` / `Ctrl+N` jump straight to history. | U21, D9 | | P2 |
| 8 | Up and Down move by logical line. A long wrapped line goes to history at once (the exact regression Claude Code fixed in 2.1.169). The editor has no width. | U4, D3 | | P1 |
| 9 | No goal column: moving through a short or blank line loses the column. | U4, D3 | | P2 |
| 10 | An edit made to a recalled history entry is lost when Up or Down is pressed again. | U10, D6 | | P1 |
| 11 | No `History n/m` rule label. | U1, D5 | | P2 |
| 12 | A recalled slash command or `@` text opens the completion popup, which then owns Up and Down. Inferred from code; blocks walking past any slash-command entry. | U14 | | P1 (if confirmed) |
| 13 | Recall cursor placement. agt puts the cursor at the end of the recalled text. Claude Code "enters at the near edge" (2.1.169) but the exact cell is not documented. | U9, D5 | | P3 |
| 14 | Ctrl+R: Enter only keeps the match, Esc cancels and restores, Ctrl+C clears the composer, Tab ends the search. Claude Code inline: Enter accepts and submits, Tab/Esc accept for editing, Ctrl+C cancels and restores the original. Up/Down inside the search: Unknown. | K5, U20 | | P2 |
| 15 | Esc Esc with text does not clear the draft (a deliberate agt rule, covered by a test). Claude Code clears and saves to history, first Esc shows `esc again to clear`. | K1 | | P2 |
| 16 | Cleared drafts (Ctrl+C) are written to the persistent prompt history. Claude Code keeps up to ten cleared drafts for the session only; Up reaches them after a send as well. | U18, K3 | | P3 |
| 17 | Queued inputs enter history at enqueue and stay there after `/unqueue` or Esc. | E7 | | P2 |
| 18 | Queued inputs are drawn as `queued N:` rows above the composer, capped at three rows. Claude Code lists them in the conversation, gray, with `⎿ Queued · ctrl+x ctrl+s to send now`. | E1 | | P2 |
| 19 | Pastes are expanded when queued, so take back and recall show the full text, not `[Pasted text #N +L lines]`; no image chips. | K7 | | P3 |
| 20 | Vim: `k`/`j` at the first/last row call history even with a queue; `/` in NORMAL does not open history search. | U15, D8, K6 | | P3 |
| 21 | Up and Down ordering of history: agt lists the workspace's entries by time; Claude Code lists the current session's prompts first, then older sessions. | U1 | | P3 |
| 22 | `!` shell mode, its history and its queue take-back rules do not exist. | U8, U19 | | P3 |
| 23 | Esc with nothing produced yet does not return the prompt to the composer; Up after an interrupt does not rewind. | E4 | | P2 |
| 24 | Child/subagent view: take back must act on the viewed session's queue only. | U17 | | P3 |
| 25 | `←` with a queue: undefined in agt. | K8 | | P3 |


## 6. Unresolved cells and the probes that settle them

Each probe is a step in `scripts/research/probe-composer-keys.sh`; the output lands in
`docs/tui/research-captures/composer-keys/`.

| Cell | Question | Probe | Expected, from the docs |
|---|---|---|---|
| U11, D5, rule | `History n/m`: numbering direction, the oldest entry, whether the rule disappears at the draft, cursor after the draft is restored | `H1`, `H2` | `3/3`, `2/3`, `1/3`; stays at `1/3`; rule gone at the draft |
| U10 | Edit of a recalled entry survives Up then Down | `H3` | Yes (2.1.149) |
| U14 | Recalled `/help` opens no menu; next Up is history | `H4` | No menu; Up reaches the older entry |
| U18 | Cleared draft recovery, cursor | `H5` | Restored, cursor at end; one Up away after a send |
| U3, U5 | Up from mid-line on row 1 goes straight to history | `M1` | History at once |
| U4, D3 | Goal column across short and blank rows | `M1`, `M2` | Column kept |
| (rows) | Wrapped line walks visual rows; recall edge | `M3` | Rows first, then history |
| U21, D9 | Ctrl+P/Ctrl+N behave as Up/Down; Down with a draft on the last row | `M4`, `M5` | Same as Up/Down; nothing |
| U2 | Take back all: separator, cursor, queue gone, Enter merges | `Q1` | `a\nb`; one entry on Enter; a `popAll` queue record |
| U6 | Take back with a draft: order, separator, cursor | `Q2` | `a\nb\ndraft` |
| U7 | Cursor row 2 then row 1 | `Q3` | Cursor first, then take back |
| D2 | Down with a queue | `Q4` | No effect |
| U12 | History reachable while busy; Up after queueing | `Q5` | History with nothing queued, take back after |
| U8 | Queued `!` take back | `Q6` | Composer in shell mode |
| E2 | Esc with queue and draft: draft kept, queue sent as one or two messages | `E1` | Draft kept; queue sent |
| E5 | Ctrl+X Ctrl+S with queue and draft | `E2` | Queue first, draft behind |
| E6, E7 | Turn end delivery: one user message or two; history entries afterwards | `E3` | One message, newline-joined |
| K1 | Esc Esc with text, Up | `E4` | Cleared, then recalled by Up |
| K5, U20 | Ctrl+R: Up/Down, Tab, Esc, Enter, Ctrl+C; stash with both present | `S1`-`S3` | As Documented |
| U15, D8, E3 | vim NORMAL `k`/`j`/arrows, queue take back, Esc in INSERT | `V1`-`V3` | History at the edge; INSERT Esc does not interrupt |

Also unknown and not probed: the bell or flash when Up has nowhere to go, behaviour under the
fullscreen renderer (`/tui fullscreen`) where the Ctrl+R search is a dialog, and Windows terminals
without extended keys.

## 7. Notes on conflicting evidence

- **Esc with a queue.** Changelog 2.1.0 ("Esc key with queued prompts to only move them to input
  without canceling the running task"), 2.1.69 ("Use Up arrow to pull queued messages back"),
  2.1.119 and 2.1.295 say Esc pulled queued messages into the prompt. The current docs (Esc row and
  "Press Esc to interrupt the turn without submitting your draft. Claude Code keeps what you queued
  and sends it right away") and capture `22` (2.1.333) say Esc interrupts and the queue is sent.
  The spec follows the current docs and the capture; probe `E1` confirms with a draft present.
- **"Up on an empty composer".** The older UX table says Up pulls the queue back; the docs say "from
  the first line of the input box", which also covers a draft. The docs win; probe `Q2` confirms.
- **Where the changelog describes a fix** (2.1.20, 2.1.149, 2.1.169, 2.1.327), the fixed behaviour is
  taken as current. #63670 reported the pre-2.1.169 behaviour on 2.1.156; it is not evidence against
  the fix.
- **#102146** (VS Code extension: Up over a multi-line draft replaces it) concerns the extension's
  own input, not the terminal composer. It shows why agt's property test "history navigation
  never loses the draft" must be kept.
