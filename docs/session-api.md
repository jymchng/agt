# agt session API

The Wasmer app is [agt/session](https://wasmer.io/apps/agt/session). Open the
[sign-in page](https://openai-agt.wasmer.app/), copy the device code, and
approve it on ChatGPT. The dashboard shows the endpoint and lets you create,
name, reveal, copy, and revoke individual API keys. New keys start with
`sk_agt_`. Existing `agt_` keys remain valid until revoked or expired.
Signing out revokes all keys for that browser session. Sessions last up to
30 days. Browser sign-in is scoped to the hostname.

Choose a key and a model in the dashboard, enter a prompt, and select **Test
API** to read the full text as it streams. The cURL example follows the selected
model and prompt.

```sh
curl https://openai-agt.wasmer.app/v1/chat/completions \
  -H "Authorization: Bearer $AGT_SESSION_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"agt-session","messages":[{"role":"user","content":"Hello"}]}'
```

For an OpenAI client, use `https://openai-agt.wasmer.app/v1` as the base URL.
The `agt-session` alias selects a model from the signed-in account's Codex
catalogue. Authenticated `GET /v1/models` lists the model IDs. The Chat
Completions route accepts text messages, client-side function tools, and
`stream: true` for server-sent events. Unsupported request parameters return
an HTTP 400 error. The caller runs any functions returned by the model.

## Package layout

- `apps/agt_session/server.py` serves the HTTP API and the browser UI from
  `assets/`. The `create_server(address, store)` entry point accepts any
  implementation of `SessionStore`.
- `sessions.py` owns the device login, credentials, renewal, and revocation.
  It uses a storage transaction to serialize polling and credential renewal
  across app instances.
- `completion.py` adapts the agt ChatGPT provider to Chat Completions.
- `store.py` implements session storage in MySQL or MariaDB. It stores a
  digest of the API key and keeps the upstream ChatGPT credentials in the
  database. Use a private database and restrict who can access it.
- `apps/wasmer/` holds the Wasmer manifest, entry point, TLS trust bundle
  dependency, and staging script. The manifest provisions the database for
  `agt/session` in Wasmer's `fr-roub1` region.

## Deploy or run on another host

From the repository root, run `apps/wasmer/deploy.sh` to deploy to Wasmer
with the authenticated CLI. The staging script packages the session service
and the agt authentication and model-provider modules it imports.

`wasmer app logs agt/session` shows when a device sign-in completes or a chat
completion returns. These entries omit account identifiers, credentials, and
message content.

The deployable app lives under `apps/agt_session/` and imports agt as a library
from `src/agt/`. On another platform, run the app with its own dependencies:

```sh
PYTHONPATH=apps uv run --with-requirements apps/agt_session/requirements.txt python -m agt_session
```

Set `DB_HOST`, `DB_PORT` (defaults to 3306), `DB_NAME`, `DB_USERNAME`, and
`DB_PASSWORD`. The database account needs permission to create the session
table and read and write its records. Set `PORT` to override port 8080.
Provide HTTPS at the ingress or reverse proxy for the browser's secure session
cookie. A platform with a different database can supply a `SessionStore`
implementation with transaction and row-lock semantics.
