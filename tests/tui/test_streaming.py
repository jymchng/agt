"""The reply must appear while it is being written, not after the turn ends.

The daemon streams ``turn.delta`` per token (``TurnEngine._stream_delta``), but
nothing in the TUI consumed it: the page waited for the turn to finish and then
re-read the item log, so a long answer showed an empty transcript while the
model wrote — indistinguishable from a hung client.
"""

from __future__ import annotations

from agt.tui.transcript import Transcript


def test_a_delta_starts_an_answer_that_is_drawn_before_the_turn_ends():
    transcript = Transcript()
    transcript.stream_delta("Hello", agent="main")
    transcript.stream_delta(", world")

    rows = [row.plain for row in transcript.render(100)]

    assert any("Hello, world" in row for row in rows), rows
    # It is the answer in progress, not a finished entry: the durable item that
    # records the same text must not draw it a second time.
    assert transcript.streaming is not None
    assert transcript.entries == []


def test_finishing_moves_the_answer_into_the_transcript_once():
    transcript = Transcript()
    transcript.stream_delta("Hello")
    finished = transcript.finish_stream()
    assert finished is not None and finished.text == "Hello"
    assert transcript.streaming is None
    assert [entry.text for entry in transcript.entries] == ["Hello"]
    assert transcript.finish_stream() is None


def test_an_empty_stream_draws_nothing():
    transcript = Transcript()
    transcript.stream_delta("   ")
    assert transcript.finish_stream() is None
    assert transcript.entries == []


def test_streamed_text_is_sanitised_like_every_other_entry():
    """Daemon text is never trusted, and a stream is daemon text (TERM-25)."""
    transcript = Transcript()
    transcript.stream_delta("safe\x1b[2Jtext")
    rows = [row.plain for row in transcript.render(100)]
    assert any("safe" in row and "text" in row for row in rows)
    assert not any("\x1b" in row for row in rows)
