# Providers, sign-in, models and prices

Code: `agt/providers/`, `agt/auth/`, `agt/sessions/model_service.py`.

**Handlers here see credentials.** Never log a request, its headers, a
`ModelConfig`'s `api_key` or a session. The `repr` of agt's own objects
(`HttpRequest`, `ModelConfig`, `ChatGPTSession`) leaves them out.

## A provider of your own

`[model] protocol` accepts any name in the `providers` table:

```python
from agt.providers.base import StreamEvent, Usage

class Local:
    name = "local"
    def __init__(self, config):          # agt.providers.base.ModelConfig
        self.config = config
    async def stream(self, request):     # agt.providers.base.Request
        async for token in my_engine(request.messages):
            yield StreamEvent(kind="text", text=token)
        yield StreamEvent(kind="usage", usage=Usage(output_tokens=1))
        yield StreamEvent(kind="done", stop_reason="end_turn")

def activate(api):
    api.registry("providers").add("local", Local)
    api.registry("model.url_schemes").add("local", True)      # base_url = "local://..."
    # Offered by /model next to the configured one, with its own endpoint and prices:
    api.registry("models").add("tiny", {"protocol": "local", "base_url": "local://gpu0",
                                        "context_window": 32_000, "input_price": 0, "output_price": 0})
```

## Tables

| Name | Entries |
| --- | --- |
| `providers` | protocol → `factory(ModelConfig)`; agt's are `anthropic`, `openai`, `chatgpt`, `fake` |
| `models` | model name → facts: any `ModelConfig` field but the name, and `provider` (a label). They win over `[model]` for that model: in requests, recorded costs, `/usage`, `/context` and `/autocompact`. An `api_key` here never leaves the daemon |
| `models.chatgpt` | fallback names when a ChatGPT plan's catalogue cannot be read |
| `model.efforts` | level → `agt.sessions.model_service.Effort(budget, description, label, aliases)`, offered in ascending budget |
| `model.url_schemes` | what `[model] base_url` may start with |
| `provider.openai.finish_reasons` | `finish_reason` → agt's stop reason |
| `auth.logins` | name → `agt.auth.flows.LoginFlow(login, logout, status, models, title)` for `agt login\|logout\|auth\|models <name>` and `/login\|/logout <name>`. The TUI calls `login` and `logout` in a thread with `out=`, a function for one line of text: print nothing there. `models([model] section)` returns names or an `AccountModels(names, in_use, notes)` |
| `auth.chatgpt` | `client_id`, `scope`, `*_url`, `redirect_uri`, `refresh_skew` of the ChatGPT sign-in |

## Components

| Name | Built |
| --- | --- |
| `auth.credential_source` | `StoredCredentialSource()`: awaited for a `CodexCredential` before each ChatGPT request |

## Points

| Name | Kind | Handler |
| --- | --- | --- |
| `models.resolve` | filter, async | `(choice, session_id=)`: `{"model", "effort", "source"}` before every request |
| `models.catalogue` | filter, async | `(entries)`: what `/model` lists and `models.set` accepts |
| `models.set` | around, async | `(call_next, session_id, model=, effort=, scope=, by=)` |
| `model.config` | filter | `(ModelConfig)`: the configuration of one request; return `dataclasses.replace(...)` |
| `model.prices` | filter | `(prices, model=)`: USD per million tokens, used for the recorded cost |
| `models.discovered`, `models.default` | filter | the ChatGPT catalogue `(names, base_url=)` and the choice from it `(name, configured=, available=)`. Synchronous |
| `provider.build` | around | `(call_next, config)` → provider |
| `provider.stream` | around | `(call_next, request, provider=, config=)` → async iterator of `StreamEvent`, for every provider |
| `provider.api_key` | filter, async | `(key, config=)` for the `anthropic` and `openai` protocols |
| `provider.http.request` | filter | `(HttpRequest)`: `url`, `headers`, `payload`, `timeout` |
| `provider.http.stream` | around | `(call_next, HttpRequest)` → async iterator of response lines; retry or replay here |
| `provider.http.send` | around | `(call_next, HttpRequest)` → parsed JSON; blocking |
| `provider.error` | filter | `(ProviderError, status=, body=)`; `retryable` decides whether the turn retries |
| `http.open` | around | `(call_next, urllib_request, timeout)` → response, for every request including sign-in: proxies, TLS. Runs in a thread |
| `auth.login`, `auth.logout` | around | `(call_next, out=, ...)`: the ChatGPT flow, from the command line and `/login` |
| `auth.refresh` | around | `(call_next, session, ...)` → `RefreshOutcome`. Runs in a thread |
| `auth.http.send` | around | `(call_next, url, body, content_type, timeout=, headers=)` → `(status, body)` |
| `auth.session.load`, `auth.session.store`, `auth.session.clear` | around | `(call_next, [session,] path)`: keep the sign-in in a keyring |

```python
def activate(api):
    @api.filter("provider.api_key")
    async def from_keyring(key, config, **_):
        return key or await read_secret("agt/" + config.protocol)

    @api.filter("provider.http.request")
    def beta(request, **_):
        request.headers["anthropic-beta"] = "my-feature"
        return request
```
