"""`!command` reaches the daemon as `session.shell`, never as a turn (COMP-19).

The composer deciding to enter shell mode is only half the feature: if the page
still routed the line through `turn.submit`, the *model* would receive a shell
command as prose and run it as a tool, which is a different thing with different
permissions. These tests pin the page's half of the contract.
"""

from __future__ import annotations


class _RecordingClient:
    def __init__(self, replies: dict[str, dict] | None = None) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.replies = replies or {}

    async def request(self, request_type: str, payload=None, timeout: float = 30.0):
        _ = timeout
        self.requests.append((request_type, dict(payload or {})))
        return self.replies.get(request_type, {})


class _App:
    def __init__(self, client) -> None:
        self.runtime = client
        self.state = type("S", (), {"agents": {}, "mode": "default"})()

    def run_worker(self, *_args, **_kwargs):
        return None


async def _page(client):
    from agt.tui.pages.session import SessionPage

    return SessionPage(_App(client), {"session_id": "session_1"})


async def test_a_shell_line_runs_through_session_shell_not_turn_submit() -> None:
    client = _RecordingClient({"session.shell": {"shell": {"ok": True, "output": "x"}}})
    page = await _page(client)
    await page._run_shell("ls -la")
    kinds = [request_type for request_type, _ in client.requests]
    assert kinds == ["session.shell"], kinds
    assert client.requests[0][1]["command"] == "ls -la"
    assert client.requests[0][1]["session_id"] == "session_1"


async def test_the_prompt_and_the_result_both_reach_the_transcript() -> None:
    client = _RecordingClient(
        {
            "session.shell": {
                "shell": {"ok": True, "output": "total 0", "exit_code": 0}
            }
        }
    )
    page = await _page(client)
    await page._run_shell("ls")
    text = "\n".join(row.plain for row in page._transcript.render(80))
    assert "!ls" in text, "the user's command is echoed"
    # One call collapses into the run line by default (REND-09); the detail
    # view (Ctrl+O) is where the individual output is drawn.
    assert "Ran 1 shell command" in text
    page._transcript.collapse_tools = False
    detailed = "\n".join(row.plain for row in page._transcript.render(80))
    assert "total 0" in detailed, "the output is on the expanded row"


async def test_a_refusal_is_drawn_as_failure_not_success() -> None:
    class _Refusing(_RecordingClient):
        async def request(self, request_type, payload=None, timeout=30.0):
            raise RuntimeError("Not run · rejected: that deletes the build")

    page = await _page(_Refusing())
    await page._run_shell("rm -rf build")
    entries = [entry for entry in page._transcript.entries if entry.kind == "tool"]
    assert entries and entries[-1].ok is False
    assert "rejected" in entries[-1].output


async def test_an_empty_shell_line_does_nothing() -> None:
    client = _RecordingClient()
    page = await _page(client)
    await page._run_shell("   ")
    assert client.requests == []
