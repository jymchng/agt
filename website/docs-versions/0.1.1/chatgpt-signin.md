# Signing in with a ChatGPT subscription

agt's default model transport is the endpoint in `[model]` — an
Anthropic-compatible gateway addressed with `base_url` and, when it needs one,
`api_key`. That stays the default. This document describes the **second,
opt-in** transport: reaching a model through the ChatGPT subscription the user
already pays for, authenticated with a ChatGPT account instead of an API key.

Nothing here is sanctioned by OpenAI. The flow is the Codex CLI's own, and the
endpoints are the ones that client uses. Every status code, error code and shape
in this document was measured against the live endpoints on **2026-12-06** with
no credential held; the sections say so where it matters.

## Quick start

```bash
agt login chatgpt      # prints a code, waits for approval, stores the credential
agt auth               # what is stored (account, plan, token lifetime)
agt logout             # remove the stored credential
```

Then point the model section at the Responses endpoint and select the protocol:

```toml
[model]
protocol = "chatgpt"
base_url = "https://chatgpt.com/backend-api/codex"
name = "gpt-6.2-sol"
```

The model name is **resolved against your plan, not trusted as written.** A
ChatGPT subscription serves a plan-specific catalogue — `gpt-6.2-sol`,
`gpt-6.1-terra`, `gpt-5.6-luna`, … — and an invented name such as
`gpt-5.1-codex` is answered with `HTTP 400: The 'gpt-5.1-codex' model is not
supported when using Codex with a ChatGPT account`, which reads like broken
authentication but is not. So the provider asks
`GET /codex/models?client_version=…` once per provider, skips entries marked
`hide`, and:

* keeps your `name` if the plan offers it;
* otherwise uses the plan's own first choice and logs which one it picked;
* sends your `name` unchanged if the catalogue cannot be read at all — an
  outage must not rewrite a correct config.

`agt.providers.codex_models` holds that logic; the measured catalogue for a
`plus` plan on 2026-12-06 was `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.1-terra`,
`gpt-6.1-sol`, `gpt-6-astra`, `gpt-6-sol`, `gpt-6-luna`, `gpt-5.6-luna`
(plus hidden `gpt-reserve`, `gpt-5.6-sol`, `gpt-5.6-terra`, `codex-auto-review`).
List the ones your account may use with:

```bash
agt models          # prints the resolved catalogue
```

`protocol = "chatgpt"` is the only switch: it selects
`agt.providers.chatgpt.ChatGPTProvider`, which reads the stored session through
`agt.auth.source.StoredCredentialSource` and refreshes it before a request when
the token is nearly expired.

## The flow, and why it is a device code

```
agt                              auth.openai.com                       user
 │ POST /api/accounts/deviceauth/usercode {client_id}
 ├──────────────────────────────────────────────▶ 200 {device_auth_id, user_code, interval, expires_at}
 │ print the code and https://auth.openai.com/codex/device
 │                                                           open the page, type the code ─┐
 │ POST /api/accounts/deviceauth/token {device_auth_id, user_code}                          │
 ├──────────────────────────────────────────────▶ 403 deviceauth_authorization_pending     │
 │  … poll, honouring the endpoint's own interval …  ◀───────────────────────────────────────┘
 ├──────────────────────────────────────────────▶ 200 {authorization_code, code_challenge, code_verifier}
 │ POST /oauth/token  (form body: code, verifier, redirect_uri, client_id)
 ├──────────────────────────────────────────────▶ 200 {access_token, id_token, refresh_token, expires_in}
 │ write $XDG_DATA_HOME/agt/chatgpt.json (mode 0600)
```

A **device code** is used rather than the browser redirect every other sign-in
shape uses, and the reason is specific to an agent runtime. A redirect ends with
OpenAI sending a browser to a loopback callback, and that is exactly what a
remote host, a container or a WASIX guest cannot offer: the callback lands on a
`127.0.0.1` that has no listener on it. A device code removes the redirect
entirely — nothing has to be reachable from the internet or from the host — so
the same flow works on a laptop, in a container and on Wasmer Edge.

### It is not RFC 8628

Measured: OpenAI's discovery document advertises no
`device_authorization_endpoint`, and `grant_types_supported` lists only
`authorization_code` and `refresh_token`. A standards-based client would not find
this flow at all. Four measured details contradict what the RFC would lead a
reader to write:

| the RFC-shaped assumption | what the endpoint actually does |
| --- | --- |
| pending is `400` | pending is **`403`** with `code: "deviceauth_authorization_pending"` |
| `interval` is a number | `interval` is the **string** `"5"` |
| an approved poll returns tokens | it returns `{authorization_code, code_challenge, code_verifier}` |
| the redirect is the app's own | the registered redirect is `https://auth.openai.com/deviceauth/callback`, never visited |

`agt.auth.device` classifies by the **error code**, never by the status, because
the statuses have already been wrong once. Each of those four facts has a test.

The lifetime is also measured: `expires_at` comes back as the issue time plus
**900 seconds**, so the flow's own fallback says 900, not ten minutes. Saying ten
would make a live code look dead three minutes early — the one direction of
error that throws away an attempt a user is still completing.

## What is stored, and where

`$XDG_DATA_HOME/agt/chatgpt.json` (falling back to
`~/.local/share/agt/chatgpt.json`), mode **`0600`**.

The path can be **named explicitly** with `AGT_CHATGPT_SESSION`, which the whole
process tree reads through `agt.auth.credentials.session_path()`. That is how a
session signs in on WASIX, where there is no `HOME` and no XDG directory to fall
back to: a deployed app points the variable at its credential file
(`AGT_CHATGPT_SESSION=/app/.wasix/run/chatgpt.json`) and the daemon, the CLI and
every spawned child agree on it. The variable holds a *path*, never a token — a
token in the environment leaks into `/proc`, into child environments and into any
log that dumps one, and the file still carries the `0600` mode.

* The file is written to a sibling temporary file and renamed, with the mode set
  on the temporary file **before** the rename. Creating the destination and
  chmod-ing afterwards would leave a window in which the credential is
  world-readable.
* The credential is **never** in an environment variable, a URL, a log line or a
  terminal echo. `agt auth` prints the account, e-mail, plan and token lifetime;
  the tokens are not printed by anything.
* `agt logout` removes the file. It is not revocation: OpenAI's revocation
  endpoint is not part of this flow, so the claim is exactly "the local
  credential is gone".

The session holds `access_token`, `id_token`, `refresh_token`, `expires_at`,
`account_id`, `email`, `plan_type` and the `client_id` that minted it. The
`client_id` is stored **with** the session rather than read from config, because
a refresh must go back to the endpoint that issued the refresh token; otherwise
a later config change silently invalidates a working session and the failure
reads as "your token died".

### Claims are decoded, never verified

`agt.auth.credentials.claims` decodes a JWT's payload and does **not** check the
signature. It cannot: the key is OpenAI's and the audience is a client this
repository does not own. So every claim is treated as user-editable text — it is
used to route a request to an account and to display an e-mail, never to grant a
capability. The server that matters verifies the token itself. This is stated in
the module and pinned by a test, because an unverified decoder that nobody has
written down is a trap for the next reader.

## Refreshing, and the two failures that look alike

The access token is refreshed before a request when it is within **60 seconds**
of expiry, and the renewed session is written back. Three outcomes, and the
distinction is the point:

| outcome | meaning | what the daemon does |
| --- | --- | --- |
| `refreshed` | new token for the **same** account | store it, use it |
| `reauthenticate` | the refresh token will never work again | fail with a sentence naming `agt login chatgpt` |
| `retry` | a rate limit, a 5xx, a dropped packet | keep the current token and try the request |

`reauthenticate` covers `invalid_refresh_token_encoding`, `invalid_refresh_token`,
`refresh_token_expired`, `refresh_token_reused`, `refresh_token_invalidated`,
`refresh_token_not_found` and RFC 6749's `invalid_grant`. Everything else is
`retry` — deliberately a list rather than "any 4xx", because a rate limit is also
a 4xx and signing a user out over one costs them real work. A transport failure
never even becomes an HTTP status, so it cannot be mistaken for a dead token.

A refresh that returns a **different** `chatgpt_account_id` ends the session
rather than being adopted: that would point the user's requests at somebody
else's subscription.

## The transport: Responses, not Chat Completions

`ChatGPTProvider` speaks the Responses API. Three differences matter:

1. **The conversation is a flat `input` array of items** — `message`,
   `function_call`, `function_call_output` — not role/content messages with
   `tool_calls` on the assistant turn. `to_responses_input` is that translation
   and nothing else in the module knows the agt message shape. Tool results are
   keyed by the **same** `call_id` as their call.
2. **Two auth headers.** `Authorization: Bearer` **and** `chatgpt-account-id`.
   The account id is not derivable from the access token; it lives in the id
   token's `https://api.openai.com/auth` claim.
3. **`store: false`.** The subscription path runs under the user's own account,
   so the conversation is not retained server-side on our instruction. The
   request also sends `stream: true`, `tool_choice: "auto"` and
   `parallel_tool_calls: false`, and tools in the flat shape
   (`{type, name, description, strict, parameters}`).

A `base_url` on `api.openai.com` gets a **bare bearer** instead: a Sign in with
ChatGPT token is bound by its `resource` claim to the documented `/v1` API, which
rejects the Codex protocol headers rather than ignoring them.

### The body decides how to read the answer

Measured: a successful stream from the Codex backend carries **no `content-type`
at all** (and `text/plain` through a proxy), while the body is a real SSE stream.
Deciding from the header sent a valid answer down the JSON path in the reference
implementation, where it surfaced as "the response was neither an SSE stream nor
JSON" — a success reported as a failure.

So `_Scan` classifies **line by line from the content**: `data:`/`event:` is a
stream, a bare JSON object is a whole response body, and a body that is neither
produces a sentence quoting its first characters. Both mislabellings therefore
work, and each has a test.

### A truncated tool call is a truncation, not bad JSON

The Responses API reports a length stop as `response.incomplete`; a body that
simply ends — a proxy timeout — looks identical to a complete one. Either way a
half-written argument string used to arrive as "the arguments are not valid
JSON", which blames the model for a cut the client is responsible for
recognising. The reader keeps a `saw_terminal` flag, and a call whose answer was
not terminated produces:

```
the tool call call-abc was cut off before its arguments were complete — the
endpoint ended the response early. Retry, and ask for less per call if it
repeats.
```

## Using it in the TUI

* `/login` starts the device flow in a background worker. Every line the flow
  prints becomes a notice, so the code and the page appear in the TUI, and
  "signed in" is only reported **after** the credential has been written.
* `/logout` removes the stored credential and says whether there was one.

The sign-in is a worker rather than an inline call because it waits for a human:
blocking the composer on it would freeze the app for as long as the user takes.

## Failure sentences to expect

| what you see | what it means |
| --- | --- |
| `no ChatGPT account is signed in. Run \`agt login chatgpt\`…` | no stored session, or it was removed |
| `the ChatGPT session can no longer be renewed: …` | the refresh token is dead; sign in again |
| `OpenAI refused to start a device-code sign-in (invalid_client)` | the client id is not registered for this flow |
| `OpenAI does not recognise this sign-in code` | `deviceauth_not_found`; start a new attempt |
| `the code expired before it was approved` | past `expires_at`; a new code is needed |
| `OpenAI would not exchange the authorization code: … (token_expired)` | the code was stale by the time it was redeemed |
| `… carries no chatgpt_account_id …` | the account has no ChatGPT access, or the token is not what it claims |
| `the endpoint answered with a body that is neither an event stream nor JSON` | not this endpoint, or a proxy rewrote the answer |

## What is not implemented

* **No revocation on logout.** The device flow has no revocation endpoint, so
  logout removes the local file and says so.
* **The catalogue is discovered, but not browsed.** `agt models` lists what the
  plan offers; there is no per-model price or capability discovery.
* **One account at a time.** The store holds one session; signing in again
  replaces it.
* **No `dynamic_agent_client` surface.** Only the client id the device endpoints
  answer `200` for (`app_EMoamEEZ73f0CkXaXp7hrann`) is wired; a client id they
  refuse is a button that always fails.

## Tests

| what | where |
| --- | --- |
| the protocol shapes above, the store's mode, the refresh taxonomy, the whole flow with an injected clock and network | `tests/unit/test_auth_device.py` |
| refresh-before-request, dead versus transient, the write-back | `tests/unit/test_auth_source.py` |
| the Responses wire shape, the headers, the body-decides reader, the truncation flag | `tests/unit/test_provider_chatgpt.py` |
| `/login` shows the code and never claims an unearned sign-in; `/logout` with nothing stored | `tests/tui/test_commands.py` |

None of them needs a credential. The one thing no test can prove is that a real
account signs in, because that needs a human to approve a code.
