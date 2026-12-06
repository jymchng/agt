# Keyboard Shortcuts

Global bindings (available on every page):

| Key | Action |
| --- | --- |
| `ctrl+o` | Toggle the detailed transcript |
| `ctrl+t` | Toggle the todo checklist |
| `ctrl+r` | Search prompt history |
| `ctrl+g` | Edit the draft in `$EDITOR` |
| `shift+tab` | Cycle the permission mode |
| `alt+p` | Model picker |
| `?` | Help page — keys, commands and aliases (empty prompt only) |
| `f2` | Home page |
| `f3` | Sessions page |
| `f4` | Agents page |
| `f5` | Tasks page |
| `f6` | Workspace page |
| `f7` | Approvals page |
| `f8` | Activity page |
| `f9` | Settings page |
| `ctrl+l` | Force a full redraw (a terminal that painted garbage) |
| `ctrl+z` | Suspend to the shell; the TUI repaints when you come back |
| `ctrl+shift+c` | Copy the mouse selection (a selection is also copied when the drag ends) |
| `ctrl+end` | Jump to the bottom of the transcript and resume auto-follow |
| `ctrl+c` | Quit the TUI (never stops the runtime) |

Below **40×10** the frame is not laid out at all: `Terminal too small: 36×9` /
`agt needs at least 40×10` replaces it, the session keeps running, and the keys
above still work, so `ctrl+c` twice is still the way out.

## The model picker

`alt+p`, or `/model` with no argument, opens `Select model` over the daemon's
catalogue:

| Key | Action |
| --- | --- |
| `↑` / `↓` | Move between models |
| `←` / `→` | Adjust the effort level |
| `enter` | Use the model **and** the effort from the next model request, and save them as the default for new sessions |
| `s` | The same, but for this session only |
| `esc` | Cancel — nothing changes |

Rows show the provider, context window and prices **only when the daemon knows
them**; an unpriced model is labelled instead of shown as `$0`. `✓` marks the
model the next request would use, which is not always the configured one.

## The live tail of a running command

A foreground `Bash` call streams its output into the transcript while it runs:
the last two lines, then `… +N lines (<elapsed> · timeout <t>)`, with the
elapsed time ticking every second. After 15 s the row adds
`(ctrl+b ctrl+b (twice) to run in background)` — the doubled key is tmux's
prefix plus agt's. When the command finishes the block collapses to the usual
three-line `└` preview.

The hint names `ctrl+b`, but promoting a running foreground call to the
background is not implemented yet (KEY-06 / BG-06): the row is the shape Claude
Code draws, and the key is not bound, so pressing it does nothing.

## Page actions

| Page | Key | Action |
| --- | --- | --- |
| Home | `s` `a` `t` `p` `v` `w` `c` | Jump to Sessions / Agents / Tasks / Approvals / Activity / Workspace / Settings |
| Home, most pages | `r` | Refresh data |
| Lists | `enter` | Open the selected row (session, agent, task, worktree) |
| Most pages | `b` or `escape` | Back |
| Sessions | `n` | New session (auto-named) |
| Sessions | `x` | Terminate selected session |
| Sessions | `d` | Delete selected session |
| Sessions | `a` | Archive selected session |
| Sessions | `r` | Resume selected session |
| Session | `i` | Interrupt root agent |
| Session | `g` | Agents of this session |
| Session | `t` | Tasks of this session |
| Session | `p` | Approvals |
| Agents | `enter` | Inspect selected agent |
| Agent | `i` / `r` / `x` | Interrupt / resume / terminate this agent |
| Tasks | `c` | Create a task in the session |
| Task | `x` | Cancel the task |
| Workspace | `enter` | Diff of the selected worktree |
| Workspace | `s` / `l` | Git status / commit log |
| Approvals | `enter` | Inspect request details |
| Approvals | `y` / `n` | Approve / reject the selected request |
| Settings | `t` | Toggle dark/light theme |

## Composer (Session / Agent pages)

| Key | Action |
| --- | --- |
| plain text | Send to the session's root agent (on an Agent page, to that agent) |
| `@agent-name message` | Address a specific agent in the session |
| `enter`, `ctrl+enter` | Submit |
| `\` then `enter`, `ctrl+j`, `alt+enter`, `shift+enter` | Newline (the four Claude Code newline keys) |
| `ctrl+p` / `ctrl+n` | Older / newer prompt (history) |
| `ctrl+up` / `ctrl+down` | Input history |
| `ctrl+s` | Stash the draft (`draft stashed`); again restores it |
| `ctrl+k` / `ctrl+u` | Kill to end / start of line, into the kill ring (`ctrl+u` shows `ctrl+y to paste deleted text`) |
| `ctrl+w`, `alt+d` | Kill the previous / next word, into the ring |
| `ctrl+y` / `alt+y` | Yank the newest kill / yank-pop to an older one |
| `↑` / `↓` | Move through the slash menu while it is open |
| `tab` | Complete the highlighted command (replacing only the word under the cursor) |
| `enter` | Complete it too, and run a command that is already exactly typed |
| `→` | Accept the ghost text after the cursor |
| `escape` | Close the slash menu without submitting |
| `/name` | Run a command (see below) |
| `?` on an empty prompt | The shortcut panel |

A bracketed paste of more than 800 characters or more than three lines
collapses to one atomic `[Pasted text #N +L lines]` token with the hint
`paste again to expand`; pasting the same text again expands it in place, and
`enter` sends the pasted words rather than the token. Invisible characters —
zero-width, bidi overrides and the Unicode tag block — are stripped from every
paste, with a one-line notice on the footer.

Typing `/` at the start of the prompt — or just after a space, anywhere in the
prompt — opens a menu of commands, filtered as you type. A slash only means
*command* when it opens a word: `src/agt/tui`, `a/b` and `https://…` are ordinary
prose and go to the agent. `tab` or `enter` accepts the highlighted row and
replaces **only** the word under the cursor, so `hi /st` becomes `hi /status`
with the rest of the prompt untouched; `escape` closes the menu and keeps the
text. When exactly one command matches, the rest of it is drawn dim after the
cursor as ghost text, and `enter`, `tab` or `→` accepts it. A command is never
sent to an agent as chat, and an unknown one reports itself in the notice row
instead.

| Command | Action |
| --- | --- |
| `/home` `/sessions` `/agents` `/tasks` `/workspace` | Open a page |
| `/approvals` `/activity` `/settings` | Open a page |
| `/session` `/agent` `/task` | Aliases for the plural pages |
| `/help` | Open the help page (also `?` on an empty prompt) |
| `/theme` | Switch dark / light |
| `/status` | Open the settings dialog on `Status` (tabs `Status · Config · Usage · Stats`, `←`/`→` to switch, `Esc` to close) |
| `/refresh` | Re-read the current page from the runtime |
| `/back` | Return to the previous page |
| `/new` | Start a new session and open it |

The composer stays responsive while agents are running: submissions are
accepted anytime and the runtime defines delivery semantics (durable
inboxes queue messages for idle or offline agents).
