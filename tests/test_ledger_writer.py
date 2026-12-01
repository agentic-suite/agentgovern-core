"""Ledger writer: append algorithm, health, lock use, config (design/ledger.md §5.3-§5.6; WBS 1.2)."""

from __future__ import annotations

import errno
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentgovern import config as cfgmod
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.layout import ensure_store
from agentgovern.record.ledger import writer as wr
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.envelope import GENESIS_PREV, Envelope, hash_of_record
from agentgovern.record.ledger.sink import Capabilities, MemorySink, RecoveryReport
from agentgovern.record.ledger.writer import Ledger, NewRecord
from tests.canary import CANARIES

pytestmark = pytest.mark.req("RE-2")

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
TYPE = "agentgovern.test.event.v1"


def _open(
    path: Path,
    sink: Any = None,
    clock: FakeClock | None = None,
    **kw: Any,
) -> Ledger:
    return Ledger.open(
        path,
        sink=sink if sink is not None else MemorySink(),
        guard=TimeGuard(clock if clock is not None else FakeClock(START)),
        is_registered=kw.pop("is_registered", lambda _t: True),
        **kw,
    )


def _first(ledger: Ledger) -> None:
    """The ledger wrote its own genesis when it opened the empty store (RE-5)."""
    assert ledger.tip is not None
    assert ledger.tip.seq == 0


def test_append_links_records_into_an_intact_chain(tmp_path: Path) -> None:
    sink = MemorySink()
    with _open(tmp_path, sink) as ledger:
        _first(ledger)
        a = ledger.append(TYPE, {"n": 1})
        b = ledger.append(TYPE, {"n": 2}, ctx={"run_id": "r1"})
    assert (a.seq, b.seq) == (1, 2)
    assert a.prev_hash == json.loads(sink.lines[0])["hash"]
    assert b.prev_hash == a.hash
    assert b.ctx == {"run_id": "r1"}
    assert verify_chain(sink.lines).intact
    assert json.loads(sink.lines[0])["prev_hash"] == GENESIS_PREV


def test_timestamp_comes_from_the_time_guard_and_never_goes_back(tmp_path: Path) -> None:
    clock = FakeClock(START)
    sink = MemorySink()
    with _open(tmp_path, sink, clock) as ledger:
        _first(ledger)
        clock.advance(10)
        ledger.append(TYPE, {})
        clock.jump_wall(-timedelta(hours=1))
        ledger.append(TYPE, {})
    stamps = [json.loads(line)["ts"] for line in sink.lines]
    assert stamps == sorted(stamps)
    assert stamps[0] == "2026-11-30T12:00:00.000000Z"


def test_payload_is_redacted_before_it_is_hashed(tmp_path: Path) -> None:
    canary = CANARIES[0]
    sink = MemorySink()
    with _open(tmp_path, sink) as ledger:
        _first(ledger)
        env = ledger.append(TYPE, {"note": canary.text}, ctx={"labels": {"x": canary.text}})
    raw = b"".join(sink.lines).decode()
    assert canary.marker not in raw
    assert env.payload is not None
    assert "[redacted" in env.payload["note"]
    assert verify_chain(sink.lines).intact  # the digest is over the redacted payload
    assert env.ctx is not None
    assert "[redacted" in env.ctx["labels"]["x"]


def test_unregistered_type_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    seen: list[str] = []

    def registered(name: str) -> bool:
        seen.append(name)
        return name != "bad.type"

    sink = MemorySink()
    with _open(tmp_path, sink, is_registered=registered) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append("bad.type", {})
        assert err.value.reason == "event_type_unregistered"
        assert len(sink.lines) == 1  # only the ledger's own genesis
        assert ledger.health.state == "recording"
        env = ledger.append(TYPE, {})
        assert env.seq == 1
    assert seen == ["bad.type", TYPE]  # the genesis the ledger writes itself never asks the hook


def test_oversize_record_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    sink = MemorySink()
    with _open(tmp_path, sink, max_record_bytes=100) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append(TYPE, {"big": "y" * 1000})
        assert err.value.reason == "record_too_large"
        assert len(sink.lines) == 1  # only the genesis
        assert ledger.tip is not None
        assert ledger.tip.seq == 0


def test_append_uses_the_configured_durability(tmp_path: Path) -> None:
    class Spy(MemorySink):
        syncs: list[bool]

        def __init__(self) -> None:
            super().__init__()
            self.syncs = []

        def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
            self.syncs.append(sync)
            super().append(lines, sync=sync)

    sink = Spy()
    with _open(tmp_path, sink) as ledger:
        _first(ledger)
    assert sink.syncs == [True]


def test_batch_is_one_sink_append_with_contiguous_chain(tmp_path: Path) -> None:
    calls: list[int] = []

    class Spy(MemorySink):
        def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
            calls.append(len(lines))
            super().append(lines, sync=sync)

    sink = Spy()
    with _open(tmp_path, sink) as ledger:
        _first(ledger)
        out = ledger.append_batch([NewRecord(TYPE, {"i": 0}), NewRecord(TYPE, {"i": 1}, {"run_id": "r"})])
        assert [e.seq for e in out] == [1, 2]
        assert ledger.tip is not None
        assert ledger.tip.seq == 2
        assert ledger.append_batch([]) == []
    assert calls == [1, 2]
    assert verify_chain(sink.lines).intact


def test_batch_with_one_bad_record_writes_nothing(tmp_path: Path) -> None:
    sink = MemorySink()
    with _open(tmp_path, sink, is_registered=lambda t: t != "bad") as ledger:
        _first(ledger)
        with pytest.raises(AgentgovernError):
            ledger.append_batch([NewRecord(TYPE, {}), NewRecord("bad", {})])
        assert len(sink.lines) == 1
        assert ledger.append(TYPE, {}).seq == 1


def test_reopen_continues_the_chain(tmp_path: Path) -> None:
    sink = MemorySink()
    with _open(tmp_path, sink) as ledger:
        _first(ledger)
        last = ledger.append(TYPE, {})
    with _open(tmp_path, sink) as again:
        assert again.tip is not None
        assert (again.tip.seq, again.tip.hash) == (last.seq, last.hash)
        nxt = again.append(TYPE, {})
    assert nxt.seq == last.seq + 1
    assert nxt.prev_hash == last.hash
    assert verify_chain(sink.lines).intact


def test_tip_mismatch_stops_the_writer(tmp_path: Path) -> None:
    sink = MemorySink()
    with _open(tmp_path, sink) as ledger:
        _first(ledger)
        tip = ledger.tip
        assert tip is not None
        sink.lines.append(  # someone wrote behind the writer
            Envelope.build(seq=1, ts=START, type=TYPE, payload={}, prev_hash=tip.hash).to_line()
        )
        with pytest.raises(AgentgovernError) as err:
            ledger.append(TYPE, {})
        assert err.value.reason == "chain_broken"
        assert ledger.health.state == "stopped"
        assert ledger.health.reason == "chain_broken"
        before = len(sink.lines)
        with pytest.raises(AgentgovernError) as again:
            ledger.append(TYPE, {})
        assert again.value.reason == "chain_broken"
        assert len(sink.lines) == before


@pytest.mark.parametrize(
    ("errno_value", "reason"), [(errno.EIO, "audit_sink_error"), (errno.ENOSPC, "store_full")]
)
def test_failed_append_is_reported_and_advances_nothing(
    tmp_path: Path, errno_value: int, reason: str
) -> None:
    class Flaky(MemorySink):
        fail = False

        def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
            if self.fail:
                raise OSError(errno_value, "boom")
            super().append(lines, sync=sync)

    sink = Flaky()
    with _open(tmp_path, sink) as ledger:
        _first(ledger)
        sink.fail = True
        with pytest.raises(AgentgovernError) as err:
            ledger.append(TYPE, {})
        assert err.value.reason == reason
        assert ledger.health.state == "degraded"
        assert ledger.health.reason == reason
        assert ledger.tip is not None
        assert ledger.tip.seq == 0
        sink.fail = False
        assert ledger.append(TYPE, {}).seq == 1
    assert verify_chain(sink.lines).intact


def test_recovered_torn_tail_is_degraded_with_the_report(tmp_path: Path) -> None:
    class Torn(MemorySink):
        def recover(self) -> RecoveryReport:
            return RecoveryReport(torn_bytes=7, saved_to=tmp_path / "torn" / "x.bin")

    with _open(tmp_path, Torn()) as ledger:
        assert ledger.health.state == "degraded"
        assert ledger.health.reason == "torn_tail_recovered"
        assert ledger.recovery.torn_bytes == 7


def test_clean_start_is_recording(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        assert ledger.health.state == "recording"
        assert ledger.recovery == RecoveryReport()
        assert ledger.stale_lock is False


def test_unreadable_tip_refuses_to_start_and_frees_the_lock(tmp_path: Path) -> None:
    class Damaged(MemorySink):
        def tip(self) -> Any:
            raise ValueError("last complete line does not parse")

    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path, Damaged())
    assert err.value.reason == "chain_broken"
    _open(tmp_path).close()  # the lock was released


def test_second_ledger_on_the_same_directory_fails_fast(tmp_path: Path) -> None:
    with _open(tmp_path):
        with pytest.raises(AgentgovernError) as err:
            _open(tmp_path)
        assert err.value.reason == "ledger_locked"


def test_sink_open_failure_releases_the_lock(tmp_path: Path) -> None:
    class Broken(MemorySink):
        def open(self, ledger_dir: Path) -> None:
            raise OSError("no")

    with pytest.raises(OSError, match="no"):
        _open(tmp_path, Broken())
    _open(tmp_path).close()


def test_sink_without_the_single_writer_flag_is_refused(tmp_path: Path) -> None:
    class Loose(MemorySink):
        capabilities = Capabilities(single_writer=False, atomic_issue=False, cluster_safe=False)

    with pytest.raises(AgentgovernError) as err:
        _open(tmp_path, Loose())
    assert err.value.reason == "ledger_unsupported"


def test_close_is_idempotent_and_append_after_close_is_refused(tmp_path: Path) -> None:
    sink = MemorySink()
    ledger = _open(tmp_path, sink)
    ledger.close()
    ledger.close()
    assert sink.is_open is False
    with pytest.raises(RuntimeError, match="closed"):
        ledger.append(TYPE, {})


def test_stale_lock_is_reported_to_the_caller(tmp_path: Path) -> None:
    (tmp_path / "writer.lock").write_text(
        json.dumps({"pid": 2**22 + 12345, "started_at": "x", "state": "running", "host": "h"})
    )
    (tmp_path / "writer.lock").chmod(0o600)
    with _open(tmp_path) as ledger:
        assert ledger.stale_lock is True


def test_hash_of_stored_line_matches(tmp_path: Path) -> None:
    sink = MemorySink()
    with _open(tmp_path, sink) as ledger:
        env = ledger.append(TYPE, {})
    assert hash_of_record(json.loads(sink.lines[1])) == env.hash


# ------------------------------------------------------------------ open_ledger and config


def test_open_ledger_builds_the_directory_and_uses_the_given_sink(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    cfg = cfgmod.Config()
    with wr.open_ledger(
        store, cfg, guard=TimeGuard(FakeClock(START)), is_registered=lambda _t: True, sink=MemorySink()
    ) as ledger:
        _first(ledger)
        assert isinstance(ledger.sink, MemorySink)
    assert (store / "ledger" / "writer.lock").is_file()


def test_open_ledger_passes_the_record_ceiling_from_capture(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    cfg = cfgmod.Config(capture=cfgmod.Capture(max_record_bytes=200))
    with wr.open_ledger(
        store, cfg, guard=TimeGuard(FakeClock(START)), is_registered=lambda _t: True, sink=MemorySink()
    ) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append(TYPE, {"big": "z" * 2000})
        assert err.value.reason == "record_too_large"


def test_open_ledger_with_an_injected_sink_ignores_the_name(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    sink = MemorySink()
    with wr.open_ledger(
        store,
        cfgmod.Config(),
        guard=TimeGuard(FakeClock(START)),
        is_registered=lambda _t: True,
        sink=sink,
    ) as ledger:
        assert ledger.sink is sink


def test_open_ledger_unknown_sink_name_is_unsupported(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    with pytest.raises(AgentgovernError) as err:
        wr.open_ledger(
            store,
            cfgmod.Config(ledger=cfgmod.Ledger(sink="nope")),
            guard=TimeGuard(FakeClock(START)),
            is_registered=lambda _t: True,
        )
    assert err.value.reason == "ledger_unsupported"


def test_ledger_config_defaults_follow_the_design() -> None:
    ledger = cfgmod.Config().ledger
    assert ledger.sink == "jsonl"
    assert ledger.checkpoint_every == 1000
    assert ledger.durability == "per-record"
    assert ledger.segment_checkpoints == 10
    assert ledger.gap_threshold_seconds == 5
    assert ledger.full_verify_every == 100_000
    assert ledger.dedup_window_seconds == 86_400
    with pytest.raises(ValueError, match="segment_checkpoints"):
        cfgmod.Ledger(segment_checkpoints=0)


def test_open_ledger_defaults_to_the_event_registry(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    cfg = cfgmod.Config()
    with wr.open_ledger(store, cfg, guard=TimeGuard(FakeClock(START)), sink=MemorySink()) as ledger:
        with pytest.raises(AgentgovernError) as err:
            ledger.append("agentgovern.never-registered.v1", {})
        assert err.value.reason == "event_type_unregistered"


def test_open_ledger_without_a_sink_uses_the_configured_one(tmp_path: Path) -> None:
    store = tmp_path / "store"
    ensure_store(store)
    cfg = cfgmod.Config(ledger=cfgmod.Ledger(sink="sqlite"))
    with wr.open_ledger(store, cfg, guard=TimeGuard(FakeClock(START))) as ledger:
        assert type(ledger.sink).__name__ == "SqliteSink"
    assert (store / "ledger" / "ledger.db").is_file()
