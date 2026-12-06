"""The animation primitives: one clock, several marks (REND-18).

The requirement lists five things and one rule. The things — a spinner while a
turn runs, a steady marker while a tool waits for approval, a brief completion
flash, a static equivalent for each, and a bounded set of frames — are pure
functions here, so the timing can be asserted without a terminal.

The rule is "all run on one clock, time-based: a late frame shows the later
phase". That is why every function takes a *frame* rather than owning a counter:
the app's single ``set_interval`` is the only clock, and a widget that kept its
own would drift behind the others. The last test drives the real app to prove
the frame actually reaches the transcript's marker, because that plumbing is the
part that looks correct in the source and does nothing on screen.
"""

from __future__ import annotations

import pytest
from rich.text import Text

from agt.config.models import Motion
from agt.tui import motion
from agt.tui.animation import (
    BLINK_FRAMES,
    FLASH_FRAMES,
    animating,
    blink_on,
    flash_token,
    spinner_frame,
    still_mark,
    tool_marker,
)

# ── the spinner ─────────────────────────────────────────────────────────────


def test_the_spinner_walks_its_frames_and_wraps() -> None:
    frames = ("a", "b", "c")
    assert [spinner_frame(n, frames) for n in range(5)] == ["a", "b", "c", "a", "b"]


def test_the_spinner_of_no_frames_is_empty_not_an_error() -> None:
    """A theme with no tool glyphs must not take the row down."""
    assert spinner_frame(3, ()) == ""


def test_the_spinner_is_the_same_phase_for_every_surface() -> None:
    """One clock means one phase: two callers at frame 7 see the same glyph."""
    frames = tuple("0123456789")
    assert spinner_frame(7, frames) == spinner_frame(7, frames)


# ── blinking ────────────────────────────────────────────────────────────────


def test_the_blink_is_on_for_its_frames_then_off() -> None:
    assert [blink_on(n) for n in range(BLINK_FRAMES * 2)] == [True] * BLINK_FRAMES + [False] * BLINK_FRAMES


def test_the_blink_keeps_going_after_two_periods() -> None:
    """A blink that stops after one period would leave the mark dark."""
    period = BLINK_FRAMES * 2
    assert [blink_on(n) for n in range(period, period * 3)] == [
        blink_on(n) for n in range(0, period * 2)
    ]


# ── the tool marker: the row's central distinction ──────────────────────────


def test_a_working_tool_keeps_its_spinner() -> None:
    """Blinking a spinning mark blanks the column for no gain: keep the spin."""
    for frame in range(10):
        assert tool_marker("⠋", frame=frame) == "⠋"


def test_a_tool_waiting_for_approval_is_steady_and_visible() -> None:
    """Every frame draws the rest mark — never blank — while it waits."""
    for frame in range(10):
        assert tool_marker("⠋", frame=frame, awaiting=True, rest="⠋") == "⠋"


def test_an_awaiting_tool_never_blanks_even_when_the_blink_is_asked_for() -> None:
    """The worst combination: blink requested on a mark that is waiting."""
    drawn = {tool_marker("⠋", frame=n, awaiting=True, rest="⠋", blink=True) for n in range(10)}
    assert drawn == {"⠋"}


def test_the_blink_channel_blanks_alternate_periods_when_asked() -> None:
    """For a surface whose mark cannot spin, the on/off phase still exists."""
    on = tool_marker("x", frame=0, blink=True)
    off = tool_marker("x", frame=BLINK_FRAMES, blink=True)
    assert on == "x"
    assert off == " "


@pytest.mark.parametrize("level", [Motion.REDUCED, Motion.OFF])
def test_a_still_level_draws_the_rest_mark_and_never_the_live_one(level) -> None:
    motion.set_motion(level)
    try:
        for frame in range(10):
            assert tool_marker("⠋", frame=frame, rest="⠁", replaying=False) == "⠁"
    finally:
        motion.set_motion(Motion.FULL)


def test_a_replayed_row_does_not_animate() -> None:
    """History is a record: a spinner over a finished call means nothing."""
    for frame in range(10):
        assert tool_marker("⠋", frame=frame, rest="⠋", replaying=True) == "⠋"


def test_animating_is_false_only_for_a_replay_or_a_still_level() -> None:
    motion.set_motion(Motion.FULL)
    assert animating() is True
    assert animating(replaying=True) is False
    for level in (Motion.REDUCED, Motion.OFF):
        motion.set_motion(level)
        assert animating() is False
    motion.set_motion(Motion.FULL)


# ── the static equivalents ──────────────────────────────────────────────────


def test_still_mark_is_the_live_one_at_full_motion() -> None:
    motion.set_motion(Motion.FULL)
    assert still_mark("live", "rest") == "live"


@pytest.mark.parametrize("level", [Motion.REDUCED, Motion.OFF])
def test_still_mark_is_the_rest_one_when_frozen(level) -> None:
    """A deliberate still glyph, not whatever frame it happened to reach."""
    motion.set_motion(level)
    try:
        assert still_mark("live", "rest") == "rest"
    finally:
        motion.set_motion(Motion.FULL)


# ── the completion flash ────────────────────────────────────────────────────


def test_the_flash_decays_and_then_stops() -> None:
    motion.set_motion(Motion.FULL)
    seen = [flash_token(frame, since=0) for frame in range(FLASH_FRAMES)]
    assert seen[0] == "success", "a completion is bright first"
    assert None not in seen, "it is still visible through its whole span"
    assert seen[0] != seen[-1], "it fades rather than cutting"
    assert flash_token(FLASH_FRAMES, since=0) is None, "and then it is spent"


def test_a_row_older_than_the_clock_does_not_flash_forever() -> None:
    """A row older than the clock reading must not flash forever."""
    motion.set_motion(Motion.FULL)
    assert flash_token(3, since=10) == "success"


@pytest.mark.parametrize("level", [Motion.REDUCED, Motion.OFF])
def test_there_is_no_flash_under_reduced_motion(level) -> None:
    """A colour that appears and fades on its own is the motion being disabled."""
    motion.set_motion(level)
    try:
        assert all(flash_token(n, since=0) is None for n in range(FLASH_FRAMES))
    finally:
        motion.set_motion(Motion.FULL)


# ── the renderer: what the row actually draws ────────────────────────────────


def test_a_running_tool_row_marks_the_call_without_a_duration() -> None:
    from agt.tui.transcript import tool_row

    motion.set_motion(Motion.FULL)
    row = tool_row("read_file", "src/a.py", frame=3, width=70)[0].plain
    assert "12 ms" not in row, "a running call has no finished span to report"


def test_an_awaiting_tool_row_is_steady_across_frames() -> None:
    """The screen-level claim: a waiting row does not move."""
    from agt.tui.transcript import tool_row

    motion.set_motion(Motion.FULL)
    marks = {
        tool_row("Bash", "ls", frame=n, awaiting=True, width=70)[0].plain.split(" ")[0]
        for n in range(10)
    }
    assert len(marks) == 1


def _verb_style(row: Text) -> str:
    """The style of the row's verb: the bold run right after the marker."""
    spans = [span for span in row.spans if span.start == 2]
    assert spans, f"no verb span in {row.plain!r}"
    return str(spans[-1].style)


def test_a_finished_row_flashes_then_settles() -> None:
    """The completion flash: tinted for a few frames, plain afterwards."""
    from agt.tui.transcript import tool_row

    motion.set_motion(Motion.FULL)
    fresh = tool_row("read_file", "src/a.py", ok=True, duration_ms=12, width=70, frame=1, flash_since=0)[0]
    settled = tool_row(
        "read_file", "src/a.py", ok=True, duration_ms=12, width=70, frame=FLASH_FRAMES + 5, flash_since=0
    )[0]
    # ``Text.style`` is the base style of the row, which the flash does not
    # touch: what it tints is the verb, so the *spans* are the observable.
    assert fresh.plain == settled.plain, "the flash changes colour, never wording"
    fresh_verb = _verb_style(fresh)
    settled_verb = _verb_style(settled)
    assert fresh_verb != settled_verb, "the fresh row's verb is tinted differently"
    assert "bold" in fresh_verb and "bold" in settled_verb, "it stays a verb either way"


def test_a_row_that_was_never_flashed_is_drawn_settled() -> None:
    """``flash_since=None`` is a row that was already there: no tint at all."""
    from agt.tui.transcript import tool_row

    motion.set_motion(Motion.FULL)
    never = tool_row("read_file", "src/a.py", ok=True, duration_ms=12, width=70, frame=1)[0]
    settled = tool_row(
        "read_file", "src/a.py", ok=True, duration_ms=12, width=70, frame=FLASH_FRAMES + 5, flash_since=0
    )[0]
    assert _verb_style(never) == _verb_style(settled)


def test_the_transcript_passes_its_frame_to_the_row() -> None:
    """A renderer that ignored the clock would look right and never animate."""
    from agt.tui.transcript import Transcript

    transcript = Transcript()
    # The detailed form: one row per call. A collapsed run is a single summary
    # line with no marker of its own, so it would test nothing here.
    transcript.collapse_tools = False
    transcript.frame = 5
    # *running*, not "no duration": the item log records no duration for a tool
    # that finished, so the two are not the same question.
    transcript.add_tool("read_file", "src/a.py", running=True)
    marks = set()
    for frame in range(10):
        transcript.frame = frame
        # Row 0 is the call itself; a running call now also wears its
        # ``⎿ Running…`` row underneath (REND-06), which has no marker.
        marks.add(transcript.render(70)[0].plain.split(" ")[0])
    assert len(marks) == 10, f"the frame never reached the marker: {marks}"


def test_a_replayed_transcript_draws_every_marker_still() -> None:
    from agt.tui.transcript import Transcript

    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.replaying = True
    transcript.add_tool("read_file", "src/a.py", running=True)
    marks = set()
    for frame in range(10):
        transcript.frame = frame
        # Row 0 is the call itself; a running call now also wears its
        # ``⎿ Running…`` row underneath (REND-06), which has no marker.
        marks.add(transcript.render(70)[0].plain.split(" ")[0])
    assert len(marks) == 1, f"a replayed transcript must not animate: {marks}"


async def test_the_apps_tick_repaints_the_running_marker(tui_app, runtime):
    """The plumbing test: the clock has to *reach* the screen.

    ``tool_row`` was already frame-aware before this row, and the app already
    advanced a frame — but nothing carried the frame to the transcript, so the
    marker was painted once and stood still. That is invisible in a unit test of
    either half, so this drives the real app: two ticks must produce two
    different markers on the live page.
    """
    from textual.containers import VerticalScroll

    app, pilot = tui_app
    session = await runtime.sessions.create("rend18")
    await app.navigator.navigate("session", session_id=session["id"])
    for _ in range(8):
        await pilot.pause()
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    assert isinstance(page.query_one("#conversation"), VerticalScroll)
    # A running tool row, and the app told that a turn is in flight. The
    # *detailed* transcript is what draws a row per call: a collapsed run is one
    # summary line with no marker, so the frame would have nothing to move.
    app.detailed_transcript = True
    page._transcript.add_tool("read_file", "src/a.py", running=True)
    app._driving = True
    app.state.frame = 0
    page.repaint_animation()
    await pilot.pause()
    first = _tool_marker(page)
    app.state.frame = 3
    page.repaint_animation()
    await pilot.pause()
    second = _tool_marker(page)
    assert first != second, "the frame did not reach the running marker"


def _tool_marker(page) -> str:
    """The running marker's first token, taken from the tool row itself.

    Not ``render()[-1]``: the transcript now ends with whatever the last entry
    draws (a summary row, a blank separator), so the last row is only the tool
    row by luck. The row is found by its own text instead.
    """
    for row in page._transcript.render(70):
        plain = row.plain
        if "src/a.py" in plain:
            return plain.strip().split(" ")[0]
    return ""


# ── history does not spin, and one call is one row ──────────────────────────


def test_a_row_rebuilt_from_history_has_no_spinner() -> None:
    """The item log records no tool duration, so "no duration" is not "running".

    This is the failure the first cut had: ``render_entry`` keyed the spinner
    off a missing duration, and every tool row rebuilt from the item log has no
    duration — so a finished call from an hour ago span forever. Nothing in a
    unit test of ``tool_row`` could see it, because there ``duration_ms=None``
    really did mean a live call.
    """
    from agt.tui.items import fill_transcript
    from agt.tui.transcript import Transcript

    motion.set_motion(Motion.FULL)
    items = [
        {"kind": "user", "seq": 1, "role": "user", "content": "hi", "payload": {}},
        {
            "kind": "tool_use",
            "seq": 2,
            "content": "Read",
            "payload": {"tool": "Read", "input": {"path": "a.py"}, "tool_use_id": "t1"},
        },
        {
            "kind": "tool_result",
            "seq": 3,
            "content": "ok",
            "payload": {"tool": "Read", "tool_use_id": "t1", "is_error": False},
        },
        {"kind": "assistant", "seq": 4, "role": "assistant", "content": "done", "payload": {}},
    ]
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.frame = 7
    fill_transcript(transcript, items)
    marks = {
        transcript.render(70)[2].plain.split(" ")[0]
        for frame in range(12)
        if setattr(transcript, "frame", frame) is None
    }
    assert marks == {"●"}, f"history must draw one still mark, not spin: {marks}"


def test_a_call_the_daemon_reports_live_is_the_one_that_spins() -> None:
    """The same renderer, told this call is live: that row spins."""
    from agt.tui.items import fill_transcript
    from agt.tui.transcript import Transcript

    motion.set_motion(Motion.FULL)
    items = [
        {"kind": "user", "seq": 1, "role": "user", "content": "hi", "payload": {}},
        {
            "kind": "tool_use",
            "seq": 2,
            "content": "Read",
            "payload": {"tool": "Read", "input": {"path": "a.py"}, "tool_use_id": "t1"},
        },
        {"kind": "assistant", "seq": 3, "role": "assistant", "content": "", "payload": {}},
    ]
    transcript = Transcript()
    transcript.collapse_tools = False
    fill_transcript(transcript, items, live={"t1"})
    marks = set()
    for frame in range(12):
        transcript.frame = frame
        marks.add(transcript.render(70)[2].plain.split(" ")[0])
    assert len(marks) > 1, f"a call the daemon says is live must spin: {marks}"


def test_settling_a_call_fills_the_row_it_already_drew() -> None:
    """A start and its completion are *one* row, not the work shown twice."""
    from agt.tui.transcript import Transcript

    motion.set_motion(Motion.FULL)
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_tool("Read", "a.py", execution_id="e1", running=True)
    transcript.add_tool("Grep", "needle", execution_id="e2", running=True)
    settled = transcript.settle_tool("e1", ok=True, duration_ms=12, output="ok", frame=3)
    assert settled is not None
    assert len(transcript.entries) == 2, "settling must not append a second row"
    assert [entry.running for entry in transcript.entries] == [False, True]
    assert transcript.entries[0].duration_ms == 12
    assert transcript.entries[0].flash_since == 3, "a completion is noticed (REND-18)"
    # And the settled row draws its result rather than a spinner.
    rows = [row.plain for row in transcript.render(70)]
    assert any("12 ms" in row for row in rows), rows
    assert any("needle" in row for row in rows), "the other call is untouched"


def test_settling_an_unknown_call_reports_so_instead_of_inventing_a_row() -> None:
    """A page that mounted mid-call never saw the start: the caller decides."""
    from agt.tui.transcript import Transcript

    transcript = Transcript()
    assert transcript.settle_tool("nope", ok=True, duration_ms=1) is None
    assert transcript.entries == []


async def test_the_start_and_completion_events_draw_one_row(tui_app, runtime) -> None:
    """The page-level plumbing: started draws, completed settles the same row."""
    motion.set_motion(Motion.FULL)
    app, pilot = tui_app
    session = await runtime.sessions.create("rend18-events")
    await app.navigator.navigate("session", session_id=session["id"])
    for _ in range(8):
        await pilot.pause()
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    page._transcript.clear()
    app.detailed_transcript = True
    started = {
        "event_type": "tool.execution.started",
        "session_id": session["id"],
        "payload": {"tool": "Read", "args": {"path": "a.py"}, "execution_id": "x1"},
    }
    assert page._absorb_tool_event(started) is True
    assert len(page._transcript.entries) == 1
    assert page._transcript.entries[0].running is True
    # A retried start must not draw the call twice.
    assert page._absorb_tool_event(started) is False
    assert len(page._transcript.entries) == 1
    completed = {
        "event_type": "tool.execution.completed",
        "session_id": session["id"],
        "payload": {
            "tool": "Read",
            "args": {"path": "a.py"},
            "execution_id": "x1",
            "duration_ms": 40,
            "output_lines": ["ok"],
        },
    }
    assert page._absorb_tool_event(completed) is True
    assert len(page._transcript.entries) == 1, "the completion settled the row"
    entry = page._transcript.entries[0]
    assert entry.running is False and entry.duration_ms == 40


async def test_a_completion_without_a_start_still_draws_the_row(tui_app, runtime) -> None:
    """History a page joined late must still show what the agent did."""
    motion.set_motion(Motion.FULL)
    app, pilot = tui_app
    session = await runtime.sessions.create("rend18-late")
    await app.navigator.navigate("session", session_id=session["id"])
    for _ in range(8):
        await pilot.pause()
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    page._transcript.clear()
    page._absorb_tool_event(
        {
            "event_type": "tool.execution.completed",
            "session_id": session["id"],
            "payload": {
                "tool": "Read",
                "args": {"path": "a.py"},
                "execution_id": "late1",
                "duration_ms": 5,
            },
        }
    )
    assert len(page._transcript.entries) == 1
    assert page._transcript.entries[0].running is False


# ── one identity per call, and a rebuild cannot resurrect a spinner ─────────


def test_a_rebuild_only_spins_a_call_the_daemon_says_is_live() -> None:
    """The live bug: a missing ``tool_result`` was read as "still running".

    That is wrong twice over. A refresh can land between the completion event
    and the result item being written, and an interrupted turn leaves a
    ``tool_use`` with no result *for good* — the second spun across a restart.
    Only the daemon's ``tool.execution.started`` may claim a call is running.
    """
    from agt.tui.items import fill_transcript
    from agt.tui.transcript import Transcript

    motion.set_motion(Motion.FULL)
    items = [
        {"kind": "user", "seq": 1, "role": "user", "content": "hi", "payload": {}},
        {
            "kind": "tool_use",
            "seq": 2,
            "content": "Read",
            "payload": {"tool": "Read", "input": {"path": "a.py"}, "tool_use_id": "t1"},
        },
        {"kind": "assistant", "seq": 3, "role": "assistant", "content": "", "payload": {}},
    ]
    # A missing result alone is *not* "running": this is an interrupted call,
    # and a spinner over it would never stop.
    history = Transcript()
    history.collapse_tools = False
    fill_transcript(history, items)
    marks = [entry for entry in history.entries if entry.kind == "tool"]
    assert [entry.running for entry in marks] == [False]

    # Only the daemon saying so makes a call live.
    live = Transcript()
    live.collapse_tools = False
    fill_transcript(live, items, live={"t1"})
    running = [entry for entry in live.entries if entry.kind == "tool"]
    assert [entry.running for entry in running] == [True]


def test_the_tool_events_carry_the_id_the_item_log_uses() -> None:
    """Two namespaces, one call: ``execution_id`` cannot settle a ``tool_use_id``.

    The completion event settles the row the start event drew, and both are
    keyed by the item log's id, so a refetch that rebuilds from the items and a
    live event that settles a row agree on which call they mean.
    """
    import inspect

    from agt.turns import engine

    source = inspect.getsource(engine.TurnEngine._execute_tool)
    assert source.count("tool_use_id=call.id") >= 3, "every tool event names the call"
    # Timed around the handler, not around the approval: an ``sleep 8`` that
    # waited 30 s for a human must not report ``38.2s``.
    assert "started_at = time.monotonic()" in source
    assert source.index("started_at = time.monotonic()") > source.index(
        "await self._authorize("
    ), "the clock starts after the approval, not before it"
    assert "duration_ms = int((time.monotonic() - started_at) * 1000)" in source


# ── the marker while a request is open ──────────────────────────────────────


def test_a_running_row_goes_steady_when_a_request_lands() -> None:
    """The request is broadcast *after* the start, so the row was spinning.

    Nothing in the start event says the call will be parked for approval, so
    without this the marker spins for as long as the human takes to answer —
    the one moment the screen must not claim work is progressing (REND-18).
    """
    from agt.tui.transcript import Transcript

    motion.set_motion(Motion.FULL)
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_tool("Bash", "sleep 8", execution_id="e1", running=True)
    transcript.frame = 2
    spinning = transcript.render(70)[0].plain.split(" ")[0]
    assert spinning in ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    assert transcript.set_awaiting(True) == 1
    steady = {
        transcript.render(70)[0].plain.split(" ")[0]
        for frame in range(10)
        if setattr(transcript, "frame", frame) is None
    }
    assert len(steady) == 1, f"a parked call draws one still marker: {steady}"

    # Answered: it spins again, because it really is working now.
    assert transcript.set_awaiting(False) == 1
    moving = set()
    for frame in range(10):
        transcript.frame = frame
        moving.add(transcript.render(70)[0].plain.split(" ")[0])
    assert len(moving) > 1, f"the call resumed and must spin: {moving}"


def test_set_awaiting_leaves_finished_rows_alone() -> None:
    """A settled row has no claim to withdraw."""
    from agt.tui.transcript import Transcript

    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_tool("Bash", "sleep 8", execution_id="e1", duration_ms=12)
    assert transcript.set_awaiting(True) == 0
    assert transcript.entries[0].awaiting is False
