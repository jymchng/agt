"""One real ChatGPT-subscription turn, plus a real tool call, live.

This is the host-side acceptance probe for "ChatGPT auth works". It signs in
from the credential file, calls the live endpoint through agt's own provider
layer, and reports what came back — tokens, text, and a tool call with its
result. It uses the repository's code, not a mock:

* ``agt.auth.credentials.load_session`` for the account,
* ``agt.providers.chatgpt.ChatGPTProvider`` for the model call,
* ``agt.providers.codex_models.discover`` for the plan's catalogue,
* ``agt.turns.tools`` for the tool the model asks for.

Run it from the repository root::

    uv run python experiments/wasix-runtime/probe_chatgpt_host.py

Exit status is 0 only when a turn completed with text and a tool call ran.
Every stage prints a JSON line; the last line is ``REPORT {...}``.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

REPORT: dict = {"stages": []}


def stage(name: str, **detail) -> None:
    REPORT["stages"].append({"stage": name, **detail})
    print(json.dumps({"stage": name, **detail}, default=str), flush=True)


async def main() -> int:
    from agt.auth.credentials import AuthError, load_session
    from agt.config.loader import load_config
    from agt.config.paths import data_dir

    # The model config is built explicitly rather than read from the user's
    # config file: a probe that inherits whatever endpoint happens to be
    # configured can report success against a local gateway while proving
    # nothing about the ChatGPT subscription path. Overridable, so the same
    # probe can be pointed at another ChatGPT-compatible endpoint.
    from agt.providers.base import ModelConfig, Request
    from agt.providers.chatgpt import ChatGPTProvider
    from agt.providers.codex_models import discover, pick_default
    from agt.turns.tools import ToolContext, get_tool

    configured = load_config().model
    model = ModelConfig(
        name=os.environ.get("PROBE_MODEL", configured.name),
        base_url=os.environ.get("PROBE_BASE_URL", "https://chatgpt.com/backend-api/codex"),
        protocol="chatgpt",
        timeout=float(os.environ.get("PROBE_TIMEOUT", "120")),
        max_tokens=512,
    )
    stage(
        "config",
        protocol=model.protocol,
        base_url=model.base_url,
        configured_name=model.name,
        config_file_protocol=configured.protocol,
        config_file_base_url=configured.base_url,
        data_dir=str(data_dir()),
    )

    try:
        session = load_session()
    except AuthError as exc:
        stage("auth_failed", error=str(exc))
        return 1
    if session is None:
        stage("not_signed_in", hint="run `agt login chatgpt` or tools/import_codex_login.py")
        return 1
    stage("account", email=session.email, plan=session.plan_type, client_id=session.client_id)

    provider = ChatGPTProvider(model, credentials=_credential_source(session))

    # The plan decides the catalogue; a name this plan does not serve is
    # replaced by one it does (measured: gpt-5.1-codex is refused by a ChatGPT
    # account with HTTP 400). The provider does this itself on the first
    # request; the probe calls the same helpers first so the report can say
    # which name will actually be sent.
    available = discover(model.base_url.rstrip("/"), _credential(session), timeout=model.timeout)
    if available is None:
        stage("catalogue", readable=False, note="keeping the configured model name")
        effective = model.name
    else:
        effective = pick_default(model.name, available)
        stage("catalogue", readable=True, count=len(available), offered=available[:12], effective=effective)
        if effective != model.name:
            stage("model_substituted", configured=model.name, effective=effective)

    # ── a plain turn ────────────────────────────────────────────────────────
    request = Request(
        system="You are a terse assistant. Answer in one short sentence.",
        messages=[{"role": "user", "content": "Reply with exactly: LIVE-HOST-OK"}],
        max_tokens=256,
        temperature=0.0,
    )
    text, _usage, stop_reason = await _run(provider, request, stage, "turn")
    if not text:
        stage("turn_failed", note="no text came back")
        return 1
    stage("answer", text=text.strip()[:200], stop_reason=stop_reason)

    # ── a turn that must call a tool ───────────────────────────────────────
    tool = get_tool("Read")
    spec = tool.to_provider()
    workspace = os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    )
    probe_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tool-target.txt")
    with open(probe_file, "w", encoding="utf-8") as handle:
        handle.write("probe-file-content\n")

    tool_request = Request(
        system=(
            "You are a terse assistant. You have one tool. Use it when asked, "
            "then answer in one short sentence."
        ),
        messages=[
            {
                "role": "user",
                "content": (
                    "Use the Read tool to read the file experiments/wasix-runtime/"
                    "tool-target.txt and reply with its contents."
                ),
            }
        ],
        tools=[spec],
        max_tokens=512,
        temperature=0.0,
    )
    names: list[str] = []
    inputs: list[dict] = []
    tool_text = ""
    try:
        async for event in provider.stream(tool_request):
            if event.kind == "text":
                tool_text += event.text
            elif event.kind == "tool_use":
                names.append(event.name)
                inputs.append(event.input or {})
            elif event.kind == "error":
                stage("tool_turn_error", error=str(event.error))
    except Exception as exc:  # reported, never swallowed
        stage("tool_turn_failed", error=f"{type(exc).__name__}: {exc}")
    stage("tool_calls", names=names, inputs=inputs)

    if names:
        # Run the tool the model asked for, against the workspace the probe
        # names, through the same handler the daemon uses.
        context = ToolContext(
            sandbox_root=workspace,
            session_id="probe-session",
            agent_id="probe-agent",
        )
        for name, arguments in zip(names, inputs, strict=False):
            entry = get_tool(name)
            try:
                result = await entry.handler(arguments, context)
                stage(
                    "tool_result",
                    tool=name,
                    is_error=result.is_error,
                    content=result.content[:200],
                )
            except Exception as exc:
                stage("tool_run_failed", tool=name, error=f"{type(exc).__name__}: {exc}")
    else:
        stage("no_tool_call", note="the model answered without using the tool")

    ok = bool(text) and bool(names)
    stage("verdict", ok=ok, answer=bool(text), tool_call=bool(names))
    print("REPORT " + json.dumps(REPORT, default=str), flush=True)
    return 0 if ok else 1


async def _run(provider, request, stage_fn, label: str):
    text = ""
    usage = None
    stop_reason = ""
    try:
        async for event in provider.stream(request):
            if event.kind == "text":
                text += event.text
            elif event.kind == "usage":
                usage = event.usage
            elif event.kind == "done":
                stop_reason = event.stop_reason
            elif event.kind == "error":
                stage_fn(f"{label}_error", error=str(event.error))
    except Exception as exc:
        stage_fn(f"{label}_failed", error=f"{type(exc).__name__}: {exc}")
    stage_fn(
        f"{label}_done",
        chars=len(text),
        stop_reason=stop_reason,
        input_tokens=getattr(usage, "input_tokens", None),
        output_tokens=getattr(usage, "output_tokens", None),
    )
    return text, usage, stop_reason


def _credential(session):
    from agt.providers.chatgpt import CodexCredential

    return CodexCredential(
        access_token=session.access_token, account_id=session.account_id
    )


def _credential_source(session):
    """A ``CredentialSource``: the provider awaits this, so it must be a coroutine.

    Not a detail to gloss: passing the credential *value* raises
    ``'CodexCredential' object can't be awaited`` — measured here first, which is
    what a probe is for. Handing over the value would also mean the provider
    could never refresh it, which is why the contract is a callable.
    """

    async def source():
        return _credential(session)

    return source


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
