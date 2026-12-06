"""Spell check (COMP-25): the system checker, and doing nothing without one.

The important property is the negative one. Claude Code's checker is external
and off by default, so a machine with no checker must underline nothing rather
than guess — and a checker that hangs, crashes or writes nonsense must not take
a keystroke down with it. Both of those are tested here against a fake checker
script, because the container has none of the three real ones installed.
"""

from __future__ import annotations

import sys

import pytest

from agt.tui import spellcheck
from agt.tui.spellcheck import (
    CHECKERS,
    checker_available,
    find_checker,
    misspellings,
    underline_spans,
    words_in,
)


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Each test starts with an empty word cache, so a fake is really consulted."""
    spellcheck._is_misspelled.cache_clear()
    yield
    spellcheck._is_misspelled.cache_clear()


def _fake_checker(tmp_path, body: str):
    """A stand-in checker that speaks ispell's pipe protocol."""
    script = tmp_path / "aspell"
    script.write_text(f"#!{sys.executable}\nimport sys\n{body}\n")
    script.chmod(0o755)
    return script


def _install(monkeypatch, path):
    monkeypatch.setattr(spellcheck.shutil, "which", lambda name: str(path) if name == "aspell" else None)


# ── the words ───────────────────────────────────────────────────────────────


def test_words_are_reported_with_their_offsets() -> None:
    words = words_in("recieve the parcel")
    assert [(w.word, w.start, w.end) for w in words] == [
        ("recieve", 0, 7),
        ("the", 8, 11),
        ("parcel", 12, 18),
    ]


def test_an_apostrophe_stays_inside_its_word() -> None:
    """``dont`` is a misspelling; ``don't`` is not, and splitting it would ask twice."""
    assert [w.word for w in words_in("don't stop")] == ["don't", "stop"]


def test_a_hyphenated_word_is_one_candidate() -> None:
    assert [w.word for w in words_in("a well-known bug")] == ["well-known", "bug"]


def test_a_single_letter_is_not_a_candidate() -> None:
    """Asking a dictionary about ``a`` costs a round trip for an answer of no."""
    assert [w.word for w in words_in("a b c")] == []


def test_a_number_is_not_a_candidate() -> None:
    assert [w.word for w in words_in("run 12 times")] == ["run", "times"]


def test_an_empty_draft_has_no_candidates() -> None:
    assert words_in("") == []


def test_punctuation_is_not_part_of_a_word() -> None:
    assert [w.word for w in words_in("hello, world!")] == ["hello", "world"]


# ── no checker ──────────────────────────────────────────────────────────────


def test_no_checker_means_no_underline(monkeypatch) -> None:
    """The honest answer on a machine that cannot check: don't guess."""
    monkeypatch.setattr(spellcheck.shutil, "which", lambda name: None)
    assert checker_available() is False
    assert find_checker() is None
    assert misspellings("recieve teh wrods") == []
    assert underline_spans("recieve") == []


def test_the_checkers_are_tried_in_a_fixed_order(monkeypatch) -> None:
    """aspell, hunspell, ispell — so two machines with different installs agree."""
    assert CHECKERS == ("aspell", "hunspell", "ispell")
    seen: list[str] = []

    def fake_which(name):
        seen.append(name)
        return "/usr/bin/hunspell" if name == "hunspell" else None

    monkeypatch.setattr(spellcheck.shutil, "which", fake_which)
    assert find_checker() == "/usr/bin/hunspell"
    assert seen == ["aspell", "hunspell"]


# ── a real checker, faked ───────────────────────────────────────────────────


def test_a_rejected_word_is_underlined(monkeypatch, tmp_path) -> None:
    checker = _fake_checker(
        tmp_path,
        'bad = {"recieve"}\n'
        'for line in sys.stdin.read().split():\n'
        '    print("& " + line if line in bad else "*")\n',
    )
    _install(monkeypatch, checker)
    assert [w.word for w in misspellings("recieve the parcel")] == ["recieve"]


def test_the_spans_are_what_a_renderer_underlines(monkeypatch, tmp_path) -> None:
    checker = _fake_checker(
        tmp_path,
        'bad = {"teh"}\n'
        'for line in sys.stdin.read().split():\n'
        '    print("# " + line if line in bad else "*")\n',
    )
    _install(monkeypatch, checker)
    assert underline_spans("the teh end") == [(4, 7)]


def test_a_word_without_suggestions_still_counts(monkeypatch, tmp_path) -> None:
    """``#`` is a misspelling the checker has no suggestion for — still wrong."""
    checker = _fake_checker(tmp_path, 'print("#")\n')
    _install(monkeypatch, checker)
    assert [w.word for w in misspellings("zzzz")] == ["zzzz"]


def test_the_same_word_is_only_asked_once(monkeypatch, tmp_path) -> None:
    """A cache, because a lookup per keystroke would make typing feel broken."""
    counter = tmp_path / "calls"
    checker = _fake_checker(
        tmp_path,
        f'open({str(counter)!r}, "a").write("x")\nprint("*")\n',
    )
    _install(monkeypatch, checker)
    misspellings("the the the the")
    assert counter.read_text() == "x"


def test_a_checker_that_crashes_underlines_nothing(monkeypatch, tmp_path) -> None:
    """A broken checker must not take a keystroke down with it."""
    checker = _fake_checker(tmp_path, "raise SystemExit(3)\n")
    _install(monkeypatch, checker)
    assert misspellings("recieve") == []


def test_a_checker_that_hangs_underlines_nothing(monkeypatch, tmp_path) -> None:
    """A hung checker cannot freeze typing: a timeout answers "no underline"."""
    checker = _fake_checker(tmp_path, "import time\ntime.sleep(30)\n")
    _install(monkeypatch, checker)
    monkeypatch.setattr(spellcheck, "TIMEOUT_SECONDS", 0.2)
    assert misspellings("recieve") == []


def test_a_checker_that_says_nothing_underlines_nothing(monkeypatch, tmp_path) -> None:
    checker = _fake_checker(tmp_path, "pass\n")
    _install(monkeypatch, checker)
    assert misspellings("recieve") == []


def test_the_checker_is_told_which_language_dictionary_to_use(monkeypatch, tmp_path) -> None:
    """ispell-family tools fall back to their build-time default without LANG."""
    envs = tmp_path / "env"
    checker = _fake_checker(
        tmp_path,
        f'import os\nopen({str(envs)!r}, "w").write(os.environ.get("LANG", ""))\nprint("*")\n',
    )
    _install(monkeypatch, checker)
    monkeypatch.delenv("LANG", raising=False)
    misspellings("word")
    assert envs.read_text().strip()


# ── the composer's switch ───────────────────────────────────────────────────


async def _composer(app, pilot):
    """The session page's composer, mounted: ``misspelled`` reads ``self.text``."""
    await app.navigator.navigate("session")
    for _ in range(12):
        await pilot.pause()
    return app.screen.composer


async def test_the_composer_underlines_nothing_until_it_is_asked_to(tui_app) -> None:
    """Off by default, as in the reference: no subprocess until the user opts in."""
    app, pilot = tui_app
    composer = await _composer(app, pilot)
    assert composer.spell_check is False
    assert composer.misspelled() == []


async def test_the_composer_uses_the_checker_it_was_given(tui_app, monkeypatch, tmp_path) -> None:
    checker = _fake_checker(
        tmp_path,
        'bad = {"recieve"}\n'
        'for line in sys.stdin.read().split():\n'
        '    print("& " + line if line in bad else "*")\n',
    )
    seen: list[str] = []
    monkeypatch.setattr(
        spellcheck.shutil,
        "which",
        lambda name: seen.append(name) or (str(checker) if name == "my-checker" else None),
    )

    app, pilot = tui_app
    composer = await _composer(app, pilot)
    composer.spell_check = True
    composer.checker = "my-checker"
    composer.set_text("recieve the parcel")
    assert composer.misspelled() == [(0, 7)]
    assert seen == ["my-checker"]


async def test_a_named_checker_that_is_not_installed_changes_nothing(tui_app, monkeypatch) -> None:
    """Silently using a different dictionary would override the user's choice."""
    monkeypatch.setattr(spellcheck.shutil, "which", lambda name: None)

    app, pilot = tui_app
    composer = await _composer(app, pilot)
    composer.spell_check = True
    composer.checker = "not-installed"
    composer.set_text("recieve")
    assert composer.misspelled() == []
