"""Design tokens, themes and glyphs for every agt TUI surface.

Every colour the TUI draws comes from a semantic **token** of the active
:class:`Theme`; no other module in ``agt.tui`` names a colour. Tokens resolve
to Rich style strings, so they work in markup (``f"[{p.accent}]x"``), in
``Text(style=...)`` and, through :func:`style`, as :class:`rich.style.Style`
objects for segment-level rendering.

Glyphs live here too: the ``unicode`` set uses only characters present in the
common monospace fonts (DejaVu Sans Mono, Noto Sans Mono, Menlo, Consolas,
Cascadia Mono); the ``ascii`` set uses nothing above U+007F.

The active theme is process-wide. :func:`use_theme` swaps it at runtime and
notifies listeners, so a theme switch needs no restart.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, replace

from rich.color import Color, ColorParseError
from rich.style import Style

__all__ = [
    "ASCII_GLYPHS",
    "BUILTIN_THEMES",
    "GLYPH_ENV",
    "THEME_BACKGROUNDS",
    "TOKENS",
    "UNICODE_GLYPHS",
    "Glyphs",
    "Palette",
    "Theme",
    "ThemeError",
    "available_themes",
    "blend_toward_black",
    "contrast_ratio",
    "current_theme",
    "glyphs",
    "key_arrows",
    "load_theme",
    "on_theme_change",
    "palette",
    "resolve_theme",
    "rich_style",
    "style",
    "terminal_has_truecolor",
    "textual_theme_colors",
    "use_theme",
]


class ThemeError(ValueError):
    """A theme is invalid; the message names the token."""


@dataclass(frozen=True)
class Palette:
    """Semantic colour tokens, each a Rich style string (``"#7aa2f7"``, ``"none"``)."""

    text: str
    muted: str
    subtle: str
    frame: str
    accent: str
    user_bg: str
    success: str
    warning: str
    danger: str
    info: str
    agent: str
    diff_add: str
    diff_del: str
    diff_add_bg: str
    diff_del_bg: str
    #: The brighter band behind a *changed word* in an added/removed line
    #: (REND-08's word-level emphasis).
    diff_add_word_bg: str
    diff_del_word_bg: str
    mode_safe: str
    mode_plan: str
    mode_yolo: str

    def get(self, token: str) -> str:
        """The style string of *token* (``KeyError`` for an unknown token)."""
        values: dict[str, str] = vars(self)
        if token not in values:
            raise KeyError(f"unknown theme token {token!r}")
        return values[token]

    def on(self, token: str) -> str:
        """The token as a background style (``"on #1c1f24"``), or ``"none"``."""
        value = self.get(token)
        return "none" if value in ("", "none", "default") else f"on {value}"


#: Every token name, in declaration order.
TOKENS: tuple[str, ...] = tuple(field.name for field in fields(Palette))


@dataclass(frozen=True)
class Glyphs:
    """Every non-ASCII character the TUI chrome draws."""

    prompt: str
    bullet: str
    elbow: str
    pipe: str
    ok: str
    fail: str
    warn: str
    info: str
    diamond: str
    spinner: tuple[str, ...]
    rule: str
    ellipsis: str
    up: str
    down: str
    left: str
    right: str
    cursor: str
    bar: str
    box: tuple[str, str, str, str, str, str]
    """Corners and edges: top-left, top-right, bottom-left, bottom-right, horizontal, vertical."""
    meter_full: str
    meter_empty: str
    sep: str
    approx: str
    """Marks an approximate value, such as partially reported token usage."""
    folder: str
    """A directory row in a file picker."""
    flower: str = "*"
    """The mark of timed rows (``✻ Worked for 37s``)."""
    minus: str = "-"
    """The sign in a removed-lines count (``+12 −3``)."""
    ring: tuple[str, ...] = ("|", "/", "-", "\\")
    """One turn of the quiet ring spinner that marks compaction."""
    ring_still: str = "o"
    """The ring's resting form: ``reduced_motion``, ``screen_reader``."""
    progress_fill: str = "="
    """A filled cell of a progress bar; ``progress_half`` ends it on a half cell."""
    progress_half: str = "-"
    progress_track: str = "."
    """An empty cell of a progress bar."""

    tool_spinner: tuple[str, ...] = ("|", "/", "-", "\\")
    """One turn of the spinner in front of a tool that is still running."""

    picker_mark: str = ">"
    """Marks the cursor row of a list dialog."""
    effort_mark: str = "o"
    """Marks the level in force on the effort bar (``◉ xHigh effort``)."""
    working_fill: str = "#"
    """A lit cell of the working meter (the marquee that marks a running turn)."""
    working_track: str = "."
    """An unlit cell of the working meter."""
    tool_spinner: tuple[str, ...] = ("|", "/", "-", "\\")
    """One turn of the spinner in front of a tool that is still running."""
    plus: str = "+"
    """Opens a collapsed line (``+ 6 commands``)."""
    mode_go: str = "\u23f5\u23f5"
    """The footer's mode mark while a mode auto-approves (``⏵⏵``)."""
    mode_pause: str = "\u23f8"
    """The footer's mode mark while a mode asks first (``⏸``)."""
    dashed: str = "\u254c"
    """A dashed rule (``╌``): the plan approval dialog fences its plan with it."""
    goal: str = "o"
    """The footer's goal mark (``◎``): a goal is being worked toward (BG-26)."""

    # ── the ``/context`` grid (SESS-12) ─────────────────────────────────────
    # Four cells, one per state: ``⛁`` a used cell, ``⛀`` a partly used one,
    # ``⛶`` free space and ``⛝`` the reserved compaction band. The shapes are
    # Claude Code's own (``cc-parity/captures/tui/28-context-command.txt``),
    # because a user who has read that grid once must be able to read this one.
    context_full: str = "\u26c1"
    """A used cell of the context grid (``⛁``)."""
    context_part: str = "\u26c0"
    """A partly used cell, at the boundary of the used band (``⛀``)."""
    context_free: str = "\u26f6"
    """A free cell of the context grid (``⛶``)."""
    context_buffer: str = "\u26dd"
    """A cell of the reserved compaction band (``⛝``)."""

    # ── reasoning rows (REND-11) ────────────────────────────────────────────
    reason: str = "\u2234"
    """Marks a row of the model's own reasoning (``∴ summary``)."""

    # ── the settings list (CMD-02/CMD-30) ──────────────────────────────────
    search: str = "\u2315"
    """The settings list's search mark (``⌕ Search settings…``), Claude Code's."""
    chevron: str = "\u203a"
    """Marks a row whose value cycles (``auto ›``), Claude Code's own mark."""


UNICODE_GLYPHS = Glyphs(
    prompt="❯",
    bullet="●",
    # Claude Code's result marker is ``⎿`` (U+23BF), not a box-drawing
    # corner: every ``⎿ Read 23 lines`` row in the captures uses it.
    elbow="⎿",
    pipe="│",
    ok="✓",
    fail="✗",
    warn="!",
    info="·",
    diamond="◆",
    spinner=("✿", "❀", "❁", "❃", "✾", "❋", "✽", "❊"),
    rule="─",
    ellipsis="…",
    up="↑",
    down="↓",
    left="←",
    right="→",
    cursor="▌",
    bar="▌",
    box=("╭", "╮", "╰", "╯", "─", "│"),
    meter_full="▰",
    meter_empty="▱",
    sep="·",
    approx="≈",
    folder="▸",
    flower="✻",
    minus="−",
    ring=("◜", "◠", "◝", "◞", "◡", "◟"),
    ring_still="◌",
    progress_fill="━",
    progress_half="╸",
    progress_track="─",
    picker_mark="▪",
    effort_mark="\u25c9",
    working_fill="■",
    working_track="⬝",
    tool_spinner=("\u280b", "\u2819", "\u2839", "\u2838", "\u283c", "\u2834", "\u2826", "\u2827", "\u2807", "\u280f"),
    plus="+",
    mode_go="\u23f5\u23f5",
    mode_pause="\u23f8",
    dashed="\u254c",
    goal="\u25ce",
    context_full="\u26c1",
    context_part="\u26c0",
    context_free="\u26f6",
    context_buffer="\u26dd",
    reason="\u2234",
)

ASCII_GLYPHS = Glyphs(
    prompt=">",
    bullet="*",
    elbow="`",
    pipe="|",
    ok="+",
    fail="x",
    warn="!",
    info="-",
    diamond="*",
    spinner=("|", "/", "-", "\\"),
    rule="-",
    ellipsis="...",
    up="^",
    down="v",
    left="<",
    right=">",
    cursor="_",
    bar="|",
    box=("+", "+", "+", "+", "-", "|"),
    meter_full="#",
    meter_empty=".",
    sep="-",
    approx="~",
    folder=">",
    ring=("|", "/", "-", "\\"),
    ring_still="o",
    progress_fill="=",
    progress_half="-",
    progress_track=".",
    picker_mark=">",
    effort_mark="*",
    working_fill="#",
    working_track=".",
    plus="+",
    mode_go=">>",
    mode_pause="||",
    # Two rows of "=" read as the dashed fence in a terminal that cannot draw
    # "╌"; a single "-" would vanish against the plain rules around it.
    dashed="=",
    # The context grid keeps four *distinct* characters in ASCII too: a grid of
    # "#" and "." alone cannot show the half cell or the reserved band, and the
    # legend beside it would say three different things about the same shape.
    context_full="#",
    context_part="+",
    context_free=".",
    context_buffer="-",
    # "therefore" has no ASCII form, so a reasoning row gets a distinct mark
    # rather than reusing the bullet a tool row already owns.
    reason=":",
    # The settings list: ``⌕`` has no ASCII form and ``›``, so the search mark
    # becomes a slash and a cycle mark an angle bracket.
    search="/",
    chevron=">",
)


@dataclass(frozen=True)
class Theme:
    """A named palette, its syntax-highlighting style and its glyph set."""

    name: str
    palette: Palette
    syntax_theme: str
    glyphs: Glyphs = UNICODE_GLYPHS
    light: bool = False

    def with_glyphs(self, glyph_set: Glyphs) -> Theme:
        return replace(self, glyphs=glyph_set)


_DARK = Palette(
    text="none",
    muted="#8a8f98",
    subtle="#636a75",
    #: The composer frame is the brand yellow.
    frame="yellow",
    accent="#7aa2f7",
    user_bg="#1c1f24",
    success="#9ece6a",
    warning="#e0af68",
    danger="#f7768e",
    info="#7dcfff",
    agent="#bb9af7",
    diff_add="#9ece6a",
    diff_del="#f7768e",
    diff_add_bg="#153a15",
    diff_del_bg="#3a1515",
    diff_add_word_bg="#2b6f2b",
    diff_del_word_bg="#6f2b2b",
    mode_safe="#9ece6a",
    mode_plan="#7dcfff",
    mode_yolo="#f7768e",
)

_LIGHT = Palette(
    text="none",
    muted="#5c6370",
    subtle="#8c939d",
    #: Yellow on white is unreadable; the light theme keeps the hue, darkened.
    frame="#8a6d00",
    accent="#2f5bd3",
    user_bg="#f1f3f5",
    success="#2e7d32",
    warning="#a15c00",
    danger="#c62828",
    info="#00639b",
    agent="#7b3fbf",
    diff_add="#2e7d32",
    diff_del="#c62828",
    diff_add_bg="#e6f4e7",
    diff_del_bg="#fbe9e9",
    diff_add_word_bg="#a8dcab",
    diff_del_word_bg="#f4bcbc",
    mode_safe="#2e7d32",
    mode_plan="#00639b",
    mode_yolo="#c62828",
)

_HIGH_CONTRAST = Palette(
    text="none",
    muted="#d0d0d0",
    subtle="#9a9a9a",
    frame="#ffe066",
    accent="#7fbfff",
    user_bg="#202020",
    success="#7dff7d",
    warning="#ffd75f",
    danger="#ff8080",
    info="#80e0ff",
    agent="#e0a0ff",
    diff_add="#7dff7d",
    diff_del="#ff8080",
    diff_add_bg="#003000",
    diff_del_bg="#400000",
    diff_add_word_bg="#007000",
    diff_del_word_bg="#800000",
    mode_safe="#7dff7d",
    mode_plan="#80e0ff",
    mode_yolo="#ff8080",
)

#: Only the 16 terminal palette colours: inherits the user's terminal scheme.
_ANSI = Palette(
    text="none",
    muted="bright_black",
    subtle="bright_black",
    frame="yellow",
    accent="blue",
    user_bg="none",
    success="green",
    warning="yellow",
    danger="red",
    info="cyan",
    agent="magenta",
    diff_add="green",
    diff_del="red",
    diff_add_bg="none",
    diff_del_bg="none",
    diff_add_word_bg="none",
    diff_del_word_bg="none",
    mode_safe="green",
    mode_plan="cyan",
    mode_yolo="red",
)

#: ``NO_COLOR``: every token removed; bold, dim and reverse still work.
_NO_COLOR = Palette(**dict.fromkeys(TOKENS, "none"))

BUILTIN_THEMES: Mapping[str, Theme] = {
    "dark": Theme("dark", _DARK, "monokai"),
    "light": Theme("light", _LIGHT, "friendly", light=True),
    "high-contrast": Theme("high-contrast", _HIGH_CONTRAST, "native"),
    "ansi": Theme("ansi", _ANSI, "ansi_dark"),
    "no-color": Theme("no-color", _NO_COLOR, "bw"),
}

#: Reference backgrounds the contrast tests measure against.
THEME_BACKGROUNDS: Mapping[str, tuple[int, int, int]] = {
    "dark": (24, 24, 27),
    "light": (255, 255, 255),
    "high-contrast": (0, 0, 0),
}


# ── active theme ──────────────────────────────────────────────────────────────

_current: Theme = BUILTIN_THEMES["dark"]
_listeners: list[Callable[[Theme], None]] = []


def current_theme() -> Theme:
    """The theme every renderer uses right now."""
    return _current


def palette() -> Palette:
    """The active theme's colour tokens."""
    return _current.palette


def glyphs() -> Glyphs:
    """The active theme's glyph set."""
    return _current.glyphs


def key_arrows(text: str) -> str:
    """*text* (a key name such as ``"↑↓"``) with the active glyph set's arrows."""
    g = _current.glyphs
    return text.replace("↑", g.up).replace("↓", g.down).replace("←", g.left).replace("→", g.right)


#: Tokens whose palette value is not an RGB colour, mapped to a concrete one so
#: Rich can still draw them outside Textual (Rich cannot parse a CSS variable).
_TOKEN_FALLBACKS = {
    "dark": {
        "text": "default",
        "muted": "#8a8f98",
        "subtle": "#636a75",
        "frame": "yellow",
        "user_bg": "#1c1f24",
    },
    "light": {
        "text": "default",
        "muted": "#5c6370",
        "subtle": "#8c939d",
        "frame": "#8a6d00",
        "user_bg": "#f1f3f5",
    },
}


def _concrete(token: str) -> str:
    """The token's colour as Rich can parse it (a CSS variable cannot be parsed).

    A name that is not a palette token but *is* a colour is used as it stands, so
    a renderer can pass a colour computed for this frame where it would pass a
    token — the goal mark's breathing blend is the first caller
    (:func:`blend_toward_black`). Anything else still raises, because a mistyped
    token must not silently become the terminal's default colour.
    """
    try:
        value = _current.palette.get(token)
    except KeyError:
        try:
            Color.parse(token)
        except ColorParseError:
            # Not a token and not a colour: still a caller's bug, and still the
            # same error a mistyped token has always raised.
            raise KeyError(f"unknown theme token {token!r}") from None
        return token
    # Explicitly colorless tokens must stay colorless: fallback colors are only
    # for CSS/ANSI tokens that cannot be parsed by Rich.
    if value in ("", "none", "default"):
        return value
    try:
        Color.parse(value)
        return value
    except ColorParseError:
        pass
    fallbacks = _TOKEN_FALLBACKS.get("light" if _current.light else "dark", {})
    return fallbacks.get(token, "default")


def blend_toward_black(token: str, factor: float) -> str:
    """*token*'s colour scaled toward black by *factor* (``1.0`` unchanged).

    The goal mark's breath (BG-26): Claude Code fades the ``◎`` toward the
    background and back, which is a *brightness* change and so cannot be done by
    swapping between palette tokens — no theme has 20 shades of its permission
    colour.

    A token with no RGB is returned unchanged: a named ANSI colour (``magenta``)
    has no triplet without the terminal's own palette, and ``none``
    (``NO_COLOR``) has no colour at all. The caller draws the result either way,
    so those terminals get the static mark they would have got before.
    """
    weight = min(1.0, max(0.0, float(factor)))
    try:
        color = Color.parse(_concrete(token))
    except (ColorParseError, KeyError):
        return token
    if color.triplet is None:
        # A named ANSI colour has no triplet of its own: its value is whatever
        # the terminal's palette says, so there is nothing to scale.
        return token
    red, green, blue = color.get_truecolor()
    return f"#{int(red * weight):02x}{int(green * weight):02x}{int(blue * weight):02x}"


def style(
    token: str,
    *,
    bold: bool = False,
    italic: bool = False,
    strike: bool = False,
    background: str | None = None,
) -> Style:
    """The *token* of the active palette as a :class:`Style` (unknown → error)."""
    value = _concrete(token)
    base = Style.parse(value) if value not in ("", "default", "none") else Style.null()
    if bold:
        base = base + Style(bold=True)
    if italic:
        # Markdown emphasis has no colour of its own, so it is carried by the
        # attribute — which is why these two exist (agt.tui.markdown).
        base = base + Style(italic=True)
    if strike:
        base = base + Style(strike=True)
    if background is not None:
        bg = _concrete(background)
        if bg not in ("", "default", "none"):
            # ``bgcolor``, not ``from_color``: the latter sets the *foreground*,
            # which silently turned every requested background into coloured
            # text (found by the user band's grey tint).
            base = base + Style(bgcolor=Color.parse(bg))
    return base


def rich_style(token: str, *, bold: bool = False) -> str:
    """The token's Rich style string, ready for markup (``f"[{rich_style('muted')}]"``)."""
    value = _current.palette.get(token)
    return f"bold {value}" if bold else value


def use_theme(theme: Theme) -> None:
    """Make *theme* active and notify every listener (no restart needed)."""
    global _current
    _current = theme
    for listener in list(_listeners):
        try:
            listener(theme)
        except Exception:  # a listener must never break a theme switch
            continue


def on_theme_change(listener: Callable[[Theme], None]) -> Callable[[], None]:
    """Call *listener* after each :func:`use_theme`; return an unsubscribe."""
    _listeners.append(listener)

    def unsubscribe() -> None:
        if listener in _listeners:
            _listeners.remove(listener)

    return unsubscribe


# ── theme lookup ──────────────────────────────────────────────────────────────


def available_themes() -> tuple[str, ...]:
    """Built-in theme names, in the order a picker shows them."""
    return tuple(BUILTIN_THEMES)


def load_theme(name: str) -> Theme:
    """A built-in theme by *name*; raises :class:`ThemeError`."""
    theme = BUILTIN_THEMES.get(name)
    if theme is None:
        raise ThemeError(f"unknown theme {name!r}")
    return theme


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    """WCAG contrast ratio between two sRGB colours."""
    a, b = sorted((_relative_luminance(fg), _relative_luminance(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def resolve_theme(
    name: str,
    glyph_setting: str = "auto",
    *,
    env: Mapping[str, str] | None = None,
    screen_reader: bool = False,
) -> tuple[Theme, tuple[str, ...]]:
    """The theme to start with, plus notices for anything that fell back.

    ``NO_COLOR`` (any value) wins over every setting; an unknown name falls
    back to ``dark`` with a notice. The glyph set is ``ascii`` when the setting
    says so, when a screen reader is on, or — for ``auto`` — when the terminal
    cannot show the Unicode set: ``TERM=dumb``, no UTF-8 in the locale chain,
    or ``AGT_TUI_GLYPHS=ascii``. That derivation is the whole point of
    ``auto``: a caller that had to name the set would have to know the terminal
    it is drawing on, which is what the environment already says.
    """
    import os

    environ = os.environ if env is None else env
    notices: list[str] = []
    theme: Theme | None = None
    if "NO_COLOR" in environ:
        theme = BUILTIN_THEMES["no-color"]
    else:
        try:
            theme = load_theme(name)
        except ThemeError as exc:
            notices.append(f"{exc}; using the dark theme")
        if theme is None:
            theme = BUILTIN_THEMES["dark"]
    ascii_glyphs = (
        glyph_setting == "ascii"
        or screen_reader
        or (glyph_setting == "auto" and not terminal_is_unicode(environ))
    )
    # Say so when the terminal forced it rather than the setting: a user who
    # asked for ASCII knows why they see flat marks, and a screen reader has
    # its own reason. Anything else is news.
    if ascii_glyphs and not screen_reader and glyph_setting != "ascii":
        notices.append("terminal is not UTF-8; using the ASCII glyph set")
    return theme.with_glyphs(ASCII_GLYPHS if ascii_glyphs else UNICODE_GLYPHS), tuple(notices)


#: Locale variables that decide whether the terminal can draw the Unicode set.
_LOCALE_VARS = ("LC_ALL", "LC_CTYPE", "LANG")

#: The environment keys that force an ASCII glyph set.
GLYPH_ENV = "AGT_TUI_GLYPHS"


def terminal_is_unicode(env: Mapping[str, str] | None = None) -> bool:
    """Whether the terminal can be expected to draw the Unicode glyph set.

    Three signals, cheapest first: an explicit ``AGT_TUI_GLYPHS=ascii``, a
    ``TERM=dumb`` (a serial console or a pipe pretending to be a terminal), and
    a locale chain with no ``UTF-8``/``utf8`` in it. A UTF-8 locale is the only
    evidence the terminal agrees with the assumption, so its absence — not just
    a contradicting value — is what decides against Unicode.
    """
    import os

    environ = os.environ if env is None else env
    if str(environ.get(GLYPH_ENV, "")).casefold() == "ascii":
        return False
    if str(environ.get("TERM", "")).strip().casefold() == "dumb":
        return False
    for var in _LOCALE_VARS:
        value = str(environ.get(var, "")).casefold()
        if not value:
            continue
        # The first set variable is the one the C library honours.
        return "utf-8" in value or "utf8" in value
    return True


#: Environment keys that promise a 24-bit colour terminal.
_TRUECOLOR_TERMS = ("truecolor", "direct", "24bit")
_TRUECOLOR_COLORTERMS = ("truecolor", "24bit")


def terminal_has_truecolor(env: Mapping[str, str] | None = None) -> bool:
    """Whether the terminal is known to draw 24-bit colour, from the environment.

    Used where no Textual app is at hand — a command that renders a row to
    stdout, a test, a one-off script. The running app asks Textual's own console
    instead (:attr:`agt.tui.state.store.UIState.truecolor`), because Textual has
    already done this detection against the real output stream.

    Absent evidence, this says *yes*: the TUI's default themes are 24-bit RGB
    for every token, so a terminal that does not understand them is already
    degrading on its own, and falsely claiming true colour only costs a fade
    that cannot be seen.
    """
    import os

    environ = os.environ if env is None else env
    if "NO_COLOR" in environ:
        return False
    if str(environ.get("COLORTERM", "")).strip().casefold() in _TRUECOLOR_COLORTERMS:
        return True
    term = str(environ.get("TERM", "")).strip().casefold()
    return any(word in term for word in _TRUECOLOR_TERMS)


def _hex_or(token: str, fallback: str, theme: Theme | None = None) -> str:
    """The token as ``#rrggbb``; no-color and non-RGB tokens use defaults."""
    active = _current if theme is None else theme
    if active.name == "no-color":
        return "ansi_default"
    value = active.palette.get(token)
    try:
        color = Color.parse(value)
    except ColorParseError:
        return fallback
    if color.triplet is None:
        return fallback
    red, green, blue = color.triplet
    return f"#{red:02x}{green:02x}{blue:02x}"


def textual_theme_colors(theme: Theme | None = None) -> dict[str, str]:
    """The active palette as Textual ``Theme`` colours, so CSS and Rich agree.

    Textual styles its widgets from its own theme; deriving it from the same
    palette is what keeps a DataTable header the same accent as a status row.

    ``background``, ``surface`` and ``panel`` are all ``ansi_default``. Textual
    turns CSS ``transparent`` into ``Color(0, 0, 0, a=0)``, and Rich drops the
    alpha when it converts a colour, so ``transparent`` reaches the terminal as
    an **opaque black** ``ESC[48;2;0;0;0m``. ``ansi_default`` is the only value
    that survives the conversion intact (it becomes Rich's ``Color("default")``),
    so it is what makes the frame genuinely see-through: the terminal's own
    background shows through every cell the TUI does not paint.
    """
    active = _current if theme is None else theme
    background = THEME_BACKGROUNDS.get(active.name, (24, 24, 27))
    panel = tuple(min(255, channel + 18) for channel in background)
    clear = "ansi_default"
    return {
        "primary": _hex_or("accent", "#7aa2f7", theme=active),
        "secondary": _hex_or("info", "#7dcfff", theme=active),
        "accent": _hex_or("accent", "#7aa2f7", theme=active),
        "foreground": _hex_or("text", "#c0caf5", theme=active),
        "background": clear,
        "surface": clear,
        # Kept opaque on purpose: a *tint* would blend against a colour Textual
        # resolves itself. Emphasis is drawn with reverse video instead.
        "panel": clear if active.name == "no-color" else "#{:02x}{:02x}{:02x}".format(*panel),
        "success": _hex_or("success", "#9ece6a", theme=active),
        "warning": _hex_or("warning", "#e0af68", theme=active),
        "error": _hex_or("danger", "#f7768e", theme=active),
    }
