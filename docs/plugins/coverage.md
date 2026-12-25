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
| `agt.events.models` | Names and one record. Change an event with `event.emit`. |
| `agt.examples.echo_agent` | An example program. `agents.default_agent_command` names the one to run. |
| `agt.exceptions` | Error types and the codes clients match on. |
| `agt.instructions.external` | Tells where a path leads without contacting another machine, before anything is read. Whether outside files load is `trust.external_imports`. |
| `agt.ipc.endpoint_env` | Names of the variables a parent hands its children, which both sides must agree on. Use `ipc.endpoint` or `process.environment`. |
| `agt.ipc.messages` | The shape of frame payloads. Add or replace a method in `ipc.methods`. |
| `agt.ipc.protocol` | The wire format, which both sides must agree on. Use `ipc.request` and `ipc.client.request`. |
| `agt.plugins` | The kernel's own names; its one function loads the patcher on first use. |
| `agt.plugins.points` | The points themselves. |
| `agt.providers.anthropic` | Reached by name through the `providers` table; `provider.http.request` and `provider.stream` see its traffic. |
| `agt.providers.chatgpt` | As above, and `auth.credential_source` supplies its credential. |
| `agt.providers.fake` | A scripted provider for tests, in the `providers` table. |
| `agt.tui` | Loads the application on first use. |
| `agt.tui.commands_data` | Each function is one request to the daemon, or a theme change, and a sentence about it. Use `tui.request`, and `tui.commands` for the command; what is listed comes from `tui.model.entries`, `tui.resume.sessions` and `tui.themes`. |
| `agt.tui.terminal` | Control sequences that terminals define. Every one written passes the `tui.terminal.write` filter; the title has `tui.window_title`. |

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
