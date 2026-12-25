"""SESS-12: the ``/context`` block — ``Context usage``, the grid and its rows.

Three layers, because the block has three kinds of thing to get wrong:

* the **grid** — how many cells are filled for a given percentage, and the
  verbatim legend line — is a pure function over a number, tested with no
  terminal at all (:func:`agt.tui.context_rows.grid_cells`, ``legend_row``);
* the **rows** — what is drawn for a report and, more importantly, what is
  *not* drawn: a category the daemon did not report must be absent, never
  ``0 tokens``;
* the **daemon report** — which categories are measurable, and the ``unaccounted``
  list that names the ones that are not — is tested against a real runtime, so a
  passing assertion means the numbers came from the files actually in the prompt.

The gesture (``/context`` opens the surface) needs a real app, and uses
``run_test``.
"""

from __future__ import annotations

import pytest
from rich.text import Text

from agt.tui.context_rows import (
    GRID_CELLS,
    GRID_COLUMNS,
    GRID_ROWS,
    category_rows,
    context_rows,
    grid_cells,
    grid_lines,
    legend_row,
    model_line,
    unaccounted_rows,
)
from agt.tui.theme import glyphs
from agt.turns.usage import UNACCOUNTED, context_report
from tests.conftest import make_git_workspace

# ── helpers ─────────────────────────────────────────────────────────────────


def report(**overrides) -> dict:
    """A complete daemon report; each field can be dropped or replaced.

    The shape is what ``session.usage``'s ``context`` really returns
    (:func:`agt.turns.usage.context_report`), including the ``unaccounted``
    entries — a fixture that only carries the convenient fields would let a
    renderer that cannot handle the real one pass.
    """
    base = {
        "model": "gpt-6-luna",
        "window": 200_000,
        "window_source": {"kind": "config", "key": "[model] context_window"},
        "used": 22_200,
        "pct": 11.1,
        "free": 177_800,
        "buffer": 20_000,
        "autocompact": {
            "enabled": False,
            "reason": "agt has no automatic trigger yet; /compact [keep] is manual",
        },
        # A session may set its own window (CMD-12), so the threshold is a token
        # count and a source, not a fraction of a fixed window.
        "autocompact_setting": {
            "value": "auto",
            "tokens": 180_000,
            "floor": 1,
            "ceiling": 200_000,
            "source": "model",
        },
        "categories": {
            "system prompt": 1_600,
            "system tools": 2_600,
            "memory": 400,
            "messages": 17_600,
        },
        "memory_files": [
            {"path": "/srv/code/agt/CLAUDE.md", "kind": "instruction", "tokens": 400},
        ],
        "unaccounted": [{"name": name, "reason": reason} for name, reason in UNACCOUNTED.items()],
    }
    base.update(overrides)
    return base


def plain(rows: list[Text]) -> str:
    return "\n".join(row.plain for row in rows)


# ── the grid ────────────────────────────────────────────────────────────────


def test_the_grid_is_twenty_cells_wide_and_ten_rows_deep():
    """The shape is Claude Code's, so the cells a user counts are the same ones."""
    assert (GRID_COLUMNS, GRID_ROWS, GRID_CELLS) == (20, 10, 200)
    rows = grid_lines(0.5)
    assert len(rows) == 10
    for row in rows:
        assert len(row.plain.split()) == 20, row.plain


def test_an_empty_window_fills_no_cells_and_a_full_one_fills_all_of_them():
    g = glyphs()
    assert grid_cells(0.0) == ["free"] * GRID_CELLS
    assert grid_cells(1.0) == ["full"] * GRID_CELLS
    # Nothing beyond the window: a report that goes over 100% still draws full.
    assert grid_cells(1.4) == ["full"] * GRID_CELLS
    assert grid_cells(0.0).count(g.context_full) == 0


def test_a_mid_value_fills_exactly_that_share_of_the_cells():
    """The picture and the percentage beside it must not disagree."""
    cells = grid_cells(0.25)
    assert cells.count("full") == 50
    assert cells.count("free") == 150
    assert "part" not in cells
    # The boundary cell of the used band is the half-filled one, and there is
    # never more than one of it.
    boundary = grid_cells(0.001)
    assert boundary.count("part") == 1
    assert boundary.count("full") == 0
    assert boundary.count("free") == GRID_CELLS - 1


def test_a_tenth_of_the_window_is_twenty_cells_not_twenty_one():
    """``0.1 * 200`` is ``20.000000000000004`` in binary floating point."""
    cells = grid_cells(0.1)
    assert cells.count("full") == 20
    assert cells.count("part") == 0


def test_the_legend_line_is_the_reference_shape():
    """``⛁ ⛁ … ⛶  Context Usage`` — the shaped row the row asks for, verbatim."""
    g = glyphs()
    full = legend_row(1.0).plain
    assert full == "  " + " ".join([g.context_full] * GRID_COLUMNS) + "  Context Usage"
    empty = legend_row(0.0).plain
    assert empty == "  " + " ".join([g.context_free] * GRID_COLUMNS) + "  Context Usage"
    half = legend_row(0.5).plain
    assert half == (
        "  "
        + " ".join([g.context_full] * 10 + [g.context_free] * 10)
        + "  Context Usage"
    )


def test_the_model_line_reads_used_over_window_with_the_percentage():
    row = model_line(report())
    assert row is not None
    assert row.plain == "  gpt-6-luna  22.2k/200k tokens (11.1%)"


def test_the_model_line_is_absent_when_the_daemon_reports_no_window():
    """A percentage over an unknown denominator is not a percentage."""
    assert model_line(report(window=0, pct=0.0)) is None


# ── the rows: what is there, and what must not be ──────────────────────────


def test_a_category_the_report_does_not_carry_is_absent_not_zero():
    """The honesty rule: an unmeasured category does not become ``0 tokens``."""
    body = plain(context_rows(report(categories={"system prompt": 1_600}), 80))
    assert "System prompt: 1.6k tokens" in body
    assert "Memory" not in body
    assert "Skills" not in body
    assert "MCP tools" not in body
    assert "0 tokens" not in body
    assert "0)" not in body


def test_a_category_the_daemon_measured_as_zero_is_also_absent():
    """A zero the daemon *did* measure is noise, not information (SESS-12)."""
    body = plain(context_rows(report(categories={"system prompt": 1_600, "memory": 0}), 80))
    assert "Memory" not in body
    assert "0 tokens" not in body


def test_every_reported_category_gets_a_row_with_its_tokens_and_share():
    body = plain(category_rows(report()))
    for row in (
        "System prompt: 1.6k tokens (0.8%)",
        "System tools: 2.6k tokens (1.3%)",
        "Memory: 400 tokens (0.2%)",
        "Messages: 17.6k tokens (8.8%)",
        "Free space: 177.8k tokens (88.9%)",
        "Autocompact buffer: 20k tokens (10%)",
    ):
        assert row in body, row


def test_a_share_too_small_to_round_says_so_rather_than_zero():
    body = plain(category_rows(report(window=1_000_000, categories={"system prompt": 100}, free=10)))
    assert "System prompt: 100 tokens (<0.1%)" in body


def test_free_space_and_the_buffer_are_absent_when_the_daemon_omits_them():
    bare = report()
    del bare["free"]
    del bare["buffer"]
    body = plain(category_rows(bare))
    assert "Free space" not in body
    assert "Autocompact buffer" not in body
    assert "System prompt: 1.6k tokens" in body


def test_the_autocompact_lines_name_the_setting_its_source_and_the_truth():
    """``Auto-compact window`` exists only because the daemon reports it — and it
    says auto-compaction is off, because nothing in agt compacts automatically."""
    body = plain(context_rows(report(), 100))
    assert "Auto-compact window: 180k of 200k tokens (source: config" in body
    assert "/compact [keep] is manual" in body


def test_the_autocompact_line_says_when_a_session_set_its_own_window():
    """``source: model`` and ``source: session`` are different promises."""
    mine = report(
        autocompact_setting={
            "value": 150_000,
            "tokens": 150_000,
            "floor": 1,
            "ceiling": 200_000,
            "source": "session",
        }
    )
    body = plain(context_rows(mine, 100))
    assert "Auto-compact window: 150k of 200k tokens (source: session)" in body


def test_the_autocompact_lines_are_absent_when_the_daemon_reports_none():
    bare = report()
    del bare["autocompact"]
    body = plain(context_rows(bare, 100))
    assert "Auto-compact window" not in body
    assert "Auto-compaction is off" not in body


def test_the_unaccounted_list_is_drawn_dimmed_and_named():
    """What the daemon cannot measure is visible, with its reason — not hidden."""
    rows = unaccounted_rows(report(), 100)
    body = plain(rows)
    assert "Not accounted for" in body
    assert "mcp tools: agt has no MCP client" in body
    # Skills used to be named here; now the daemon measures the index, so the
    # gap moved from this list to a real category (see the report tests).
    assert "skills:" not in body
    # Dimmed: the reason rows are drawn in the recessive token, not the body one.
    from agt.tui.theme import style

    reason_rows = [row for row in rows if "mcp tools" in row.plain]
    assert reason_rows[0].spans[0].style == style("subtle")


def test_no_unaccounted_block_when_the_daemon_names_nothing():
    assert unaccounted_rows(report(unaccounted=[]), 100) == []


def test_a_report_with_no_window_says_so_instead_of_drawing_an_empty_grid():
    body = plain(context_rows(None, 80))
    assert "did not report context usage" in body
    assert glyphs().context_free not in body


def test_the_block_carries_the_memory_files_it_counts():
    """``/context all`` lists the files behind the ``Memory`` number."""
    collapsed = plain(context_rows(report(), 100))
    assert "1 instruction/memory file(s) · /context all to list them" in collapsed
    expanded = plain(context_rows(report(), 100, expanded=True))
    assert "/srv/code/agt/CLAUDE.md" in expanded
    assert "400 tokens" in expanded


def test_the_suggestion_names_what_compact_actually_does():
    """``/compact`` truncates here (SESS-11), so the hint must not promise a summary."""
    low = plain(context_rows(report(), 80))
    assert "Context is" not in low
    high = plain(context_rows(report(pct=72.0, used=144_000), 140))
    assert "Context is 72% full" in high
    assert "/compact" in high
    assert "does not summarise them" in high


def test_the_footer_names_what_the_next_press_does():
    """``a`` says "expand" while collapsed and "collapse" once expanded."""
    from agt.tui.context_rows import footer_row

    assert "to expand the details" in footer_row(False).plain
    assert "to collapse" in footer_row(True).plain
    assert "r to refresh" in footer_row(False).plain
    assert "Esc to close" in footer_row(False).plain
    # And it is the last row of the block, so a reader always finds it.
    assert context_rows(report(), 80)[-1].plain == footer_row(False).plain


# ── the daemon report ───────────────────────────────────────────────────────


async def _session_in(runtime, tmp_path, *, with_memory: bool = False) -> str:
    # ``make_git_workspace`` builds ``<tmp_path>/project``, so each session that
    # wants its own tree needs its own parent directory.
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo = make_git_workspace(tmp_path)
    if with_memory:
        (repo / "CLAUDE.md").write_text("# rules\n" + "x" * 400 + "\n", encoding="utf-8")
    workspace = await runtime.workspaces.register(repo)
    return (await runtime.sessions.create("context", workspace_id=workspace["id"]))["id"]


async def test_the_report_names_what_it_cannot_measure(runtime, tmp_path):
    """``unaccounted`` is part of the report, with a reason for each entry.

    It is the reason the category rows can be trusted: MCP tools, MCP
    instructions, custom agents and deferred tools are *named* as
    unmeasurable, so the absence of those rows reads as a gap in agt rather than
    as a session that has none of them. Skills are no longer on the list: the
    index is measured as its own category now, so a skill that exists in this
    workspace is counted rather than excused.
    """
    session_id = await _session_in(runtime, tmp_path)
    report_ = await context_report(runtime, session_id)

    names = [entry["name"] for entry in report_["unaccounted"]]
    assert names == [name for name in UNACCOUNTED]
    assert "mcp tools" in names
    assert "skills" not in names
    for entry in report_["unaccounted"]:
        assert entry["reason"], entry
        assert "agt" in entry["reason"], entry
    # And nothing unmeasurable was smuggled into the measured categories.
    for name in names:
        assert name not in report_["categories"]


async def test_the_skills_category_measures_the_index_that_is_sent(runtime, tmp_path):
    """A workspace with skills reports them instead of excusing them (CMD-37).

    The index line is what a request pays for until a skill is loaded, so that is
    what the category counts — and a workspace with no skills omits the row
    rather than showing a zero, because zero would claim there are none rather
    than that this session carries no index.
    """
    session_id = await _session_in(runtime, tmp_path)
    without = await context_report(runtime, session_id)
    assert "skills" not in without["categories"]

    repo = tmp_path / "project"
    manifest = repo / ".agt" / "skills" / "pdf" / "SKILL.md"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        "---\nname: pdf\ndescription: Extract text and tables from PDF files\n---\n\n"
        "Use pdftotext for the text layer.\n",
        encoding="utf-8",
    )
    # The report reads the registry's scan of this workspace, and that scan is a
    # cache; a file written behind the daemon's back only appears after a
    # reload — which is exactly what ``/reload-skills`` asks for.
    runtime.skills.reload(str(repo))
    with_skills = await context_report(runtime, session_id)

    assert with_skills["categories"]["skills"] > 0
    assert with_skills["used"] == sum(with_skills["categories"].values())
    # The index moved out of the prompt remainder into its own row rather than
    # being counted in both: the two together still describe the same prompt.
    assert (
        with_skills["categories"]["system prompt"] + with_skills["categories"]["skills"]
        >= without["categories"]["system prompt"]
    )


async def test_the_report_counts_only_categories_it_can_read(runtime, tmp_path):
    """``used`` is the sum of the categories, and free + used is the window.

    The buffer is reported but *not* deducted from free: nothing compacts
    automatically (SESS-10), so reserving that space in the figure would make
    the free number a fiction.
    """
    session_id = await _session_in(runtime, tmp_path)
    await runtime.items.append(session_id, "user", content="z" * 400, role="user")
    report_ = await context_report(runtime, session_id)

    assert set(report_["categories"]) == {"system prompt", "system tools", "memory", "messages"}
    assert report_["used"] == sum(report_["categories"].values())
    assert report_["free"] + report_["used"] == report_["window"]
    assert report_["categories"]["messages"] == 100
    assert report_["model"] == runtime.config.model.name


async def test_the_memory_category_counts_the_files_that_are_really_injected(runtime, tmp_path):
    """``memory`` is the instruction chain's own tokens, taken from the loader.

    This is why the category is measurable without loading anything extra: the
    prompt was assembled anyway, and the loader records what went into it.
    """
    with_memory = await _session_in(runtime, tmp_path / "with", with_memory=True)
    report_ = await context_report(runtime, with_memory)

    paths = [entry["path"] for entry in report_["memory_files"]]
    assert any(path.endswith("CLAUDE.md") for path in paths), paths
    assert report_["categories"]["memory"] > 0
    assert sum(entry["tokens"] for entry in report_["memory_files"]) == report_["categories"]["memory"]

    without = await _session_in(runtime, tmp_path / "without")
    bare = await context_report(runtime, without)
    assert bare["categories"]["memory"] == 0
    assert bare["memory_files"] == []


async def test_the_report_says_auto_compaction_is_off_because_nothing_compacts(runtime, tmp_path):
    session_id = await _session_in(runtime, tmp_path)
    report_ = await context_report(runtime, session_id)
    autocompact = report_["autocompact"]
    assert autocompact["enabled"] is False
    assert "/compact" in autocompact["reason"]
    assert report_["buffer"] > 0


# ── the gesture: ``/context`` opens the surface ────────────────────────────


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot
    app.exit()


def _screen_text(dialog) -> str:
    from textual.widgets import Static

    return str(dialog.query_one("#context-dialog-text", Static).render())


async def _open_session(app, pilot, runtime, tmp_path) -> str:
    session_id = await _session_in(runtime, tmp_path)
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()
    return session_id


async def test_slash_context_opens_the_grid_surface(runtime, tui, tmp_path):
    """``/context`` puts the block on a screen: header, model line and free space."""
    from agt.tui.components.context_dialog import ContextDialog

    app, pilot = tui
    session_id = await _open_session(app, pilot, runtime, tmp_path)
    await runtime.items.append(session_id, "user", content="z" * 400, role="user")

    await app.run_slash_command("/context")
    for _ in range(4):
        await pilot.pause()

    assert isinstance(app.screen, ContextDialog)
    body = _screen_text(app.screen)
    # The block's heading, in Claude Code's own casing and gutter: the live
    # 2026-12-07 ``/context`` reads ``'  ⎿\\xa0Context usage'`` (a non-breaking
    # space, because CC writes one there). There is no separate "Context Usage"
    # legend row any more -- the model name sits beside the grid.
    assert "Context usage" in body
    assert f"{runtime.config.model.name}" in body
    assert "200k tokens (" in body
    assert "Free space" in body
    assert "Estimated tokens by category" in body
    # The grid is really on the screen: ten rows of twenty cells. A partly
    # used grid has at least one non-free cell, so the free count is below 200;
    # what matters is that the block is a *grid*, not a legend row.
    assert body.count(glyphs().context_free) >= 190
    assert body.count(glyphs().context_full) + body.count(glyphs().context_part) >= 1

    app.screen.action_close()
    await pilot.pause()
    assert not isinstance(app.screen, ContextDialog)


async def test_context_all_opens_the_detail_sections(runtime, tui, tmp_path):
    """``/context all`` is the reference's own toggle, not a second command."""
    from agt.tui.components.context_dialog import ContextDialog

    app, pilot = tui
    await _open_session(app, pilot, runtime, tmp_path)
    await app.run_slash_command("/context all")
    for _ in range(4):
        await pilot.pause()

    assert isinstance(app.screen, ContextDialog)
    assert app.screen.expanded is True
    app.screen.action_close()
    await pilot.pause()


async def test_context_without_a_session_says_so_and_opens_nothing(tui):
    from agt.tui.components.context_dialog import ContextDialog

    app, pilot = tui
    await app.run_slash_command("/context")
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None
    assert notice.message == "no session open"
    assert not isinstance(app.screen, ContextDialog)


async def test_the_a_key_expands_the_details_and_r_refreshes(runtime, tui, tmp_path):
    """The two keys the footer advertises must do what the footer says."""
    from agt.tui.components.context_dialog import ContextDialog

    app, pilot = tui
    await _open_session(app, pilot, runtime, tmp_path)
    await app.run_slash_command("/context")
    for _ in range(4):
        await pilot.pause()
    dialog = app.screen
    assert isinstance(dialog, ContextDialog)
    assert dialog.expanded is False
    before = _screen_text(dialog)
    assert "to expand the details" in before

    app.screen.action_toggle_expanded()
    await pilot.pause()
    assert dialog.expanded is True
    assert "to collapse" in _screen_text(dialog)

    report_before = dict(dialog.report)
    await dialog.refresh_data()
    await pilot.pause()
    # A refresh re-reads the same route: the numbers may move, the shape may not.
    assert dialog.report["window"] == report_before["window"]
    assert "Context usage" in _screen_text(dialog)
    app.screen.action_close()
    await pilot.pause()


async def test_the_surface_says_so_when_the_daemon_does_not_answer(tmp_path):
    """A failed route is one honest line, never an empty grid.

    An empty grid is a *claim* — that this session carries nothing — and a route
    that raised makes no claim at all, so the screen must say which it is.
    """
    from agt.tui.components.context_dialog import ContextDialog

    class _Broken:
        connected = True

        async def request(self, kind, payload):
            raise ConnectionError("daemon went away")

    class _App:
        runtime = _Broken()

    dialog = ContextDialog(_App(), session_id="ses_x")
    assert await dialog.refresh_data() == {}
    assert "daemon went away" in dialog.error
    body = "\n".join(row.plain for row in dialog.rows)
    assert "did not report context usage" in body
    assert glyphs().context_free not in body
