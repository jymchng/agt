"""The ``@`` popup's file half, in a live composer (COMP-17).

The unit tests prove the matcher and the listing; these drive the widget, which
is where the pieces meet and where each of the three user-visible failures would
show: a popup with no file rows, a Tab that inserts half a path, and a submit
that sends the words but forgets the reference.

The popup's ordering rule is asserted too — agents, then definitions, then
paths — because a file row that jumps above a live agent makes ``@rev`` mean
"the file rev.py" instead of "talk to reviewer".
"""

from __future__ import annotations

import pytest
from textual.app import App, ComposeResult

from agt.tui.components.composer import Composer
from agt.tui.mentions import file_entries_mention, file_references

_AGENTS = [
    {"name": "root", "id": "id-root", "role": "root", "status": "running"},
    {"name": "reviewer", "id": "id-rev", "role": "worker", "status": "idle"},
]

#: A ``workspace.files`` answer, as the daemon sends it.
_LISTING = {
    "entries": [
        {"path": "README.md", "kind": "file"},
        {"path": "src", "kind": "dir"},
        {"path": "src/agt", "kind": "dir"},
        {"path": "src/agt/tui", "kind": "dir"},
        {"path": "src/agt/tui/app.py", "kind": "file"},
        {"path": "src/agt/tui/components", "kind": "dir"},
        {"path": "src/agt/tui/components/composer.py", "kind": "file"},
        {"path": "tests/tui/test_mentions.py", "kind": "file"},
    ],
    "truncated": False,
    "source": "git",
}


class _Harness(App):
    """A throwaway app whose only child is the composer; it records submissions."""

    def __init__(self) -> None:
        super().__init__()
        self.submitted: list = []

    def compose(self) -> ComposeResult:
        yield Composer()

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        self.submitted.append(event)


@pytest.fixture()
def composer_app():
    return _Harness


# ── the pure pieces the popup uses ───────────────────────────────────────────


def test_file_rows_carry_the_plus_marker() -> None:
    rows = file_entries_mention(_LISTING["entries"], "composer")
    assert rows[0].insert == "@src/agt/tui/components/composer.py"
    assert rows[0].kind == "file"
    assert rows[0].marker == "+"


def test_a_directory_row_inserts_with_a_trailing_slash() -> None:
    """``@src/`` is how the next keystroke narrows into the directory."""
    rows = file_entries_mention(_LISTING["entries"], "src/agt")
    directory = next(row for row in rows if row.label == "src/agt")
    assert directory.insert == "@src/agt/"
    assert directory.marker == "+"


def test_the_file_list_is_paged() -> None:
    many = [{"path": f"f{index:02}.py", "kind": "file"} for index in range(40)]
    first = file_entries_mention(many, "", limit=8)
    second = file_entries_mention(many, "", limit=8, page_index=1)
    assert len(first) == 8
    assert [row.insert for row in first] != [row.insert for row in second]


# ── the live popup ──────────────────────────────────────────────────────────


async def test_typing_at_lists_workspace_files(composer_app) -> None:
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(_LISTING)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        await pilot.pause()
        assert composer.menu_open
        kinds = [row.kind for row in composer._menu_rows]
        assert "file" in kinds
        files = [row for row in composer._menu_rows if row.marker == "+"]
        assert files, "the file rows carry Claude Code's + marker"


async def test_agents_come_before_files(composer_app) -> None:
    """``@rev`` must reach the agent, so an agent row can never be below a path."""
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(_LISTING)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        await pilot.pause()
        kinds = [row.kind for row in composer._menu_rows]
        path_rows = [index for index, kind in enumerate(kinds) if kind in ("file", "dir")]
        agent_rows = [index for index, kind in enumerate(kinds) if kind not in ("file", "dir")]
        assert path_rows and agent_rows
        assert max(agent_rows) < min(path_rows), "every agent row sits above every path"


async def test_the_popup_narrows_to_a_file_and_tab_inserts_the_path(composer_app) -> None:
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(_LISTING)
        composer.focus_input()
        await pilot.pause()
        await pilot.press(*"read @composer")
        await pilot.pause()
        assert [row.insert for row in composer._menu_rows] == [
            "@src/agt/tui/components/composer.py"
        ]
        await pilot.press("tab")
        await pilot.pause()
        assert composer.text == "read @src/agt/tui/components/composer.py "


async def test_tab_on_a_directory_descends(composer_app) -> None:
    """Tab completes ``@src/agt/``, so the next keystroke is inside it."""
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(_LISTING)
        composer.focus_input()
        await pilot.pause()
        await pilot.press(*"see @src/agt")
        await pilot.pause()
        assert composer._menu_rows[0].insert == "@src/agt/"
        await pilot.press("tab")
        await pilot.pause()
        assert composer.text == "see @src/agt/ "
        # The next token is inside the directory: the popup offers its children.
        assert all(row.label.startswith("src/agt/") for row in composer._menu_rows)


async def test_the_file_rows_come_from_the_loader_not_a_local_walk(composer_app) -> None:
    """COMP-17: the listing is the daemon's. A loader is what proves it."""
    seen: list[str] = []

    async def loader(query: str) -> dict:
        seen.append(query)
        return _LISTING

    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_loader(loader)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        # Wait past the debounce.
        await pilot.pause(0.4)
        assert seen == [""], "one request for the popup, not one per keystroke"
        assert any(row.marker == "+" for row in composer._menu_rows)


async def test_typing_is_debounced_into_one_request(composer_app) -> None:
    """Typing an eleven-character token must not be eleven round trips."""
    seen: list[str] = []

    async def loader(query: str) -> dict:
        seen.append(query)
        return _LISTING

    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_loader(loader)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        # Faster than the debounce, so every keystroke cancels the last timer.
        for character in "composer":
            await pilot.press(character)
        await pilot.pause(0.5)
        assert len(seen) == 1, f"expected one debounced request, got {seen}"


async def test_a_complete_listing_is_never_refetched(composer_app) -> None:
    """A complete listing answers every token locally; the cache is the point."""
    seen: list[str] = []

    async def loader(query: str) -> dict:
        seen.append(query)
        return _LISTING

    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_loader(loader)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        await pilot.pause(0.4)
        await pilot.press("c", "o", "m")
        await pilot.pause(0.4)
        assert seen == [""], "the second token is filtered locally"


async def test_a_truncated_listing_is_narrowed_by_the_daemon(composer_app) -> None:
    """A capped list is re-asked with the token, or the file would stay invisible."""
    seen: list[str] = []

    async def loader(query: str) -> dict:
        seen.append(query)
        return {**_LISTING, "truncated": True}

    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_loader(loader)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("@")
        await pilot.pause(0.4)
        await pilot.press("c", "o", "m")
        await pilot.pause(0.5)
        assert seen[-1] == "com", "the daemon narrows a capped listing"


async def test_submit_carries_the_file_reference(composer_app) -> None:
    """The payload, not just the text: this is the "structured reference" half."""
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(_LISTING)
        composer.focus_input()
        await pilot.pause()
        await pilot.press(*"read @composer")
        await pilot.pause()
        await pilot.press("tab")
        await pilot.pause()
        assert composer.text == "read @src/agt/tui/components/composer.py "
        await pilot.press("enter")
        await pilot.pause()
        assert composer.text == "", "submit clears the draft"
        assert len(app.submitted) == 1
        message = app.submitted[0]
        assert "@src/agt/tui/components/composer.py" in message.text
        assert message.files == [
            {"path": "src/agt/tui/components/composer.py", "kind": "file"}
        ]


async def test_a_mention_of_an_unknown_path_is_only_prose(composer_app) -> None:
    """A typo must not become a reference to a file that does not exist."""
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(_LISTING)
        composer.focus_input()
        await pilot.pause()
        assert composer.mentioned_files("read @composerx.py") == []


async def test_an_agent_name_is_not_a_file_reference(composer_app) -> None:
    """The agent wins, matching the routing rule: ``@reviewer`` addresses it."""
    listing = {
        "entries": [{"path": "reviewer", "kind": "file"}],
        "truncated": False,
    }
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(listing)
        composer.focus_input()
        await pilot.pause()
        assert composer.mentioned_files("@reviewer look") == []


async def test_the_slash_menu_still_works(composer_app) -> None:
    """The third source must not regress the other two."""
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(_AGENTS, "")
        composer.set_file_listing(_LISTING)
        composer.focus_input()
        await pilot.pause()
        await pilot.press(*"/ag")
        await pilot.pause()
        assert composer._menu_kind == "command"
        assert any(row.syntax == "/agents" for row in composer._menu_rows)


def test_a_daemon_path_is_sanitised_before_it_is_drawn() -> None:
    """A filename may contain ESC; the popup must not execute it.

    Every daemon-sourced string goes through ``agt.tui.sanitize.sanitize``, and
    a path is one: it is drawn *and* pasted back into the prompt, so a control
    byte would reach the terminal and then the model.
    """
    entries = [{"path": "src/bad\x1b]0;pwned\x07.py", "kind": "file"}]
    rows = file_entries_mention(entries, "bad")
    assert rows
    assert "\x1b" not in rows[0].insert
    assert "\x07" not in rows[0].insert
    assert rows[0].insert.startswith("@src/bad")


async def test_file_references_keeps_only_exact_paths() -> None:
    refs = file_references("look at @src/agt/tui/app.py and @src", _LISTING["entries"])
    assert refs == [
        {"path": "src/agt/tui/app.py", "kind": "file"},
        {"path": "src", "kind": "dir"},
    ]
