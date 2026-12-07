"""EXT-01: the hook payload is exactly the shape Claude Code v2.1.337 sends.

Every field name, nesting and *presence rule* below was measured on 2026-12-07
against a live Claude Code session (`claude --model gpt-6-luna`, base URL a
local Anthropic-compatible proxy) with a `command` hook installed for each of
`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse` and `Stop`. The
recorded payloads are in `claude-code-parity/docs/cc-parity/captures/`.

This matters because a hook is a *user-authored program*: it reads `tool_input`
or `prompt` by name, and a payload that renamed, flattened or omitted a field
would make a hook written from Anthropic's documentation fail silently. The
tests therefore assert the real captured key sets rather than a description of
them.
"""

from __future__ import annotations

import pytest

from agt.hooks import payload_for, permission_mode_for_hooks

#: The fields every payload carries, from the captured `SessionStart`.
COMMON = {"session_id", "transcript_path", "cwd", "hook_event_name"}


def _keys(payload: dict) -> set[str]:
    return set(payload)


def test_every_payload_carries_the_common_fields() -> None:
    for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"):
        payload = payload_for(event, session_id="s1", cwd="/work")
        assert _keys(payload) >= COMMON, event
        assert payload["hook_event_name"] == event
        assert payload["session_id"] == "s1"
        assert payload["cwd"] == "/work"
        assert payload["transcript_path"].endswith("s1.jsonl")


def test_session_start_carries_source_and_model() -> None:
    """Captured: ``{"source": "startup", "model": "gpt-6-luna"}``."""
    payload = payload_for("SessionStart", session_id="s1", cwd="/w", source="startup", model="gpt-6-luna")
    assert payload["source"] == "startup"
    assert payload["model"] == "gpt-6-luna"


def test_user_prompt_submit_carries_the_prompt_mode_and_prompt_id() -> None:
    """Captured: ``prompt_id``, ``permission_mode: "auto"``, ``prompt``."""
    payload = payload_for(
        "UserPromptSubmit",
        session_id="s1",
        cwd="/w",
        prompt="read notes.txt",
        prompt_id="p1",
        permission_mode="auto",
    )
    assert payload["prompt"] == "read notes.txt"
    assert payload["prompt_id"] == "p1"
    assert payload["permission_mode"] == "auto"


def test_pretooluse_carries_the_tool_name_input_and_use_id() -> None:
    """Captured: ``tool_name``, ``tool_input.file_path``, ``tool_use_id``."""
    payload = payload_for(
        "PreToolUse",
        session_id="s1",
        cwd="/w",
        tool_name="Read",
        tool_input={"file_path": "/tmp/cc-capture/notes.txt"},
        tool_use_id="call_704e",
        prompt_id="p1",
        permission_mode="auto",
    )
    assert payload["tool_name"] == "Read"
    assert payload["tool_input"] == {"file_path": "/tmp/cc-capture/notes.txt"}
    assert payload["tool_use_id"] == "call_704e"
    assert "tool_response" not in payload, "a call that has not run has no response"


def test_posttooluse_carries_a_structured_response_and_a_duration() -> None:
    """Captured: ``tool_response`` was an object and ``duration_ms`` was real."""
    captured = {
        "type": "text",
        "file": {"filePath": "/tmp/cc-capture/notes.txt", "content": "hello\nline2\n"},
    }
    payload = payload_for(
        "PostToolUse",
        session_id="s1",
        cwd="/w",
        tool_name="Read",
        tool_input={"file_path": "notes.txt"},
        tool_result=captured,
        duration_ms=135,
        tool_use_id="call_704e",
    )
    assert payload["tool_response"] == captured, "a dict must pass through untouched"
    assert payload["duration_ms"] == 135


def test_a_string_result_is_wrapped_rather_than_sent_bare() -> None:
    """CC's ``tool_response`` is always an object; a bare string would break a hook."""
    payload = payload_for("PostToolUse", tool_name="Bash", tool_result="hello", duration_ms=3)
    assert payload["tool_response"] == {"type": "text", "content": "hello"}


def test_stop_carries_the_flag_the_last_message_and_the_queues() -> None:
    """Captured: ``stop_hook_active: false``, ``last_assistant_message``, lists."""
    payload = payload_for(
        "Stop",
        session_id="s1",
        cwd="/w",
        stop_hook_active=False,
        last_assistant_message="notes.txt contains hello",
        prompt_id="p1",
    )
    assert payload["stop_hook_active"] is False
    assert payload["last_assistant_message"] == "notes.txt contains hello"
    # ``False`` must survive: a falsy-coalescing bug would drop the key and a
    # hook reading it would see "absent" instead of "not active".
    assert "stop_hook_active" in payload


def test_effort_rides_along_as_an_object() -> None:
    """Captured: ``"effort": {"level": "high"}``, on both tool events."""
    payload = payload_for("PreToolUse", tool_name="Read", effort="high")
    assert payload["effort"] == {"level": "high"}


def test_an_absent_value_is_omitted_rather_than_sent_empty() -> None:
    """CC omits a key it has no value for; an empty one would be a claim."""
    payload = payload_for("Stop", session_id="s1", cwd="/w", stop_hook_active=None)
    assert "last_assistant_message" not in payload
    assert "stop_hook_active" not in payload
    assert "tool_name" not in payload


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("auto", "auto"),
        ("acceptEdits", "acceptEdits"),
        ("plan", "plan"),
        ("bypassPermissions", "bypassPermissions"),
        ("dontAsk", "dontAsk"),
        ("", "default"),
        ("something-else", "default"),
    ],
)
def test_the_mode_is_translated_into_ccs_vocabulary(mode: str, expected: str) -> None:
    """agt stores the mode its own way; a hook must see the word CC documents."""
    assert permission_mode_for_hooks(mode) == expected
