# Plugins: turns

A turn is one prompt and everything the model does with it. Handlers get the
engine; `engine.runtime` is the whole daemon.

## Tables

| Table | Entries |
| --- | --- |
| `turn.limits` | `rounds`, `provider_retries`, `retry_delay` (doubles each time), `item_chars`, `head_lines` |
| `turn.message_kinds` | item kind -> `(item, expand)` -> message, `ContentBlock` or `None`: what the model sees of the log |
| `item.kinds` | the kinds of transcript item; only the key counts |
| `tools.subjects` | tool -> `(args)` -> text that a "don't ask again" rule matches |
| `permissions.protected` | text in a command or path that asks even when the mode bypasses permissions |
| `recap.tools` | lower-case tool name -> `(verb, noun)` in `/recap` |
| `context.unaccounted` | what `/context` says it cannot count -> why |

```python
def activate(api):
    api.registry("turn.limits").add("rounds", 200)
    api.registry("permissions.protected").add(".env", True)
```

## Points

### Queue

| Point | Kind | Handler |
| --- | --- | --- |
| `turn.submit` | around, async | `(call_next, engine, session_id, prompt, **options)` |
| `turn.creating` | filter, async | `(record, *, store)`: every new turn, daemon-made ones too |
| `turn.next` | filter, async | `(row, *, engine, session_id)`: the queued turn about to start; `NONE` holds the queue |
| `turn.steer`, `turn.cancel`, `turn.drain`, `turn.take_back`, `turn.send_now` | around, async | `(call_next, engine, session_id, ...)` |
| `turn.inject` | around, async | `(call_next, engine, session_id, turn, agent)`: deliver a steered prompt between rounds |

### Flow

| Point | Kind | Handler |
| --- | --- | --- |
| `turn.run` | around, async | `(call_next, engine, session_id, turn_id)`: a whole turn. A turn it does not run is cancelled |
| `turn.loop` | around, async | `(call_next, engine, session_id, turn, agent, usage, cancel, state)` -> stop reason. Replace it to bring your own agent loop |
| `turn.followup` | filter, async | `("", *, engine, session_id, turn, agent, answer, stop_reason)`: return a prompt to keep the model going. `rounds` still ends it |
| `turn.interrupted` | around, async | `(call_next, engine, session_id, turn_id, turn, *, agent)` |
| `turn.after` | around, async | `(call_next, engine, session_id, turn_id)`: goal check and queue |

### Request

| Point | Kind | Handler |
| --- | --- | --- |
| `turn.model` | filter | `(config, *, engine, turn, agent, resolved)`: before every request |
| `turn.request.building` | event, async | `(*, engine, session_id, turn, agent, config)`: the last moment to change the log |
| `turn.tools` | filter | `(specs, *, engine, session_id, agent)` |
| `instructions.sections` | filter, async | `(sections, *, session_id, agent, workspace, runtime)`: ordered dict of `base`, `agent`, `instructions`, `memory`, `skills` |
| `turn.skills` | filter, async | `(index, *, engine, workspace)` |
| `turn.references` | around | `(call_next, engine, item, workspace_root)`: a prompt with the files it mentions |
| `turn.messages` | filter, async | `(messages, *, engine, session_id, agent_id)` |
| `turn.request` | filter, async | `(request, *, engine, session_id, turn, agent, config)`: the finished `Request` |

### Answer and tool calls

| Point | Kind | Handler |
| --- | --- | --- |
| `turn.stream` | around, async | `(call_next, engine, provider, request)` -> list of events: one request with its retries |
| `turn.event` | filter, async | `(event, *, provider, request, attempt)`: each `StreamEvent`; `NONE` drops it |
| `turn.retry` | filter, async | `(delay, *, error, attempt, provider, request)`: seconds, or `NONE` to give up |
| `turn.schedule` | around, async | `(call_next, engine, calls, run)`: `await run(call)` once for each call |
| `turn.tool_call` | around, async | `(call_next, engine, session_id, turn, agent, call, mode)`: hooks, permission and execution of one call |
| `permission.protected` | around | `(call_next, args)`: must this ask although the mode does not? |

`turn.tool_call` surrounds the permission check, so a handler that does not call
`call_next` skips it. [tools.md](./tools.md) has the points inside a call.

### Records

| Point | Kind | Handler |
| --- | --- | --- |
| `item.creating` | filter, async | `(item, *, store)`: every transcript item before it is stored |
| `item.created` | event, async | `(*, item, store)` |
| `usage.cost` | filter | `(micro_usd, *, engine, model, usage)`; `NONE` means unpriced |
| `usage.record` | around, async | `(call_next, engine, session_id, turn, agent, usage, *, model)` |
| `turn.summary` | filter, async | `(payload, *, engine, session_id, turn, agent, usage)` |
| `usage.report`, `context.report` | filter, async | `(report, *, runtime, session_id)`: `/usage` and `/context` |
| `context.categories` | filter, async | `(counts, *, runtime, session_id)`: before they are summed |
| `usage.estimate` | around | `(call_next, text)`: tokens in a text |
| `recap.compose`, `recap.line` | around | `(call_next, items, *, session_name)`, `(call_next, recap)` |
| `autocompact.threshold` | around | `(call_next, service, model)`: what `auto` means, in tokens |
| `autocompact.parse` | around | `(call_next, value)` |
| `autocompact.setting` | filter | `(setting, *, service, value)` |

## Examples

Run the tool calls of a round at the same time:

```python
import asyncio

def activate(api):
    @api.around("turn.schedule")
    async def together(call_next, engine, calls, run):
        await asyncio.gather(*(run(call) for call in calls))
```

Compact automatically (agt only stores the threshold):

```python
def activate(api):
    @api.on("turn.request.building")
    async def compact(engine, session_id, **context):
        runtime = engine.runtime
        items = [i for i in await runtime.items.list(session_id) if not i["compacted_at"]]
        size = sum(len(i["content"]) // 4 for i in items)
        prompts = [i for i in items if i["kind"] == "user"]
        if size > (await runtime.autocompact.get(session_id))["tokens"] and len(prompts) > 1:
            await runtime.items.mark_compacted(session_id, prompts[-1]["seq"] - 1)
```
