"""Transactions for the flow: atomic append with an external participant (design/ledger.md §6; WBS 1.4)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.sink import Capabilities, MemorySink
from agentgovern.record.ledger.transaction import FinalizeError, recover_transactions
from agentgovern.record.ledger.writer import Ledger, NewRecord
from tests.tx_participant import PARTS, SINKS, START, TYPE, FilePart, open_ledger

pytestmark = pytest.mark.req("RE-4")

ROOT = Path(__file__).resolve().parent.parent
COMBOS = [(s, p) for s in sorted(SINKS) for p in sorted(PARTS)]
COMBO_IDS = [f"{s}-{p}" for s, p in COMBOS]
OTHER = "agentgovern.test.other.v1"


def _ids(directory: Path, sink: str) -> list[str]:
    with open_ledger(directory, sink) as ledger:
        rows = [json.loads(line) for line in ledger.sink.read()]
    return [r["payload"]["id"] for r in rows if r["type"] == TYPE]


def _lines(directory: Path, sink: str) -> list[bytes]:
    with open_ledger(directory, sink) as ledger:
        return list(ledger.sink.read())


def _child(dirs: tuple[Path, Path], combo: tuple[str, str], crash: str, ident: str) -> None:
    (ledger_dir, part_dir), (sink, part) = dirs, combo
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "src")])}
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.tx_participant",
            str(ledger_dir),
            str(part_dir),
            sink,
            part,
            crash,
            ident,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == -signal.SIGKILL, proc.stderr.decode()


# ---------------------------------------------------------------- the happy path


@pytest.mark.parametrize(("sink", "part"), COMBOS, ids=COMBO_IDS)
def test_commit_appends_then_finalizes(tmp_path: Path, sink: str, part: str) -> None:
    participant = PARTS[part](tmp_path / "p")
    with open_ledger(tmp_path / "l", sink) as ledger:
        with ledger.transaction(participant, key=(TYPE, "a1")) as tx:
            tx.stage((TYPE, "a1"))
            assert participant.states() == {"a1": "pending"}
            tx.append(TYPE, {"id": "a1"})
        assert [r.seq for r in tx.records] == [1]
        assert ledger.tip is not None
        assert ledger.tip.seq == 1
    assert participant.states() == {"a1": "committed"}
    assert _ids(tmp_path / "l", sink) == ["a1"]


def test_multi_record_transaction_is_one_batch_with_the_last_record_as_marker(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        with ledger.transaction(participant, key=(TYPE, "m1")) as tx:
            tx.stage((TYPE, "m1"))
            tx.append(OTHER, {"step": "first"})
            tx.append(TYPE, {"id": "m1"})
        assert [r.type for r in tx.records] == [OTHER, TYPE]
        assert len({r.ts for r in tx.records}) == 1
    assert participant.states() == {"m1": "committed"}
    assert verify_chain(_lines(tmp_path / "l", "jsonl")).intact


def _tx(
    ledger: Ledger,
    part: FilePart,
    ident: str,
    records: list[tuple[str, dict[str, object]]],
    *,
    boom: bool = False,
) -> None:
    """Stage ``ident`` on ``part`` and queue ``records``; ``boom`` raises inside the block."""
    with ledger.transaction(part, key=(TYPE, ident)) as tx:
        tx.stage((TYPE, ident))
        for type_, payload in records:
            tx.append(type_, payload)
        if boom:
            raise ZeroDivisionError


def test_exception_in_the_body_aborts_and_writes_nothing(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        with pytest.raises(ZeroDivisionError):
            _tx(ledger, participant, "x", [(TYPE, {"id": "x"})], boom=True)
        assert ledger.tip is not None
        assert ledger.tip.seq == 0  # only the genesis
    assert participant.states() == {"x": "aborted"}


def test_refused_ledger_append_aborts_the_participant(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    (tmp_path / "l").mkdir()
    ledger = Ledger.open(
        tmp_path / "l",
        sink=MemorySink(),
        guard=TimeGuard(FakeClock(START)),
        is_registered=lambda t: t != "agentgovern.test.unknown.v1",
    )
    with ledger:
        records: list[tuple[str, dict[str, object]]] = [
            (OTHER, {"a": 1}),
            ("agentgovern.test.unknown.v1", {"b": 1}),
            (TYPE, {"id": "u"}),
        ]
        with pytest.raises(AgentgovernError) as err:
            _tx(ledger, participant, "u", records)
        assert err.value.reason == "event_type_unregistered"
        assert ledger.tip is not None
        assert ledger.tip.seq == 0  # only the genesis
    assert participant.states() == {"u": "aborted"}


def test_transaction_without_records_is_refused_and_aborted(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger, pytest.raises(ValueError, match="no records"):
        _tx(ledger, participant, "e", [])
    assert participant.states() == {"e": "aborted"}


def test_marker_must_be_last_record_with_the_key_type_and_id(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        with pytest.raises(ValueError, match="commit marker"):
            _tx(ledger, participant, "k", [(TYPE, {"id": "other"})])
        with pytest.raises(ValueError, match="commit marker"):
            _tx(ledger, participant, "k2", [(OTHER, {"id": "k2"})])
        with pytest.raises(ValueError, match="distinct"):
            _tx(ledger, participant, "k3", [(TYPE, {"id": "k3"}), (TYPE, {"id": "k3"})])
        assert ledger.tip is not None
        assert ledger.tip.seq == 0  # only the genesis
    assert set(participant.states().values()) == {"aborted"}


def test_nested_or_reused_transaction_is_refused(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        with ledger.transaction(participant, key=(TYPE, "n")) as tx:
            tx.stage((TYPE, "n"))
            tx.append(TYPE, {"id": "n"})
            with pytest.raises(RuntimeError, match="already open"):
                ledger.transaction(participant, key=(TYPE, "n2")).__enter__()
        with pytest.raises(RuntimeError, match="finished"):
            tx.append(TYPE, {"id": "n"})
        with pytest.raises(RuntimeError, match="finished"):
            tx.stage((TYPE, "n"))
        with pytest.raises(RuntimeError, match="already used"):
            tx.__enter__()
    assert participant.states() == {"n": "committed"}


def test_sink_without_atomic_issue_refuses_the_flow(tmp_path: Path) -> None:
    sink = MemorySink()
    sink.capabilities = Capabilities(single_writer=True, atomic_issue=False, cluster_safe=False)
    participant = FilePart(tmp_path / "p")
    (tmp_path / "l").mkdir()
    ledger = Ledger.open(
        tmp_path / "l", sink=sink, guard=TimeGuard(FakeClock(START)), is_registered=lambda _t: True
    )
    with ledger, pytest.raises(AgentgovernError) as err:
        ledger.transaction(participant, key=(TYPE, "z"))
    assert err.value.reason == "ledger_unsupported"
    assert "atomic_issue" in str(err.value)
    assert participant.states() == {}


# ---------------------------------------------------------------- failures after the commit point


class _FinalizeBreaks(FilePart):
    def finalize(self, tx_id: str) -> None:
        raise OSError("finalize failed")


def test_finalize_failure_after_commit_is_reported_and_left_for_recovery(tmp_path: Path) -> None:
    participant = _FinalizeBreaks(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        with pytest.raises(FinalizeError) as err:
            _tx(ledger, participant, "f", [(TYPE, {"id": "f"})])
        assert [r.type for r in err.value.records] == [TYPE]
        assert participant.states() == {"f": "pending"}
        # the next transaction on this ledger first recovers the pending change: record present, finalize
        plain = FilePart(tmp_path / "p")
        _tx(ledger, plain, "g", [(TYPE, {"id": "g"})])
    assert plain.states() == {"f": "committed", "g": "committed"}


class _AppendBreaks(MemorySink):
    armed = False  # the ledger's own genesis is written at open, before the disk "fills"

    def append(self, lines: Sequence[bytes], *, sync: bool) -> None:
        if self.armed:
            raise OSError(28, "No space left on device")
        super().append(lines, sync=sync)


def test_failed_sink_write_aborts_the_participant(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    (tmp_path / "l").mkdir()
    sink = _AppendBreaks()
    ledger = Ledger.open(
        tmp_path / "l", sink=sink, guard=TimeGuard(FakeClock(START)), is_registered=lambda _t: True
    )
    sink.armed = True
    with ledger, pytest.raises(AgentgovernError) as err:
        _tx(ledger, participant, "w", [(TYPE, {"id": "w"})])
    assert err.value.reason == "store_full"
    assert participant.states() == {"w": "aborted"}


# ---------------------------------------------------------------- recovery


class _Spy(FilePart):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.calls: list[tuple[str, str]] = []

    def finalize(self, tx_id: str) -> None:
        self.calls.append(("finalize", tx_id))
        super().finalize(tx_id)

    def abort(self, tx_id: str) -> None:
        self.calls.append(("abort", tx_id))
        super().abort(tx_id)


def test_recovery_finalizes_present_and_aborts_absent_and_is_idempotent(tmp_path: Path) -> None:
    spy = _Spy(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        ledger.append(TYPE, {"id": "have"})
        ledger.append(OTHER, {"id": "wrong-type"})
    spy.prepare("t-have", (TYPE, "have"))
    spy.prepare("t-none", (TYPE, "none"))
    spy.prepare("t-type", (TYPE, "wrong-type"))
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        report = recover_transactions(ledger, spy)
        assert report.finalized == ("t-have",)
        assert set(report.aborted) == {"t-none", "t-type"}
        again = recover_transactions(ledger, spy)
        assert again.finalized == again.aborted == ()
    assert spy.states() == {"have": "committed", "none": "aborted", "wrong-type": "aborted"}
    assert len(spy.calls) == 3


def test_recovery_with_nothing_pending_does_not_read_the_ledger(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        report = recover_transactions(ledger, participant)
    assert report.finalized == report.aborted == ()


def test_first_transaction_recovers_leftovers_before_appending(tmp_path: Path) -> None:
    participant = FilePart(tmp_path / "p")
    participant.prepare("old", (TYPE, "lost"))
    with open_ledger(tmp_path / "l", "jsonl") as ledger:
        _tx(ledger, participant, "new", [(TYPE, {"id": "new"})])
    assert participant.states() == {"lost": "aborted", "new": "committed"}


def test_torn_prefix_of_a_multi_record_transaction_aborts(tmp_path: Path) -> None:
    """A torn tail can keep the first record of a batch; the missing marker means the change is aborted.

    The kept record is standalone-valid (Q10) and stays in the chain.
    """
    participant = FilePart(tmp_path / "p")
    ledger_dir = tmp_path / "l"
    with open_ledger(ledger_dir, "jsonl") as ledger:
        participant.prepare("tx", (TYPE, "m"))
        ledger.append_batch([NewRecord(OTHER, {"step": 1}), NewRecord(TYPE, {"id": "m"})])
    segment = next(ledger_dir.glob("seg-*.jsonl"))
    data = segment.read_bytes()
    segment.write_bytes(
        data[: data.rfind(b"\n", 0, len(data) - 1) + 1] + data[data.rfind(b"\n", 0, len(data) - 1) + 1 :][:20]
    )
    with open_ledger(ledger_dir, "jsonl") as ledger:
        assert ledger.recovery.torn_bytes > 0
        recover_transactions(ledger, participant)
        types = [json.loads(x)["type"] for x in ledger.sink.read()]
        assert types[-2:] == [OTHER, "agentgovern.recording-gap.v1"]  # the torn tail is a gap (1.7)
    assert participant.states() == {"m": "aborted"}


# ---------------------------------------------------------------- kill -9 at each step boundary


@pytest.mark.parametrize(("sink", "part"), COMBOS, ids=COMBO_IDS)
def test_kill_9_before_ledger_append_rolls_back(tmp_path: Path, sink: str, part: str) -> None:
    ledger_dir, part_dir = tmp_path / "l", tmp_path / "p"
    _child((ledger_dir, part_dir), (sink, part), "before_append", "r1")
    participant = PARTS[part](part_dir)
    assert participant.states() == {"r1": "pending"}  # prepared, never committed
    assert _ids(ledger_dir, sink) == []  # nothing in the ledger (and opening recovered the ledger itself)

    with open_ledger(ledger_dir, sink) as ledger:
        report = recover_transactions(ledger, participant)
        assert [k for _t, k in ((t, "r1") for t in report.aborted)] == ["r1"]
        assert report.finalized == ()
    assert participant.states() == {"r1": "aborted"}
    assert _ids(ledger_dir, sink) == []
    assert verify_chain(_lines(ledger_dir, sink)).intact


@pytest.mark.parametrize(("sink", "part"), COMBOS, ids=COMBO_IDS)
def test_kill_9_after_ledger_append_before_finalize_rolls_forward(
    tmp_path: Path, sink: str, part: str
) -> None:
    ledger_dir, part_dir = tmp_path / "l", tmp_path / "p"
    _child((ledger_dir, part_dir), (sink, part), "before_finalize", "r2")
    participant = PARTS[part](part_dir)
    assert participant.states() == {"r2": "pending"}  # the participant never finalized
    assert _ids(ledger_dir, sink) == ["r2"]  # the record is committed

    with open_ledger(ledger_dir, sink) as ledger:
        report = recover_transactions(ledger, participant)
        assert len(report.finalized) == 1
        assert report.aborted == ()
        # a second recovery, as after a crash during recovery, changes nothing
        again = recover_transactions(ledger, participant)
        assert again.finalized == again.aborted == ()
    assert participant.states() == {"r2": "committed"}
    assert _ids(ledger_dir, sink) == ["r2"]
    assert verify_chain(_lines(ledger_dir, sink)).intact


@pytest.mark.parametrize(("sink", "part"), COMBOS, ids=COMBO_IDS)
def test_all_or_nothing_across_repeated_crashes(tmp_path: Path, sink: str, part: str) -> None:
    ledger_dir, part_dir = tmp_path / "l", tmp_path / "p"
    _child((ledger_dir, part_dir), (sink, part), "before_append", "a")
    _child((ledger_dir, part_dir), (sink, part), "before_finalize", "b")
    # a later flow on the same ledger recovers both before it commits its own change
    participant = PARTS[part](part_dir)
    with open_ledger(ledger_dir, sink) as ledger, ledger.transaction(participant, key=(TYPE, "c")) as tx:
        tx.stage((TYPE, "c"))
        tx.append(TYPE, {"id": "c"})
    assert participant.states() == {"a": "aborted", "b": "committed", "c": "committed"}
    assert _ids(ledger_dir, sink) == ["b", "c"]
