# What has no name of its own

Everything in agt can be changed with `api.patch`. Nearly every module also has
a *named* seam: a table, a component, a point or a limit that is a supported
interface (see [writing-seams.md](./writing-seams.md)). This page lists the
modules that have none, and why. `tests/unit/test_plugins_seams.py` reads it: a
new module needs a named seam or a line here.

The test asks whether a module has *any* named seam. Whether it has the right
ones is a reviewer's question.

## Left to `api.patch`

| Module | Why, and what to use instead |
| --- | --- |
| `agt.broker.retries` | Three helpers that only their tests call. The decision is the `broker.exhausted` point. |
| `agt.events.models` | Names and one record. Change an event with `event.emit`. |
| `agt.examples.echo_agent` | An example program. `agents.default_agent_command` names the one to run. |
| `agt.exceptions` | Error types and the codes clients match on. |
| `agt.ipc.endpoint_env` | Names of the variables a parent hands its children, which both sides must agree on. Use `ipc.endpoint` or `process.environment`. |
| `agt.ipc.messages` | The shape of frame payloads. Add or replace a method in `ipc.methods`. |
| `agt.ipc.protocol` | The wire format, which both sides must agree on. Use `ipc.request` and `ipc.client.request`. |
| `agt.plugins.patching` | The patcher itself. |
| `agt.plugins.points` | The points themselves. |
| `agt.providers.anthropic` | Reached by name through the `providers` table; `provider.http.request` and `provider.stream` see its traffic. |
| `agt.providers.chatgpt` | As above, and `auth.credential_source` supplies its credential. |
| `agt.providers.fake` | A scripted provider for tests, in the `providers` table. |
| `agt.tui` | Loads the application on first use. |

Some things inside modules that do have seams are left to `api.patch` too:

- **Records** (`Agent`, `Session`, `Task`, `Message`, `Delivery`): built where
  they are used. The operation that creates one is a point.
- **Closed vocabularies**: the event kinds of a model stream, the outcomes of a
  sign-in, block types on the wire. A new word would mean nothing to the code
  that reads it. A provider translates its own words in `provider.stream`.
- **Names shared with another program or an older database**: environment
  variables, the SQL of applied migrations, endpoint and header names. OAuth
  addresses are in `auth.chatgpt`.
- **Poll and flush intervals** below a second that only decide how soon
  something already true is noticed.

## Still open

Work is under way in these. An entry may stay here after its module gets a seam;
remove it when the area is finished.

| Module |
| --- |
| `agt.hooks` |
| `agt.permissions.models` |
| `agt.sessions.plans` |
| `agt.tui.animation` |
| `agt.tui.clipboard` |
| `agt.tui.commands_data` |
| `agt.tui.components.agent_tree` |
| `agt.tui.components.command_palette` |
| `agt.tui.components.composer` |
| `agt.tui.components.context_dialog` |
| `agt.tui.components.goal_dialog` |
| `agt.tui.components.help_dialog` |
| `agt.tui.components.history_search` |
| `agt.tui.components.model_picker` |
| `agt.tui.components.picker` |
| `agt.tui.components.plan_dialog` |
| `agt.tui.components.resume_picker` |
| `agt.tui.components.scroll_speed_dialog` |
| `agt.tui.components.workspace_trust` |
| `agt.tui.composer_text` |
| `agt.tui.follow` |
| `agt.tui.goal_prompt` |
| `agt.tui.hub` |
| `agt.tui.menu_window` |
| `agt.tui.minimum_size` |
| `agt.tui.model_picker` |
| `agt.tui.motion` |
| `agt.tui.navigation.navigator` |
| `agt.tui.permission_actions` |
| `agt.tui.permission_prompt` |
| `agt.tui.permission_prompt_widget` |
| `agt.tui.plan_prompt` |
| `agt.tui.restore` |
| `agt.tui.runtime_client` |
| `agt.tui.scroll_speed` |
| `agt.tui.scroll_view` |
| `agt.tui.shortcuts` |
| `agt.tui.state.store` |
| `agt.tui.terminal` |
