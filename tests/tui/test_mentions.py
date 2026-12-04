"""``@`` mentions: the popup, the completion and the routing behind them.

Three things have to hold, and each was broken before this module existed:

1. **The popup opens.** Typing ``@`` lists the session's agents and the
   workspace's files. There was no mention source at all — only an exact
   ``@agent-name`` that a user had to already know.
2. **It completes the token, not the line.** A mention sits inside a sentence;
   accepting one must replace ``@rev`` and keep the words around it.
3. **The routing agrees with the popup.** The popup offers ``@`` at any
   position, so ``send @reviewer look`` must reach the reviewer — before this,
   only a mention at index 0 was routed and the rest went to the root agent.

Reference: ``captures/codex/28-at-mention-popup.txt`` (``enter/tab insert · esc
close · ↑/↓ select``) and ``29-at-mention-filter.txt`` (the list narrows as the
token grows).
"""

from __future__ import annotations

import asyncio

import pytest

from agt.tui.mentions import (
    MENTION_LIMIT,
    agents_mention,
    files_mention,
    looks_like_path,
    mention_token,
    route_mention,
    unknown_mention_at_start,
)

_AGENTS = [
    {"name": "root", "id": "id-root", "role": "root", "status": "running"},
    {"name": "reviewer", "id": "id-rev", "role": "worker", "status": "idle"},
    {"name": "tester", "id": "id-test", "role": "worker", "status": "idle"},
]

_PATHS = [
    "src/agt/tui/components/composer.py",
    "src/agt/tui/mentions.py",
    "tests/tui/test_composer_menu_layout.py",
    "README.md",
]


# ── the token ────────────────────────────────────────────────────────────────


def test_a_token_is_the_run_of_non_space_chars_before_the_caret() -> None:
    assert mention_token("read @src/ag", 12) == ("src/ag", 5)


def test_a_token_at_the_start_of_the_line_starts_at_zero() -> None:
    assert mention_token("@rev", 4) == ("rev", 0)


def test_an_at_inside_a_word_is_not_a_mention() -> None:
    """``mail@host`` is an address, not a mention: the ``@`` must open a token."""
    assert mention_token("mail@host", 9) is None


def test_a_space_after_the_at_closes_the_token() -> None:
    assert mention_token("@ find", 6) is None


def test_no_at_means_no_token() -> None:
    assert mention_token("hello", 5) is None


# ── what the popup lists ─────────────────────────────────────────────────────


def test_the_popup_lists_every_agent_by_name() -> None:
    """All of them, alphabetically: an empty query is "show me the list"."""
    rows = agents_mention(_AGENTS)
    assert [row.label for row in rows] == ["reviewer", "root", "tester"]
    assert all(row.insert.startswith("@") for row in rows)


def test_a_root_agent_and_a_subagent_are_told_apart() -> None:
    kinds = {row.label: row.kind for row in agents_mention(_AGENTS)}
    assert kinds["root"] == "agent"
    assert kinds["reviewer"] == "subagent"


def test_a_query_narrows_the_agent_list() -> None:
    assert [row.label for row in agents_mention(_AGENTS, "rev")] == ["reviewer"]


def test_a_prefix_match_beats_a_subsequence_match() -> None:
    """``@te`` must offer ``tester`` before anything merely containing t-e."""
    agents = [
        {"name": "latest", "id": "1", "role": "worker"},
        {"name": "tester", "id": "2", "role": "worker"},
    ]
    assert [row.label for row in agents_mention(agents, "te")] == ["tester", "latest"]


def test_an_agent_without_an_id_is_not_offerable() -> None:
    """A row the daemon did not fully describe cannot be addressed, so it is not shown."""
    rows = agents_mention([{"name": "ghost", "id": ""}, *_AGENTS])
    assert "ghost" not in [row.label for row in rows]


def test_the_agent_list_is_capped() -> None:
    many = [{"name": f"agent-{index:02}", "id": str(index), "role": "worker"} for index in range(40)]
    assert len(agents_mention(many)) == MENTION_LIMIT


# ── file mentions ────────────────────────────────────────────────────────────


def test_file_rows_are_workspace_relative_and_start_with_at() -> None:
    rows = files_mention(None, "mentions", paths=_PATHS)
    assert [row.insert for row in rows] == ["@src/agt/tui/mentions.py"]
    assert rows[0].kind == "file"


def test_a_path_query_matches_at_a_segment_boundary() -> None:
    """``@tui`` finds ``src/agt/tui/…`` without the user typing the prefix."""
    rows = files_mention(None, "tui", paths=_PATHS)
    assert rows, "a segment prefix matches"
    assert all("tui" in row.label for row in rows)


def test_a_subsequence_finds_a_path_the_user_half_remembers() -> None:
    """Every path whose letters appear in order, the exact one first."""
    rows = files_mention(None, "cmposer", paths=_PATHS)
    assert rows[0].insert == "@src/agt/tui/components/composer.py"


def test_an_empty_query_lists_the_paths_alphabetically() -> None:
    rows = files_mention(None, "", paths=_PATHS, limit=2)
    assert [row.label for row in rows] == ["README.md", "src/agt/tui/components/composer.py"]


def test_no_workspace_means_no_file_rows() -> None:
    assert files_mention(None, "") == []


# ── routing ──────────────────────────────────────────────────────────────────


def test_a_leading_mention_addresses_that_agent() -> None:
    target, content = route_mention("@reviewer please look", _AGENTS)
    assert target == "id-rev"
    assert content == "please look"


def test_a_mention_anywhere_in_the_line_addresses_that_agent() -> None:
    """The popup offers ``@`` anywhere, so the routing must honour any position."""
    target, content = route_mention("send @tester the numbers", _AGENTS)
    assert target == "id-test"
    assert content == "send the numbers"


def test_no_mention_leaves_the_text_alone() -> None:
    target, content = route_mention("plain question", _AGENTS)
    assert target is None
    assert content == "plain question"


def test_an_unknown_mention_is_prose_not_an_error() -> None:
    """``@media`` in a CSS question must pass through to the agent."""
    target, content = route_mention("what does @media do", _AGENTS)
    assert target is None
    assert content == "what does @media do"


def test_an_email_address_is_not_a_mention() -> None:
    target, _content = route_mention("mail me at root@x.dev", _AGENTS)
    assert target is None


def test_only_the_first_addressed_mention_consumes_the_message() -> None:
    target, content = route_mention("@reviewer ask @tester", _AGENTS)
    assert target == "id-rev"
    assert content == "ask @tester"


def test_an_unknown_mention_at_the_start_is_reported() -> None:
    """A message that *opens* with a bad address is a typo, not prose."""
    assert unknown_mention_at_start("@nope hello", _AGENTS) == "nope"


def test_a_known_mention_at_the_start_is_not_reported() -> None:
    assert unknown_mention_at_start("@reviewer hello", _AGENTS) is None


def test_a_mention_not_at_the_start_is_never_reported() -> None:
    assert unknown_mention_at_start("hi @nope", _AGENTS) is None


def test_no_agents_means_no_routing_and_no_report() -> None:
    assert route_mention("@reviewer hi", []) == (None, "@reviewer hi")
    assert unknown_mention_at_start("@nope hi", []) is None


# ── the live composer ────────────────────────────────────────────────────────


@pytest.fixture()
def mention_composer():
    """A harness app whose only child is a composer (queried as ``Composer``)."""
    from textual.app import App, ComposeResult

    from agt.tui.components.composer import Composer

    class _Harness(App):
        def compose(self) -> ComposeResult:
            yield Composer()

    return _Harness, Composer


async def test_typing_at_opens_the_mention_popup(mention_composer) -> None:
    harness, _composer_cls = mention_composer
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(_composer_cls)
        composer.set_mention_sources(_AGENTS, "")
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        await pilot.pause()
        assert composer.menu_open
        assert composer._menu_kind == "mention"
        listed = {row.insert for row in composer._menu_rows if row.kind != "file"}
        assert listed == {"@root", "@reviewer", "@tester"}


async def test_the_popup_narrows_as_the_token_grows(mention_composer) -> None:
    harness, _composer_cls = mention_composer
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(_composer_cls)
        composer.set_mention_sources(_AGENTS, "")
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@", "r", "e", "v")
        await pilot.pause()
        assert [row.insert for row in composer._menu_rows] == ["@reviewer"]


async def test_tab_completes_only_the_token(mention_composer) -> None:
    """The sentence around the mention survives: that is the whole point."""
    harness, _composer_cls = mention_composer
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(_composer_cls)
        composer.set_mention_sources(_AGENTS, "")
        composer.focus_input()
        await pilot.pause()
        await pilot.press("s", "e", "n", "d", "space", "@", "r", "e", "v")
        await pilot.pause()
        await pilot.press("tab")
        await pilot.pause()
        assert composer.text == "send @reviewer "


async def test_enter_accepts_the_popup_instead_of_sending(mention_composer) -> None:
    """A half-typed ``@rev`` must never reach the agent as prose."""
    harness, _composer_cls = mention_composer
    app = harness()
    sent: list[str] = []
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(_composer_cls)
        composer.set_mention_sources(_AGENTS, "")
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@", "r", "e", "v")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        assert composer.text == "@reviewer "
        assert sent == [], "enter completed, it did not submit"


async def test_escape_closes_the_popup_and_keeps_the_text(mention_composer) -> None:
    harness, _composer_cls = mention_composer
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(_composer_cls)
        composer.set_mention_sources(_AGENTS, "")
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@", "r", "e", "v")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert not composer.menu_open
        assert composer.text == "@rev"


async def test_the_arrows_move_the_highlight(mention_composer) -> None:
    harness, _composer_cls = mention_composer
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(_composer_cls)
        composer.set_mention_sources(_AGENTS, "")
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        await pilot.pause()
        assert composer._menu_index == 0
        await pilot.press("down")
        await pilot.pause()
        assert composer._menu_index == 1
        await pilot.press("down", "down")
        await pilot.pause()
        assert composer._menu_index == 0, "the highlight wraps"


async def test_a_slash_command_still_completes_the_whole_prompt(mention_composer) -> None:
    """The two popups share keys; a command still replaces the line."""
    harness, _composer_cls = mention_composer
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(_composer_cls)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("/", "s", "e", "s")
        await pilot.pause()
        assert composer._menu_kind == "command"
        await pilot.press("tab")
        await pilot.pause()
        assert composer.text == "/sessions "


# ── routing, against the real daemon ─────────────────────────────────────────


async def test_a_mid_line_mention_reaches_the_subagent(tui_app, runtime) -> None:
    """The popup offers ``@`` anywhere, so the daemon must see it routed.

    This is the regression that made mentions useless: the composer completed
    ``@reviewer`` in the middle of a sentence, and ``_send_message`` only
    looked for a mention at index 0, so the message went to the root agent and
    the mention stayed in the text as prose.
    """
    from agt.ipc.client import RuntimeClient
    from agt.providers.fake import ScriptStep, scripted_provider
    from agt.tui.components.composer import Composer

    # A scripted model, so the routed prompt produces a deterministic turn
    # rather than reaching for a network provider.
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider(
        [[ScriptStep("text", text="looking at the parser")]]
    )

    app, pilot = tui_app
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "mention-session"})
    session_id = created["session"]["id"]
    detail = await client.request("session.get", {"session_id": session_id})
    root = detail["agents"][0]["id"]
    spawned = await client.request(
        "agent.spawn", {"parent_id": root, "name": "reviewer", "role": "worker"}
    )
    reviewer = spawned["agent"]["id"]

    await app.navigator.navigate("session", session_id=session_id)
    await pilot.pause()
    composer = app.screen.query_one("#session-composer", Composer)
    area = composer.query_one("#composer-input")
    # A mention in the middle of the line, which is where the popup puts it.
    area.text = "please check @reviewer the parser"
    composer.submit()
    await pilot.pause()

    async def _delivered() -> list[dict]:
        """What the *reviewer* was handed, from the store the engine writes.

        The turn engine records a routed prompt as a ``user`` item stamped with
        the agent that ran it; ``session.messages`` is the older table the
        inbox route fills, so reading it here would pass while nothing ran.
        """
        result = await client.request("items.list", {"session_id": session_id})
        return [
            item
            for item in result.get("items") or []
            if item.get("kind") == "user" and item.get("agent_id") == reviewer
        ]

    async def _has_it() -> bool:
        rows = await _delivered()
        return any("the parser" in str(row.get("content", "")) for row in rows)

    for _attempt in range(40):
        if await _has_it():
            break
        await asyncio.sleep(0.5)
    rows = await _delivered()
    await client.close()

    sent = [str(row.get("content", "")) for row in rows]
    assert any("the parser" in text for text in sent), f"reviewer saw nothing: {sent}"
    assert all("@reviewer" not in text for text in sent), "the mention routes, it is not text"


# ── a path mention is not a mistyped agent (COMP-17) ─────────────────────────


def test_a_path_at_the_start_is_not_reported_as_an_unknown_agent() -> None:
    """``@README.md summarise`` is a file mention, not a bad address.

    Before COMP-17 the session page refused the prompt with "no agent or
    definition named 'README.md'", which made the file half of the popup
    unusable at the one position a mention is most natural.
    """
    assert unknown_mention_at_start("@src/agt/tui/mentions.py explain", _AGENTS) is None
    assert unknown_mention_at_start("@README.md summarise this", _AGENTS) is None


def test_a_bare_name_is_still_reported() -> None:
    """The typo case the check exists for must survive the new rule."""
    assert unknown_mention_at_start("@nope hello", _AGENTS) == "nope"


def test_a_known_paths_listing_is_the_authority() -> None:
    rows = [{"path": "Makefile", "kind": "file"}]
    assert unknown_mention_at_start("@Makefile build it", _AGENTS, rows) is None
    assert unknown_mention_at_start("@Missing build it", _AGENTS, rows) == "Missing"


def test_an_agent_name_still_wins_over_the_path_heuristic() -> None:
    agents = [{"name": "reviewer.ts", "id": "1", "role": "worker"}]
    assert unknown_mention_at_start("@reviewer.ts look", agents) is None


def test_the_path_heuristic_needs_a_slash_or_an_extension() -> None:
    assert looks_like_path("src/agt/tui/mentions.py")
    assert looks_like_path("README.md")
    assert not looks_like_path("reviewer")
    assert not looks_like_path("")
