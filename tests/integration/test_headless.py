"""Headless runs (``-p``): text, json and stream-json output for real.

Each test drives a live daemon over the real IPC socket with a scripted
provider, so the headless path is exercised exactly as a caller's script would.
"""

from __future__ import annotations

import io
import json

import pytest

from agt.headless import OutputFormat, format_result, run_headless
from agt.ipc.client import RuntimeClient
from agt.providers.fake import ScriptStep, scripted_provider


def _client_for(runtime) -> RuntimeClient:
    return RuntimeClient(str(runtime.config.runtime.socket_path))


async def _connected(runtime):
    client = _client_for(runtime)
    await client.connect(client_kind="cli")
    return client


def _text_provider(text="the answer"):
    return scripted_provider([[ScriptStep("text", text=text)]])


async def test_headless_text_prints_only_the_answer(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("forty two")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        result = await run_headless(
            client, "what is the answer?", output_format=OutputFormat.TEXT, out=out
        )
    finally:
        await client.close()
    assert out.getvalue().strip() == "forty two"
    assert result["type"] == "result"
    assert result["subtype"] == "success"
    assert result["is_error"] is False
    assert result["result"] == "forty two"
    assert result["session_id"].startswith("session_")
    assert result["num_turns"] == 1


async def test_headless_json_is_a_single_object(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("json answer")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        await run_headless(client, "hello", output_format=OutputFormat.JSON, out=out)
    finally:
        await client.close()
    payload = json.loads(out.getvalue())
    for key in (
        "type",
        "subtype",
        "is_error",
        "result",
        "session_id",
        "duration_ms",
        "num_turns",
        "total_cost_usd",
        "usage",
        "model_usage",
    ):
        assert key in payload, f"missing {key}"
    assert payload["result"] == "json answer"
    # No price configured: the cost is null, never a made-up zero.
    assert payload["total_cost_usd"] is None


async def test_headless_stream_json_emits_one_object_per_line(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("streamed")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        await run_headless(
            client, "hello", output_format=OutputFormat.STREAM_JSON, out=out
        )
    finally:
        await client.close()
    lines = [line for line in out.getvalue().splitlines() if line.strip()]
    assert lines, "stream-json produced no output"
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["type"] == "system"
    assert parsed[0]["subtype"] == "init"
    assert parsed[-1]["type"] == "result"
    assert all("session_id" in item for item in parsed)


async def test_headless_reuses_an_existing_session(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("second")
    session = await runtime.sessions.create("existing")
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        result = await run_headless(
            client, "again", session_id=session["id"], out=out
        )
    finally:
        await client.close()
    assert result["session_id"] == session["id"]
    turns = await runtime.turn_store.list(session["id"])
    assert len(turns) == 1


async def test_headless_applies_permission_mode(runtime):
    runtime.turn_engine.provider_factory = lambda _config: _text_provider("planned")
    client = await _connected(runtime)
    session = await runtime.sessions.create("mode-run")
    out = io.StringIO()
    try:
        result = await run_headless(
            client,
            "think about it",
            session_id=session["id"],
            permission_mode="plan",
            out=out,
        )
    finally:
        await client.close()
    assert await runtime.modes.get(session["id"]) == "plan"
    assert result["is_error"] is False


async def test_headless_reports_a_failed_turn(runtime):
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider(
        [[ScriptStep("error", text="model exploded")]]
    )
    client = await _connected(runtime)
    out = io.StringIO()
    try:
        result = await run_headless(
            client, "break", output_format=OutputFormat.JSON, out=out
        )
    finally:
        await client.close()
    assert result["is_error"] is True
    assert result["subtype"] == "failed"


async def test_headless_rejects_an_unknown_format(runtime):
    client = await _connected(runtime)
    try:
        with pytest.raises(ValueError):
            await run_headless(client, "x", output_format="yaml")
    finally:
        await client.close()


def test_format_result_falls_back_to_text():
    result = {"result": "hello", "type": "result"}
    assert format_result(result, OutputFormat.TEXT) == "hello"
    assert json.loads(format_result(result, OutputFormat.JSON))["result"] == "hello"


# ── the CLI surface ──────────────────────────────────────────────────────────
def test_cli_accepts_p_and_output_format():
    from agt.cli import build_parser

    args = build_parser().parse_args(["-p", "hello", "--output-format", "json"])
    assert args.prompt == "hello"
    assert args.output_format == "json"


def test_cli_p_without_a_prompt_reads_stdin():
    from agt.cli import build_parser

    args = build_parser().parse_args(["-p"])
    assert args.prompt == "-"


def test_cli_default_output_format_is_text():
    from agt.cli import build_parser

    assert build_parser().parse_args([]).output_format == "text"
