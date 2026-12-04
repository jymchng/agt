# Keyboard Shortcuts

Global bindings (available on every page):

| Key | Action |
| --- | --- |
| `ctrl+p` | Command palette (fuzzy navigation + `/` commands) |
| `?` | Help page — keys, commands and aliases (empty prompt only) |
| `f2` | Home page |
| `f3` | Sessions page |
| `f4` | Agents page |
| `f5` | Tasks page |
| `f6` | Workspace page |
| `f7` | Approvals page |
| `f8` | Activity page |
| `f9` | Settings page |
| `ctrl+c` | Quit the TUI (never stops the runtime) |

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
| `ctrl+enter` or `ctrl+s` | Submit |
| `ctrl+up` / `ctrl+down` | Input history |
| `↑` / `↓` | Move through the slash menu while it is open |
| `tab` | Complete the highlighted command |
| `escape` | Close the slash menu without submitting |
| `/name` | Run a command (see below) |

Typing `/` at the start of the prompt opens a menu of commands, filtered as you
type. A slash only means *command* at the **start** of the prompt followed by a
name: `src/agt/tui` or `a / b` are ordinary prose and go to the agent. A command
is never sent to an agent as chat, and an unknown one reports itself in the
notice row instead.

| Command | Action |
| --- | --- |
| `/home` `/sessions` `/agents` `/tasks` `/workspace` | Open a page |
| `/approvals` `/activity` `/settings` | Open a page |
| `/session` `/agent` `/task` | Aliases for the plural pages |
| `/help` | Open the help page (also `?` on an empty prompt) |
| `/theme` | Switch dark / light |
| `/refresh` | Re-read the current page from the runtime |
| `/back` | Return to the previous page |
| `/new` | Start a new session and open it |

The composer stays responsive while agents are running: submissions are
accepted anytime and the runtime defines delivery semantics (durable
inboxes queue messages for idle or offline agents).
