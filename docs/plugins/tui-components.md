# Plugins: dialogs, prompts and the composer

Everything the user answers or types into, in the TUI process. A plugin that
fails is recorded, and agt's own widget, option, row or key takes its place.

## Components

`api.replace_component(name, Subclass)` or `api.wrap_component(name, wrapper)`.
What you return **must be a subclass** of agt's class: the pages find widgets by
type. One that is not, or whose constructor raises, is not used. When a method
raises once it is on screen, whoever called it, agt's own widget takes its place
with the text that was in it; a dialog closes as Esc would close it. A permission
prompt that fails approves nothing: agt's own asks again.

| Component | Class |
| --- | --- |
| `tui.composer` | `components.composer.Composer` |
| `tui.composer_input` | `components.composer._PromptArea`, the text area inside it |
| `tui.permission_prompt` | `permission_prompt_widget.PermissionPrompt` |
| `tui.plan_dialog` | `components.plan_dialog.PlanDialog` |
| `tui.model_picker` | `components.model_picker.ModelPicker` |
| `tui.resume_picker` | `components.resume_picker.ResumePicker` |
| `tui.command_palette` | `components.command_palette.CommandPalette` |
| `tui.history_search` | `components.history_search.HistorySearch` |
| `tui.help_dialog` | `components.help_dialog.HelpDialog` |
| `tui.context_dialog` | `components.context_dialog.ContextDialog` |
| `tui.goal_dialog` | `components.goal_dialog.GoalDialog` |
| `tui.scroll_speed_dialog` | `components.scroll_speed_dialog.ScrollSpeedDialog` |
| `tui.trust_dialog` | `components.workspace_trust.WorkspaceTrustDialog` |
| `tui.external_imports_dialog` | `components.external_imports.ExternalImportsDialog` |
| `tui.conversation` | `scroll_view.ConversationScroll`, what the transcript scrolls in |
| `tui.agent_tree`, `tui.status_bar` | `AgentTree`, `StatusBar` |

The trust and external imports dialogs open by themselves: they take no answer for
`dialog.settle_seconds` (`tui.limits`, 0.5) after they appear or after a letter
typed at them. Subclass `components.dialog_keys.UnaskedDialog` and close with
`self.answer(value)` for the same in a dialog of yours.

A dialog of your own needs no table: `app.push_screen(MyScreen())` from a
command or a key.

## Tables

| Table | Key → value |
| --- | --- |
| `tui.dialog.keys` | `"<component>:<key>"` → `fn(dialog)`, sync or async; `False` lets agt act too. The command palette is `tui.command_palette` |
| `tui.composer.keys` | key, or `*` → `fn(composer, event)`, before agt sees it; `False` lets agt handle it |
| `tui.permission.subjects` | tool, kind or `*` → `fn(request, width) -> rows`: what the user is asked to approve |
| `tui.permission.kinds` | tool → kind of prompt: `shell`, `monitor`, `edit`, `create`, `mcp`, `tool`, or your own |
| `tui.permission.titles` | kind → title |
| `tui.permission.grants` | kind → category its "don't ask again" rule is recorded under |
| `tui.model.columns` | fact in a model row → `Section(order, fn(entry) -> str)`: `provider` 0, `context` 10, `price` 20 |
| `tui.resume.columns` | fact under a session → `Section(order, fn(row) -> str)`: `age` 0, `branch` 10, `size` 20, `model` 30, `state` 40, `clients` 50, `outcome` 60, `goal` 70 |
| `tui.help.tabs` | tab → `Section(order, fn(dialog, width) -> rows)` |

## Points

All are filters. `NONE` as an answer means an empty one.

| Point | Value | Context |
| --- | --- | --- |
| `tui.permission.actions` | tuple of `PromptAction` | `request`, `kind` |
| `tui.permission.decision` | the `Decision` the user made | `request` |
| `tui.plan.options` | tuple of `PlanOption` | `assistant` |
| `tui.composer.submit` | text about to be sent; `NONE` sends nothing, `PluginVeto` keeps the draft and says why | `composer`, `shell` |
| `tui.composer.paste` | pasted text, before agt cleans it | `composer` |
| `tui.composer.history` | prompts Up and Ctrl+R offer, oldest first | `composer` |
| `tui.composer.placeholder` | what the empty prompt says | `composer`, `shell` |
| `tui.composer.ghost` | the dim continuation after the caret | `composer`, `draft` |
| `tui.picker.groups` | `PickerGroup`s of a list dialog; a `PickerRow(run=fn)` does what you want | `picker`, `query` |
| `tui.model.entries` | models listed, as dicts | `state` |
| `tui.resume.sessions` | sessions listed, as dicts | `picker`, `query` |

Parts (`tui.parts`): `permission.rows|title|intent|reason|question|meta|keys`,
`plan.rows|title|question|header|editor_row|box|decided`,
`model.rows|row|effort|warning`, `resume.entry`, `agent.label`. Limits:
`composer.paste_characters`, `composer.paste_lines`, `composer.chord_seconds`,
`composer.mention_seconds`, `menu.rows`, `resume.visible_rows`.

## Options of a permission prompt

`PromptAction(label, approve, mode=None, grant=None, amendable=False, handler=None)`.
With a `handler(request)`, sync or async, the option does whatever you like and
its answer decides:

| Answer | Effect |
| --- | --- |
| `True` / `False` | approve / refuse |
| `Decision(request["id"], approve, note=…)` | the same, with a note, mode or grant |
| `None` | nothing: the prompt goes on asking |
| raises `PluginVeto` | refuse, with its message as the note |
| anything else, or an exception | nothing is sent; the user sees the error and is still asked |

**A mistake never approves.** Only `True` itself does, not something truthy.
Options agt cannot use are dropped as a whole and its own offered. There is
always a row that refuses, and Esc always refuses. An answer that arrives after
the user has decided is ignored. `tui.permission.decision` can make a decision
stricter but cannot turn a refusal into an approval. A subject that raises or
draws nothing is replaced by agt's, so the command is always shown.

`PlanOption(key, label, hint="", decide=None)` follows the same rules, *decide*
being a `PlanDecision` or `fn(plan) -> PlanDecision | None`. Use one of agt's
keys in the decision (`accept_edits`, `accept_manual`, `feedback`): they are what
the daemon acts on.

## Example

```python
"""Explain a command before approving it, hold back secrets, sort the models."""

import re

from agt.plugins import PluginVeto
from agt.tui.permission_actions import Decision, PromptAction

SECRET = re.compile(r"sk-[A-Za-z0-9]{20,}")


def activate(api):
    @api.filter("tui.permission.actions")
    def dry_run(actions, *, request, kind, **_):
        if kind != "shell":
            return None
        ask = PromptAction("No, show me a dry run first", False, handler=lambda request: Decision(
            request["id"], False, note="run it with --dry-run first and show me the output"))
        return (*actions, ask)

    @api.filter("tui.composer.submit")
    def secrets(text, **_):
        if SECRET.search(text):
            raise PluginVeto("not sent: that looks like an API key")

    api.filter("tui.model.entries", lambda models, **_: sorted(models, key=lambda model: model["name"]))
    api.registry("tui.composer.keys").add("f6", lambda composer, event: composer.set_text("/review "))
```
