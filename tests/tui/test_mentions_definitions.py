"""Agent *definitions* in the ``@`` popup: the type is offered beside the agent.

A live agent and an agent *definition* are two different things with the same
kind of name — one is a running child you can message, the other is a file the
session could spawn a child from. Both belong in ``@``, because ``@rev`` is the
only discoverable way to learn a name, and hiding the spawnable type when no
child exists yet leaves the user with nothing to type.

Three things have to hold, and each is a rule rather than a rendering detail:

1. **Order.** A live agent comes first: messaging an agent that exists beats
   offering to spawn another one of the same name. Files come last, because a
   path is the least precise thing ``@`` can name.
2. **The kind is on the row.** ``definition`` has to be distinguishable from
   ``agent``/``subagent``/``file`` at a glance, or the popup clicks nothing —
   the user would type ``@reviewer`` and not know if it dispatches or spawns.
3. **The composer accepts the third source.** ``set_mention_sources`` grew a
   ``definitions`` argument; a caller that passes it and sees nothing in
   ``_menu_rows`` has a popup that silently ignores definitions.

Reference: ``captures/codex/28-at-mention-popup.txt`` (the ``@`` list, with the
kind right-aligned on each row) as ported for Claude Code parity.
"""

from __future__ import annotations

import pytest

from agt.tui.mentions import Mention, definitions_mention

_AGENTS = [
    {"name": "root", "id": "id-root", "role": "root", "status": "running"},
    {"name": "reviewer", "id": "id-rev", "role": "worker", "status": "idle"},
]

_DEFINITIONS = [
    {"name": "architect", "description": "Plans the change", "source": "project"},
    {"name": "reviewer", "description": "Reviews a diff", "source": "user"},
]

_FILES = [
    "README.md",
    "src/agt/tui/mentions.py",
]


# ── what the definition source offers ────────────────────────────────────────


def test_a_definition_row_inserts_an_at_name_and_is_kind_definition() -> None:
    """``kind`` is the only thing telling a spawnable type from a live agent."""
    rows = definitions_mention(_DEFINITIONS)

    assert [row.insert for row in rows] == ["@architect", "@reviewer"]
    assert [row.label for row in rows] == ["architect", "reviewer"]
    assert {row.kind for row in rows} == {"definition"}


def test_a_definition_row_names_where_it_was_found() -> None:
    """``project`` vs ``user`` is how a shadowed definition shows itself."""
    detail = {row.label: row.detail for row in definitions_mention(_DEFINITIONS)}

    assert detail["architect"] == "project"
    assert detail["reviewer"] == "user"


def test_an_empty_query_lists_definitions_alphabetically() -> None:
    """``@`` with nothing typed is "show me everything", so it reads like a list."""
    rows = definitions_mention(list(reversed(_DEFINITIONS)))

    assert [row.label for row in rows] == ["architect", "reviewer"]


def test_a_query_narrows_the_definition_list() -> None:
    assert [row.label for row in definitions_mention(_DEFINITIONS, "arch")] == ["architect"]


def test_a_query_that_matches_nothing_offers_no_definition() -> None:
    assert definitions_mention(_DEFINITIONS, "zzz") == []


def test_a_definition_without_a_name_is_never_offered() -> None:
    """An empty name would insert a bare ``@`` that names nothing."""
    rows = definitions_mention([{"name": "", "description": "d"}, *_DEFINITIONS])

    assert "" not in [row.label for row in rows]
    assert [row.label for row in rows] == ["architect", "reviewer"]


def test_the_definition_list_is_capped() -> None:
    from agt.tui.mentions import MENTION_LIMIT

    many = [{"name": f"def-{index:02}", "description": "d"} for index in range(40)]

    assert len(definitions_mention(many)) == MENTION_LIMIT


# ── the popup's order: live agents, then definitions, then files ─────────────


def test_agents_come_before_definitions_before_files() -> None:
    """The order is the composer's, so it is asserted on the composer's sources in
    the composer's order. A running agent is the most precise thing ``@`` can
    name; a path is the least."""
    from agt.tui.mentions import agents_mention, files_mention

    rows = [
        *agents_mention(_AGENTS),
        *definitions_mention(_DEFINITIONS),
        *files_mention(None, "", paths=_FILES),
    ]
    kinds = [row.kind for row in rows]

    # Within a source the order is alphabetical (``reviewer`` before ``root``);
    # across sources it is agents, then definitions, then files.
    assert kinds == ["subagent", "agent", "definition", "definition", "file", "file"]
    assert [row.label for row in rows] == [
        "reviewer",
        "root",
        "architect",
        "reviewer",
        "README.md",
        "src/agt/tui/mentions.py",
    ]
    assert kinds.index("definition") > max(
        index for index, kind in enumerate(kinds) if kind in ("agent", "subagent")
    )
    assert max(index for index, kind in enumerate(kinds) if kind == "definition") < kinds.index("file")


# ── the live composer ────────────────────────────────────────────────────────


@pytest.fixture()
def mention_app():
    """A harness app whose only child is a composer (queried as ``Composer``)."""
    from textual.app import App, ComposeResult

    from agt.tui.components.composer import Composer

    class _Harness(App):
        def compose(self) -> ComposeResult:
            yield Composer()

    return _Harness, Composer


async def test_set_mention_sources_accepts_definitions_as_its_third_argument(mention_app) -> None:
    """The page passes three sources; a two-argument signature would make the
    definitions silently invisible however many files exist."""
    harness, composer_cls = mention_app
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(composer_cls)
        composer.set_mention_sources(_AGENTS, "", _DEFINITIONS)
        await pilot.pause()

        assert [row.label for row in definitions_mention(composer._definitions)] == [
            "architect",
            "reviewer",
        ]


async def test_typing_at_lists_a_definition_among_the_live_agents(mention_app) -> None:
    """The whole feature in one keystroke: ``@`` shows a spawnable type next to
    the running agents, with its kind on the row."""
    harness, composer_cls = mention_app
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(composer_cls)
        composer.set_mention_sources(_AGENTS, "", _DEFINITIONS)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        await pilot.pause()

        assert composer.menu_open
        assert composer._menu_kind == "mention"
        rows = [(row.insert, row.kind) for row in composer._menu_rows]
        assert ("@architect", "definition") in rows
        assert ("@root", "agent") in rows
        assert ("@reviewer", "subagent") in rows, "the live agent still wins the name it shares"


async def test_a_definition_shares_a_name_with_a_live_agent_without_hiding_it(mention_app) -> None:
    """``@reviewer`` is both a running child and a definition, and the popup must
    offer both: one dispatches, the other spawns."""
    harness, composer_cls = mention_app
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(composer_cls)
        composer.set_mention_sources(_AGENTS, "", _DEFINITIONS)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@", "r", "e", "v")
        await pilot.pause()

        rows = composer._menu_rows
        assert [row.insert for row in rows] == ["@reviewer", "@reviewer"]
        assert [row.kind for row in rows] == ["subagent", "definition"]


async def test_the_live_agent_is_offered_before_the_definition_of_the_same_name(mention_app) -> None:
    """Highlighting row 0 and pressing Tab must dispatch, not spawn."""
    harness, composer_cls = mention_app
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(composer_cls)
        composer.set_mention_sources(_AGENTS, "", _DEFINITIONS)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@", "r", "e", "v")
        await pilot.pause()

        assert composer._menu_index == 0
        assert composer._menu_rows[0].kind == "subagent"


async def test_a_definition_row_completes_the_typed_token(mention_app) -> None:
    """A definition is inserted exactly like an agent: only the ``@token`` is
    replaced, so the sentence around it survives."""
    harness, composer_cls = mention_app
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(composer_cls)
        composer.set_mention_sources([], "", _DEFINITIONS)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("s", "p", "a", "w", "n", "space", "@", "a", "r", "c")
        await pilot.pause()
        await pilot.press("tab")
        await pilot.pause()

        assert composer.text == "spawn @architect "


async def test_a_query_matching_only_a_definition_still_finds_it(mention_app) -> None:
    """No live agent is called ``architect``; before definitions existed this
    query left the popup empty and the name unwritable."""
    harness, composer_cls = mention_app
    app = harness()
    async with app.run_test(size=(100, 20)) as pilot:
        composer = app.query_one(composer_cls)
        composer.set_mention_sources(_AGENTS, "", _DEFINITIONS)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@", "a", "r", "c", "h")
        await pilot.pause()

        assert [(row.insert, row.kind) for row in composer._menu_rows] == [("@architect", "definition")]


def test_a_mention_row_cannot_change_between_being_drawn_and_accepted() -> None:
    """The popup keeps the row it drew and re-reads it when Tab is pressed, so a
    mutable row could insert something other than what the user saw."""
    from dataclasses import FrozenInstanceError

    mention = Mention("@reviewer", "reviewer", "definition", "project")

    with pytest.raises(FrozenInstanceError):
        mention.insert = "@other"  # type: ignore[misc]
