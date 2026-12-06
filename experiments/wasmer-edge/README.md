# The deployable Wasmer Edge app

The files a deployment actually consists of, and a script that checks them
against the code. The operational guide is
[`docs/wasmer-deployment-guide.md`](../../docs/wasmer-deployment-guide.md).

| File | What it is |
| --- | --- |
| `app.yaml` | the Edge app manifest: start command, install inputs, Wasmer's Python index |
| `main.py` | the entry point: sets `sys.path`, names the volume, names the credential path, then hands the process to `agt daemon` |
| `requirements.txt` | the runtime dependencies the image installs |
| `config.toml` | the daemon configuration, validated against the real `AgtConfig` |
| `verify_deploy.py` | checks every one of the above against the code |

## Check it before deploying

```sh
uv run python experiments/wasmer-edge/verify_deploy.py
```

30 checks, exit 0 only when all pass. It validates `config.toml` through the
real `AgtConfig` (so a removed key fails here, not in a rollout), asserts the
transport is one WASIX can bind and the port is one the platform accepts, that
every written path is under the mounted volume, that the start command names a
shipped file, that `main.py` does not import `agt` before `prepare()` puts it on
`sys.path`, that `prepare()` is idempotent, and that no credential is committed.

It is worth keeping honest: a deployment guide rots silently, and the failures
are expensive to read on a platform you cannot debug interactively. Editing
`config.toml` to `transport = "unix"` makes it fail with the reason —
`transport='unix'; socket.AF_UNIX is absent on WASIX`.

## Run the entry point locally first

The same file runs under WASIX or on a host, because every value it sets is a
`setdefault`:

```sh
AGT_WASIX_ROOT=$PWD AGT_DATA_DIR=/tmp/agt-edge uv run python \
  experiments/wasmer-edge/main.py
```

It prints a platform report before the daemon starts — platform, paths, whether
each dependency imported, and whether the account was found. Read those lines
first when an app is up but nothing works.

## Deploy

Set `owner:` (and `name:`) in `app.yaml`, then:

```sh
wasmer deploy --non-interactive --no-wait \
  --owner <your-namespace> --dir . --build-remote
```

Two traps: do not put a `pyproject.toml` here (the remote builder runs
`uv sync` and fails without a `LICENSE` file), and `--build-remote` is required
for a local package with no `wasmer.toml`.

## What is proven, and what is not

A real session with real turns and a real `Read` tool call is **measured** under
local WASIX, including a live ChatGPT-subscription turn
(`experiments/wasix-runtime/probe_runtime.py`, 3268 input / 9 output tokens).
A **deployed** Edge turn is verified only as far as the provider call; SQLite on
the Edge volume, persistence across restarts, public ingress and the TUI are not
proven. `docs/wasmer-deployment-guide.md` §9 keeps that table current.
