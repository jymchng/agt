"""``-c``/``--continue`` and ``-r``/``--resume`` (LAUNCH-02, HEAD-02).

Claude Code's two flags mean different things: ``-c`` is the most recent
session *in this directory*, ``-r`` is a named one. Neither may silently start
a new session when there is nothing to resume, because that loses the
conversation the user asked for.

The rules are pure (``agt.sessions.resume``); the parser and the wiring are
checked directly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agt.cli import build_parser
from agt.sessions.resume import (
    ResumeError,
    candidates_for_workspace,
    resolve_continue,
    resolve_resume,
)


def _rows() -> list[dict]:
    return [
        {"id": "session_03", "name": "newest", "workspace_path": "/w/one"},
        {"id": "session_02", "name": "middle", "workspace_path": "/w/two"},
        {"id": "session_01", "name": "oldest", "workspace_path": "/w/one"},
    ]


# ── the flags exist ──────────────────────────────────────────────────────────


def test_continue_and_resume_are_mutually_exclusive():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["-c", "prompt"])
    with pytest.raises(SystemExit):
        parser.parse_args(["-c", "-r", "abc", "prompt"])


def test_continue_is_a_switch_and_resume_takes_an_optional_id():
    parser = build_parser()
    assert parser.parse_args(["-c"]).continue_session is True
    assert parser.parse_args(["-r"]).resume_session == ""
    # ``-r <id>`` needs the id before the positional prompt is reachable.
    assert parser.parse_args(["--resume=session_02"]).resume_session == "session_02"
    assert parser.parse_args([]).resume_session is None


def test_the_long_forms_are_spelled_like_claude_codes():
    parser = build_parser()
    assert parser.parse_args(["--continue"]).continue_session is True
    assert parser.parse_args(["--resume"]).resume_session == ""


def test_a_bare_argument_is_the_positional_prompt(monkeypatch):
    """``agt "hi"`` runs that prompt headlessly (LAUNCH-01)."""
    seen: dict = {}

    def fake_prompt(args):
        seen["prompt"] = args.prompt
        return 0

    import agt.cli as cli

    monkeypatch.setattr(cli, "cmd_prompt", fake_prompt)
    assert cli.main(["hi", "there"]) == 0
    assert seen["prompt"] == "hi there"


def test_a_subcommand_is_not_swallowed_by_the_positional_prompt():
    parser = build_parser()
    assert parser.parse_args(["sessions", "list"]).func is not None


# ── -c: the most recent session in this directory ────────────────────────────


def test_continue_picks_the_most_recent_session_in_the_workspace(tmp_path):
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()
    rows = [
        {"id": "session_03", "workspace_path": str(two)},
        {"id": "session_02", "workspace_path": str(one)},
    ]
    # Newest in *this* directory, not simply the newest overall.
    assert resolve_continue(rows, str(one)) == "session_02"
    assert resolve_continue(rows, str(two)) == "session_03"


def test_continue_ignores_another_projects_conversation(tmp_path):
    mine = tmp_path / "mine"
    other = tmp_path / "other"
    mine.mkdir()
    other.mkdir()
    rows = [{"id": "session_other", "workspace_path": str(other)}]
    with pytest.raises(ResumeError) as caught:
        resolve_continue(rows, str(mine))
    assert "no session to continue" in str(caught.value)
    assert str(mine) in str(caught.value)


def test_continue_with_nothing_at_all_names_the_problem():
    with pytest.raises(ResumeError) as caught:
        resolve_continue([], "/w/one")
    assert "no session to continue" in str(caught.value)


def test_continue_without_a_workspace_filter_takes_the_newest():
    assert resolve_continue(_rows(), None) == "session_03"


def test_a_workspace_that_differs_only_by_a_symlink_still_matches(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    rows = [{"id": "session_x", "workspace_path": str(real)}]
    assert resolve_continue(rows, str(link)) == "session_x"


def test_candidates_are_returned_in_daemon_order(tmp_path):
    rows = _rows()
    assert [r["id"] for r in candidates_for_workspace(rows, None)] == [
        "session_03",
        "session_02",
        "session_01",
    ]


# ── -r: a named session ──────────────────────────────────────────────────────


def test_resume_takes_an_exact_id():
    assert resolve_resume(_rows(), "session_02") == "session_02"


def test_resume_takes_a_unique_name_case_insensitively():
    assert resolve_resume(_rows(), "MIDDLE") == "session_02"


def test_resume_takes_a_unique_id_prefix():
    assert resolve_resume(_rows(), "session_01") == "session_01"


def test_an_ambiguous_name_is_an_error_not_a_guess():
    rows = [
        {"id": "session_09", "name": "same"},
        {"id": "session_08", "name": "same"},
    ]
    with pytest.raises(ResumeError) as caught:
        resolve_resume(rows, "same")
    assert "2 sessions are named" in str(caught.value)


def test_an_ambiguous_prefix_is_an_error_not_a_guess():
    rows = [{"id": "session_aa"}, {"id": "session_ab"}]
    with pytest.raises(ResumeError) as caught:
        resolve_resume(rows, "session_a")
    assert "use more characters" in str(caught.value)


def test_a_missing_session_is_an_error():
    with pytest.raises(ResumeError) as caught:
        resolve_resume(_rows(), "nope")
    assert "no session matches" in str(caught.value)


def test_resume_without_an_argument_takes_the_most_recent():
    assert resolve_resume(_rows(), "") == "session_03"
    assert resolve_resume(_rows(), None) == "session_03"


def test_resume_with_no_sessions_at_all_is_an_error():
    with pytest.raises(ResumeError) as caught:
        resolve_resume([], "")
    assert "no sessions to resume" in str(caught.value)


# ── the error is not a crash ─────────────────────────────────────────────────


def test_resume_error_is_a_lookup_error():
    """Callers can catch it narrowly without catching every programming bug."""
    assert issubclass(ResumeError, LookupError)


def test_continue_resolves_a_workspace_id_through_the_path_map(tmp_path):
    """A session row carries a workspace *id*; ``-c`` matches on the path."""
    mine = tmp_path / "mine"
    mine.mkdir()
    rows = [{"id": "session_byid", "workspace_id": "ws_1"}]
    assert resolve_continue(rows, str(mine), {"ws_1": str(mine)}) == "session_byid"


def test_a_row_whose_workspace_id_is_unknown_is_not_matched(tmp_path):
    mine = tmp_path / "mine"
    mine.mkdir()
    rows = [{"id": "session_ghost", "workspace_id": "ws_missing"}]
    with pytest.raises(ResumeError):
        resolve_continue(rows, str(mine), {})


def test_a_row_without_a_workspace_is_not_matched_by_continue(tmp_path):
    """An unknown workspace must not be adopted by every directory."""
    mine = tmp_path / "mine"
    mine.mkdir()
    rows = [{"id": "session_nowhere", "workspace_path": ""}]
    with pytest.raises(ResumeError):
        resolve_continue(rows, str(mine))


def test_continue_resolves_a_relative_workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sub").mkdir()
    rows = [{"id": "session_rel", "workspace_path": str(tmp_path / "sub")}]
    assert resolve_continue(rows, "sub") == "session_rel"
    assert Path("sub").resolve() == tmp_path / "sub"


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(ConnectionError("daemon unavailable"), id="request-exception"),
        pytest.param({"workspaces": None}, id="malformed-response"),
    ],
)
async def test_resume_reports_workspace_list_failure(response, capsys):
    from types import SimpleNamespace

    from agt.cli import _resume_target

    class Client:
        async def request(self, request_type, payload):
            if request_type == "session.list":
                return {"sessions": []}
            if isinstance(response, Exception):
                raise response
            return response

    args = SimpleNamespace(continue_session=True, resume_session=None, workspace="/work")
    assert await _resume_target(Client(), args) == 1
    assert "workspace.list" in capsys.readouterr().err
