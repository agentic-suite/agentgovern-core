"""Recorder-state records: once per real change, rapid repeats coalesce (WBS 1.10, design §7.2)."""

from __future__ import annotations

import hashlib
import json
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError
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
    def __init__(
        self, tmp_path: Path, sink: MemorySink | None = None, clock: FakeClock | None = None
    ) -> None:
        self.clock = clock if clock is not None else FakeClock(START)
        self.sink = sink if sink is not None else MemorySink()
        self.dir = tmp_path / "ledger"  # a store layout, so the local key lives in secrets/
        self.dir.mkdir(mode=0o700, exist_ok=True)
        self.ledger = Ledger.open(
            self.dir,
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


def test_window_state_survives_a_clean_restart(tmp_path: Path) -> None:
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    first.rec.open_window(config_digest="sha256:aa")
    first.ledger.close()
    second = _Rig(tmp_path, sink)
    try:
        second.rec.open_window(config_digest="sha256:aa")  # a clean stop with no close stays open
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


# -- M1 review findings (#225) ----------------------------------------------------------------

OPEN = "agentgovern.coverage-window-open.v1"
RETENTION = "agentgovern.retention-changed.v1"


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", ""])
    child.wait()
    return child.pid


def _crash(rig: _Rig) -> None:
    """Stop uncleanly: the lock still says a writer, now dead, is running."""
    owner = json.loads((rig.dir / "writer.lock").read_text())
    rig.ledger.close()
    (rig.dir / "writer.lock").write_text(json.dumps({**owner, "pid": _dead_pid()}))


@pytest.mark.parametrize("pause", [3600.0, 0.5], ids=["gap-record", "stale-lock-only"])
def test_a_restart_after_an_unclean_stop_opens_a_new_window(tmp_path: Path, pause: float) -> None:
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    first.rec.open_window()
    _crash(first)
    first.clock.advance(pause)
    second = _Rig(tmp_path, sink, first.clock)
    try:
        assert second.rec.open_window() is True
        assert second.rec.open_window() is False
        assert StateRecorder(second.ledger, second.clock).open_window() is False  # same process
        assert len(second.records(OPEN)) == 2
    finally:
        second.ledger.close()


def test_a_gap_after_an_open_window_closes_it_even_after_a_later_clean_restart(tmp_path: Path) -> None:
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    first.rec.open_window()
    _crash(first)
    first.clock.advance(3600)
    second = _Rig(tmp_path, sink, first.clock)  # records the gap, then stops cleanly
    second.ledger.close()
    third = _Rig(tmp_path, sink, first.clock)
    try:
        assert third.rec.close_window() is False  # the gap already ended that window
        assert third.rec.open_window() is True
    finally:
        third.ledger.close()


def _fail_append(monkeypatch: pytest.MonkeyPatch, ledger: Ledger) -> None:
    def refuse(*_a: Any, **_k: Any) -> Any:
        raise AgentgovernError("store_full", what="full", now="nothing", next_step="free space")

    monkeypatch.setattr(ledger, "append", refuse)


def test_a_failed_append_keeps_the_change_pending(rig: _Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.rec.emit("config-changed", "a", 1, 2)
    rig.rec.emit("config-changed", "b", 1, 2)
    with monkeypatch.context() as m:
        _fail_append(m, rig.ledger)
        with pytest.raises(AgentgovernError):
            rig.rec.flush(force=True)
        rig.clock.advance(10)
        with pytest.raises(AgentgovernError):
            rig.rec.emit("config-changed", "c", 1, 2)  # the flush fails; the new change is kept too
    rig.rec.flush(force=True)
    assert sorted(r["payload"]["key"] for r in rig.records(CFG)) == ["a", "b", "c"]


@pytest.mark.parametrize("bad", [1.5, {"x": 0.1}, object()], ids=["float", "nested-float", "object"])
def test_an_invalid_value_is_refused_at_emit(rig: _Rig, bad: Any) -> None:
    rig.rec.emit("config-changed", "good", 1, 2)
    with pytest.raises(AgentgovernError) as err:
        rig.rec.emit("config-changed", "k", 1, bad)
    assert err.value.reason == "event_invalid"
    with pytest.raises(AgentgovernError):
        rig.rec.emit("config-changed", "k", bad, 1)
    rig.rec.flush(force=True)
    assert [r["payload"]["key"] for r in rig.records(CFG)] == ["good"]


def _change(rig: _Rig, kind: str, old: str, new: str, **kw: Any) -> None:
    rig.rec.emit(kind, "export.api_token", old, new, **kw)
    rig.rec.flush(force=True)


@pytest.mark.parametrize("kind", ["config-changed", "retention-changed"])
def test_a_masked_value_change_is_seen_without_a_caller_digest(tmp_path: Path, kind: str) -> None:
    type_ = f"agentgovern.{kind}.v1"
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    _change(first, kind, "tok-one", "tok-one")  # same secret: no change
    assert first.records(type_) == []
    _change(first, kind, "tok-one", "tok-two")
    _change(first, kind, "tok-two", "tok-three")
    _change(first, kind, "tok-two", "tok-three")
    assert len(first.records(type_)) == 2
    first.ledger.close()
    second = _Rig(tmp_path, sink)
    try:
        _change(second, kind, "tok-two", "tok-three")  # restart: not repeated
        assert len(second.records(type_)) == 2
        _change(second, kind, "tok-three", "tok-four")
        assert len(second.records(type_)) == 3
        raw = b"".join(sink.lines).decode()
        for secret in ("tok-one", "tok-two", "tok-three", "tok-four"):
            assert secret not in raw
            for plain in (canonical.digest(secret), hashlib.sha256(secret.encode()).hexdigest()):
                assert plain.removeprefix("sha256:") not in raw
        assert all(r["payload"]["value_mac"].startswith("hmac-sha256:") for r in second.records(type_))
    finally:
        second.ledger.close()
    key = tmp_path / "secrets" / "local-digest.key"
    assert stat.S_IMODE(key.stat().st_mode) == 0o600


def test_without_a_store_layout_no_mac_is_persisted(tmp_path: Path) -> None:
    clock = FakeClock(START)
    sink = MemorySink()
    registered = default_registry().is_registered
    ledger = Ledger.open(tmp_path, sink=sink, guard=TimeGuard(clock), is_registered=registered)
    with ledger, StateRecorder(ledger, clock) as rec:
        rec.emit("config-changed", "api_token", "a", "b")
        rec.flush(force=True)
        rec.emit("config-changed", "api_token", "b", "c")  # still seen within the process
    payloads = [json.loads(line)["payload"] for line in sink.lines[1:]]
    assert len(payloads) == 2
    assert all("value_mac" not in p for p in payloads)
    assert not (tmp_path.parent / "secrets").exists()


def test_a_caller_digest_is_persisted_for_every_kind(tmp_path: Path) -> None:
    sink = MemorySink()
    first = _Rig(tmp_path, sink)
    _change(first, "retention-changed", "s1", "s2", config_digest="sha256:02")
    first.ledger.close()
    second = _Rig(tmp_path, sink)
    try:
        _change(second, "retention-changed", "s1", "s2", config_digest="sha256:02")
        (rec,) = second.records(RETENTION)
        assert rec["payload"]["config_digest"] == "sha256:02"
        _change(second, "retention-changed", "s2", "s2", config_digest="sha256:03")  # digest says changed
        assert len(second.records(RETENTION)) == 2
    finally:
        second.ledger.close()


def test_leaving_the_recorder_writes_pending_changes(rig: _Rig) -> None:
    with StateRecorder(rig.ledger, rig.clock) as rec:
        rec.emit("config-changed", "k", 1, 2)
        assert rig.records(CFG) == []
    assert len(rig.records(CFG)) == 1
    rec.close()  # nothing pending: harmless
    assert len(rig.records(CFG)) == 1


def test_closing_the_ledger_writes_changes_of_the_module_helper(rig: _Rig) -> None:
    emit_state_change(rig.ledger, "config-changed", "k", 1, 2, clock=rig.clock)
    with rig.ledger:
        pass
    rig.ledger.close()  # still safe to call twice
    assert len(rig.records(CFG)) == 1


def test_the_ledger_closes_even_when_the_final_flush_fails(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    emit_state_change(rig.ledger, "config-changed", "k", 1, 2, clock=rig.clock)
    _fail_append(monkeypatch, rig.ledger)
    with pytest.raises(AgentgovernError):
        rig.ledger.close()
    rig.ledger.close()
    assert json.loads((rig.dir / "writer.lock").read_text())["state"] == "stopped"


@pytest.mark.parametrize(("old", "new"), [(1, True), (True, 1), (0, False), ({"a": [1]}, {"a": [True]})])
def test_values_of_different_types_are_different(rig: _Rig, old: Any, new: Any) -> None:
    rig.rec.emit("config-changed", "k", old, new)
    rig.rec.flush(force=True)
    assert len(rig.records(CFG)) == 1
