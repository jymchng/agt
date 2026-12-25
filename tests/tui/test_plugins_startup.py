"""A plugin that fails while the TUI starts costs its part, not the TUI (docs/plugins/tui-shell.md)."""

from __future__ import annotations

import asyncio

import pytest

from agt.plugins import Plugin, host
from agt.plugins.host import _load_file
from agt.tui import app as module
from agt.tui.app import AgtApp
from agt.tui.components.status_bar import StatusBar
from agt.tui.navigation import PageNavigator
from agt.tui.pages.base import PageBase
from agt.tui.pages.home import HomePage
from agt.tui.runtime_client import TuiRuntimeClient


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run the TUI as ``agt`` does, headless, and quit once *look* has seen it settle."""

    def go(source: str, look=lambda app: None, until=lambda app: True) -> tuple[int, list[AgtApp]]:
        file = tmp_path / "bad.py"
        file.write_text(source)
        loaded = _load_file("bad", file)
        record = Plugin("bad", "test", lambda: loaded, module=loaded)
        assert host.activate(record, {})
        apps: list[AgtApp] = []

        def headless(self, *_args, **_kwargs):
            apps.append(self)
            self.notices = []
            post = self._post_notice
            self._post_notice = lambda severity, message: (self.notices.append(message), post(severity, message))

            async def auto_pilot(_pilot):
                # Not `pilot.pause`: it waits for widgets whose loop has ended.
                for _ in range(200):
                    if not self.looping or (isinstance(self.screen, PageBase) and until(self)):
                        break
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.3)
                if self.looping:
                    look(self)
                    self.exit()

            super(AgtApp, self).run(headless=True, size=(100, 30), auto_pilot=auto_pilot)

        monkeypatch.setattr(AgtApp, "run", headless)
        return module.run_tui("/nonexistent/agt.sock"), apps

    return go


def _said(app) -> str:
    """Every notice so far; without a daemon the page soon has one of its own."""
    return " | ".join(app.notices)


def _named(app) -> bool:
    return "plugin bad failed" in _said(app)


def _component(name: str, base: str, method: str) -> str:
    where, _, cls = base.rpartition(".")
    return (
        f"from {where} import {cls}\n"
        f"class Bad({cls}):\n"
        f"    {method}\n"
        "        raise RuntimeError('no luck')\n"
        "def activate(agt):\n"
        f"    agt.replace_component({name!r}, Bad)\n"
    )


@pytest.mark.parametrize(
    "method",
    [
        "def on_mount(self):",
        "def on_load(self):",
        "def compose(self):",
        "async def _ready(self):",
        "def _apply_theme(self, theme):",
        "def run(self, *args, **kwargs):",
    ],
)
def test_an_app_that_fails_to_start_gives_way_to_agts_own(run, capsys, method):
    seen = []

    def look(app):
        seen.append((type(app), type(app.screen), _said(app)))

    code, _apps = run(_component("tui.app", "agt.tui.app.AgtApp", method), look)
    assert code == 0
    assert [entry[:2] for entry in seen] == [(AgtApp, HomePage)]
    assert "no luck" in " ".join(host.plugins["bad"].errors) and not host.is_active("bad")
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err


def test_an_app_whose_constructor_fails_is_named(run):
    said = []
    code, apps = run(
        _component("tui.app", "agt.tui.app.AgtApp", "def __init__(self, *args, **kwargs):"),
        lambda app: said.append(_said(app)),
        until=_named,
    )
    assert code == 0 and [type(app) for app in apps] == [AgtApp]
    assert "plugin bad failed" in said[0] and "no luck" in said[0]


def test_an_app_whose_css_does_not_parse_gives_way(run, capsys):
    source = (
        "from agt.tui.app import AgtApp\n"
        "class Bad(AgtApp):\n"
        "    CSS = 'Screen { nonsense: }'\n"
        "def activate(agt):\n"
        "    agt.replace_component('tui.app', Bad)\n"
    )
    code, apps = run(source)
    assert code == 0 and type(apps[-1]) is AgtApp
    assert "CSS parsing failed" not in capsys.readouterr().err


def test_an_app_that_fails_while_closing_says_so_in_one_line(run, capsys):
    code, apps = run(_component("tui.app", "agt.tui.app.AgtApp", "def on_unmount(self):"))
    err = capsys.readouterr().err
    assert code == 1 and len(apps) == 1
    assert apps[0]._restored and apps[0].runtime is None, "agt still cleans up after itself"
    assert err.startswith("agt: plugin bad failed: RuntimeError: no luck") and "agt --no-plugins" in err
    assert len(err.splitlines()) == 1


@pytest.mark.parametrize(
    ("name", "base", "method", "own"),
    [
        ("tui.runtime_client", "agt.tui.runtime_client.TuiRuntimeClient", "async def start(self):", "runtime"),
        ("tui.navigator", "agt.tui.navigation.PageNavigator", "async def navigate(self, page, **params):", "navigator"),
        ("tui.navigator", "agt.tui.navigation.PageNavigator", "def __init__(self, *args):", "navigator"),
        ("tui.state", "agt.tui.state.store.UIState", "def __init__(self):", "state"),
        ("tui.status_bar", "agt.tui.components.status_bar.StatusBar", "def __init__(self, *args):", None),
        ("tui.status_bar", "agt.tui.components.status_bar.StatusBar", "def on_mount(self):", None),
        ("tui.status_bar", "agt.tui.components.status_bar.StatusBar", "def compose(self):", None),
    ],
)
def test_a_part_of_the_first_page_gives_way_to_agts_own(run, name, base, method, own):
    seen = []

    def look(app):
        parts = [getattr(app, own)] if own else app.screen.query(StatusBar)
        seen.append((type(app.screen), [type(part).__name__ for part in parts], _said(app)))

    code, apps = run(_component(name, base, method), look, until=_named)
    assert code == 0 and len(apps) == 1
    [(page, part, said)] = seen
    assert page is HomePage and part == [base.rpartition(".")[2]]
    assert "plugin bad failed" in said and "no luck" in said


@pytest.mark.parametrize("method", ["def __init__(self, *args):", "def on_mount(self):", "def compose(self):"])
def test_a_first_page_that_fails_gives_way_to_agts_own(run, method):
    source = _component("x", "agt.tui.pages.home.HomePage", method).replace(
        "agt.replace_component('x', Bad)", "agt.registry('tui.pages').add('home', Bad)"
    )
    seen = []
    code, _apps = run(source, lambda app: seen.append((type(app.screen), _said(app))), until=_named)
    assert code == 0 and seen[0][0] is HomePage
    assert "plugin bad failed" in seen[0][1] and "no luck" in seen[0][1]


def test_a_component_whose_css_does_not_parse_does_not_end_the_tui(run):
    source = (
        "from agt.tui.components.status_bar import StatusBar\n"
        "class Bad(StatusBar):\n"
        "    DEFAULT_CSS = 'Bad { nonsense: }'\n"
        "def activate(agt):\n"
        "    agt.replace_component('tui.status_bar', Bad)\n"
    )
    seen = []
    code, _apps = run(source, lambda app: seen.append((type(app.screen), _said(app))), until=_named)
    assert code == 0 and seen[0][0] is HomePage and "plugin bad failed" in seen[0][1]


def test_a_failure_of_agts_own_is_reported_as_before(run, monkeypatch, capsys):
    """Same traceback on stderr, same exit code, with an innocent plugin loaded."""

    def broken(self):
        raise RuntimeError("agt's fault")

    monkeypatch.setattr(PageNavigator, "__init__", lambda self, *_args: broken(self))
    code, apps = run("def activate(agt):\n    pass\n")
    err = capsys.readouterr().err
    assert code == 0 and len(apps) == 1 and host.is_active("bad")
    assert "Traceback" in err and "agt's fault" in err and "--no-plugins" not in err


def test_the_runtime_client_is_agts_again(run):
    seen = []
    run(
        _component("tui.runtime_client", "agt.tui.runtime_client.TuiRuntimeClient", "async def start(self):"),
        lambda app: seen.append(type(app.runtime)),
    )
    assert seen == [TuiRuntimeClient]
