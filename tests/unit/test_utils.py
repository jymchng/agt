"""Unit tests: identifiers, timestamps and path helpers."""

from __future__ import annotations

import pytest

from agt.utils import expand_path, iso_now, new_id, truncate


def test_new_id_prefix_and_uniqueness():
    ids = {new_id("agent") for _ in range(1000)}
    assert len(ids) == 1000
    sample = ids.pop()
    assert sample.startswith("agent_")
    # ULID-style: 26 base32 chars after prefix.
    assert len(sample.split("_", 1)[1]) == 26


def test_new_id_sorts_chronologically():
    import time

    first = new_id("x")
    time.sleep(0.002)  # ensure a different millisecond timestamp bucket
    second = new_id("x")
    assert first < second


def test_iso_now_format():
    value = iso_now()
    assert value.endswith("Z")
    assert "T" in value
    assert len(value) == 24  # YYYY-MM-DDTHH:MM:SS.mmmZ


@pytest.mark.parametrize(
    ("raw", "env", "expected"),
    [
        ("/tmp/x", {}, "/tmp/x"),
        ("$HOME/x", {}, None),  # expanded, value checked below
    ],
)
def test_expand_path(raw, env, expected):
    import os

    for key, value in env.items():
        os.environ[key] = value
    result = expand_path(raw)
    if expected is None:
        assert str(result).endswith("/x")
        assert not str(result).startswith("$")
    else:
        assert str(result) == expected


def test_truncate():
    assert truncate("short") == "short"
    cut = truncate("a" * 100, limit=10)
    assert cut.startswith("a" * 10)
    assert "+90 chars" in cut
