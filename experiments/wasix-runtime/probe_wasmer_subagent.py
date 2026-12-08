"""Can a subagent be spawned inside a Wasmer sandbox and actually run?

This is the acceptance probe for "subagents can run in Wasmer". It starts the
real runtime over the real TCP transport (WASIX has no ``AF_UNIX``), creates a
session whose ``execution_config`` asks for the ``wasmer`` backend, and reports
whether that session's root agent registered and served a turn.

Requires the ``wasmer`` CLI and a Wasix CPython image, plus the wasix wheels in
``.wasix/site``. Run with:

    PATH=/root/.wasmer/bin:$PATH WASMER_CACHE_DIR=/tmp/wasmer-cache \
      uv run python experiments/wasix-runtime/probe_wasmer_subagent.py
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="agt-wasmer-probe-"))
os.environ.setdefault("XDG_RUNTIME_DIR", str(TMP))
os.environ.setdefault("XDG_DATA_HOME", str(TMP / "data"))
os.environ.setdefault("AGT_WASMER_BIN", "/root/.wasmer/bin/wasmer")
os.environ.setdefault("WASMER_CACHE_DIR", "/tmp/wasmer-cache")

from agt.config.models import AgtConfig  # noqa: E402
from agt.runtime.lifecycle import Runtime  # noqa: E402

REPORT: dict[str, object] = {}


async def main() -> int:
    config = AgtConfig(
        runtime={
            "socket_path": TMP / "agt.sock",
            "database_path": TMP / "agt.db",
            "log_file": None,
            "log_level": "WARNING",
            # A sandboxed child cannot reach a Unix socket.
            "transport": "tcp",
            "tcp_port": 18978,
        },
        agents={"spawn_timeout": 120.0, "heartbeat_interval": 2.0, "heartbeat_timeout": 60.0},
    )
    runtime = Runtime(config, monitor_enabled=False)
    await runtime.start()
    try:
        REPORT["endpoint"] = f"{runtime.endpoint.kind}:{runtime.endpoint.address}"
        host = await runtime.sessions.create("host parent")
        REPORT["host_session"] = (await runtime.sessions.get(host["id"]))["status"]

        try:
            sandboxed = await runtime.sessions.create(
                "sandboxed child", execution_config={"backend": "wasmer"}
            )
        except Exception as exc:
            REPORT["start_error"] = f"{type(exc).__name__}: {exc}"
            for agent in await runtime.db.fetch_all("SELECT id FROM agents"):
                tail = runtime.supervisor.output_tail(agent["id"], limit=30)
                if tail:
                    REPORT.setdefault("failed_output", []).extend(
                        line[:300] for line in tail
                    )
            raise
        row = await runtime.sessions.repo.get(sandboxed["id"])
        REPORT["execution_config"] = row.get("execution_config")
        agents = await runtime.db.fetch_all(
            "SELECT id, status, name FROM agents WHERE session_id = ?", (sandboxed["id"],)
        )
        REPORT["child_agents"] = [(a["id"][:22], a["status"]) for a in agents]
        REPORT["verdict"] = all(a["status"] in {"idle", "working"} for a in agents) and bool(agents)
        for agent in agents:
            tail = runtime.supervisor.output_tail(agent["id"], limit=6)
            if tail:
                REPORT.setdefault("child_output", []).extend(line[:200] for line in tail)
        print("REPORT " + json.dumps(REPORT, default=str), flush=True)
    finally:
        # A sandboxed child's ``wasmer`` launcher does not always report its own
        # exit promptly, so shutdown is bounded: the verdict is already known by
        # the time the agents are idle, and a hanging teardown must not turn a
        # pass into a timeout.
        try:
            await asyncio.wait_for(runtime.shutdown(grace=3.0), timeout=45)
        except TimeoutError:
            REPORT["shutdown"] = "timed out"
    return 0 if REPORT.get("verdict") else 1


if __name__ == "__main__":
    import json
    import sys

    try:
        code = asyncio.run(main())
    except Exception as exc:
        REPORT["error"] = f"{type(exc).__name__}: {exc}"
        code = 1
    print("REPORT " + json.dumps(REPORT, default=str))
    sys.exit(code)
