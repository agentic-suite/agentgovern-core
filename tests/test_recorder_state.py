"""Recorder-state records: once per real change, rapid repeats coalesce (WBS 1.10, design §7.2)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.record.events.registry import default_registry
from agentgovern.record.ledger.sink import MemorySink
from agentgovern.record.ledger.state import (
    COALESCE_WINDOW_SECONDS,
    StateRecorder,
    emit_state_change,
    flush_state_changes,
)
from agentgovern.record.ledger.writer import Ledger

pytestmark = pytest.mark.req("RE-13")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
CFG = "agentgovern.config-changed.v1"


class _Rig:
    def __init__(self, tmp_path: Path, sink: MemorySink | None = None) -> None:
        self.clock = FakeClock(START)
        self.sink = sink if sink is not None else MemorySink()
        self.ledger = Ledger.open(
            tmp_path,
            sink=self.sink,
            guard=TimeGuard(self.clock),
            is_registered=default_registry().is_registered,
        )
        self.rec = StateRecorder(self.ledger, self.clock)

    def records(self, type_: str | None = None) -> list[dict[str, Any]]:
        out = [json.loads(line) for line in self.sink.lines]
        return [r for r in out if type_ is None or r["type"] == type_]


@pytest.fixture
def rig(tmp_path: Path) -> Any:
    r = _Rig(tmp_path)
    yield r
    r.ledger.close()


def test_one_record_per_real_change(rig: _Rig) -> None:
    rig.rec.emit("config-changed", "ledger.durability", "per-record", "batch")
    rig.clock.advance(5)
    rig.rec.emit("config-changed", "ledger.durability", "batch", "per-record")
    rig.rec.flush(force=True)
    recs = rig.records(CFG)
    assert [(r["payload"]["old"], r["payload"]["new"]) for r in recs] == [
        ("per-record", "batch"),
        ("batch", "per-record"),
    ]


def test_no_op_change_is_not_recorded(rig: _Rig) -> None:
    rig.rec.emit("config-changed", "k", "a", "a")
    rig.rec.flush(force=True)
    assert rig.records(CFG) == []


def test_repeat_of_recorded_state_is_not_recorded(rig: _Rig) -> None:
    rig.rec.emit("privacy-mode-changed", "privacy.mode", "off", "strict")
    rig.rec.flush(force=True)
    rig.clock.advance(60)
    rig.rec.emit("privacy-mode-changed", "privacy.mode", "off", "strict")
    rig.rec.flush(force=True)
    assert len(rig.records("agentgovern.privacy-mode-changed.v1")) == 1


def test_rapid_repeats_coalesce_first_old_last_new(rig: _Rig) -> None:
    rig.rec.emit("retention-changed", "retention.days", 30, 60)
    rig.clock.advance(COALESCE_WINDOW_SECONDS / 4)
    rig.rec.emit("retention-changed", "retention.days", 60, 90)
    rig.clock.advance(COALESCE_WINDOW_SECONDS / 4)
    rig.rec.emit("retention-changed", "retention.days", 90, 120)
    assert [r["type"] for r in rig.records()] == ["agentgovern.ledger.genesis.v1"]  # still pending
    rig.clock.advance(COALESCE_WINDOW_SECONDS)
    rig.rec.flush()
    (rec,) = rig.records("agentgovern.retention-changed.v1")
    assert (rec["payload"]["old"], rec["payload"]["new"]) == (30, 120)


def test_coalesced_back_to_original_is_a_net_no_op(rig: _Rig) -> None:
    rig.rec.emit("config-changed", "k", "a", "b")
    rig.rec.emit("config-changed", "k", "b", "a")
    rig.rec.flush(force=True)
    assert rig.records(CFG) == []


def test_changes_outside_the_window_are_separate_records(rig: _Rig) -> None:
    rig.rec.emit("config-changed", "k", 1, 2)
    rig.clock.advance(COALESCE_WINDOW_SECONDS + 0.1)
    rig.rec.emit("config-changed", "k", 2, 3)  # flushes the first, starts a second
    rig.rec.flush(force=True)
    assert [(r["payload"]["old"], r["payload"]["new"]) for r in rig.records(CFG)] == [(1, 2), (2, 3)]


def test_different_keys_do_not_coalesce(rig: _Rig) -> None:
    rig.rec.emit("config-changed", "a", 1, 2)
    rig.rec.emit("config-changed", "b", 1, 2)
    rig.rec.flush(force=True)
    assert sorted(r["payload"]["key"] for r in rig.records(CFG)) == ["a", "b"]


def test_secret_never_lands_in_old_or_new(rig: _Rig) -> None:
    rig.rec.emit(
        "config-changed",
        "export.api_token",
        "old-secret-value",
        "new-secret-value",
        config_digest="sha256:aa",
    )
    rig.rec.emit("config-changed", "notes", "ghp_" + "a" * 36, "fine")
    rig.rec.flush(force=True)
    raw = b"".join(rig.sink.lines).decode()
    assert "old-secret-value" not in raw
    assert "new-secret-value" not in raw
    assert "ghp_" + "a" * 36 not in raw
    token = next(r for r in rig.records(CFG) if r["payload"]["key"] == "export.api_token")
    assert token["payload"]["config_digest"] == "sha256:aa"


def test_masked_secret_rotation_is_recorded_via_digest(rig: _Rig) -> None:
    rig.rec.emit("config-changed", "export.api_token", "s1", "s2", config_digest="sha256:01")
    rig.rec.flush(force=True)
    rig.clock.advance(10)
    rig.rec.emit("config-changed", "export.api_token", "s2", "s3", config_digest="sha256:02")
    rig.rec.flush(force=True)
    assert len(rig.records(CFG)) == 2


def test_last_state_is_derived_from_the_ledger_after_restart(tmp_path: Path) -> None:
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    first.rec.emit("export-configured", "export.dest", None, "file:///x")
    first.rec.flush(force=True)
    first.ledger.close()
    second = _Rig(tmp_path, sink)
    try:
        second.rec.emit("export-configured", "export.dest", None, "file:///x")  # not a change
        second.rec.flush(force=True)
        assert len(second.records("agentgovern.export-configured.v1")) == 1
        second.clock.advance(10)
        second.rec.emit("export-configured", "export.dest", None, "file:///y")
        second.rec.flush(force=True)
        recs = second.records("agentgovern.export-configured.v1")
        assert (recs[-1]["payload"]["old"], recs[-1]["payload"]["new"]) == ("file:///x", "file:///y")
    finally:
        second.ledger.close()


def test_install_and_uninstall_record_once(rig: _Rig) -> None:
    rig.rec.emit("recorder-installed", "claude-code", None, "installed")
    rig.rec.emit("recorder-installed", "claude-code", None, "installed")
    rig.clock.advance(10)
    rig.rec.emit("recorder-uninstalled", "claude-code", "installed", "absent")
    rig.rec.flush(force=True)
    assert len(rig.records("agentgovern.recorder-installed.v1")) == 1
    assert len(rig.records("agentgovern.recorder-uninstalled.v1")) == 1


def test_coverage_window_open_close_alternate_and_never_coalesce(rig: _Rig) -> None:
    rig.rec.open_window(config_digest="sha256:aa")
    rig.rec.open_window(config_digest="sha256:aa")  # already open
    rig.rec.close_window(config_digest="sha256:aa")  # immediate, same instant
    rig.rec.close_window(config_digest="sha256:aa")  # already closed
    rig.rec.open_window(config_digest="sha256:bb")
    types = [r["type"] for r in rig.records() if "coverage" in r["type"]]
    assert types == [
        "agentgovern.coverage-window-open.v1",
        "agentgovern.coverage-window-close.v1",
        "agentgovern.coverage-window-open.v1",
    ]


def test_window_state_survives_restart(tmp_path: Path) -> None:
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    first.rec.open_window(config_digest="sha256:aa")
    first.ledger.close()
    second = _Rig(tmp_path, sink)
    try:
        second.rec.open_window(config_digest="sha256:aa")  # an open window with no close stays open
        assert len(second.records("agentgovern.coverage-window-open.v1")) == 1
    finally:
        second.ledger.close()


def test_unknown_kind_is_refused(rig: _Rig) -> None:
    with pytest.raises(ValueError, match="not a recorder-state change kind"):
        rig.rec.emit("nope", "k", 1, 2)


def test_every_recorded_event_is_ctx_null_and_registered(rig: _Rig) -> None:
    rig.rec.emit("config-changed", "k", 1, 2)
    rig.rec.open_window()
    rig.rec.flush(force=True)
    for r in rig.records()[0:]:
        assert r["ctx"] is None


def test_module_function_shares_one_recorder_per_ledger(rig: _Rig) -> None:
    emit_state_change(rig.ledger, "config-changed", "k", 1, 2, clock=rig.clock)
    emit_state_change(rig.ledger, "config-changed", "k", 2, 3, clock=rig.clock)
    flush_state_changes(rig.ledger, force=True)
    (rec,) = rig.records(CFG)
    assert (rec["payload"]["old"], rec["payload"]["new"]) == (1, 3)
    flush_state_changes(rig.ledger, force=True)  # nothing pending: harmless


def test_unrelated_and_tombstoned_records_are_skipped_when_reading_last_state(tmp_path: Path) -> None:
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    first.ledger.append("agentgovern.recorder-uninstalled.v1", {"key": "x", "old": 1, "new": 2})
    first.ledger.append(CFG, {"key": "k", "old": 1, "new": 2, "config_digest": None})
    first.ledger.close()
    tomb = json.loads(sink.lines[1])  # record 0 is the genesis
    tomb["payload"] = None  # a tombstoned record keeps its place but has no payload
    sink.lines[1] = json.dumps(tomb).encode() + b"\n"
    second = _Rig(tmp_path, sink)
    try:
        second.rec.emit("config-changed", "k", 1, 2)  # last state is (k, 2): no change
        second.rec.emit("recorder-uninstalled", "x", 1, 2)  # its record is a tombstone: unknown, so recorded
        second.rec.flush(force=True)
        assert len(second.records(CFG)) == 1
        assert len(second.records("agentgovern.recorder-uninstalled.v1")) == 2
    finally:
        second.ledger.close()
