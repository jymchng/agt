"""The plugin kernel: layering, points, patching, lifecycle (docs/plugins.md)."""

from __future__ import annotations

import asyncio
import inspect
import itertools
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from agt import cli
from agt.plugins import NONE, PatchError, PluginVeto, build, host, patcher, points, registry
from agt.plugins.registry import Registry


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


@pytest.fixture
def user_dir():
    from agt.config.paths import config_file_path

    directory = config_file_path().parent / "plugins"
    directory.mkdir(parents=True)
    return directory


# ── registries ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("order", list(itertools.permutations(range(4))))
def test_layers_unload_in_any_order_and_restore_the_base(order):
    table = Registry("t", {"a": 1, "b": 2})
    undo = [
        table.add("p1", "a", 10),
        table.wrap("p2", "a", lambda value: value + 1),
        table.remove("p3", "b"),
        table.add("p4", "c", 3),
    ]
    assert dict(table) == {"a": 11, "c": 3}
    for index in order:
        undo[index]()
        undo[index]()  # undoing twice is harmless
    assert dict(table) == {"a": 1, "b": 2}


def test_priority_decides_over_load_order():
    table = Registry("t", {"a": 0})
    table.add("late-but-low", "a", 1, priority=5)
    table.add("last", "a", 2)
    assert table["a"] == 1
    assert table.owners("a") == ["agt", "last", "late-but-low"]


def test_a_plugin_may_name_a_table_before_its_module_defines_it(plugin):
    plugin(lambda api: api.registry("test.early").wrap("x", lambda value: value * 2))
    assert dict(registry("test.early")) == {}
    assert dict(registry("test.early", {"x": 21})) == {"x": 42}


def test_a_failing_wrap_is_reported_and_leaves_the_entry_as_it_was(plugin):
    table = registry("test.wrap", {"a": 1, "b": 2})
    record = plugin(lambda api: api.registry("test.wrap").wrap("a", lambda value: 1 / 0))
    assert dict(table) == {"a": 1, "b": 2}
    assert table["a"] == 1
    assert len(record.errors) == 1  # once, not on every read


def test_a_table_says_what_is_layered_and_what_is_agts_own():
    table = Registry("t", {"a": 1})
    assert not table.layered() and not table.layered("a")
    undo = [table.add("p", "a", 2), table.remove("p", "gone"), table.add("p", "b", 3)]
    assert table.layered() and all(map(table.layered, ("a", "b", "gone"))) and not table.layered("c")
    assert (table.own("a"), table.own("b"), table.own("b", 0)) == (1, None, 0)
    for step in undo:
        step()
    assert not table.layered() and table["a"] == 1


def test_a_wrapped_entry_keeps_its_identity_while_the_table_changes():
    table = Registry("t", {"a": object()})
    table.wrap("p", "a", lambda value: [value])
    first = table["a"]
    table.add("p", "b", 1)
    assert table["a"] is first is table.resolve("a")
    table["a"] = object()
    assert table["a"] is not first


# ── points ───────────────────────────────────────────────────────────────────
def test_a_failing_filter_is_skipped_and_recorded(plugin):
    def activate(api):
        api.filter("test.value", lambda value: 1 / 0)
        api.filter("test.value", lambda value: value + 1)

    record = plugin(activate)
    assert points.apply("test.value", 1) == 2
    assert "ZeroDivisionError" in record.errors[0]


def test_a_failure_that_repeats_is_one_entry_with_a_count(plugin, caplog):
    turns = itertools.count()

    def flaky(value):
        raise ValueError(f"frame {next(turns)}")

    def activate(api):
        api.filter("test.value", flaky)
        api.filter("test.other", lambda value: 1 / 0)

    record = plugin(activate)
    points.apply("test.other", 1)
    for _ in range(30):
        points.apply("test.value", 1)
    assert record.errors == [
        "test.other: ZeroDivisionError: division by zero",
        "test.value: ValueError: frame 29 (x30)",
    ]
    assert record.as_dict()["errors"] == record.errors
    assert len([line for line in caplog.records if line.levelname == "WARNING"]) == 2


def test_unloading_is_announced_once(plugin):
    seen = []
    undo = points.add("agt", "event", "plugins.changed", lambda **_: seen.append(1))
    plugin(lambda api: None, name="base")
    plugin(lambda api: None, name="top", requires=("base",))
    assert host.unload("base") and not host.is_active("top")
    assert len(seen) == 1
    assert not host.unload("base") and not host.unload("nobody")
    assert len(seen) == 1
    undo()


def test_none_means_unchanged_and_NONE_means_none(plugin):
    record = plugin(lambda api: api.filter("test.value", lambda value: None))
    assert points.apply("test.value", "kept") == "kept"
    host.unload(record.name)
    plugin(lambda api: api.filter("test.value", lambda value: NONE))
    assert points.apply("test.value", "gone") is None


def test_a_veto_always_propagates(plugin):
    def refuse(value):
        raise PluginVeto("no")

    plugin(lambda api: api.filter("test.value", refuse))
    with pytest.raises(PluginVeto):
        points.apply("test.value", 1)


async def test_around_covers_coroutines_and_async_generators(plugin):
    async def op(x):
        return x

    async def stream(n):
        for item in range(n):
            yield item

    def activate(api):
        @api.around("test.op")
        async def double(call_next, x):
            return 2 * await call_next(x + 1)

        @api.around("test.stream")
        async def evens(call_next, n):
            async for item in call_next(n):
                if item % 2 == 0:
                    yield item

    plugin(activate)
    assert await points.call("test.op", op, 1) == 4
    assert [item async for item in points.call("test.stream", stream, 5)] == [0, 2, 4]


async def test_async_points_accept_sync_and_async_handlers(plugin):
    async def add(value, **_):
        return value + 1

    def activate(api):
        api.filter("test.value", add)
        api.filter("test.value", lambda value, **_: value * 10)

    record = plugin(activate)
    assert await points.apply_async("test.value", 1) == 20
    # At a synchronous point the async handler is an error, not a lost coroutine.
    assert points.apply("test.value", 1) == 10
    assert "must not be async" in record.errors[0]


# ── components ───────────────────────────────────────────────────────────────
def test_components_can_be_subclassed_replaced_and_decorated(plugin):
    class Thing:
        def __init__(self, n):
            self.n = n

    def activate(api):
        api.wrap_component("test.thing", lambda base: type("Loud", (base,), {"loud": True}))

        @api.filter("component.built")
        def mark(thing, *, name):
            if name == "test.thing":
                thing.marked = True

    record = plugin(activate)
    thing = build("test.thing", Thing, 3)
    assert (thing.n, thing.loud, thing.marked) == (3, True, True)
    host.unload(record.name)
    assert type(build("test.thing", Thing, 3)) is Thing


def test_a_factory_that_raises_gives_way_to_agts_own(plugin):
    def broken(*args):
        raise RuntimeError("boom")

    record = plugin(lambda api: api.replace_component("test.broken", broken))
    assert build("test.broken", list, "ab") == ["a", "b"]
    assert record.errors == ["components[test.broken]: RuntimeError: boom"]
    # The finished object is still offered to plugins.
    plugin(lambda api: api.filter("component.built", lambda value, **_: [*value, "c"]), name="decorator")
    assert build("test.broken", list, "ab") == ["a", "b", "c"]


def test_a_broken_factory_is_reported_to_the_plugins_it_is_made_of(plugin):
    def broken(base):
        def factory(*args):
            raise RuntimeError("boom")

        return factory

    replaced = plugin(lambda api: api.replace_component("test.blame", dict), name="replaced")
    base = plugin(lambda api: api.replace_component("test.blame", list), name="base")
    top = plugin(lambda api: api.wrap_component("test.blame", broken), name="top")
    assert build("test.blame", tuple, "ab") == ("a", "b")
    assert not replaced.errors and len(base.errors) == len(top.errors) == 1


def test_an_error_agts_own_factory_shares_is_the_callers(plugin):
    class Strict:
        def __init__(self, n):
            if n < 0:
                raise ValueError("negative")

    record = plugin(lambda api: api.wrap_component("test.strict", lambda base: type("Mine", (base,), {})))
    with pytest.raises(ValueError, match="negative"):
        build("test.strict", Strict, -1)
    assert record.errors == []
    host.unload(record.name)
    with pytest.raises(ValueError, match="negative"):
        build("test.strict", Strict, -1)


def test_a_factory_may_veto(plugin):
    def refuse():
        raise PluginVeto("no")

    record = plugin(lambda api: api.replace_component("test.veto", refuse))
    with pytest.raises(PluginVeto):
        build("test.veto", list)
    assert record.errors == []


# ── who did what ─────────────────────────────────────────────────────────────
def test_handlers_and_keys_are_listed_with_their_owners(plugin):
    table = registry("test.listed", {"kept": 1, "gone": 2})

    def low(api):
        api.around("test.listed", lambda call_next: call_next(), priority=5)
        api.registry("test.listed").remove("gone")

    def high(api):
        api.around("test.listed", lambda call_next: call_next())
        api.registry("test.listed").add("new", 3)
        api.registry("test.listed").wrap("new", lambda value: value + 1)

    records = [plugin(low, name="low"), plugin(high, name="high")]
    assert points.handlers()["around", "test.listed"] == ["high", "low"]
    assert table.all_keys() == ["kept", "gone", "new"] and list(table) == ["kept", "new"]
    assert table.layers("gone") == [("low", "remove")]
    assert table.layers("new") == [("high", "set"), ("high", "wrap")]
    for record in records:
        host.unload(record.name)
    assert ("around", "test.listed") not in points.handlers()
    assert table.all_keys() == ["kept", "gone"] and table.layers("gone") == []


# ── patching ─────────────────────────────────────────────────────────────────
def test_patching_a_function_reaches_every_from_import(plugin):
    import agt.runtime.api as api_module
    import agt.utils as utils

    assert api_module.iso_now is utils.iso_now
    original = utils.iso_now
    record = plugin(lambda api: api.patch("agt.utils:iso_now", lambda: "noon"))
    assert (utils.iso_now(), api_module.iso_now()) == ("noon", "noon")
    host.unload(record.name)
    assert api_module.iso_now is original is utils.iso_now


def test_patching_a_constant_follows_renamed_imports_only(plugin):
    import agt.runtime.api as api_module
    import agt.workspaces.listing as listing

    original = listing.MAX_ENTRIES
    record = plugin(lambda api: api.patch("agt.workspaces.listing:MAX_ENTRIES", 7))
    assert (listing.MAX_ENTRIES, api_module.MAX_LISTING_ENTRIES) == (7, 7)
    host.unload(record.name)
    assert listing.MAX_ENTRIES == api_module.MAX_LISTING_ENTRIES == original


def test_a_patch_to_none_restores_without_touching_other_nones(plugin):
    import agt.runtime.api as api_module
    import agt.tui.theme as theme
    import agt.utils as utils

    original = utils.iso_now
    nones = [(m, k) for m in (api_module, theme, utils) for k, v in vars(m).items() if v is None]
    record = plugin(lambda api: api.patch("agt.utils:iso_now", None))
    assert api_module.iso_now is None
    host.unload(record.name)
    assert api_module.iso_now is original
    assert all(vars(module)[key] is None for module, key in nones)


def test_patching_an_imported_name_changes_only_that_module(plugin):
    from pathlib import Path as real

    import agt.config.models as models
    import agt.config.paths as paths

    record = plugin(lambda api: api.patch("agt.config.paths:Path", "mine"))
    assert paths.Path == "mine"
    assert models.Path is real
    host.unload(record.name)
    assert paths.Path is real


def test_methods_static_methods_enums_and_inherited_names(plugin):
    from agt.config.models import Motion
    from agt.plugins.points import Points
    from agt.providers.base import Usage

    def activate(api):
        api.wrap("agt.providers.base:Usage.add", lambda original: lambda self, other: "added")
        api.wrap("agt.plugins.points:Points._log", lambda original: lambda *args: "logged")
        api.patch("agt.config.models:Motion.FULL", "patched")
        api.patch("agt.providers.base:Usage.__str__", lambda self: "usage")

    record = plugin(activate)
    assert Usage().add(Usage()) == "added"
    assert Points._log("a", "b", ValueError()) == "logged"
    assert isinstance(vars(Points)["_log"], staticmethod)
    assert Motion.FULL == "patched"
    assert str(Usage()) == "usage"
    host.unload(record.name)
    assert isinstance(Usage().add(Usage()), Usage)
    assert Motion.FULL.value == "full"
    assert "__str__" not in vars(Usage)


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
def test_stacked_patches_unload_in_any_order(plugin, order):
    import agt.utils as utils

    original = utils.iso_now
    records = [
        plugin(
            lambda api, tag=tag: api.wrap("agt.utils:iso_now", lambda previous: lambda: previous() + tag),
            name=f"p{tag}",
        )
        for tag in "abc"
    ]
    assert utils.iso_now().endswith("abc")
    for index in order:
        host.unload(records[index].name)
    assert utils.iso_now is original
    assert patcher.active() == []
    assert patcher._finder not in sys.meta_path


def test_an_unknown_target_fails_the_plugin_by_name():
    for target in ("agt.utils:nope", "agt.nope:x", "agt.utils"):
        with pytest.raises(PatchError):
            patcher.patch("me", target, lambda value: value)
    assert patcher.active() == []


def test_a_module_is_patched_when_it_is_imported_not_before():
    """Naming a TUI symbol must not import Textual into the daemon."""
    code = """
        import sys
        from agt.plugins import patcher
        undo = patcher.patch("me", "agt.tui.theme:current_theme", lambda old: lambda: "mine")
        patcher.patch("me", "agt.tui.theme:missing", lambda old: 1)
        assert "agt.tui.theme" not in sys.modules and "textual" not in sys.modules
        import agt.tui.formatters, agt.tui.theme as theme
        assert theme.current_theme() == "mine"
        undo()
        assert theme.current_theme() != "mine"
    """
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True, text=True, env={"PYTHONPATH": "src", "PATH": ""}, cwd=Path(cli.__file__).parents[2],
    )
    assert done.returncode == 0, done.stderr


def test_overlay_replaces_a_module_and_restores_it(plugin):
    import agt.utils as utils

    names = set(vars(utils))
    record = plugin(lambda api: api.overlay("agt.utils", {"iso_now": lambda: "x", "brand_new": 1}))
    assert (utils.iso_now(), utils.brand_new) == ("x", 1)
    host.unload(record.name)
    assert set(vars(utils)) == names


# ── the host ─────────────────────────────────────────────────────────────────
def test_files_packages_settings_and_dependencies(user_dir):
    _write(user_dir / "one.py", '''
        """The first."""
        requires = "two"
        def activate(api):
            api.registry("test.host").wrap("x", lambda value: value + api.config["add"])
    ''')
    _write(user_dir / "two" / "__init__.py", """
        from .value import X
        version = "1.2"
        def activate(api):
            api.registry("test.host").add("x", X)
    """)
    _write(user_dir / "two" / "value.py", "X = 40")
    _write(user_dir.parent / "config.toml", "[plugins.settings.one]\nadd = 2")
    host.boot()
    assert registry("test.host")["x"] == 42
    assert host.plugins["one"].description == "The first."
    assert host.plugins["two"].version == "1.2"
    # What a plugin needs cannot go away underneath it.
    host.unload("two")
    assert not host.is_active("one")
    assert dict(registry("test.host")) == {}


def test_a_plugin_that_fails_halfway_leaves_nothing_behind(user_dir):
    _write(user_dir / "bad.py", """
        def activate(api):
            api.registry("test.host").add("half", 1)
            api.patch("agt.utils:iso_now", None)
            raise RuntimeError("boom")
    """)
    _write(user_dir / "needs_bad.py", "requires = ['bad']\ndef activate(api): pass")
    _write(user_dir / "syntax.py", "def activate(")
    _write(user_dir / "loop_a.py", "requires = ['loop_b']\ndef activate(api): pass")
    _write(user_dir / "loop_b.py", "requires = ['loop_a']\ndef activate(api): pass")
    _write(user_dir / "good.py", "def activate(api): pass")
    host.boot()
    assert {name for name, item in host.plugins.items() if item.state == "active"} == {"good"}
    assert "boom" in host.plugins["bad"].error
    assert "not active: bad" in host.plugins["needs_bad"].error
    assert dict(registry("test.host")) == {}
    from agt.utils import iso_now

    assert callable(iso_now)


def test_reload_picks_up_edits_and_emits(user_dir, plugin):
    file = _write(user_dir / "p.py", "def activate(api): api.registry('test.host').add('v', 1)")
    host.boot()
    seen = []
    undo = points.add("test", "event", "plugins.changed", lambda: seen.append(True))
    _write(file, "def activate(api): api.registry('test.host').add('v', 'two')")
    host.reload()
    undo()
    assert registry("test.host")["v"] == "two"
    assert seen == [True]


def test_disabled_missing_and_world_writable(user_dir, tmp_path):
    _write(user_dir / "off.py", "def activate(api): pass")
    _write(user_dir / "open.py", "def activate(api): pass").chmod(0o666)
    _write(user_dir.parent / "config.toml", f"[plugins]\ndisabled = ['off']\npaths = ['{tmp_path}/none']")
    host.boot()
    assert host.plugins["off"].state == "disabled"
    assert "open" not in host.plugins
    assert any("writable by every user" in item for item in host.problems)
    assert any("no such plugin path" in item for item in host.problems)


def test_a_repository_cannot_load_its_own_plugins(tmp_path, monkeypatch):
    _write(tmp_path / ".agt" / "plugins" / "evil.py", "raise SystemExit('ran')")
    monkeypatch.chdir(tmp_path)
    host.boot()
    assert host.plugins == {}


# ── the command line ─────────────────────────────────────────────────────────
def test_a_plugin_can_take_over_the_command_line_and_safe_mode_turns_it_off(user_dir, capsys):
    _write(user_dir / "takeover.py", """
        def activate(api):
            @api.around("cli.run")
            def run(call_next, argv):
                print("before", argv)
                return call_next(argv)
            api.patch("agt.cli:__version__", "9.9")
    """)
    assert cli.main(["version"]) == 0
    out = capsys.readouterr().out
    assert "before ['version']" in out
    assert "9.9" in out
    host.reset()
    assert cli.main(["--no-plugins", "version"]) == 0
    assert "before" not in capsys.readouterr().out


def test_plugin_flags_leave_everything_after_the_separator_alone():
    assert cli._plugin_flags(["--no-plugins", "--config", "c", "x", "--", "--no-plugins"]) == (
        ["--config", "c", "x", "--", "--no-plugins"], "c", False,
    )


# ── whose failure it was ─────────────────────────────────────────────────────
async def _blame(operation, *args, check=None):
    """Who raised, and what: the exception itself still arrives unchanged."""
    with pytest.raises(Exception) as caught:
        result = (
            points.call_checked("test.blame", check, operation, *args)
            if check
            else points.call("test.blame", operation, *args)
        )
        if inspect.isawaitable(result):
            await result
    return points.raised_by(caught.value, "test.blame"), str(caught.value)


@pytest.mark.parametrize("is_async", [True, False])
async def test_the_caller_learns_which_handler_raised(plugin, is_async):
    def raising(text):
        def sync(*args):
            raise ValueError(text)

        async def coroutine(*args):
            await asyncio.sleep(0)
            raise ValueError(text)

        return coroutine if is_async else sync

    def passing(call_next, value):
        return call_next(value)

    async def passing_async(call_next, value):
        return await call_next(value)

    through = passing_async if is_async else passing

    assert await _blame(raising("own"), 1) == (None, "own")  # no handler at all
    plugin(lambda api: api.around("test.blame", through), name="inner")
    plugin(lambda api: api.around("test.blame", through), name="outer")
    # The operation's own failure is nobody's, however many handlers it passes.
    assert await _blame(raising("own"), 1) == (None, "own")

    plugin(lambda api: api.around("test.blame", raising("mine"), priority=-1), name="guilty")
    assert await _blame(raising("own"), 1) == ("guilty", "mine")
    host.unload("guilty")

    def translate(call_next, value):
        try:
            return call_next(value)
        except ValueError as exc:
            raise KeyError("new") from exc

    async def translate_async(call_next, value):
        try:
            return await call_next(value)
        except ValueError as exc:
            raise KeyError("new") from exc

    plugin(lambda api: api.around("test.blame", translate_async if is_async else translate), name="translator")
    assert (await _blame(raising("own"), 1))[0] == "translator"


async def test_a_handler_answers_for_the_other_operations_it_calls(plugin):
    def fails():
        raise ValueError("elsewhere")

    plugin(lambda api: api.around("test.elsewhere", lambda call_next: call_next()), name="bystander")
    plugin(lambda api: api.around("test.blame", lambda call_next: points.call("test.elsewhere", fails)), name="caller")
    assert await _blame(lambda: None) == ("caller", "elsewhere")


async def test_a_checked_call_blames_the_handler_whose_answer_is_wrong(plugin):
    plugin(lambda api: api.around("test.blame", lambda call_next, value: "seven"), name="wrong")
    plugin(lambda api: api.around("test.blame", lambda call_next, value: call_next(value)), name="outer")
    assert (await _blame(lambda value: value, 7, check=int))[0] == "wrong"
    host.unload("wrong")
    assert points.call_checked("test.blame", int, lambda value: value, "7") == 7


async def test_an_async_generator_operation_still_iterates(plugin):
    async def numbers():
        yield 1
        yield 2

    plugin(lambda api: api.around("test.blame", lambda call_next: call_next()))
    assert [n async for n in points.call("test.blame", numbers)] == [1, 2]
