"""A streamed turn must not repaint more than the frame cap allows (ARCH-10).

Streaming is only smooth if the *paint* rate is bounded: a fast model emits
hundreds of tokens a second, and repainting the transcript on every one spends
the frame budget on work no reader can see. The text is still all there — the
deltas accumulate immediately; only the repaint is coalesced.
"""

from __future__ import annotations

from agt.tui.pages.session import STREAM_PAINT_SECONDS


def test_the_cap_is_a_real_frame_rate() -> None:
    """30fps: above what a reader perceives, far below what a socket delivers."""
    assert 1 / 60 <= STREAM_PAINT_SECONDS <= 1 / 20


class _Recorder:
    """Stands in for SessionPage's paint path without building a Textual app."""

    def __init__(self) -> None:
        import time

        self.paints = 0
        self.now = time.monotonic()
        self.queued: list[float] = []

    def paint(self) -> None:
        self.paints += 1


def _page():
    """A SessionPage with its client and widgets stubbed out."""
    from agt.tui.pages.session import SessionPage

    class _App:
        state = type("S", (), {"runtime_status": {}, "connected": True})()

        def run_worker(self, *_a, **_k):
            return None

    page = SessionPage(_App(), {"session_id": "session_1"})
    page._redraw_transcript = lambda: None  # type: ignore[method-assign]
    page._transcript.stream_delta = lambda *a, **k: None  # type: ignore[method-assign]
    return page


def test_deltas_inside_one_window_paint_once(monkeypatch) -> None:
    import time

    page = _page()
    paints: list[float] = []
    page._redraw_transcript = lambda: paints.append(time.monotonic())  # type: ignore[method-assign]
    page._stream_paint_timer = None
    planted: list = []
    page.set_timer = lambda delay, cb: planted.append(cb) or object()  # type: ignore[method-assign]
    page._last_stream_paint = 0.0

    envelope = {
        "event_type": "turn.delta",
        "session_id": "session_1",
        "payload": {"kind": "text", "text": "tok"},
    }
    monkeypatch.setattr(time, "monotonic", lambda: 100.0)
    for _ in range(50):
        page._absorb_stream(envelope)

    # The first delta paints immediately (the window had long expired); the
    # other 49 join the queued paint instead of repainting 49 more times.
    assert len(paints) == 1, paints
    assert len(planted) == 1, "exactly one paint queued for the end of the window"

    # Closing the window paints the accumulated text once.
    planted[0]()
    assert len(paints) == 2


def test_the_text_is_never_dropped_only_the_paint_bounded(monkeypatch) -> None:
    import time

    page = _page()
    seen: list[str] = []
    page._transcript.stream_delta = (  # type: ignore[method-assign]
        lambda text, **kw: seen.append(text)
    )
    page._redraw_transcript = lambda: None  # type: ignore[method-assign]
    page.set_timer = lambda delay, cb: object()  # type: ignore[method-assign]
    page._stream_paint_timer = None
    monkeypatch.setattr(time, "monotonic", lambda: 100.0)
    envelope = {
        "event_type": "turn.delta",
        "session_id": "session_1",
        "payload": {"kind": "text", "text": "x"},
    }
    for _ in range(20):
        page._absorb_stream(envelope)
    assert seen == ["x"] * 20, "every delta reaches the transcript, painted or not"
