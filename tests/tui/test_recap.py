"""SESS-19: ``/recap`` is a description of the record, not a summary of it.

agt has no summariser, and a recap that read like a model's prose but was
written by the client would be a fabrication. The line is composed by the
daemon from the item log, so every number in it is true; these tests pin what
it says for the three shapes a session has (empty, talking only, real work) and
that the shape does not change into something it cannot support.
"""

from __future__ import annotations

import pytest

from agt.turns.recap import (
    RECAP_MARK,
    RECAP_NOTE,
    compose_recap,
    recap_from_items,
)


@pytest.fixture(autouse=True)
def _restore_theme():
    """An ``AgtApp`` installs a theme process-wide; put the old one back."""
    from agt.tui.theme import current_theme, use_theme

    before = current_theme()
    yield
    use_theme(before)


def _prompt(text: str) -> dict:
    return {"kind": "user", "content": text}


def _tool(name: str, **args) -> dict:
    return {"kind": "tool_use", "payload": {"tool": name, "args": args}}


def _summary(tokens: int = 13) -> dict:
    return {"kind": "turn_summary", "payload": {"total_tokens": tokens, "duration_ms": 2000}}


def test_an_empty_session_says_so_rather_than_inventing_a_description() -> None:
    line = recap_from_items([], session_name="parity")
    assert line == "No turns yet — nothing has been asked in this session."


def test_a_session_that_only_talked_does_not_claim_tool_calls() -> None:
    line = recap_from_items([_prompt("what does this repo do?"), {"kind": "assistant"}])
    assert "1 turn" in line
    assert "no tool calls" in line
    assert '"what does this repo do?"' in line


def test_the_counts_come_from_the_items_and_are_separated_by_kind() -> None:
    items = [
        _prompt("fix the flaky test"),
        _tool("read_file", path="a.py"),
        _tool("read_file", path="b.py"),
        _tool("edit_file", path="a.py"),
        _tool("bash", command="pytest -q"),
        _summary(),
    ]
    line = recap_from_items(items, session_name="parity")
    assert "1 turn in parity" in line
    assert "edited 1 file" in line
    assert "read 2 files" in line
    assert "ran 1 command" in line, "a read is not a command"
    assert '"fix the flaky test"' in line


def test_the_turn_count_prefers_the_recorded_summaries() -> None:
    """A turn whose prompt was edited away still had a summary."""
    items = [_summary(), _summary(), _prompt("the only prompt left")]
    assert "2 turns" in recap_from_items(items)


def test_the_newest_prompt_is_the_one_quoted() -> None:
    items = [_prompt("first"), _prompt("second"), _prompt("third")]
    line = recap_from_items(items)
    assert '"third"' in line and '"first"' not in line


def test_a_long_prompt_is_cut_to_one_line() -> None:
    line = recap_from_items([_prompt("word " * 60)])
    assert "\n" not in line
    quoted = line.split('last: "', 1)[1].rstrip('".')
    assert len(quoted) <= 60
    assert quoted.endswith("…")


@pytest.mark.parametrize("count,singular", [(1, "turn"), (2, "turns")])
def test_copied_counts_read_as_english(count: int, singular: str) -> None:
    items = [_summary() for _ in range(count)]
    assert f"{count} {singular}" in recap_from_items(items)


def test_the_printed_line_wears_claude_codes_mark() -> None:
    assert compose_recap("3 turns in agt") == "※ recap: 3 turns in agt"
    assert RECAP_MARK == "※"


def test_the_note_says_what_the_line_is() -> None:
    """The reader must not mistake a record description for a summary."""
    assert "not summarised" in RECAP_NOTE


async def test_the_daemon_route_composes_the_line(runtime, client) -> None:
    from agt.turns.items import ItemStore

    session = await runtime.sessions.create("recap-route")
    session_id = session["id"]
    items = ItemStore(runtime.db)
    await items.append(session_id, "user", content="list the files")
    await items.append(session_id, "tool_use", content="", payload={"tool": "bash"})

    answer = await client.request("session.recap", {"session_id": session_id})
    assert answer["line"].startswith("\u203b recap: 1 turn")
    assert "ran 1 command" in answer["line"]
    assert answer["note"] == RECAP_NOTE


async def test_the_command_asks_the_daemon_and_prints_the_line(tui_app, runtime) -> None:
    """/recap is backed by the route, so it answers instead of refusing."""
    app, pilot = tui_app
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "recap-tui"})
    session_id = created["session"]["id"]
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()

    await app.run_slash_command("/recap")
    await pilot.pause()
    notice = app.state.notice
    said = notice.message if notice is not None else ""
    assert "/recap is unavailable" not in said
    assert said.startswith("\u203b recap: "), said
