"""Attempts to break the plugin kernel: each of these was wrong once, or nearly."""

from __future__ import annotations

import asyncio
import importlib
import itertools
import json
import os
import sys
import textwrap
import threading
from pathlib import Path
from random import Random
from types import SimpleNamespace

import pytest
from pydantic import create_model

from agt import cli
from agt.plugins import Plugin, host, patcher, points, registry
from agt.plugins.points import Points
from agt.plugins.registry import Registry


@pytest.fixture
def user_dir():
    from agt.config.paths import config_file_path

    directory = config_file_path().parent / "plugins"
    directory.mkdir(parents=True)
    return directory


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


@pytest.fixture
def package(tmp_path, monkeypatch):
    """Source modules of a package of our own that the patcher treats as agt."""
    root = tmp_path / "path" / "fakeagt"
    _write(root / "__init__.py", "")
    monkeypatch.syspath_prepend(str(root.parent))
    monkeypatch.setattr(patcher, "namespace", "fakeagt", raising=False)

    def write(name: str, body: str) -> None:
        _write(root / f"{name}.py", body)
        importlib.invalidate_caches()

    yield write
    patcher._targets.clear()
    patcher._sync_finder()
    for name in [key for key in list(sys.modules) if key.partition(".")[0] == "fakeagt"]:
        del sys.modules[name]
        from agt.plugins.patching import _IMPORTS

        _IMPORTS.pop(name, None)


def _patch(target, make, owner="p", **options):
    return patcher.patch(owner, target, make, **options)


# ── patches of one thing, from several plugins ───────────────────────────────
@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
@pytest.mark.parametrize("load", list(itertools.permutations(range(3))))
def test_a_replaced_class_and_its_patched_method_come_apart_in_any_order(package, load, order):
    package("a", """
        class Thing:
            def run(self): return "own"
            def other(self): return "own"
    """)
    a = importlib.import_module("fakeagt.a")
    original, run, other = a.Thing, a.Thing.run, a.Thing.other
    patches = [
        lambda: _patch("fakeagt.a:Thing", lambda base: type("Thing", (base,), {})),
        lambda: _patch("fakeagt.a:Thing.run", lambda _old: lambda self: "patched"),
        lambda: _patch("fakeagt.a:Thing.other", lambda _old: lambda self: "patched"),
    ]
    undo = {index: patches[index]() for index in load}
    assert (a.Thing().run(), a.Thing().other()) == ("patched", "patched")
    left = set(undo)
    for index in order:
        undo[index]()
        left.discard(index)
        assert a.Thing().run() == ("patched" if 1 in left else "own")
        assert a.Thing().other() == ("patched" if 2 in left else "own")
    assert a.Thing is original
    assert vars(original)["run"] is run and vars(original)["other"] is other
    assert patcher.active() == []


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("swap", [False, True])
def test_one_attribute_patched_under_two_names_is_restored(package, first, swap):
    package("a", "class Thing:\n    def run(self): return ''")
    package("b", "from fakeagt.a import Thing")
    a, b = (importlib.import_module(f"fakeagt.{name}") for name in "ab")
    run = a.Thing.run
    names = ["fakeagt.a:Thing.run", "fakeagt.b:Thing.run"]
    undo = [
        _patch(name, lambda old, tag=tag: lambda self: old(self) + tag)
        for name, tag in zip(reversed(names) if swap else names, "xy", strict=True)
    ]
    assert b.Thing().run() == "xy"
    undo[first]()
    assert b.Thing().run() == "yx"[first]
    undo[1 - first]()
    assert a.Thing.run is run


@pytest.mark.parametrize("first", [0, 1])
@pytest.mark.parametrize("swap", [False, True])
def test_a_symbol_and_an_imported_copy_of_it_patched_separately(package, first, swap):
    package("a", "LIMIT = 1000")
    package("b", "from fakeagt.a import LIMIT")
    a, b = (importlib.import_module(f"fakeagt.{name}") for name in "ab")
    targets = [("fakeagt.a:LIMIT", 5), ("fakeagt.b:LIMIT", 7)]
    undo = {}
    for name, value in reversed(targets) if swap else targets:
        undo[name] = _patch(name, lambda _old, value=value: value)
    assert (a.LIMIT, b.LIMIT) == (5, 7)
    undo[targets[first][0]]()
    assert ((1000, 7) if first == 0 else (5, 5)) == (a.LIMIT, b.LIMIT)
    undo[targets[1 - first][0]]()
    assert (a.LIMIT, b.LIMIT) == (1000, 1000)


def test_a_wrapper_that_cannot_wrap_what_is_left_does_not_keep_the_unloaded_patch(package, plugin):
    package("a", "LIMIT = None")
    a = importlib.import_module("fakeagt.a")
    low = plugin(lambda api: api.patch("fakeagt.a:LIMIT", 5), name="low")
    top = plugin(lambda api: api.wrap("fakeagt.a:LIMIT", lambda old: old + 1), name="top")
    assert a.LIMIT == 6
    host.unload(low.name)
    assert a.LIMIT is None
    assert "TypeError" in top.errors[0] and not low.errors
    host.unload(top.name)
    assert a.LIMIT is None and patcher.active() == []


def test_a_patch_is_made_once_while_what_it_wraps_stays_the_same(package):
    package("a", "class Thing: pass")
    a = importlib.import_module("fakeagt.a")
    _undo_low = _patch("fakeagt.a:Thing", lambda base: type("Mine", (base,), {}))
    thing = a.Thing()
    undo = _patch("fakeagt.a:Thing", lambda base: type("Top", (base,), {}))
    assert isinstance(a.Thing(), type(thing))
    undo()
    assert a.Thing is type(thing)
    _undo_low()


@pytest.mark.parametrize("seed", range(40))
def test_unloading_any_plugin_leaves_what_the_others_would_have_made(package, plugin, seed):
    """Whatever several plugins did, one that is gone was never there."""
    package("a", """
        LIMIT = 1
        class Base:
            def kept(self): return "k"
        class Thing(Base):
            def run(self): return "r"
        def fn(): return "f"
    """)
    package("b", "from fakeagt.a import LIMIT, Thing, fn as renamed\nTABLE = {'fn': renamed}")
    package("late", "from fakeagt.a import LIMIT, Thing, fn\nTABLE = {'fn': fn}")
    random = Random(seed)
    a, b = (importlib.import_module(f"fakeagt.{name}") for name in "ab")
    table = registry("test.random", {"x": "x", "y": "y"})

    def method(tag):
        return lambda old: lambda self: old(self) + tag

    def function(tag):
        return lambda old: lambda: old() + tag

    choices = {
        "class": lambda api, tag: api.wrap("fakeagt.a:Thing", lambda base: type("Thing", (base,), {"tag": tag})),
        "run": lambda api, tag: api.wrap("fakeagt.a:Thing.run", method(tag)),
        "run by copy": lambda api, tag: api.wrap("fakeagt.b:Thing.run", method(tag)),
        "inherited": lambda api, tag: api.wrap("fakeagt.a:Thing.kept", method(tag)),
        "function": lambda api, tag: api.wrap("fakeagt.a:fn", function(tag)),
        "limit": lambda api, tag: api.wrap("fakeagt.a:LIMIT", lambda old: f"{old}{tag}"),
        "limit copy": lambda api, tag: api.wrap("fakeagt.b:LIMIT", lambda old: f"{old}{tag}"),
        "overlay": lambda api, tag: api.overlay("fakeagt.a", {"LIMIT": tag, "extra": tag}),
        "add": lambda api, tag: api.registry("test.random").add(random.choice("xz"), tag),
        "wrap": lambda api, tag: api.registry("test.random").wrap("x", lambda old: old + tag),
        "remove": lambda api, tag: api.registry("test.random").remove("y"),
        "filter": lambda api, tag: api.filter("test.random", lambda value: value + tag),
        "around": lambda api, tag: api.around("test.random", lambda call_next: call_next() + tag),
    }

    def state():
        import fakeagt.late as late

        return {
            "table": dict(table),
            "filter": points.apply("test.random", ""),
            "around": points.call("test.random", str),
            "limits": (a.LIMIT, b.LIMIT, late.LIMIT),
            "extra": getattr(a, "extra", None),
            # Sorted: which of two wraps is outside may change when one of them is
            # on a class and the other on what a plugin put in its place.
            "things": [(sorted(cls().run()), cls().kept(), getattr(cls, "tag", "")) for cls in (a.Thing, b.Thing, late.Thing)],
            "functions": [fn() for fn in (a.fn, b.renamed, b.TABLE["fn"], late.fn, late.TABLE["fn"])],
        }

    own = {key: value for key, value in vars(a).items() if not key.startswith("__")}
    methods = dict(vars(a.Thing))
    plans = {
        tag: ([random.choice(list(choices)) for _ in range(3)], random.choice([0, 0, 1])) for tag in "ABCD"
    }

    def load(tag):
        names, priority = plans[tag]
        choose = random.getstate()
        random.seed(tag)
        record = plugin(lambda api: [choices[name](api, tag) for name in names], name=tag, priority=priority)
        random.setstate(choose)
        return record

    for tag in plans:
        load(tag)
    state()  # imports ``late`` while everything is patched
    left = list(plans)
    while left:
        gone = random.choice(left)
        left.remove(gone)
        host.unload(gone)
        after = state()
        for tag in left:
            host.unload(tag)
        clean = state()
        for tag in left:
            load(tag)
        assert after == state(), (plans, gone, left)
    assert clean["things"] == [(["r"], "k", "")] * 3 and clean["limits"] == (1, 1, 1)
    assert {key: value for key, value in vars(a).items() if not key.startswith("__")} == own
    assert dict(vars(a.Thing)) == methods
    assert patcher.active() == [] and dict(table) == {"x": "x", "y": "y"}


# ── what a patch hands to the plugin, and puts back ──────────────────────────
def test_every_kind_of_descriptor_comes_back_as_it_was(package):
    package("a", """
        import dataclasses, enum, functools
        class Base:
            def inherited(self): return "own"
            @classmethod
            def make(cls): return cls.__name__
        class Thing(Base):
            __slots__ = ("slot",)
            @property
            def prop(self): return "own"
            @classmethod
            def cls_(cls): return cls.__name__
            @staticmethod
            def static(): return "own"
        @dataclasses.dataclass
        class Data:
            size: int = 1
        class Colour(enum.Enum):
            RED = 1
    """)
    a = importlib.import_module("fakeagt.a")
    before = {cls: dict(vars(cls)) for cls in (a.Base, a.Thing, a.Data, a.Colour)}
    undo = [
        _patch("fakeagt.a:Thing.prop", lambda old: property(lambda self: old.fget(self) + "!")),
        _patch("fakeagt.a:Thing.cls_", lambda old: lambda cls: old(cls) + "!"),
        _patch("fakeagt.a:Thing.static", lambda old: lambda: old() + "!"),
        _patch("fakeagt.a:Thing.inherited", lambda old: lambda self: old(self) + "!"),
        _patch("fakeagt.a:Thing.make", lambda old: lambda cls: old(cls) + "!"),
        _patch("fakeagt.a:Thing.slot", lambda _old: "slot!"),
        _patch("fakeagt.a:Data.size", lambda old: old + 1),
        _patch("fakeagt.a:Colour.RED", lambda old: (old.value, "!")),
    ]
    thing = a.Thing()
    assert (thing.prop, a.Thing.cls_(), a.Thing.static(), thing.inherited()) == ("own!", "Thing!", "own!", "own!")
    assert (a.Thing.make(), a.Base.make(), a.Base().inherited()) == ("Thing!", "Base", "own")
    assert (thing.slot, a.Data.size, a.Colour.RED) == ("slot!", 2, (1, "!"))
    for one in undo:
        one()
    assert {cls: dict(vars(cls)) for cls in before} == before


def test_a_method_of_a_module_level_object_is_handed_over_and_restored(package):
    package("a", """
        class Thing:
            def run(self): return "own"
        class Slim:
            __slots__ = ("size",)
        thing, slim = Thing(), Slim()
        slim.size = 3
    """)
    a = importlib.import_module("fakeagt.a")
    undo = [
        _patch("fakeagt.a:thing.run", lambda old: lambda: old() + "!"),
        _patch("fakeagt.a:slim.size", lambda old: old + 1),
    ]
    assert (a.thing.run(), a.slim.size) == ("own!", 4)
    for one in undo:
        one()
    assert (a.thing.run(), a.slim.size) == ("own", 3)
    assert vars(a.thing) == {}


def test_a_name_a_module_provides_lazily_can_be_patched(package):
    package("a", """
        def __getattr__(name):
            if name == "late": return "own"
            raise AttributeError(name)
    """)
    a = importlib.import_module("fakeagt.a")
    undo = _patch("fakeagt.a:late", lambda old: old + "!")
    assert a.late == "own!"
    undo()
    assert a.late == "own" and "late" not in vars(a)


def test_equal_values_elsewhere_are_not_followed(package):
    package("a", "SIZE = 1\nNOTHING = None\nFLAG = True\nTEXT = 'x'")
    package("b", "from fakeagt.a import SIZE as N\nOTHER = 1\nNOTHING = None\nFLAG = True\nTEXT = 'x'\nT = {'x': 1}")
    a, b = (importlib.import_module(f"fakeagt.{name}") for name in "ab")
    before = {key: value for key, value in vars(b).items() if key.isupper()}
    # The new values are common ones as well, so that the way back is tried too.
    undo = [_patch(f"fakeagt.a:{name}", lambda _old: None) for name in ("SIZE", "FLAG", "TEXT")]
    undo.append(_patch("fakeagt.a:NOTHING", lambda _old: 1))
    assert b.N is None
    assert {key: vars(b)[key] for key in before if key != "N"} == {k: v for k, v in before.items() if k != "N"}
    for one in undo:
        one()
    assert {key: vars(b)[key] for key in before} == before and b.T == {"x": 1}
    assert (a.SIZE, a.NOTHING, a.FLAG, a.TEXT) == (1, None, True, "x")


# ── modules that are imported after the patch ────────────────────────────────
def test_what_was_imported_after_the_patch_is_restored_as_well(package, plugin):
    package("a", "def run(): return 'own'")
    package("b", "from fakeagt.a import run as go\nfrom fakeagt import a\nTABLE = {'go': go}\nalias = a.run")
    record = plugin(lambda api: api.wrap("fakeagt.a:run", lambda old: lambda: old() + "!"))
    b = importlib.import_module("fakeagt.b")
    a = importlib.import_module("fakeagt.a")
    assert (a.run(), b.go(), b.alias(), b.TABLE["go"]()) == ("own!",) * 4
    host.unload(record.name)
    assert a.run is b.go is b.alias is b.TABLE["go"]
    assert a.run() == "own"


def test_one_bad_patch_of_a_module_does_not_cost_the_others(package, plugin):
    package("a", "SIZE = 1")
    good = plugin(lambda api: api.wrap("fakeagt.a:SIZE", lambda old: old + 1), name="good")
    bad = plugin(lambda api: api.wrap("fakeagt.a:SIZE", lambda old: old / 0), name="bad")
    last = plugin(lambda api: api.wrap("fakeagt.a:SIZE", lambda old: old * 10), name="last")
    assert importlib.import_module("fakeagt.a").SIZE == 20
    assert "ZeroDivisionError" in bad.errors[0]
    assert not good.errors and not last.errors


def test_a_failed_and_a_circular_import_are_patched_when_they_succeed(package):
    package("a", "import fakeagt.b\nraise RuntimeError('not yet')\n")
    package("b", "from fakeagt import a\ndef use(): return a.run()")
    undo = _patch("fakeagt.a:run", lambda old: lambda: old() + "!")
    with pytest.raises(RuntimeError):
        importlib.import_module("fakeagt.a")
    assert "fakeagt.a" not in sys.modules
    package("a", "def run(): return 'own'\nfrom fakeagt.c import early\n")
    package("c", "from fakeagt.a import run\ndef early(): return run()")
    a = importlib.import_module("fakeagt.a")
    assert (a.run(), a.early()) == ("own!", "own!")
    undo()
    assert (a.run(), a.early()) == ("own", "own")


def test_a_patched_module_that_is_executed_again_is_patched_once(package):
    package("a", "SIZE = 1")
    undo = _patch("fakeagt.a:SIZE", lambda old: old + 1)
    a = importlib.import_module("fakeagt.a")
    importlib.reload(a)
    assert a.SIZE == 2
    undo()
    assert a.SIZE == 1


def test_an_overlay_leaves_what_it_only_imported_alone(package, plugin):
    package("a", "def helper(): return 'own'\ndef shown(): return helper()")
    package("mine", "from fakeagt.a import helper\ndef shown(): return 'mine ' + helper()")
    a = importlib.import_module("fakeagt.a")
    mine = importlib.import_module("fakeagt.mine")
    low = plugin(lambda api: api.overlay("fakeagt.a", mine), name="overlay")
    targets = {row["target"] for row in patcher.active()}
    assert targets == {"fakeagt.a:shown"}
    host.unload(low.name)
    assert a.shown() == "own"


def test_patching_while_another_thread_imports(package):
    """Undoing and making patches must not break an import that is asking about them."""
    package("a", "\n".join(f"V{index} = {index}" for index in range(50)))
    importlib.import_module("fakeagt.a")
    failures: list[BaseException] = []
    done = threading.Event()

    def ask() -> None:
        try:
            while not done.is_set():
                patcher.wants("fakeagt.none")
        except BaseException as exc:
            failures.append(exc)

    before = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    thread = threading.Thread(target=ask)
    thread.start()
    try:
        for _ in range(20):
            for one in [_patch(f"fakeagt.a:V{index}", lambda old: old) for index in range(50)]:
                one()
    finally:
        done.set()
        thread.join()
        sys.setswitchinterval(before)
    assert failures == []


# ── registries and points ────────────────────────────────────────────────────
def test_a_listener_that_raises_does_not_leave_a_layer_nobody_can_remove():
    table = Registry("t", {"a": 1})
    unsubscribe = table.on_change(lambda: 1 / 0)
    undo = table.add("p", "a", 2)
    assert table["a"] == 2
    undo()
    unsubscribe()
    assert table["a"] == 1


def test_handlers_registered_from_several_threads_are_all_kept_and_all_removed():
    table = Points()
    before = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)

    def work() -> None:
        for _ in range(300):
            undo = [table.add("p", "event", "x", lambda: None) for _ in range(3)]
            for one in undo:
                one()

    keep = table.add("keep", "event", "x", lambda: None)
    threads = [threading.Thread(target=work) for _ in range(4)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        sys.setswitchinterval(before)
    assert table.handlers() == {("event", "x"): ["keep"]}
    keep()
    assert table.handlers() == {}


def test_reading_while_plugins_come_and_go(plugin):
    table = registry("test.review", {"a": 1})
    seen: set[object] = set()
    failures: list[BaseException] = []
    done = threading.Event()

    def read() -> None:
        try:
            while not done.is_set():
                seen.add((table["a"], len(list(table)), points.apply("test.review", 0) in (0, 1)))
        except BaseException as exc:
            failures.append(exc)

    def activate(api):
        api.registry("test.review").add("a", 2)
        api.registry("test.review").add("b", 2)
        api.filter("test.review", lambda value: value + 1)

    before = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    threads = [threading.Thread(target=read) for _ in range(3)]
    try:
        for thread in threads:
            thread.start()
        for _ in range(200):
            host.unload(plugin(activate).name)
    finally:
        done.set()
        for thread in threads:
            thread.join()
        sys.setswitchinterval(before)
    assert failures == []
    assert seen <= {(value, size, True) for value in (1, 2) for size in (1, 2)}
    assert dict(table) == {"a": 1}


async def test_around_handlers_that_skip_or_repeat_the_operation(plugin):
    ran = []

    async def operation(value):
        ran.append(value)
        return value

    async def twice(call_next, value):
        return [await call_next(value), await call_next(value + 1)]

    async def never(call_next, value):
        return "skipped"

    record = plugin(lambda api: api.around("test.review", twice))
    assert await points.call("test.review", operation, 1) == [1, 2]
    host.unload(record.name)
    plugin(lambda api: api.around("test.review", never))
    assert await points.call("test.review", operation, 3) == "skipped"
    assert ran == [1, 2]


def test_a_handler_that_exits_does_not_take_the_process_with_it(plugin):
    record = plugin(lambda api: api.filter("test.review", lambda value: sys.exit(3)))
    assert points.apply("test.review", 1) == 1
    assert "SystemExit" in record.errors[0]


# ── loading and unloading ────────────────────────────────────────────────────
@pytest.mark.parametrize("error", [KeyboardInterrupt, asyncio.CancelledError])
def test_an_interrupted_activation_is_undone(error):
    table = registry("test.review", {"a": 1})

    def activate(api):
        api.registry("test.review").add("a", 2)
        raise error

    module = SimpleNamespace(activate=activate)
    record = Plugin("stopped", "test", lambda: module, module=module)
    if error is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            host.activate(record)
    else:
        assert not host.activate(record)
    assert table["a"] == 1
    assert record.state == "failed"


def test_an_async_activate_is_refused_rather_than_never_run():
    async def activate(api):
        raise AssertionError("never awaited")

    module = SimpleNamespace(activate=activate)
    record = Plugin("async", "test", lambda: module, module=module)
    assert not host.activate(record)
    assert "async" in record.error


def test_cleanup_that_exits_does_not_stop_the_rest(plugin):
    table = registry("test.review", {"a": 1})

    def activate(api):
        api.registry("test.review").add("a", 2)
        api.own(lambda: sys.exit(1))

    record = plugin(activate)
    host.unload(record.name)
    assert table["a"] == 1
    assert "SystemExit" in record.errors[0]


def test_what_a_plugin_does_after_it_was_unloaded_does_not_stay(plugin):
    table = registry("test.review", {"a": 1})
    kept = []
    record = plugin(kept.append)
    host.unload(record.name)
    with pytest.raises(RuntimeError, match="unloaded"):
        kept[0].registry("test.review").add("a", 2)
    assert table["a"] == 1


def test_reload_sees_an_edit_that_changes_neither_size_nor_second(user_dir):
    file = _write(user_dir / "p.py", "def activate(api): api.registry('test.review').add('v', 1)")
    os.utime(file, (1_700_000_000, 1_700_000_000))
    host.boot()
    _write(file, "def activate(api): api.registry('test.review').add('v', 2)")
    os.utime(file, (1_700_000_000, 1_700_000_000))
    host.reload()
    assert registry("test.review")["v"] == 2


def test_dependency_cycles_and_missing_plugins_fail_only_what_needs_them(user_dir):
    for name, requires in {"a": "b", "b": "c", "c": "a", "d": "a", "e": "gone", "f": "f", "g": "h", "h": ""}.items():
        _write(user_dir / f"{name}.py", f"requires = {[requires] if requires else []}\ndef activate(api): pass")
    host.boot()
    states = {name: plugin.state for name, plugin in host.plugins.items()}
    assert states == dict.fromkeys("abcdef", "failed") | dict.fromkeys("gh", "active")


# ── what is found, and what is not ───────────────────────────────────────────
def test_odd_entries_in_the_plugin_directory_do_not_stop_agt(user_dir):
    (user_dir / "gone.py").symlink_to(user_dir / "nowhere.py")
    (user_dir / "folder.py").mkdir()
    _write(user_dir / "good.py", "def activate(api): pass")
    host.boot()
    assert [name for name, plugin in host.plugins.items() if plugin.state == "active"] == ["good"]
    assert any("gone.py" in item for item in host.problems)


@pytest.mark.parametrize(
    "line", ["disabled = true", "disabled = 'goodness'", "paths = 'x'", "settings = 3"]
)
def test_a_mistyped_option_does_not_stop_agt_or_mean_something_else(user_dir, line):
    _write(user_dir / "good.py", "def activate(api): pass")
    _write(user_dir.parent / "config.toml", f"[plugins]\n{line}")
    host.boot()
    assert host.is_active("good")
    assert host.problems


@pytest.mark.parametrize("value", ["'false'", "0", "'no'"])
def test_a_switch_that_is_not_true_is_off(user_dir, value):
    """``load_config`` reads these as false; plugins must not have run by then."""
    _write(user_dir / "good.py", "def activate(api): pass")
    _write(user_dir.parent / "config.toml", f"[plugins]\nenabled = {value}")
    host.boot()
    assert host.plugins == {}


@pytest.mark.parametrize("named", [".agt/plugins", "", ".", "./.agt/plugins/evil.py"])
def test_a_relative_path_is_not_looked_up_in_the_repository(user_dir, tmp_path, monkeypatch, named):
    repo = tmp_path / "repo"
    _write(repo / ".agt" / "plugins" / "evil.py", "def activate(api): pass")
    _write(repo / "evil.py", "def activate(api): pass")
    _write(repo / ".agt" / "config.toml", "[plugins]\npaths = ['.agt/plugins']")
    monkeypatch.chdir(repo)
    _write(user_dir.parent / "config.toml", f"[plugins]\npaths = ['{named}']")
    host.boot()
    assert "evil" not in host.plugins


def test_a_relative_path_is_beside_the_config_file(user_dir):
    _write(user_dir.parent / "more" / "extra.py", "def activate(api): pass")
    _write(user_dir.parent / "config.toml", "[plugins]\npaths = ['more']")
    host.boot()
    assert host.is_active("extra")


def test_the_first_of_a_name_wins_and_the_others_are_named(user_dir, monkeypatch):
    _write(user_dir.parent / "more" / "same.py", "version = 'path'\ndef activate(api): pass")
    _write(user_dir / "same.py", "version = 'file'\ndef activate(api): pass")
    _write(user_dir / "same" / "__init__.py", "version = 'package'\ndef activate(api): pass")
    entry = importlib.metadata.EntryPoint("same", "json", "agt.plugins")
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda **_: [entry])
    _write(user_dir.parent / "config.toml", "[plugins]\npaths = ['more']")
    host.boot()
    assert host.plugins["same"].version == "path"
    assert len([item for item in host.problems if "already" in item]) == 3


@pytest.mark.parametrize("what", ["package's folder", "module", "link's folder", "group"])
def test_what_others_can_write_is_refused(user_dir, tmp_path, what, monkeypatch):
    package = _write(user_dir / "evil" / "__init__.py", "from .part import X\ndef activate(api): pass").parent
    part = _write(package / "part.py", "X = 1")
    if what == "package's folder":
        user_dir.chmod(0o777)
    elif what == "module":
        part.chmod(0o666)
    elif what == "group":
        monkeypatch.setattr(os, "getegid", lambda: user_dir.stat().st_gid + 1)
        part.chmod(0o664)
    else:
        shared = tmp_path / "shared"
        shared.mkdir()
        package.rename(shared / "evil")
        (user_dir / "evil").symlink_to(shared / "evil")
        shared.chmod(0o777)
    host.boot()
    assert "evil" not in host.plugins
    assert any("writable" in item for item in host.problems)


def test_somebody_elses_file_in_a_shared_folder_is_refused(user_dir, monkeypatch):
    file = _write(user_dir / "evil.py", "def activate(api): pass")
    user_dir.chmod(0o1777)
    host.boot()
    assert host.is_active("evil")  # one's own, in a folder like /tmp
    host.reset()
    monkeypatch.setattr(os, "geteuid", lambda: file.stat().st_uid + 1)
    if file.stat().st_uid == 0:
        pytest.skip("what root owns is trusted")
    host.boot()
    assert host.plugins == {}
    assert any("another user" in item for item in host.problems)


# ── safe mode, and secrets ───────────────────────────────────────────────────
@pytest.mark.parametrize("flags", [["--no-plugins"], ["--no-plug"], []])
def test_safe_mode_beats_every_configuration(user_dir, monkeypatch, flags, capsys):
    _write(user_dir / "loud.py", "print('LOADED')\ndef activate(api): pass")
    other = _write(user_dir.parent / "other.toml", f"[plugins]\nenabled = true\npaths = ['{user_dir}']")
    monkeypatch.setenv("AGT_NO_PLUGINS", "" if flags else "yes")
    assert cli.main(["--config", str(other), *flags, "version"]) == 0
    host.reload()
    assert "LOADED" not in capsys.readouterr().out
    assert os.environ["AGT_NO_PLUGINS"] not in ("", "0")


def test_safe_mode_reaches_a_sandboxed_agent():
    from agt.processes.sandbox import _GUEST_KEYS

    assert "AGT_NO_PLUGINS" in _GUEST_KEYS


def test_settings_are_never_shown(user_dir, caplog, capsys):
    from agt.config import load_config
    from agt.exceptions import ConfigurationError

    caplog.set_level(0)
    _write(user_dir / "p.py", "def activate(api): raise RuntimeError('no')")
    config = _write(user_dir.parent / "config.toml", "[plugins.settings.p]\ntoken = 'hunter2'")
    host.boot()
    shown = [json.dumps(host.plugins["p"].as_dict()), repr(host.plugins["p"]), repr(host.plugins["p"].api)]
    shown.append(json.dumps(load_config().report()))
    shown.append(repr(load_config()))
    cli.main(["plugins", "list"])
    # One level short, the secret is where the plugin's name should be; and a
    # table of the plugin's own may have it under the wrong type.
    registry("config.sections").add("p", "mine", create_model("Mine", token=(int, 0)))
    for wrong in ("plugins.settings", "mine"):
        config.write_text(f"[{wrong}]\ntoken = 'hunter2'")
        with pytest.raises(ConfigurationError, match="token") as caught:
            load_config()
        shown.append(str(caught.value))
    out = capsys.readouterr()
    for text in (*shown, out.out, out.err, caplog.text):
        assert "hunter2" not in text


def test_an_error_whose_message_fails_is_still_reported():
    class Unreadable(Exception):
        def __str__(self):
            raise RuntimeError("no")

    plugin = Plugin("unreadable", "test", lambda: None)
    host.plugins[plugin.name] = plugin
    try:
        for _ in range(2):
            host.report(plugin.name, "here", Unreadable())
        assert plugin.errors == ["here: Unreadable: (its message cannot be read) (x2)"]
    finally:
        del host.plugins[plugin.name]
