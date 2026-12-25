"""Coverage for usage aggregation and the ``/context`` report (``turns.usage``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agt.config.models import ModelSection
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.turns import usage as usage_mod
from agt.turns.usage import context_report, session_usage_report


async def _insert_session(db, session_id, parent=None):
    await db.execute(
        "INSERT INTO sessions (id, name, created_at, updated_at, parent_session_id)"
        " VALUES (?, ?, 'now', 'now', ?)",
        (session_id, session_id, parent),
    )


async def _insert_usage(db, record_id, session_id, *, model="m", priced=0, **tokens):
    values = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_micro_usd": None,
    }
    values.update(tokens)
    await db.execute(
        "INSERT INTO usage_records (id, session_id, model, input_tokens, output_tokens,"
        " cache_read_tokens, cache_write_tokens, cost_micro_usd, priced, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'now')",
        (
            record_id,
            session_id,
            model,
            values["input_tokens"],
            values["output_tokens"],
            values["cache_read_tokens"],
            values["cache_write_tokens"],
            values["cost_micro_usd"],
            priced,
        ),
    )


@pytest.fixture()
async def db(tmp_path) -> Database:
    database = Database(tmp_path / "usage.db")
    await database.connect()
    await Migrator(database).migrate()
    yield database
    await database.close()


async def test_usage_report_walks_child_sessions_and_aggregates(db):
    await _insert_session(db, "root")
    await _insert_session(db, "child", parent="root")
    await _insert_session(db, "grandchild", parent="child")
    await _insert_session(db, "unrelated")
    await _insert_usage(db, "u1", "root", model="m1", input_tokens=10, output_tokens=2)
    await _insert_usage(
        db, "u2", "child", model="m2", priced=1, input_tokens=5, cost_micro_usd=1_000_000
    )
    await _insert_usage(db, "u3", "grandchild", model="m3", priced=1, output_tokens=3, cost_micro_usd=250_000)
    await _insert_usage(db, "u4", "unrelated", model="m3", input_tokens=999)

    report = await session_usage_report(SimpleNamespace(db=db), "root")
    assert report["sessions"] == ["root", "child", "grandchild"]
    assert report["requests"] == 3
    assert report["totals"]["input_tokens"] == 15
    assert report["totals"]["output_tokens"] == 5
    assert report["totals"]["priced_requests"] == 2
    assert report["totals"]["unpriced_requests"] == 1
    assert report["totals"]["cost_micro_usd"] == 1_250_000
    assert report["cost"] == "$1.25"
    assert report["cost_state"] == "priced"
    models = {row["model"]: row for row in report["by_model"]}
    assert models["m1"]["requests"] == 1
    assert models["m1"]["priced"] is False
    assert models["m2"]["cost_micro_usd"] == 1_000_000
    assert models["m3"]["cost_micro_usd"] == 250_000
    assert report["unpriced_models"] == ["m1"]


async def test_usage_report_states_cost_honestly(db):
    await _insert_session(db, "s")
    empty = await session_usage_report(SimpleNamespace(db=db), "s")
    assert empty["cost"] is None
    assert empty["cost_state"] == "no_usage"
    assert empty["requests"] == 0

    await _insert_usage(db, "u1", "s", model=None, input_tokens=1)
    unpriced = await session_usage_report(SimpleNamespace(db=db), "s")
    assert unpriced["cost"] == "unpriced"
    assert unpriced["cost_state"] == "unpriced"
    assert unpriced["by_model"][0]["model"] == "unknown"
    assert unpriced["unpriced_models"] == ["unknown"]

    await _insert_usage(db, "u2", "s", model="m", priced=1, cost_micro_usd=12_345)
    priced = await session_usage_report(SimpleNamespace(db=db), "s")
    assert priced["cost"] == "$0.0123"  # sub-half-dollar totals keep four decimals
    assert priced["cost_state"] == "priced"


# ── context report ──────────────────────────────────────────────────────────
class _Item:
    def __init__(self, content):
        self._content = content

    def get(self, key):
        return self._content if key == "content" else None


class _Instructions:
    def __init__(self):
        self.loaded = [SimpleNamespace(path="/repo/CLAUDE.md", content="rule one")]
        self.memory = [SimpleNamespace(path="/home/.agt/memory.md", content="remember", kind="user")]
        self.calls = []

    async def system_prompt(self, **kwargs):
        self.calls.append(kwargs)
        return (
            "BASE PROMPT " * 30
            + "## /repo/CLAUDE.md\nrule one\n"
            + "## /home/.agt/memory.md\nremember\n"
        )


class _Skills:
    def __init__(self, index):
        self._index = index

    def index(self, workspace):
        if isinstance(self._index, Exception):
            raise self._index
        return self._index


class _Models:
    def __init__(self, answer):
        self._answer = answer

    async def resolve(self, session_id):
        if isinstance(self._answer, Exception):
            raise self._answer
        return {"model": self._answer}


class _Autocompact:
    def __init__(self, answer):
        self._answer = answer

    async def get(self, session_id):
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


def _context_runtime(**overrides):
    values = {
        "config": SimpleNamespace(model=ModelSection(context_window=1000)),
        "items": SimpleNamespace(list=_items_list),
        "instructions": _Instructions(),
        "skills": _Skills([{"name": "deploy", "description": "ship it"}]),
        "models": _Models("m1"),
        "autocompact": _Autocompact({"value": "auto", "tokens": 900, "floor": 1, "ceiling": 1000, "source": "model"}),
        "tool_specs": lambda: [SimpleNamespace(description="read a file", input_schema={"type": "object"})],
    }
    values.update(overrides)
    runtime = SimpleNamespace(**values)

    async def resolve_workspace(session_id):
        return "/repo"

    runtime._resolve_session_workspace = resolve_workspace
    return runtime


async def _items_list(session_id, include_hidden=False):
    assert include_hidden is False
    return [_Item("hello"), _Item(None)]


async def test_context_report_splits_the_prompt_into_measured_categories():
    runtime = _context_runtime()
    report = await context_report(runtime, "s1")
    assert report["model"] == "m1"
    assert report["window"] == 1000
    assert report["window_source"] == {"kind": "config", "key": "[model] context_window"}
    assert report["autocompact"]["enabled"] is False
    assert "manual" in report["autocompact"]["reason"]
    assert report["autocompact_setting"]["tokens"] == 900
    assert report["buffer"] == 100
    categories = report["categories"]
    # memory is the two injected files, skills is the index line, and the
    # system prompt is the remainder - no character is double counted.
    assert categories["memory"] > 0
    assert categories["skills"] == (len("- deploy: ship it") + 3) // 4
    assert categories["system tools"] > 0
    assert categories["messages"] == (len("hello") + 3) // 4
    assert categories["system prompt"] >= 1
    assert report["used"] == sum(categories.values())
    assert report["free"] == 1000 - report["used"]
    assert report["pct"] == round(100 * report["used"] / 1000, 1)
    assert [row["kind"] for row in report["memory_files"]] == ["instruction", "memory:user"]
    assert [row["name"] for row in report["unaccounted"]] == [
        "mcp tools",
        "mcp instructions",
        "custom agents",
        "deferred tools",
    ]
    assert runtime.instructions.calls[0]["session_id"] == "s1"
    assert runtime.instructions.calls[0]["runtime"] is runtime


async def test_context_report_omits_an_empty_skills_row():
    runtime = _context_runtime(skills=_Skills([]))
    report = await context_report(runtime, "s1")
    assert "skills" not in report["categories"]


async def test_context_report_falls_back_when_services_are_missing():
    runtime = _context_runtime(skills=None, models=None, autocompact=None)
    runtime.config.model.autocompact_threshold = 0.5
    report = await context_report(runtime, "s1")
    assert report["model"] == runtime.config.model.name
    assert report["autocompact_setting"]["source"] == "model"
    assert report["autocompact_setting"]["tokens"] == 500
    assert "skills" not in report["categories"]


async def test_context_report_survives_broken_services():
    runtime = _context_runtime(
        skills=_Skills(RuntimeError("bad manifest")),
        models=_Models(RuntimeError("no session")),
        autocompact=_Autocompact(RuntimeError("gone")),
    )
    report = await context_report(runtime, "s1")
    assert report["model"] == runtime.config.model.name
    assert report["autocompact_setting"]["tokens"] == 900


async def test_context_report_with_a_zero_window_reports_zero_percent():
    runtime = _context_runtime(
        config=SimpleNamespace(
            model=SimpleNamespace(context_window=0, autocompact_threshold=0.9, name="zero")
        )
    )
    report = await context_report(runtime, "s1")
    assert report["pct"] == 0.0
    assert report["free"] == 0
    assert report["buffer"] == 0


def test_estimate_rounds_up_by_four_characters():
    assert usage_mod._estimate("") == 0
    assert usage_mod._estimate("a") == 1
    assert usage_mod._estimate("abcd") == 1
    assert usage_mod._estimate("abcde") == 2


def test_unaccounted_entries_all_carry_a_reason():
    assert usage_mod.UNACCOUNTED
    for name, reason in usage_mod.UNACCOUNTED.items():
        assert name and reason


def test_fmt_tokens_scales_to_k_and_m():
    assert usage_mod._fmt_tokens(999) == "999"
    assert usage_mod._fmt_tokens(1_000) == "1.0k"
    assert usage_mod._fmt_tokens(1_500) == "1.5k"
    assert usage_mod._fmt_tokens(1_000_000) == "1.0M"
    assert usage_mod._fmt_tokens(2_250_000) == "2.2M"
