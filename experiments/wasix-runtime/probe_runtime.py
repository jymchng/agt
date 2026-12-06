"""Run the real agt runtime under WASIX and take one real turn.

This is the acceptance probe for "agt sessions work on Wasmer". It is not a
mock of the runtime: it starts the same ``Runtime`` the daemon starts, over the
same IPC transport, creates a real session through the same ``session.create``
route, submits a real turn through ``turn.submit``, and reports what the real
copies of the database say afterwards.

Everything is reported as observed. A stage that fails prints the exception it
failed with; no stage is marked green because the one before it was.
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import traceback

# The image layout this probe was measured in: agt at /app/src, and the WASIX
# wheels installed with ``pip --target /app/.wasix/site`` (PyPI has no
# wasip1/cp313 pydantic-core, so they come from Wasmer's own index - see
# README.md). Overridable so the probe can be pointed at another layout.
ROOT = os.environ.get("AGT_WASIX_ROOT", "/app")
sys.path.insert(0, os.path.join(ROOT, ".wasix", "site"))
sys.path.insert(0, os.path.join(ROOT, "src"))

REPORT: dict = {"stages": []}


def stage(name: str, **detail) -> None:
    REPORT["stages"].append({"stage": name, **detail})
    print(json.dumps({"stage": name, **detail}), flush=True)


async def main() -> int:
    import logging
    logging.basicConfig(level=logging.DEBUG, stream=sys.stdout,
                        format="LOG %(levelname)s %(name)s: %(message)s")
    from agt.config.models import AgtConfig
    from agt.ipc.client import RuntimeClient
    from agt.runtime.lifecycle import Runtime

    workdir = os.path.join(ROOT, ".wasix", "run")
    os.makedirs(workdir, exist_ok=True)
    workspace = os.path.join(ROOT, ".wasix", "ws")
    os.makedirs(workspace, exist_ok=True)

    # Set before the runtime starts, so the agents it spawns inherit them: a
    # child gets the parent's environment, and the credential path and data
    # directory are exactly what a child needs to find the same account.
    os.environ.setdefault(
        "AGT_CHATGPT_SESSION", os.path.join(workdir, "chatgpt.json")
    )
    os.environ.setdefault("XDG_DATA_HOME", os.path.join(ROOT, ".wasix", "data"))

    config = AgtConfig.model_validate(
        {
            "runtime": {
                "database_path": f"{workdir}/probe.db",
                "log_file": f"{workdir}/probe.log",
                "log_level": "INFO",
                "transport": "tcp",
                "tcp_host": "127.0.0.1",
                "tcp_port": 18913,
            },
            "model": {
                "protocol": "chatgpt",
                "base_url": "https://chatgpt.com/backend-api/codex",
                "name": "gpt-6.2-sol",
                "max_tokens": 512,
            },
        }
    )
    stage("config", transport=config.runtime.transport, model=config.model.name)

    runtime = Runtime(config)
    try:
        await runtime.start()
        stage("runtime_started", endpoint=(await runtime.status())["endpoint"])
    except Exception as exc:
        stage("runtime_start_failed", error=f"{type(exc).__name__}: {exc}",
              trace=traceback.format_exc()[-1500:])
        return 1

    from agt.ipc.transport import endpoint_from_config

    client = RuntimeClient(config.runtime.socket_path, endpoint=endpoint_from_config(config.runtime))
    try:
        await client.connect(client_kind="cli", capabilities={"tool": "cli"})
        hello = client.welcome or {}
        stage("ipc_hello", protocol_version=hello.get("protocol_version"))
    except Exception as exc:
        stage("ipc_failed", error=f"{type(exc).__name__}: {exc}")
        await runtime.shutdown(grace=5.0)
        return 1

    session_id = None
    try:
        created = await client.request(
            "session.create", {"name": "wasix-probe", "workspace_path": workspace}
        )
        session_id = (created.get("session") or {}).get("id") or created.get("id")
        stage("session_created", session_id=session_id,
              root_agent_id=(created.get("session") or {}).get("root_agent_id")
              or created.get("root_agent_id"))
    except Exception as exc:
        stage("session_create_failed", error=f"{type(exc).__name__}: {exc}",
              trace=traceback.format_exc()[-2000:])

    if session_id:
        try:
            submitted = await client.request(
                "turn.submit",
                {"session_id": session_id, "prompt": "Reply with exactly: WASIX-OK"},
            )
            turn = submitted.get("turn") or {}
            stage("turn_submitted", turn_id=turn.get("id"), status=turn.get("status"))
        except Exception as exc:
            stage("turn_submit_failed", error=f"{type(exc).__name__}: {exc}")

        # Wait for the turn to leave 'queued'/'running' and report what landed.
        answer = None
        for _ in range(120):
            await asyncio.sleep(2)
            turns = await client.request("turn.list", {"session_id": session_id})
            rows = turns.get("turns") or []
            if not rows:
                continue
            turn = rows[0]
            if turn.get("status") in {"completed", "failed", "cancelled"}:
                stage("turn_finished", status=turn.get("status"),
                      error=turn.get("error"), input_tokens=turn.get("input_tokens"),
                      output_tokens=turn.get("output_tokens"))
                items = await client.request("items.list", {"session_id": session_id})
                for item in (items.get("items") or []):
                    kind = item.get("kind")
                    # The transcript stores the spoken text in ``content``; the
                    # payload carries metadata (model, usage) alongside it.
                    if kind in {"assistant", "agent", "user", "turn_summary"}:
                        text = item.get("content") or ""
                        if kind in {"assistant", "agent"} and text:
                            answer = str(text)
                        stage("item", kind=kind, text=str(text)[:120])
                break
        if answer:
            stage("answer", text=answer.strip()[:200])
        else:
            stage("no_answer", note="no agent text item was recorded")

        # ── a second turn, and a real tool call, in the same session ────────
        (pathlib.Path(workspace) / "note.txt").write_text("wasix-file-ok\n", encoding="utf-8")
        try:
            second = await client.request(
                "turn.submit",
                {"session_id": session_id,
                 "prompt": "Read note.txt in the workspace and reply with only its contents."},
            )
            stage("second_turn_submitted", turn_id=(second.get("turn") or {}).get("id"))
        except Exception as exc:
            stage("second_turn_submit_failed", error=f"{type(exc).__name__}: {exc}")
        tool_text = None
        for _ in range(150):
            await asyncio.sleep(2)
            turns = await client.request("turn.list", {"session_id": session_id})
            rows = turns.get("turns") or []
            done = [r for r in rows if r.get("status") in {"completed", "failed", "cancelled"}]
            still = [r for r in rows if r.get("status") not in {"completed", "failed", "cancelled"}]
            if done and not still:
                stage("second_turn_finished", status=done[0].get("status"),
                      error=done[0].get("error"), total=len(rows))
                items = await client.request("items.list", {"session_id": session_id})
                kinds = [i.get("kind") for i in (items.get("items") or [])]
                stage("item_kinds", kinds=kinds[-8:])
                for item in (items.get("items") or []):
                    if item.get("kind") in {"tool_use", "tool_result"}:
                        stage("tool", kind=item.get("kind"),
                              content=str(item.get("content"))[:100])
                assistant = [
                    i.get("content") for i in (items.get("items") or [])
                    if i.get("kind") == "assistant" and i.get("content")
                ]
                tool_text = assistant[0] if assistant else None
                break
        if tool_text:
            stage("tool_turn_answer", text=str(tool_text).strip()[:150])

    try:
        await client.close()
    except Exception:
        pass
    try:
        await runtime.shutdown(grace=5.0)
        stage("runtime_stopped")
    except Exception as exc:
        stage("runtime_stop_failed", error=f"{type(exc).__name__}: {exc}")

    print("REPORT " + json.dumps(REPORT), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
