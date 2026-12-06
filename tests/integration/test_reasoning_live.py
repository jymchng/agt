"""A real turn's reasoning reaches the transcript (REND-11, REND-12).

The row renderer is unit-tested; what this pins is the *path* — that the engine
records a reasoning item with its span, that ``items.list`` carries it, and that
``fill_transcript`` draws it where it happened. Each layer is correct on its own
and the row still never appears if any one of them drops it, which is exactly the
failure the requirement describes ("the grouped count is the only trace").
"""

from __future__ import annotations

import pytest

from agt.providers.fake import ScriptStep, scripted_provider
from agt.tui.items import fill_transcript
from agt.tui.transcript import Transcript
from tests.tui.test_submit_gate import wait_for


async def _agent_ready(client, agent_id: str, wanted: tuple[str, ...]) -> bool:
    detail = await client.request("agent.get", {"agent_id": agent_id})
    return str(detail["agent"]["status"]) in wanted


async def test_reasoning_reaches_the_transcript_with_its_span(runtime):
    provider = scripted_provider(
        [
            [
                ScriptStep(
                    "thinking",
                    thinking="17 x 23 = 340 + 51 = 391, so answer 391.",
                ),
                ScriptStep("text", text="391"),
                ScriptStep("done", stop_reason="end_turn"),
            ]
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider

    from agt.tui.runtime_client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "reasoning-live"})
        session_id = created["session"]["id"]
        detail = await client.request("session.get", {"session_id": session_id})
        root = detail["agents"][0]["id"]
        await wait_for(lambda: _agent_ready(client, root, ("idle", "running")), timeout=25)

        await client.request(
            "turn.submit",
            {
                "session_id": session_id,
                "prompt": "what is 17 times 23?",
                "agent_id": root,
                "source": "user",
            },
        )

        async def thinking_recorded() -> bool:
            result = await client.request("items.list", {"session_id": session_id})
            return any(
                item.get("kind") == "thinking" and str(item.get("content") or "").strip()
                for item in result.get("items") or []
            )

        await wait_for(thinking_recorded, timeout=40)
        result = await client.request("items.list", {"session_id": session_id})
        items = result.get("items") or []

        thinking = [item for item in items if item.get("kind") == "thinking"]
        assert thinking, "the engine must record what the model reasoned"
        assert "391" in str(thinking[0]["content"])
        assert "duration_ms" in (thinking[0].get("payload") or {}), (
            "REND-12 reports a measured span, so the item must carry one"
        )

        transcript = Transcript()
        fill_transcript(transcript, items)
        body = "\n".join(row.plain for row in transcript.render(100))
        assert "Thought for" in body, f"the span the engine recorded was not reported:\n{body}"
        # The detailed transcript carries the `∴` summary (REND-11), drawn
        # before the answer it produced rather than after it.
        transcript.collapse_tools = False
        detail = "\n".join(row.plain for row in transcript.render(100))
        assert "∴" in detail, f"no reasoning row was drawn:\n{detail}"
        assert "391" in detail
        assert detail.index("∴") < detail.index("● 391")
    finally:
        await client.close()


async def test_a_turn_that_does_not_reason_draws_no_reasoning_row(runtime):
    """No thinking item, no ``∴`` — the row is evidence, never a decoration."""
    provider = scripted_provider(
        [[ScriptStep("text", text="just an answer"), ScriptStep("done", stop_reason="end_turn")]]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider

    from agt.tui.runtime_client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "reasoning-none"})
        session_id = created["session"]["id"]
        detail = await client.request("session.get", {"session_id": session_id})
        root = detail["agents"][0]["id"]
        await wait_for(lambda: _agent_ready(client, root, ("idle", "running")), timeout=25)
        await client.request(
            "turn.submit",
            {
                "session_id": session_id,
                "prompt": "hi",
                "agent_id": root,
                "source": "user",
            },
        )

        async def answered() -> bool:
            result = await client.request("items.list", {"session_id": session_id})
            return any(
                str(item.get("content") or "").startswith("just an answer")
                for item in result.get("items") or []
            )

        await wait_for(answered, timeout=40)
        result = await client.request("items.list", {"session_id": session_id})
        transcript = Transcript()
        transcript.collapse_tools = False
        fill_transcript(transcript, result.get("items") or [])
        body = "\n".join(row.plain for row in transcript.render(100))
        assert "∴" not in body, f"a row was invented:\n{body}"
        assert "just an answer" in body
    finally:
        await client.close()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__]))
