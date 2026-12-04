#!/usr/bin/env python3
"""Capture the OpenCode TUI into ``.references/`` as text and PNG screenshots.

The TUI parity work needs a visual target, not a memory of one. This script
drives a real ``opencode`` in a detached tmux pane, captures each screen with
``tmux capture-pane`` (ANSI included), and renders it to a PNG with the same
colours and cell grid the terminal showed.

Every screen starts from a fresh OpenCode process in a never-used project
directory on purpose: OpenCode keeps per-project tabs in its shared server and
paints lists over the current page, so reusing a session leaves the previous
screen's text bleeding through the next capture.

Usage::

    python scripts/capture_references.py            # all scenarios
    python scripts/capture_references.py home help  # just these

Requires ``tmux``, ``opencode`` on ``PATH`` (or ``$OPENCODE_BIN``), Pillow and
fontTools. The font paths default to Debian's DejaVu/FreeMono; override with
``$CAPTURE_FONT`` and ``$CAPTURE_FALLBACK_FONT``.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / ".references"
# OpenCode keeps per-project tabs in its shared server, so every screen gets a
# never-seen-before directory (the run tag keeps one regeneration consistent).
RUN_TAG = os.environ.get("CAPTURE_TAG") or f"{os.getpid() & 0xFFFF:04x}"
WORKROOT = Path(f"/tmp/agt-ref-{RUN_TAG}")
SESSION = "agt-reference"

COLS, ROWS = 110, 34
FONT_PATH = os.environ.get("CAPTURE_FONT", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
FALLBACK_FONT_PATH = os.environ.get(
    "CAPTURE_FALLBACK_FONT", "/usr/share/fonts/truetype/freefont/FreeMono.ttf"
)
FONT_SIZE = 16
LINE_HEIGHT = 20
PAD = 12
DEFAULT_FG = (255, 255, 255)
DEFAULT_BG = (8, 8, 8)

SGR = re.compile(r"\x1b\[([0-9;]*)m")
OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")

# Glyphs a terminal draws as graphics rather than type. Render them as boxes so
# the composer's ``╹▀▀▀`` edge and the working meter do not depend on a font
# happening to carry the block.
BLOCKS = {
    "▀": (0.0, 0.0, 1.0, 0.5),
    "▁": (0.0, 0.875, 1.0, 1.0),
    "▂": (0.0, 0.75, 1.0, 1.0),
    "▃": (0.0, 0.625, 1.0, 1.0),
    "▄": (0.0, 0.5, 1.0, 1.0),
    "▅": (0.0, 0.375, 1.0, 1.0),
    "▆": (0.0, 0.25, 1.0, 1.0),
    "▇": (0.0, 0.125, 1.0, 1.0),
    "█": (0.0, 0.0, 1.0, 1.0),
    "▉": (0.0, 0.0, 0.875, 1.0),
    "▊": (0.0, 0.0, 0.75, 1.0),
    "▋": (0.0, 0.0, 0.625, 1.0),
    "▌": (0.0, 0.0, 0.5, 1.0),
    "▍": (0.0, 0.0, 0.375, 1.0),
    "▎": (0.0, 0.0, 0.25, 1.0),
    "▏": (0.0, 0.0, 0.125, 1.0),
    "▐": (0.5, 0.0, 1.0, 1.0),
    "▕": (0.875, 0.0, 1.0, 1.0),
    "▔": (0.0, 0.0, 1.0, 0.125),
    "▖": (0.0, 0.5, 0.5, 1.0),
    "▗": (0.5, 0.5, 1.0, 1.0),
    "▘": (0.0, 0.0, 0.5, 0.5),
    "▙": (0.0, 0.0, 0.5, 1.0),
    "▚": (0.0, 0.0, 0.5, 0.5),
    "▛": (0.0, 0.0, 1.0, 0.5),
    "▜": (0.0, 0.0, 1.0, 0.5),
    "▝": (0.5, 0.0, 1.0, 0.5),
    "▞": (0.5, 0.0, 1.0, 0.5),
    "▟": (0.5, 0.0, 1.0, 1.0),
}

XTERM256 = [
    (0, 0, 0),
    (128, 0, 0),
    (0, 128, 0),
    (128, 128, 0),
    (0, 0, 128),
    (128, 0, 128),
    (0, 128, 128),
    (192, 192, 192),
    (128, 128, 128),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (0, 0, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
]


def xterm256(index: int) -> tuple[int, int, int]:
    if index < 16:
        return XTERM256[index]
    if index < 232:
        index -= 16
        levels = [0, 95, 135, 175, 215, 255]
        return (levels[index // 36], levels[(index // 6) % 6], levels[index % 6])
    level = 8 + (index - 232) * 10
    return (level, level, level)


def char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def parse(text: str) -> list[list[tuple[str, tuple[int, int, int], tuple[int, int, int]]]]:
    """Turn an ANSI stream into rows of ``(char, fg, bg)`` cells."""
    rows: list[list[tuple[str, tuple[int, int, int], tuple[int, int, int]]]] = []
    fg: tuple[int, int, int] = DEFAULT_FG
    bg: tuple[int, int, int] = DEFAULT_BG
    for raw_line in text.split("\n"):
        raw_line = OSC.sub("", raw_line)
        row: list[tuple[str, tuple[int, int, int], tuple[int, int, int]]] = []
        last = 0
        for match in SGR.finditer(raw_line):
            for ch in raw_line[last : match.start()]:
                if ch.isprintable() or ch == " ":
                    row.append((ch, fg, bg))
            last = match.end()
            params = [int(p) if p else 0 for p in match.group(1).split(";")]
            i = 0
            while i < len(params):
                p = params[i]
                if p == 0:
                    fg, bg = DEFAULT_FG, DEFAULT_BG
                elif p == 39:
                    fg = DEFAULT_FG
                elif p == 49:
                    bg = DEFAULT_BG
                elif p in (38, 48) and i + 1 < len(params):
                    if params[i + 1] == 2 and i + 4 < len(params):
                        colour = tuple(params[i + 2 : i + 5])
                        i += 4
                    elif params[i + 1] == 5 and i + 2 < len(params):
                        colour = xterm256(params[i + 2])
                        i += 2
                    else:
                        colour = DEFAULT_FG
                    if p == 38:
                        fg = colour  # type: ignore[assignment]
                    else:
                        bg = colour  # type: ignore[assignment]
                elif 30 <= p <= 37:
                    fg = xterm256(p - 30)
                elif 40 <= p <= 47:
                    bg = xterm256(p - 40)
                elif 90 <= p <= 97:
                    fg = xterm256(p - 90 + 8)
                elif 100 <= p <= 107:
                    bg = xterm256(p - 100 + 8)
                i += 1
        for ch in raw_line[last:]:
            if ch.isprintable() or ch == " ":
                row.append((ch, fg, bg))
        rows.append(row)
    return rows


def _font_coverage(path: str) -> set[int]:
    from fontTools.ttLib import TTFont

    covered: set[int] = set()
    for table in TTFont(path)["cmap"].tables:
        covered.update(table.cmap)
    return covered


def render(ansi: str, out: Path) -> tuple[int, int]:
    rows = parse(ansi.rstrip("\n"))
    font = ImageFont.truetype(FONT_PATH, FONT_SIZE)
    fallback = ImageFont.truetype(FALLBACK_FONT_PATH, FONT_SIZE)
    covered = _font_coverage(FONT_PATH)
    cell_w = max(8, round(font.getlength("M")))
    cols = max(COLS, max((sum(max(1, char_width(c[0])) for c in row) for row in rows), default=0))
    img = Image.new("RGB", (cols * cell_w + PAD * 2, len(rows) * LINE_HEIGHT + PAD * 2), DEFAULT_BG)
    draw = ImageDraw.Draw(img)
    for y, row in enumerate(rows):
        x = 0
        for ch, fg, bg in row:
            w = char_width(ch)
            if w == 0:
                continue
            px = PAD + x * cell_w
            py = PAD + y * LINE_HEIGHT
            if bg != DEFAULT_BG:
                draw.rectangle([px, py, px + w * cell_w - 1, py + LINE_HEIGHT - 1], fill=bg)
            block = BLOCKS.get(ch)
            if block is not None:
                left, top, right, bottom = block
                draw.rectangle(
                    [
                        px + left * cell_w,
                        py + top * LINE_HEIGHT,
                        px + right * cell_w - 1,
                        py + bottom * LINE_HEIGHT - 1,
                    ],
                    fill=fg,
                )
            else:
                # DejaVu has no braille or dotted-circle glyphs; FreeMono does.
                active = font if ord(ch) in covered else fallback
                draw.text((px, py), ch, font=active, fill=fg)
            x += w
    img.save(out)
    return img.size


def tmux(*args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["tmux", *args], check=check, capture_output=True)


def send_literal(text: str) -> None:
    tmux("send-keys", "-t", SESSION, "-l", text)


def press(key: str) -> None:
    tmux("send-keys", "-t", SESSION, key)


def pane_text() -> str:
    result = tmux("capture-pane", "-t", SESSION, "-p", check=False)
    return result.stdout.decode("utf-8", "replace")


def pane_ansi() -> str:
    result = tmux("capture-pane", "-t", SESSION, "-p", "-e", check=False)
    return result.stdout.decode("utf-8", "replace")


def session_alive() -> bool:
    return tmux("has-session", "-t", SESSION, check=False).returncode == 0


def stop() -> None:
    tmux("kill-session", "-t", SESSION, check=False)


def wait_for(predicate, timeout: float, interval: float = 0.25) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate(pane_text()):
            return True
        time.sleep(interval)
    return False


def start(name: str) -> Path:
    stop()
    binary = os.environ.get("OPENCODE_BIN", "opencode")
    # A never-seen-before project directory gives a clean home screen: OpenCode
    # keeps per-project tabs in its shared server, so reusing a path restores
    # the last scenario's tabs. Retry if the launcher hands off and exits.
    for attempt in range(4):
        workdir = WORKROOT / (name if attempt == 0 else f"{name}-{attempt}")
        if workdir.exists():
            shutil.rmtree(workdir)
        workdir.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=workdir, check=True)
        tmux(
            "new-session",
            "-d",
            "-s",
            SESSION,
            "-x",
            str(COLS),
            "-y",
            str(ROWS),
            f"cd {shlex.quote(str(workdir))} && OPENCODE_DISABLE_AUTOUPDATE=1 {binary}",
        )
        # OpenCode occasionally hands the TUI to its background service and the
        # launching shell exits, taking the tmux session with it.
        for _ in range(8):
            time.sleep(0.5)
            if not session_alive():
                break
        if not session_alive():
            continue
        # The home shell paints before the provider/model list has loaded; keys
        # are dropped until the app is warm, so wait for the model row.
        if wait_for(
            lambda text: (
                "Ask anything" in text and ("Build ·" in text or "Plan ·" in text or "Safe ·" in text)
            ),
            45,
        ):
            time.sleep(6.0)
            return workdir
        stop()
    raise RuntimeError(f"could not start opencode for {name!r}")


@dataclass
class Scenario:
    name: str
    actions: list[tuple] = field(default_factory=list)
    settle: float = 1.0


def submit() -> None:
    """Press Enter, retrying once if the prompt did not start a turn.

    OpenCode occasionally drops the Enter that follows a burst of typed text
    while the page is still settling; the composer keeps the text, so a second
    Enter is safe. While a turn runs the composer is disabled, so the retry
    cannot double-send.
    """
    press("Enter")
    time.sleep(0.9)
    if "esc interrupt" not in pane_text():
        press("Enter")
        time.sleep(0.6)


def open_palette() -> bool:
    """Ctrl-P, retried until the palette paints (the first key can be dropped)."""
    for _ in range(4):
        press("C-p")
        time.sleep(0.8)
        if "Search commands" in pane_text():
            return True
    return False


def open_leader(key: str, expected: str) -> bool:
    """Open a ``ctrl+x`` list, retrying until its title is on screen."""
    for _ in range(4):
        press("C-x")
        time.sleep(0.3)
        press(key)
        time.sleep(0.9)
        if expected in pane_text():
            return True
    return False


def run_scenario(scenario: Scenario) -> Path:
    start(scenario.name)
    for action in scenario.actions:
        kind, *rest = action
        if kind == "type":
            send_literal(rest[0])
        elif kind == "key":
            press(rest[0])
        elif kind == "sleep":
            time.sleep(rest[0])
        elif kind == "submit":
            submit()
        elif kind == "wait-working":
            wait_for(lambda text: "esc interrupt" in text, 10)
            # The 8-cell meter is a marquee; wait for a frame with several
            # cells lit so the reference shows the meter, not just one cell.
            wait_for(lambda text: "██" in text, 6)
        elif kind == "wait-idle":
            wait_for(lambda text: "esc interrupt" not in text and "tok/s" in text, 45)
        elif kind == "palette":
            open_palette()
        elif kind == "leader":
            open_leader(rest[0], rest[1])
        else:  # pragma: no cover - defensive
            raise ValueError(f"unknown action {kind}")
        time.sleep(0.4)
    time.sleep(scenario.settle)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / f"opencode-{scenario.name}.txt").write_text(pane_text(), encoding="utf-8")
    out = OUT_DIR / f"opencode-{scenario.name}.png"
    size = render(pane_ansi(), out)
    stop()
    print(f"  opencode-{scenario.name}.png  {size[0]}x{size[1]}")
    return out


CHAT_PROMPT = "Run `sleep 8` in bash, then tell me it is done."

SCENARIOS = [
    Scenario("home"),
    Scenario("slash-menu", [("type", "/")], settle=0.8),
    Scenario("command-palette", [("palette",)], settle=0.8),
    # Direct bindings keep the capture independent of slash-menu/Enter timing.
    Scenario("models", [("leader", "m", "Search models")], settle=0.8),
    Scenario(
        "themes",
        [("palette",), ("type", "theme"), ("key", "Enter")],
        settle=1.0,
    ),
    Scenario(
        "sessions",
        [
            ("type", CHAT_PROMPT),
            ("submit",),
            ("wait-idle",),
            ("leader", "l", "Search sessions"),
        ],
        settle=1.0,
    ),
    Scenario("status", [("leader", "s", "Status")], settle=0.8),
    Scenario(
        "help",
        [("palette",), ("type", "help"), ("key", "Enter")],
        settle=0.8,
    ),
    Scenario(
        "running",
        [("type", CHAT_PROMPT), ("submit",), ("wait-working",)],
        settle=0.5,
    ),
    Scenario(
        "conversation",
        [("type", CHAT_PROMPT), ("submit",), ("wait-idle",)],
        settle=1.0,
    ),
]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screens", nargs="*", help="scenario names (default: all)")
    args = parser.parse_args(argv)
    wanted = set(args.screens)
    scenarios = [s for s in SCENARIOS if not wanted or s.name in wanted]
    if wanted - {s.name for s in scenarios}:
        parser.error(f"unknown screens: {sorted(wanted - {s.name for s in scenarios})}")
    print(f"capturing {len(scenarios)} screen(s) at {COLS}x{ROWS} -> {OUT_DIR}")
    for scenario in scenarios:
        run_scenario(scenario)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
