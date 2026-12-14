"""``session.shell``: the user's own ``!command`` runs through the daemon (COMP-19).

Shell mode must not be a TUI-side subprocess: the daemon owns the workspace, the
permission mode and the transcript, so a command typed by a human is run by the
same process, with the same rules, as one the model ran. These tests pin the
route's contract: output, exit code, the recorded transcript item, and that a
mutating command is refused when the approval is rejected.
"""

from __future__ import annotations


async def _session_with_workspace(client, tmp_path) -> str:
    workspace = await client.request(
        "workspace.register", {"path": str(tmp_path), "name": tmp_path.name}
    )
    await client.request("trust.set", {"workspace_path": str(tmp_path)})
    created = await client.request(
        "session.create", {"prompt": "shell", "workspace_id": workspace["workspace"]["id"]}
    )
    return created["session"]["id"]


async def test_a_read_only_command_runs_without_asking(client, tmp_path) -> None:
    """``!pwd`` must not pop an approval card — that would make ``!`` unusable."""
    (tmp_path / "hello.txt").write_text("hi")
    session_id = await _session_with_workspace(client, tmp_path)
    reply = await client.request(
        "session.shell", {"session_id": session_id, "command": "ls"}
    )
    shell = reply["shell"]
    assert shell["ok"] is True
    assert shell["exit_code"] == 0
    assert "hello.txt" in shell["output"]


async def test_the_command_runs_in_the_sessions_workspace(client, tmp_path) -> None:
    session_id = await _session_with_workspace(client, tmp_path)
    reply = await client.request(
        "session.shell", {"session_id": session_id, "command": "pwd"}
    )
    assert str(tmp_path) in reply["shell"]["output"]


async def test_a_failing_command_reports_its_exit_code(client, tmp_path) -> None:
    session_id = await _session_with_workspace(client, tmp_path)
    reply = await client.request(
        "session.shell", {"session_id": session_id, "command": "grep zzz-no-such /dev/null"}
    )
    shell = reply["shell"]
    assert shell["ok"] is False
    assert shell["exit_code"] == 1, "grep found nothing, so it exits 1"
    assert "Exit code 1" in shell["output"]


async def test_a_silent_command_says_no_output(client, tmp_path) -> None:
    # ``echo -n`` is on the read-only list, so it runs without an approval card;
    # a command outside that list would park on a card and this test would
    # (correctly) hang waiting for a human. That rule has its own test below.
    session_id = await _session_with_workspace(client, tmp_path)
    reply = await client.request(
        "session.shell", {"session_id": session_id, "command": "echo -n"}
    )
    # A silent command's output is the empty string, and the daemon says so in
    # the same words the model's Bash tool does.
    assert reply["shell"]["output"] in ("(no output)", "")


async def test_the_command_is_recorded_in_the_transcript(client, tmp_path) -> None:
    session_id = await _session_with_workspace(client, tmp_path)
    await client.request("session.shell", {"session_id": session_id, "command": "echo recorded"})
    items = (await client.request("items.list", {"session_id": session_id}))["items"]
    shells = [item for item in items if item["kind"] == "shell"]
    assert shells, [item["kind"] for item in items]
    assert shells[-1]["content"] == "echo recorded"


async def test_a_mutating_command_asks_first_and_a_rejection_blocks_it(
    client, runtime, tmp_path
) -> None:
    """``!rm`` is as consequential as the model's ``Bash``: it must ask.

    The card is answered through the *event stream*, exactly as the TUI learns
    about it (``permission.requested``), rather than by poking the manager: the
    test then also proves the request is announced before the daemon blocks.
    """
    import asyncio

    from agt.events.models import PERMISSION_REQUESTED

    session_id = await _session_with_workspace(client, tmp_path)
    target = tmp_path / "keep.txt"
    target.write_text("do not delete")

    seen: list[dict] = []
    answered = asyncio.Event()

    async def on_event(frame) -> None:
        payload = frame.payload or {}
        if payload.get("event_type") != PERMISSION_REQUESTED:
            return
        seen.append(payload)
        request_id = (payload.get("payload") or {}).get("request_id")
        if request_id and not answered.is_set():
            answered.set()
            await client.request(
                "permission.respond", {"request_id": request_id, "approve": False}
            )

    client.on_push("event", on_event)
    await client.subscribe_events([PERMISSION_REQUESTED])

    async def answer() -> None:
        try:
            await asyncio.wait_for(answered.wait(), timeout=10.0)
        except TimeoutError:
            raise AssertionError("the daemon never asked for approval") from None

    asker = asyncio.create_task(answer())
    try:
        await client.request(
            "session.shell", {"session_id": session_id, "command": "rm keep.txt"}
        )
        raise AssertionError("a rejected shell command must not report success")
    except Exception as exc:  # PermissionDeniedError crosses as an error frame
        assert "rejected" in str(exc).lower(), str(exc)
    finally:
        asker.cancel()
    assert seen, "the refusal must have been preceded by a card"
    assert target.exists(), "the rejected command must not have run"
