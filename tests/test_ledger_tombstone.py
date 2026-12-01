"""Ledger.tombstone: event first, then null the payload; a crash is finished at the next start.

Design/ledger.md §3.6 (PRD 21 §2 rule 4, PRD 14 §8 and §12). The kill -9 tests are real: a child process
stops between the two steps and the parent kills it with SIGKILL.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError, ExitCode
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.envelope import TOMBSTONED_TYPE
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sink import MemorySink, Sink, get_sink
from agentgovern.record.ledger.writer import Ledger
from tests.checkpoint_support import SINKS, TYPE, corrupt, fill, open_ledger

pytestmark = pytest.mark.req("RE-1")

ROOT = Path(__file__).resolve().parent.parent


def _records(sink: Sink) -> list[dict[str, object]]:
    return [json.loads(line) for line in sink.read()]


def _verdict(sink: Sink) -> tuple[bool, list[int]]:
    result = verify_chain(list(sink.read()))
    assert result.breaks == []
    return result.intact, result.tombstones


@pytest.mark.parametrize("kind", SINKS)
def test_tombstone_appends_the_event_then_nulls_the_payload(tmp_path: Path, kind: str) -> None:
    clock = FakeClock(datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC))
    with open_ledger(tmp_path, kind, clock=clock, every=50) as ledger:
        fill(ledger, 5)
        before = _records(ledger.sink)[3]
        clock.advance(10)
        event = ledger.tombstone(3, "retention", hold_checked=True)
        records = _records(ledger.sink)
        assert event.type == TOMBSTONED_TYPE
        assert event.seq == 5  # the event is appended; the record it names stays where it was
        assert event.payload == {"seq": 3, "reason": "retention", "hold_checked": True}
        assert event.ctx is None
        target = records[3]
        assert target["payload"] is None
        assert target["tombstone"] == {"reason": "retention", "at": event.ts, "hold_checked": True}
        for hashed in ("seq", "ts", "type", "ctx", "payload_digest", "prev_hash", "hash"):
            assert target[hashed] == before[hashed]  # the chain does not move (D-11)
        assert _verdict(ledger.sink) == (True, [3])
        assert ledger.tip is not None
        assert ledger.tip.seq == 5


@pytest.mark.parametrize("kind", SINKS)
def test_the_tripwire_does_not_flag_the_writers_own_replace(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=50) as ledger:
        fill(ledger, 6)
        ledger.tombstone(2, "retention", hold_checked=False)
        env = ledger.append(TYPE, {"n": 99})  # the next append is where the tripwire looks
        assert env.seq == 7
        assert ledger.health.state == "recording"
        assert ledger.health.reason == ""


@pytest.mark.parametrize("kind", SINKS)
def test_an_outside_edit_after_a_tombstone_is_still_caught(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=50) as ledger:
        fill(ledger, 6)
        ledger.tombstone(2, "retention", hold_checked=True)
        corrupt(tmp_path, kind, 3)
        with pytest.raises(AgentgovernError) as caught:
            ledger.append(TYPE, {"n": 99})
        assert caught.value.reason == "chain_broken"
        assert ledger.health.state == "stopped"


@pytest.mark.parametrize("kind", SINKS)
def test_an_edit_made_before_the_tombstone_is_not_hidden_by_it(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=50) as ledger:
        fill(ledger, 6)
        corrupt(tmp_path, kind, 3)  # behind the writer's back, then the writer tombstones another record
        with pytest.raises(AgentgovernError):
            ledger.tombstone(2, "retention", hold_checked=True)
        assert ledger.health.state == "stopped"
        assert _records(ledger.sink)[2]["payload"] is not None


def test_tombstone_of_a_record_that_cannot_be_tombstoned_is_refused(tmp_path: Path) -> None:
    with open_ledger(tmp_path, "jsonl", every=50) as ledger:
        fill(ledger, 4)
        ledger.tombstone(2, "retention", hold_checked=True)  # now seq 4 is the naming event
        tip = ledger.tip
        for seq in (0, 2, 4, 5, 99, -1):  # genesis, already tombstoned, a naming event, past the tip
            with pytest.raises(AgentgovernError) as err:
                ledger.tombstone(seq, "retention", hold_checked=True)
            assert err.value.reason == "tombstone_refused"
            assert err.value.code == ExitCode.USAGE
        assert ledger.tip == tip  # nothing was written
        assert ledger.health.state == "recording"


def test_a_closed_ledger_cannot_tombstone(tmp_path: Path) -> None:
    ledger = open_ledger(tmp_path, "jsonl", every=50)
    fill(ledger, 3)
    ledger.close()
    with pytest.raises(RuntimeError, match="closed"):
        ledger.tombstone(1, "retention", hold_checked=True)


# ------------------------------------------------------------------------------ crash between the steps


class _ReplaceBreaks(JsonlSink):
    """The nulling step fails once, as a full disk or a crash would leave it."""

    armed = False

    def replace_line(self, seq: int, line: bytes) -> None:
        if self.armed:
            self.armed = False
            raise OSError(5, "I/O error")
        super().replace_line(seq, line)


def test_a_failed_nulling_leaves_the_event_and_the_next_start_finishes_it(tmp_path: Path) -> None:
    sink = _ReplaceBreaks()
    with open_ledger(tmp_path, sink=sink, every=50) as ledger:
        fill(ledger, 5)
        sink.armed = True
        with pytest.raises(AgentgovernError) as err:
            ledger.tombstone(3, "retention", hold_checked=True)
        assert err.value.reason == "audit_sink_error"
        assert ledger.health.state == "degraded"
        records = _records(sink)
        assert records[-1]["type"] == TOMBSTONED_TYPE  # the event is stored first
        assert records[3]["payload"] is not None  # and the payload is still there
    with open_ledger(tmp_path, "jsonl", every=50) as again:
        records = _records(again.sink)
        assert records[3]["payload"] is None
        assert records[3]["tombstone"] == {
            "reason": "retention",
            "at": records[-1]["ts"],
            "hold_checked": True,
        }
        assert _verdict(again.sink) == (True, [3])
        assert again.health.state == "recording"


@pytest.mark.parametrize("kind", SINKS)
def test_finishing_a_tombstone_is_idempotent(tmp_path: Path, kind: str) -> None:
    with open_ledger(tmp_path, kind, every=50) as ledger:
        fill(ledger, 5)
        ledger.tombstone(3, "retention", hold_checked=True)
        stored = list(ledger.sink.read())
    for _ in range(2):  # reopening a finished store changes nothing and writes nothing
        with open_ledger(tmp_path, kind, every=50) as again:
            assert list(again.sink.read()) == stored
            assert again.health.state == "recording"


def test_recovery_ignores_events_that_name_nothing_it_may_null(tmp_path: Path) -> None:
    sink = MemorySink()
    with open_ledger(tmp_path, sink=sink) as ledger:  # MemorySink: no monitor, same recovery
        fill(ledger, 4)
        ledger.append(TOMBSTONED_TYPE, {"seq": 0, "reason": "x", "hold_checked": True})  # the genesis
        ledger.append(TOMBSTONED_TYPE, {"seq": 40, "reason": "x", "hold_checked": True})  # no such record
        ledger.append(
            TOMBSTONED_TYPE, {"seq": 7, "reason": "x", "hold_checked": True}
        )  # it names itself later
        ledger.append(TOMBSTONED_TYPE, {"seq": "2", "reason": "x", "hold_checked": True})  # not an integer
    with open_ledger(tmp_path, sink=sink) as again:
        assert [r["tombstone"] for r in _records(again.sink)] == [None] * len(sink.lines)


# ------------------------------------------------------------------------------ real kill -9


def _kill_between_the_steps(directory: Path, sink: str, records: int, seq: int) -> None:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "src")])}
    proc = subprocess.Popen(
        [sys.executable, "-m", "tests.ledger_tombstone_child", str(directory), sink, str(records), str(seq)],
        stdout=subprocess.PIPE,
        text=True,
        cwd=ROOT,
        env=env,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "READY"
        proc.send_signal(signal.SIGKILL)
        assert proc.wait(timeout=10) == -signal.SIGKILL
    finally:
        proc.kill()


@pytest.mark.parametrize("kind", SINKS)
def test_kill_9_between_the_event_and_the_nulling_is_finished_at_the_next_open(
    tmp_path: Path, kind: str
) -> None:
    _kill_between_the_steps(tmp_path, kind, records=4, seq=3)

    sink = get_sink(kind)  # what the dead process left: the event, and the payload still intact
    sink.open(tmp_path)
    try:
        left = _records(sink)
    finally:
        sink.close()
    assert [r["type"] for r in left][-1] == TOMBSTONED_TYPE
    assert left[3]["payload"] is not None
    assert left[3]["tombstone"] is None
    assert verify_chain([json.dumps(r).encode() for r in left]).intact

    clock = FakeClock(datetime.now(UTC) + timedelta(seconds=1))  # a restart inside the gap threshold
    with Ledger.open(
        tmp_path, sink=get_sink(kind), guard=TimeGuard(clock), is_registered=lambda _t: True
    ) as ledger:
        assert ledger.stale_lock is True
        records = _records(ledger.sink)
        assert records[3]["payload"] is None
        assert records[3]["tombstone"] == {
            "reason": "retention",
            "at": left[-1]["ts"],
            "hold_checked": True,
        }
        assert ledger.health.state == "recording"
        assert _verdict(ledger.sink) == (True, [3])
        ledger.append(TYPE, {"after": "crash"})  # the tripwire does not mistake the recovery for an edit
        assert ledger.health.state == "recording"


@pytest.mark.parametrize("kind", SINKS)
def test_kill_9_leaves_no_tombstone_without_its_event(tmp_path: Path, kind: str) -> None:
    """Order is the point: a crash can leave an event with a live payload, never a tombstone with no event."""
    _kill_between_the_steps(tmp_path, kind, records=2, seq=1)
    sink = get_sink(kind)
    sink.open(tmp_path)
    try:
        lines: Sequence[bytes] = list(sink.read())
    finally:
        sink.close()
    result = verify_chain(lines)
    assert result.intact
    assert result.tombstones == []
