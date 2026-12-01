"""Continuous verification: tip, record, span, full layers, the tripwire, health (design §8.3-8.4, 1.6)."""

from __future__ import annotations

import os
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.doctor import DoctorContext, build_context, run_checks
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger import checkpoint as cp
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.envelope import Envelope
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sqlite import DB_NAME
from agentgovern.record.ledger.writer import Ledger
from tests.checkpoint_support import (
    SINKS,
    START,
    TYPE,
    corrupt,
    fill,
    open_ledger,
    segment_file,
)

pytestmark = pytest.mark.req("RE-7")


# ------------------------------------------------ acceptance: a seeded edit is caught within one append


@pytest.mark.parametrize("kind", SINKS)
def test_a_seeded_edit_in_a_sealed_segment_is_caught_within_one_append(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 23)  # segments 1 and 2 sealed, segment 3 open
        assert _state(ledger) == "recording"
        corrupt(tmp_path, kind, 3)  # a record in the first, sealed segment
        with pytest.raises(AgentgovernError) as caught:
            ledger.append(TYPE, {"n": 99})  # one append
        assert _state(ledger) == "stopped"
        assert ledger.health.reason == "chain_broken"
        assert "payload_mismatch at seq 3" in ledger.health.detail
        assert caught.value.reason == "chain_broken"


@pytest.mark.parametrize("kind", SINKS)
def test_a_stopped_writer_does_not_extend_the_broken_chain(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 12)
        corrupt(tmp_path, kind, 1)
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 1})
        tip = ledger.tip
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 2})
        assert ledger.tip == tip
        assert ledger.sink.tip() == tip


@pytest.mark.parametrize("kind", SINKS)
def test_an_edit_in_the_open_segment_is_caught_too(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=50) as ledger:
        fill(ledger, 6)
        corrupt(tmp_path, kind, 2)
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 99})
        assert _state(ledger) == "stopped"


@pytest.mark.parametrize("kind", SINKS)
def test_a_rewrite_with_recomputed_hashes_is_caught_by_the_checkpoint_at_start(
    tmp_path: Path, kind: str
) -> None:
    """The chain alone passes; only the checkpoint's head_hash gives the rewrite away (design §13.2)."""
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 8)
    _rewrite_with_new_hashes(tmp_path, kind, from_seq=2, to_seq=7)
    assert verify_chain(_stored(tmp_path, kind)).intact  # the chain alone is fooled
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        assert _state(ledger) == "stopped"
        assert "checkpoint_head_mismatch at seq 4" in ledger.health.detail


@pytest.mark.parametrize("kind", SINKS)
def test_a_rewrite_of_a_running_ledger_is_caught_at_the_next_append(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 8)
        _rewrite_with_new_hashes(tmp_path, kind, from_seq=2, to_seq=7)
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 99})
        assert _state(ledger) == "stopped"


@pytest.mark.parametrize("kind", SINKS)
def test_an_untouched_ledger_never_trips(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 60)
        assert _state(ledger) == "recording"


@pytest.mark.parametrize("kind", SINKS)
def test_a_change_that_still_verifies_degrades_instead_of_stopping(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 12)
        _touch(tmp_path, kind)
        ledger.append(TYPE, {"n": 99})  # still appends
        assert _state(ledger) == "degraded"
        assert ledger.health.reason == "ledger_changed"
        ledger.append(TYPE, {"n": 100})  # the tripwire re-baselined; degraded does not repeat or stop
        assert _state(ledger) == "degraded"


# ------------------------------------------------------- the layers below the tripwire


def _state(ledger: Ledger) -> str:
    return ledger.health.state


def _blind(ledger: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """An attacker who defeats the stat tripwire (a clock set back, a raw device write)."""
    monkeypatch.setattr(ledger.sink, "tripwire", lambda: ())
    ledger._monitor._token = ()  # the writer's last look, taken before the attacker defeated it


def test_restoring_mtime_does_not_hide_an_edit_from_the_tripwire(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=50) as ledger:
        fill(ledger, 4)
        corrupt(tmp_path, "jsonl", 1, keep_stat=True)  # ctime still moves
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 10})


def test_the_tripwire_is_not_a_security_boundary_the_periodic_full_verify_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the tripwire beaten, the count-based full verify still finds the edit."""
    with open_ledger(tmp_path, "jsonl", every=50, full_verify_every=6) as ledger:
        fill(ledger, 4)
        _blind(ledger, monkeypatch)
        corrupt(tmp_path, "jsonl", 1)
        ledger.append(TYPE, {"n": 10})
        assert _state(ledger) == "recording"  # tripwire blind, full verify not yet due
        ledger.append(TYPE, {"n": 11})  # the sixth record since the full verify at start
        assert _state(ledger) == "stopped"
        assert "payload_mismatch at seq 1" in ledger.health.detail


def test_the_hourly_full_verify_uses_the_injected_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock(START)
    with open_ledger(tmp_path, "jsonl", every=50, clock=clock) as ledger:
        fill(ledger, 4)
        _blind(ledger, monkeypatch)
        corrupt(tmp_path, "jsonl", 1)
        clock.advance(timedelta(minutes=59))
        ledger.append(TYPE, {"n": 10})
        assert _state(ledger) == "recording"
        clock.advance(timedelta(minutes=2))
        ledger.append(TYPE, {"n": 11})
        assert _state(ledger) == "stopped"


def test_the_span_check_at_a_checkpoint_finds_an_edit_the_tripwire_missed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, "jsonl", every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 3)
        _blind(ledger, monkeypatch)
        corrupt(tmp_path, "jsonl", 1)
        ledger.append(TYPE, {"n": 3})
        assert _state(ledger) == "recording"
        ledger.append(TYPE, {"n": 4})  # seq 4 closes the span
        assert _state(ledger) == "stopped"
        assert "payload_mismatch at seq 1" in ledger.health.detail
        assert cp.read_sidecars(tmp_path).checkpoints == []  # no checkpoint blesses a broken span


class _LyingSink(JsonlSink):
    """Writes a line other than the one it was given: the write that did not land as computed."""

    def append(self, lines: Any, *, sync: bool) -> None:
        super().append([ln.replace(b'"n":3', b'"n":8') for ln in lines], sync=sync)


def test_the_record_check_catches_a_write_that_did_not_land_as_computed(tmp_path: Path) -> None:
    with open_ledger(tmp_path, sink=_LyingSink(), every=50) as ledger:
        fill(ledger, 3)
        ledger.append(TYPE, {"n": 3})
        assert _state(ledger) == "stopped"
        assert ledger.health.reason == "chain_broken"
        assert "record_mismatch" in ledger.health.detail


def test_a_failed_checkpoint_write_degrades_without_losing_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 4)

        def boom(seq: int, body: bytes) -> bytes | None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(ledger.sink, "put_checkpoint", boom)
        env = ledger.append(TYPE, {"n": 4})
        assert env.seq == 4
        assert _state(ledger) == "degraded"
        assert ledger.health.reason == "store_full"
        monkeypatch.undo()
        fill(ledger, 10)  # the next boundary writes a checkpoint covering both spans
    assert [p.seq for p in cp.read_sidecars(tmp_path).checkpoints] == [9]


def test_a_failed_checkpoint_write_through_the_layout_error_degrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_ledger(tmp_path, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 4)

        def boom(seq: int, body: bytes) -> bytes | None:
            raise AgentgovernError("store_unwritable", what="no", now="no", next_step="no")

        monkeypatch.setattr(ledger.sink, "put_checkpoint", boom)
        ledger.append(TYPE, {"n": 4})
        assert (_state(ledger), ledger.health.reason) == ("degraded", "store_unwritable")


# ------------------------------------------------------- start and existing health


@pytest.mark.parametrize("kind", SINKS)
def test_an_edit_made_while_the_writer_was_down_is_found_at_start(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 15)
    corrupt(tmp_path, kind, 6)
    with open_ledger(tmp_path, kind, every=5, segment_checkpoints=2) as ledger:
        assert _state(ledger) == "stopped"
        assert "payload_mismatch at seq 6" in ledger.health.detail
        with pytest.raises(AgentgovernError):
            ledger.append(TYPE, {"n": 99})


def test_a_torn_tail_degrade_is_not_lost_by_a_clean_start_verify(tmp_path: Path) -> None:
    with open_ledger(tmp_path, every=50) as ledger:
        fill(ledger, 3)
    with segment_file(tmp_path).open("ab") as handle:
        handle.write(b'{"seq":3,"half')
    with open_ledger(tmp_path, every=50) as ledger:
        assert (_state(ledger), ledger.health.reason) == ("degraded", "torn_tail_recovered")


def test_a_sink_without_sidecar_storage_gets_no_monitor() -> None:
    from agentgovern.record.ledger.sink import MemorySink  # noqa: PLC0415

    guard = TimeGuard(FakeClock(START))
    assert cp.Monitor.attach(MemorySink(), guard=guard, every=5, segment_checkpoints=2) is None


# ------------------------------------------------------- doctor ledger.chain


def _doctor(home: Path) -> dict[str, tuple[str, str]]:
    ctx: DoctorContext = build_context(env={}, cwd=home, home=home, flag=home / "store", system=None)
    return {r.id: (r.status, r.detail) for r in run_checks(ctx)}


def _ledger_dir(tmp_path: Path) -> Path:
    root = tmp_path / "store" / "ledger"
    root.mkdir(parents=True)
    return root


def test_doctor_ledger_chain_with_no_ledger_is_ok(tmp_path: Path) -> None:
    status, detail = _doctor(tmp_path)["ledger.chain"]
    assert status == "ok"
    assert "no ledger" in detail


@pytest.mark.parametrize("kind", SINKS)
def test_doctor_ledger_chain_reports_an_intact_chain(tmp_path: Path, kind: str) -> None:
    with open_ledger(_ledger_dir(tmp_path), kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 23)
    status, detail = _doctor(tmp_path)["ledger.chain"]
    assert status == "ok"
    assert "23 records" in detail
    assert "4 checkpoints" in detail
    assert "2 sealed segments" in detail


@pytest.mark.parametrize("kind", SINKS)
def test_doctor_ledger_chain_fails_on_a_break_and_never_writes(tmp_path: Path, kind: str) -> None:
    root = _ledger_dir(tmp_path)
    with open_ledger(root, kind, every=5, segment_checkpoints=2) as ledger:
        fill(ledger, 12)
    corrupt(root, kind, 3)
    before = sorted(p.name for p in root.rglob("*"))
    status, detail = _doctor(tmp_path)["ledger.chain"]
    assert status == "fail"
    assert "payload_mismatch at seq 3" in detail
    assert sorted(p.name for p in root.rglob("*")) == before


def test_doctor_ledger_chain_fails_on_an_unreadable_checkpoint(tmp_path: Path) -> None:
    root = _ledger_dir(tmp_path)
    with open_ledger(root, every=5, segment_checkpoints=99) as ledger:
        fill(ledger, 6)
    (root / "checkpoints" / "cp-000000000004.json").write_bytes(b"{")
    status, detail = _doctor(tmp_path)["ledger.chain"]
    assert status == "fail"
    assert "checkpoint" in detail


def test_doctor_ledger_chain_reads_a_directory_with_a_torn_tail_as_ok(tmp_path: Path) -> None:
    root = _ledger_dir(tmp_path)
    with open_ledger(root, every=50) as ledger:
        fill(ledger, 3)
    with segment_file(root).open("ab") as handle:
        handle.write(b'{"seq":3,"half')
    status, _ = _doctor(tmp_path)["ledger.chain"]
    assert status == "ok"


# ------------------------------------------------------- helpers


def _touch(root: Path, kind: str) -> None:
    """A change that leaves the chain valid: a new mtime, or a write by another connection."""
    if kind == "jsonl":
        path = segment_file(root)
        info = path.stat()
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))
        return
    con = sqlite3.connect(root / DB_NAME)
    try:
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('note', 'x')")
        con.commit()
    finally:
        con.close()


def _rewrite_with_new_hashes(root: Path, kind: str, *, from_seq: int, to_seq: int) -> None:
    """Edit record ``from_seq`` and recompute every later hash so the chain still links."""
    if kind == "jsonl":
        path = segment_file(root)
        lines = path.read_bytes().splitlines()
    else:
        con = sqlite3.connect(root / DB_NAME)
        lines = [bytes(r[0]) for r in con.execute("SELECT line FROM records ORDER BY seq")]
    rebuilt = lines[:from_seq]
    prev = _field(lines[from_seq - 1], "hash")
    for seq in range(from_seq, len(lines)):
        old = _load(lines[seq])
        payload = {"n": 1000 + seq} if seq == from_seq else old["payload"]
        new = Envelope.build(seq=seq, ts=old["ts"], type=old["type"], payload=payload, prev_hash=prev)
        rebuilt.append(new.to_line().rstrip(b"\n"))
        prev = new.hash
    assert to_seq == len(lines) - 1
    if kind == "jsonl":
        path.write_bytes(b"".join(ln + b"\n" for ln in rebuilt))
        return
    for seq, line in enumerate(rebuilt):
        con.execute("UPDATE records SET line = ? WHERE seq = ?", (line, seq))
    con.commit()
    con.close()


def _load(line: bytes) -> dict[str, Any]:
    import json  # noqa: PLC0415

    value: dict[str, Any] = json.loads(line)
    return value


def _stored(root: Path, kind: str) -> list[bytes]:
    if kind == "jsonl":
        return segment_file(root).read_bytes().splitlines()
    con = sqlite3.connect(root / DB_NAME)
    try:
        return [bytes(r[0]) for r in con.execute("SELECT line FROM records ORDER BY seq")]
    finally:
        con.close()


def _field(line: bytes, name: str) -> str:
    return str(_load(line)[name])
