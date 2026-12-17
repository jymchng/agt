"""A11Y-04: visible state and emphasis must survive a monochrome terminal."""

from __future__ import annotations

from io import StringIO

import pytest
from rich.console import Console

from agt.tui.theme import (
    BUILTIN_THEMES,
    TOKENS,
    current_theme,
    style,
    textual_theme_colors,
    use_theme,
)


@pytest.fixture(autouse=True)
def _restore_theme():
    before = current_theme()
    yield
    use_theme(before)


def test_no_color_removes_color_from_every_rich_token_but_keeps_emphasis() -> None:
    use_theme(BUILTIN_THEMES["no-color"])

    for token in TOKENS:
        resolved = style(token)
        assert resolved.color is None, token
        assert resolved.bgcolor is None, token

    assert style("danger", bold=True).bold is True


def test_no_color_textual_theme_uses_terminal_defaults() -> None:
    # The explicit theme must win even when the process-wide theme is colored.
    use_theme(BUILTIN_THEMES["dark"])
    colors = textual_theme_colors(BUILTIN_THEMES["no-color"])

    assert set(colors.values()) == {"ansi_default"}


@pytest.mark.parametrize(
    ("severity", "marker", "title"),
    [
        ("error", "✗", "permission denied"),
        ("warning", "!", "approval needed"),
        ("info", "·", "session ready"),
        ("success", "✓", "task completed"),
    ],
)
def test_notice_status_renders_without_color_and_keeps_its_glyph_and_bold(
    severity: str, marker: str, title: str
) -> None:
    from agt.tui.notice import Notice

    use_theme(BUILTIN_THEMES["no-color"])
    rendered = Notice(severity, title).render()
    output = StringIO()
    Console(file=output, force_terminal=True, color_system="truecolor", width=80).print(
        rendered, end=""
    )

    assert rendered.plain == f" {marker} {title}"
    assert any(span.style.bold for span in rendered.spans)
    assert "\x1b[1m" in output.getvalue()
    assert "\x1b[38;" not in output.getvalue()
    assert "\x1b[48;" not in output.getvalue()


def test_failed_agent_status_keeps_its_word_and_glyph_without_color() -> None:
    from agt.tui.components.agent_tree import agent_label

    use_theme(BUILTIN_THEMES["no-color"])
    rendered = agent_label({"name": "worker", "role": "child", "status": "failed"})

    assert "✗" in rendered.plain
    assert "failed" in rendered.plain
    assert all(span.style.color is None for span in rendered.spans)
