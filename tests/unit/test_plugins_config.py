"""Plugins changing configuration, paths and what agt stores."""

from __future__ import annotations

import textwrap
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, Field

from agt import cli
from agt.config import load_config
from agt.config.models import SECTIONS, AgtConfig, UiSection
from agt.config.paths import config_file_path, data_dir, runtime_dir
from agt.config.writer import write_table_setting
from agt.exceptions import ConfigurationError, PersistenceError
from agt.persistence.database import Database
from agt.persistence.migrations import MIGRATIONS, Migrator
from agt.persistence.plugin_data import apply_plugin_migrations
from agt.plugins import NONE, bootstrap, host
from agt.runtime.lifecycle import Runtime
from agt.runtime.reload import reload_config, set_config_value
from agt.utils import iso_now, new_id
from tests.conftest import wait_for


class Weather(BaseModel):
    city: str = "Oslo"
    days: int = Field(default=3, ge=1)


class MyUi(UiSection):
    sparkle: bool = False


@pytest.fixture
def file(tmp_path):
    path = tmp_path / "config.toml"

    def write(body: str) -> str:
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        return str(path)

    return write


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "test.db")
    yield database
    await database.close()


def declare(name, section):
    return lambda api: api.registry("config.sections").add(name, section)


# ── configuration ────────────────────────────────────────────────────────────
def test_raw_and_validated_configuration_are_filtered(plugin, file):
    path = file('[model]\nname = "from-file"\n')
    seen: list[object] = []

    def activate(api):
        @api.filter("config.raw")
        def raw(table, *, path, **_):
            seen.append(path)
            return {**table, "model": {**table.get("model", {}), "timeout": 7}}

        @api.filter("config.loaded")
        def loaded(config, **_):
            config.ui.theme = config.model.name
            return config

    record = plugin(activate)
    config = load_config(path)
    assert (config.model.name, config.model.timeout, config.ui.theme) == ("from-file", 7, "from-file")
    # Without a file there is still a table to add to.
    assert load_config().model.timeout == 7
    assert [str(item) for item in seen] == [path, str(config_file_path())]
    host.unload(record.name)
    assert load_config(path).model.timeout == 120


def test_a_raw_table_a_plugin_broke_is_reported_as_a_configuration_error(plugin, file):
    plugin(lambda api: api.filter("config.raw", lambda table, **_: {"model": {"timeout": -1}}))
    with pytest.raises(ConfigurationError, match="timeout"):
        load_config(file(""))


def test_a_typed_section_of_a_plugins_own(plugin, file):
    path = file("[weather]\ndays = 5\n")
    plain = load_config(path)
    record = plugin(declare("weather", Weather))
    config = load_config(path)
    assert config.section("weather") == Weather(city="Oslo", days=5)
    assert config.report()["weather"] == {"city": "Oslo", "days": 5}
    # A plugin loaded after the file was read still finds its table.
    assert plain.section("weather").days == 5
    with pytest.raises(ConfigurationError, match=r"\[weather\].*\n?.*days"):
        load_config(file("[weather]\ndays = 0\n"))
    host.unload(record.name)
    assert load_config(path).report() == load_config(path).model_dump(mode="json")
    with pytest.raises(KeyError):
        config.section("weather")


def test_a_core_section_with_more_fields(plugin, file):
    path = file('[ui]\nsparkle = true\ntheme = "light"\n')
    record = plugin(declare("ui", MyUi))
    config = load_config(path)
    assert config.ui.sparkle and config.ui.theme == "light"  # ty: ignore[unresolved-attribute]
    assert config.report()["ui"]["sparkle"] is True
    assert not AgtConfig().section("ui").sparkle
    host.unload(record.name)
    assert type(load_config(path).ui) is UiSection
    assert SECTIONS["ui"] is UiSection


def test_assigning_a_section_keeps_the_plugins_tables(plugin, file):
    plugin(declare("weather", Weather))
    config = load_config(file("[weather]\ndays = 5\n"))
    config.ui = UiSection(theme="x")
    assert config.section("weather").days == 5 and config.ui.theme == "x"


async def test_a_plugins_section_is_reloaded_and_written(plugin, file):
    path = file("[weather]\ndays = 5\n")

    def activate(api):
        api.registry("config.sections").add("weather", Weather)
        api.registry("config.writable_tables").add("weather", True)

    plugin(activate)
    runtime = SimpleNamespace(config=load_config(path), config_path=path)
    file("[weather]\ndays = 6\n")
    assert (await reload_config(runtime))["changed"] == ["weather.days"]
    assert runtime.config.section("weather").days == 6
    assert (await set_config_value(runtime, "weather.city", "Rome"))["value"] == "Rome"
    assert runtime.config.section("weather") == load_config(path).section("weather") == Weather(city="Rome", days=6)
    with pytest.raises(ValueError, match=r"weather\.days"):
        await set_config_value(runtime, "weather.days", 0)


def test_the_writer(plugin, tmp_path):
    target = tmp_path / "c.toml"

    def activate(api):
        @api.around("config.write")
        def upper(call_next, table, name, value, path):
            return call_next(table, name, str(value).upper(), path)

    record = plugin(activate)
    write_table_setting("ui", "theme", "dark", target)
    assert 'theme = "DARK"' in target.read_text()
    host.unload(record.name)
    write_table_setting("ui", "theme", "dark", target)
    assert 'theme = "dark"' in target.read_text()


def test_the_sample_configuration(plugin, capsys):
    plugin(lambda api: api.filter("config.default_toml", lambda text, **_: text + "\n[weather]\n"))
    cli.cmd_config(SimpleNamespace(show_sample=True, config=None))
    assert capsys.readouterr().out.rstrip().endswith("[weather]")


def test_paths(plugin, tmp_path):
    before = (config_file_path(), data_dir(), runtime_dir())

    def activate(api):
        api.filter("config.path", lambda path, *, name, **_: tmp_path / name)

    record = plugin(activate)
    assert config_file_path() == tmp_path / "config_file"
    (tmp_path / "config_file").write_text('[ui]\ntheme = "moved"\n')
    config = load_config()
    assert config.ui.theme == "moved"
    assert config.runtime.database_path == tmp_path / "data_dir" / "agt.db"
    assert config.runtime.socket_path == tmp_path / "runtime_dir" / "agt.sock"
    host.unload(record.name)
    assert (config_file_path(), data_dir(), runtime_dir()) == before


def test_the_default_file_is_found_where_xdg_says(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config_file_path().parent.mkdir()
    config_file_path().write_text('[ui]\ntheme = "xdg"\n')
    assert load_config().ui.theme == "xdg"


# ── database ─────────────────────────────────────────────────────────────────
async def test_connection_setup(plugin, db):
    async def add_function(database, connection, **_):
        await connection.create_function("shout", 1, str.upper)

    def activate(api):
        api.registry("db.pragmas").add("synchronous", "FULL")
        api.on("db.connected", add_function)

    plugin(activate)
    await db.connect()
    assert await db.fetch_one("PRAGMA synchronous") == {"synchronous": 2}
    assert await db.fetch_one("PRAGMA foreign_keys") == {"foreign_keys": 1}
    assert await db.fetch_one("SELECT shout('a') AS x") == {"x": "A"}


async def test_reads_and_writes_pass_through_points(plugin, db):
    await db.connect()
    log: list[object] = []

    def activate(api):
        @api.around("db.write")
        async def write(call_next, statements):
            log.append([sql.split()[0] for sql, _ in statements])
            await call_next([*statements, ("INSERT INTO t VALUES (99)", ())] if "1" in statements[0][0] else statements)

        @api.around("db.read")
        async def read(call_next, sql, params, one):
            return [{**row, "seen": True} for row in await call_next(sql, params, one)]

    record = plugin(activate)
    await db.execute("CREATE TABLE t (n INTEGER)")
    await db.execute("INSERT INTO t VALUES (1)")
    await db.execute_many([("INSERT INTO t VALUES (2)", ()), ("INSERT INTO t VALUES (3)", ())])
    assert log == [["CREATE"], ["INSERT"], ["INSERT", "INSERT"]]
    assert await db.fetch_one("SELECT n FROM t WHERE n = 99") == {"n": 99, "seen": True}
    host.unload(record.name)
    assert await db.fetch_all("SELECT n FROM t ORDER BY n") == [{"n": 1}, {"n": 2}, {"n": 3}, {"n": 99}]
    assert await db.fetch_one("SELECT n FROM t WHERE n = 5") is None
    with pytest.raises(PersistenceError, match="execute failed"):
        await db.execute("nonsense")


async def test_plugin_migrations_have_their_own_versions(plugin, db):
    first = ("0001_init", "CREATE TABLE notes_note (id INTEGER); CREATE INDEX notes_i ON notes_note (id)")
    second = ("0002_trigger", ["CREATE TRIGGER notes_t AFTER INSERT ON notes_note BEGIN SELECT 1; SELECT 2; END"])
    record = plugin(lambda api: api.registry("db.migrations").add("notes", [first]))
    core = await Migrator(db).migrate()
    assert core == [version for version, _ in MIGRATIONS]
    assert await Migrator(db).applied_versions() == core
    assert await db.fetch_all("SELECT plugin, version FROM plugin_migrations") == [
        {"plugin": "notes", "version": "0001_init"}
    ]
    host.unload(record.name)
    plugin(lambda api: api.registry("db.migrations").add("notes", [first, second]))
    assert await apply_plugin_migrations(db) == {"notes": ["0002_trigger"]}
    assert await apply_plugin_migrations(db) == {}


async def test_a_failing_plugin_migration_is_undone_and_costs_only_its_plugin(plugin, db):
    def activate(api):
        api.registry("db.migrations").add("bad", [("1", "CREATE TABLE bad_t (id); nonsense"), ("2", "CREATE TABLE bad_u (id)")])

    record = plugin(activate, name="bad")
    plugin(lambda api: api.registry("db.migrations").add("good", [("1", "CREATE TABLE good_t (id)")]), name="good")
    await Migrator(db).migrate()
    tables = {row["name"] for row in await db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "good_t" in tables and not {"bad_t", "bad_u"} & tables
    assert "db.migrations[bad] 1" in record.errors[0]


async def test_no_plugin_no_plugin_tables(db):
    await Migrator(db).migrate()
    assert await db.fetch_all("SELECT name FROM sqlite_master WHERE name LIKE 'plugin%'") == []


async def test_the_migration_can_be_wrapped(plugin, db):
    order: list[str] = []

    def activate(api):
        @api.around("db.migrate")
        async def backup(call_next, database):
            order.append(database.path.name)
            return [*await call_next(database), "extra"]

    plugin(activate)
    assert (await Migrator(db).migrate())[-1] == "extra"
    assert order == ["test.db"]


async def test_each_plugin_has_its_own_keys_and_they_survive(runtime_config):
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    one, two = runtime.store("one"), runtime.store("two")
    assert await one.get("k", "none yet") == "none yet"
    await one.set("k", {"a": [1, None]})
    await one.set("k", {"a": [2]})
    await one.set("list%1", 1)
    await one.set("listx1", 2)
    await two.set("k", None)
    assert await one.items("list%") == {"list%1": 1}
    assert await two.get("k", "default") is None
    await two.clear()
    await one.delete("listx1")
    await runtime.shutdown(1.0)

    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    try:
        assert await runtime.store("one").items() == {"k": {"a": [2]}, "list%1": 1}
        assert await runtime.store("two").items() == {}
    finally:
        await runtime.shutdown(1.0)


async def test_a_plugin_loaded_by_a_reload_has_its_tables_before_its_service(runtime, client):
    directory = config_file_path().parent / "plugins"
    directory.mkdir(parents=True)
    bootstrap()
    (directory / "notes.py").write_text(
        textwrap.dedent(
            """
            def activate(api):
                async def service(runtime):
                    await runtime.db.execute("INSERT INTO notes_note VALUES (1)")

                api.registry("db.migrations").add("notes", [("1", "CREATE TABLE notes_note (id INTEGER)")])
                api.registry("runtime.services").add("notes", service)
            """
        )
    )
    await client.request("plugins.reload")

    async def written():
        return await runtime.db.fetch_all("SELECT id FROM notes_note")

    await wait_for(written, interval=0.02)
    assert host.plugins["notes"].errors == []


# ── identifiers and time ─────────────────────────────────────────────────────
def test_identifiers_and_the_clock(plugin):
    def activate(api):
        api.around("ids.new", lambda call_next, prefix: f"{prefix}_fixed")
        api.filter("clock.now", lambda now, **_: datetime(2030, 1, 1, tzinfo=UTC))

    record = plugin(activate)
    assert new_id("evt") == "evt_fixed"
    assert iso_now() == "2030-01-01T00:00:00.000Z"
    host.unload(record.name)
    assert new_id("evt") != new_id("evt")
    assert not iso_now().startswith("2030-01-01T00")


def test_a_filter_may_not_make_the_configuration_disappear(plugin, file):
    # NONE is the plugin's own doing, and is reported as the broken value it is.
    plugin(lambda api: api.filter("config.raw", lambda table, **_: NONE))
    with pytest.raises(ConfigurationError):
        load_config(file(""))


def test_config_get_names_plugin_settings_without_showing_them():
    config = AgtConfig.model_validate({"plugins": {"settings": {"mail": {"token": "hunter2"}}}})
    assert config.report()["plugins"]["settings"] == {"mail": {"token": "(set)"}}
    assert config.plugins.settings["mail"]["token"] == "hunter2"
