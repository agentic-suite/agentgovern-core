"""0.15 Structured logging (X-9, design base.md section 12.4)."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import stat
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern.clock import FakeClock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_store
from agentgovern.log import (
    OMITTED,
    JsonLinesFormatter,
    get_logger,
    setup_logging,
)
from tests.canary import CANARIES, assert_no_canary

pytestmark = pytest.mark.req("X-9")

T0 = datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> Path:
    root = tmp_path / "store"
    ensure_store(root)
    return root


@pytest.fixture(autouse=True)
def _reset_logger() -> Iterator[None]:
    yield
    logger = logging.getLogger("agentgovern")
    for handler in _file_handlers():
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(logging.NOTSET)


def _file_handlers() -> list[logging.FileHandler]:
    return [h for h in logging.getLogger("agentgovern").handlers if isinstance(h, logging.FileHandler)]


def _lines(store: Path) -> list[str]:
    for handler in _file_handlers():
        handler.flush()
    text = (store / "logs" / "agentgovern.log").read_text(encoding="utf-8")
    return text.split("\n")[:-1] if text else []


def _records(store: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in _lines(store)]


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_record_shape_and_clock_timestamp(store: Path) -> None:
    clock = FakeClock(T0)
    setup_logging(store, clock)
    get_logger("agentgovern.unit").info("hello %s", "world", extra={"run": "r1", "n": 3})
    (rec,) = _records(store)
    assert rec["ts"] == "2026-01-02T03:04:05.678000Z"
    assert rec["level"] == "INFO"
    assert rec["logger"] == "agentgovern.unit"
    assert rec["msg"] == "hello world"
    assert rec["fields"] == {"run": "r1", "n": 3}


def test_get_logger_is_child_of_agentgovern() -> None:
    assert get_logger("proxy").name == "agentgovern.proxy"
    assert get_logger("agentgovern.proxy").name == "agentgovern.proxy"
    assert get_logger("agentgovern").name == "agentgovern"


def test_timestamp_follows_fake_clock(store: Path) -> None:
    clock = FakeClock(T0)
    log = setup_logging(store, clock)
    log.info("a")
    clock.advance(60)
    log.info("b")
    first, second = _records(store)
    assert first["ts"] == "2026-01-02T03:04:05.678000Z"
    assert second["ts"] == "2026-01-02T03:05:05.678000Z"


@pytest.mark.parametrize("canary", CANARIES, ids=lambda c: c.marker)
def test_canary_never_reaches_file(store: Path, canary: Any) -> None:
    log = setup_logging(store, FakeClock(T0))
    log.info(canary.text)
    log.info("as field", extra={"detail": canary.text, "nested": {"x": [canary.text]}})
    log.info("as key", extra={"password": canary.text})
    log.warning("as arg %s", canary.text)
    raw = (store / "logs" / "agentgovern.log").read_text(encoding="utf-8")
    assert_no_canary(raw)


@pytest.mark.parametrize(
    "text",
    [
        "line1\nline2",
        "line1\r\nline2\rline3",
        "\x1b[31mred\x1b[0m",
        "bell\x07 nul\x00 del\x7f",
        "c1\x85\x9b csi",
        "sep\u2028one\u2029two\u0085",
        "fake\n" + '{"ts":"x","level":"CRITICAL","msg":"forged"}',
    ],
)
def test_injection_is_neutralised(store: Path, text: str) -> None:
    log = setup_logging(store, FakeClock(T0))
    log.info(text, extra={"f": text, text: text})
    log.info("after")
    raw = (store / "logs" / "agentgovern.log").read_bytes()
    assert raw.count(b"\n") == 2
    assert b"\r" not in raw
    for byte in raw.replace(b"\n", b""):
        assert 0x20 <= byte < 0x7F
    first, second = _records(store)
    assert first["level"] == "INFO"
    assert second["msg"] == "after"


def test_unformattable_message_does_not_break_logging(store: Path) -> None:
    log = setup_logging(store, FakeClock(T0))
    (handler,) = _file_handlers()
    record = logging.LogRecord("agentgovern", logging.INFO, __file__, 1, "bad %d", ("x",), None)
    handler.handle(record)
    log.info("ok")
    first, second = _records(store)
    assert first["msg"] == "bad %d"
    assert second["msg"] == "ok"


def test_non_json_field_values_are_stringified_then_redacted(store: Path) -> None:
    canary = CANARIES[2]
    log = setup_logging(store, FakeClock(T0))

    class Thing:
        def __repr__(self) -> str:
            return canary.text

        __str__ = __repr__

    log.info("x", extra={"thing": Thing(), "when": T0, "path": Path("/a/b")})
    (rec,) = _records(store)
    assert rec["fields"]["path"] == "/a/b"
    assert_no_canary(json.dumps(rec))


@pytest.mark.parametrize("key", ["payload", "arguments", "content", "prompt", "response"])
def test_payload_fields_dropped_at_info(store: Path, key: str) -> None:
    log = setup_logging(store, FakeClock(T0))
    log.info("call", extra={key: {"body": "secret-ish text"}, "kept": "yes", "o": {key: "nested"}})
    (rec,) = _records(store)
    assert rec["fields"][key] == OMITTED
    assert rec["fields"]["o"][key] == OMITTED
    assert rec["fields"]["kept"] == "yes"
    assert "secret-ish" not in json.dumps(rec)


def test_payload_fields_kept_redacted_at_debug(store: Path) -> None:
    canary = CANARIES[2]
    log = setup_logging(store, FakeClock(T0), level="DEBUG")
    log.debug("call", extra={"payload": {"body": "visible text", "tok": canary.text}})
    log.info("info", extra={"payload": "hidden"})
    debug_rec, info_rec = _records(store)
    assert debug_rec["fields"]["payload"]["body"] == "visible text"
    assert_no_canary(json.dumps(debug_rec))
    assert info_rec["fields"]["payload"] == OMITTED


def test_level_filter(store: Path) -> None:
    log = setup_logging(store, FakeClock(T0), level="WARNING")
    log.info("no")
    log.warning("yes")
    assert [r["msg"] for r in _records(store)] == ["yes"]


def test_exception_renders_type_and_redacted_message_only(store: Path) -> None:
    canary = CANARIES[4]
    log = setup_logging(store, FakeClock(T0))
    secret_local = canary.text  # noqa: F841 - would appear in a traceback-with-locals dump
    try:
        raise ValueError(f"boom {canary.text}\nsecond line")
    except ValueError:
        log.exception("failed")
    raw = (store / "logs" / "agentgovern.log").read_text(encoding="utf-8")
    assert "Traceback" not in raw
    assert "File " not in raw
    assert "test_log.py" not in raw
    assert_no_canary(raw)
    (rec,) = _records(store)
    assert rec["exc"]["type"] == "ValueError"
    assert rec["exc"]["msg"].startswith("boom ")
    assert len(_lines(store)) == 1


def test_exception_without_instance_is_ignored() -> None:
    fmt = JsonLinesFormatter(FakeClock(T0))
    record = logging.LogRecord("agentgovern", logging.ERROR, __file__, 1, "m", (), (ValueError, None, None))  # type: ignore[arg-type]
    assert "exc" not in json.loads(fmt.format(record))


def test_file_and_dir_modes(store: Path) -> None:
    setup_logging(store, FakeClock(T0)).info("x")
    assert _mode(store / "logs") == 0o700
    assert _mode(store / "logs" / "agentgovern.log") == 0o600


def test_preexisting_log_file_is_appended_not_replaced(store: Path) -> None:
    path = store / "logs" / "agentgovern.log"
    path.write_text("old\n", encoding="utf-8")
    path.chmod(0o600)
    setup_logging(store, FakeClock(T0)).info("new")
    assert path.read_text(encoding="utf-8").startswith("old\n")
    assert len(_lines(store)) == 2


def test_logs_dir_created_when_missing(tmp_path: Path) -> None:
    root = tmp_path / "bare"
    root.mkdir(mode=0o700)
    setup_logging(root, FakeClock(T0)).info("x")
    assert _mode(root / "logs") == 0o700
    assert _mode(root / "logs" / "agentgovern.log") == 0o600


def test_rotation_keeps_five_backups_all_0600(store: Path) -> None:
    log = setup_logging(store, FakeClock(T0), max_bytes=400, backup_count=5)
    for i in range(80):
        log.info("record number %d with some padding to fill the file", i)
    logs = store / "logs"
    names = sorted(p.name for p in logs.iterdir())
    assert names == [
        "agentgovern.log",
        "agentgovern.log.1",
        "agentgovern.log.2",
        "agentgovern.log.3",
        "agentgovern.log.4",
        "agentgovern.log.5",
    ]
    for p in logs.iterdir():
        assert _mode(p) == 0o600
        assert p.stat().st_size <= 400 + 400
    assert _mode(logs) == 0o700


def test_default_rotation_limits(store: Path) -> None:
    setup_logging(store, FakeClock(T0))
    (handler,) = _file_handlers()
    assert isinstance(handler, logging.handlers.RotatingFileHandler)
    assert handler.maxBytes == 10 * 1024 * 1024
    assert handler.backupCount == 5


def test_setup_is_idempotent(store: Path) -> None:
    a = setup_logging(store, FakeClock(T0))
    b = setup_logging(store, FakeClock(T0), level="DEBUG")
    assert a is b
    assert len(_file_handlers()) == 1
    assert a.propagate is False
    a.info("once")
    assert len(_lines(store)) == 1
    assert b.level == logging.DEBUG


def test_no_propagation_to_root(store: Path) -> None:
    seen: list[logging.LogRecord] = []

    class Spy(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record)

    root = logging.getLogger()
    spy = Spy()
    root.addHandler(spy)
    try:
        setup_logging(store, FakeClock(T0)).info("x")
    finally:
        root.removeHandler(spy)
    assert seen == []


def test_symlinked_log_is_refused_and_target_untouched(store: Path, tmp_path: Path) -> None:  # M0-CR-02
    victim = tmp_path / "victim"
    victim.write_text("keep\n")
    victim.chmod(0o644)
    (store / "logs" / "agentgovern.log").symlink_to(victim)
    with pytest.raises(AgentgovernError) as err:
        setup_logging(store, FakeClock(T0)).info("x")
    assert err.value.reason == "store_unwritable"
    assert victim.read_text() == "keep\n"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644


def test_handler_open_never_follows_a_link(store: Path, tmp_path: Path) -> None:  # M0-CR-02
    logger = setup_logging(store, FakeClock(T0))
    handler = next(h for h in logger.handlers if isinstance(h, logging.handlers.RotatingFileHandler))
    victim = tmp_path / "victim"
    victim.write_text("keep\n")
    victim.chmod(0o644)
    live = store / "logs" / "agentgovern.log"
    live.unlink()
    live.symlink_to(victim)  # planted after the rollover renamed the live file
    with pytest.raises(OSError):  # noqa: PT011 - ELOOP
        handler._open()
    assert victim.read_text() == "keep\n"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644


def test_non_regular_log_is_refused(store: Path) -> None:  # M0-CR-02
    live = store / "logs" / "agentgovern.log"
    live.unlink(missing_ok=True)
    os.mkfifo(live)
    with pytest.raises(AgentgovernError):
        setup_logging(store, FakeClock(T0))
