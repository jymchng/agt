"""Coverage for the shared utility helpers (``agt.utils``)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from agt import utils


# ── timestamps ───────────────────────────────────────────────────────────────
def test_iso_converts_to_utc_and_trims_to_millis():
    local = datetime(2026, 12, 6, 14, 30, 5, 123456, tzinfo=timezone(timedelta(hours=2)))
    assert utils.iso(local) == "2026-12-06T12:30:05.123Z"


def test_utc_now_is_aware_utc():
    now = utils.utc_now()
    assert now.tzinfo is UTC
    assert (datetime.now(UTC) - now).total_seconds() < 5


# ── logging ─────────────────────────────────────────────────────────────────
@pytest.fixture()
def clean_agt_logger():
    root = logging.getLogger("agt")
    before = list(root.handlers)
    yield root
    for handler in list(root.handlers):
        if handler not in before:
            handler.close()
    root.handlers[:] = before


def test_setup_logging_replaces_handlers_and_sets_level(clean_agt_logger):
    clean_agt_logger.addHandler(logging.NullHandler())
    utils.setup_logging("debug")
    assert clean_agt_logger.level == logging.DEBUG
    assert clean_agt_logger.propagate is False
    assert len(clean_agt_logger.handlers) == 1
    assert isinstance(clean_agt_logger.handlers[0], logging.StreamHandler)


def test_setup_logging_writes_a_log_file(clean_agt_logger, tmp_path):
    log_file = tmp_path / "nested" / "agt.log"
    utils.setup_logging("INFO", log_file)
    logging.getLogger("agt.coverage").info("hello from the coverage test")
    for handler in clean_agt_logger.handlers:
        handler.flush()
    text = log_file.read_text()
    assert "hello from the coverage test" in text
    assert any(isinstance(h, logging.FileHandler) for h in clean_agt_logger.handlers)


def test_setup_logging_unknown_level_falls_back_to_info(clean_agt_logger):
    utils.setup_logging("not-a-level")
    assert clean_agt_logger.level == logging.INFO


# ── peer credentials ────────────────────────────────────────────────────────
class _Sock:
    def __init__(self, raw: bytes | Exception):
        self.raw = raw
        self.calls: list[tuple[int, int, int]] = []

    def getsockopt(self, level: int, optname: int, buflen: int):
        self.calls.append((level, optname, buflen))
        if isinstance(self.raw, Exception):
            raise self.raw
        return self.raw


def test_peer_credentials_none_without_a_socket():
    assert utils.peer_credentials(None) is None


def test_peer_credentials_unpacks_pid_uid_gid():
    import socket
    import struct

    sock = _Sock(struct.pack("3i", 4321, 1000, 1001))
    assert utils.peer_credentials(sock) == (1000, 4321, 1001)
    assert sock.calls == [(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)]


@pytest.mark.parametrize("failure", [OSError("gone"), AttributeError("no getsockopt"), ValueError("short")])
def test_peer_credentials_failures_return_none(failure):
    assert utils.peer_credentials(_Sock(failure)) is None


# ── paths ──────────────────────────────────────────────────────────────────
def test_expand_path_expands_env_and_user(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AGT_TEST_DIR", "sub")
    assert utils.expand_path("~/x") == tmp_path / "x"
    assert utils.expand_path("$AGT_TEST_DIR/file") == Path("sub/file")


def test_expand_path_keeps_tilde_when_no_home(monkeypatch):
    def refuse(self):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "expanduser", refuse)
    assert utils.expand_path("~/missing") == Path("~/missing")


def test_truncate_keeps_short_text_and_marks_long_text():
    assert utils.truncate("abc", limit=3) == "abc"
    assert utils.truncate("abcd", limit=3) == "abc... [+1 chars]"
