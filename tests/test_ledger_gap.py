"""Recording-gap events: one chained record after an unclean stop, none otherwise (design §7.1; WBS 1.7).

The crash fixtures are real: a child process holds the real sink and is killed with SIGKILL, so the
lock file is genuinely stale. The restart uses a fake clock so the outage can be longer than the
5 second threshold without sleeping.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern import config as cfgmod
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.record.events.definitions_ledger import RecordingGap
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.envelope import GAP_TYPE
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sink import get_sink
from agentgovern.record.ledger.writer import Ledger, open_ledger

pytestmark = pytest.mark.req("RE-8")

ROOT = Path(__file__).resolve().parent.parent
SINKS = ["jsonl", "sqlite"]


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "src")])}


def _kill_child(directory: Path, args: list[str]) -> int:
    """Run a child that holds the ledger, kill -9 it, and return its pid."""
    proc = subprocess.Popen(
        [sys.executable, "-m", *args],
        stdout=subprocess.PIPE,
        text=True,
        cwd=ROOT,
        env=_env(),
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "READY"
        proc.send_signal(signal.SIGKILL)
        assert proc.wait(timeout=10) == -signal.SIGKILL
    finally:
        proc.kill()
    return proc.pid


def _crash(directory: Path, sink: str, records: int = 2) -> int:
    return _kill_child(directory, ["tests.ledger_gap_child", str(directory), sink, str(records)])


def _torn_crash(directory: Path) -> None:
    _kill_child(directory, ["tests.ledger_file_sink", str(directory), "2", "jsonl"])


def _open(directory: Path, sink: str, *, after: float = 60.0, threshold: int = 5) -> Ledger:
    """Open as a new writer ``after`` seconds from now (the child wrote with the real clock)."""
    clock = FakeClock(datetime.now(UTC) + timedelta(seconds=after))
    return Ledger.open(
        directory,
        sink=get_sink(sink),
        guard=TimeGuard(clock),
        is_registered=lambda _t: True,
        gap_threshold_seconds=threshold,
    )


def _records(ledger: Ledger) -> list[dict[str, Any]]:
    return [json.loads(line) for line in ledger.sink.read()]


def _gaps(ledger: Ledger) -> list[dict[str, Any]]:
    return [r for r in _records(ledger) if r["type"] == GAP_TYPE]


@pytest.mark.parametrize("sink", SINKS)
def test_kill_9_then_restart_writes_exactly_one_gap(tmp_path: Path, sink: str) -> None:
    pid = _crash(tmp_path, sink)
    with _open(tmp_path, sink) as ledger:
        assert ledger.stale_lock
        records = _records(ledger)
        gaps = _gaps(ledger)
        assert len(gaps) == 1
        gap = gaps[0]
        assert gap["seq"] == len(records) - 1  # the first append after recovery, last in the chain
        assert gap["seq"] == records[-2]["seq"] + 1
        assert gap["prev_hash"] == records[-2]["hash"]  # chained like any record
        assert gap["ctx"] is None
        payload = RecordingGap.model_validate(gap["payload"])
        assert payload.last_seq == records[-2]["seq"]
        assert payload.from_ == records[-2]["ts"]
        assert payload.to == gap["ts"]
        assert payload.cause == "unclean-stop"
        assert payload.torn_tail is None
        assert payload.previous_pid == pid
        assert ledger.health.state == "recording"
        assert ledger.tip is not None
        assert ledger.tip.seq == gap["seq"]


def test_chain_verifies_and_reports_the_gap(tmp_path: Path) -> None:
    _crash(tmp_path, "jsonl")
    with _open(tmp_path, "jsonl") as ledger:
        lines = list(ledger.sink.read())
    result = verify_chain(lines)
    assert result.intact
    assert len(result.gaps) == 1
    assert result.complete == "no"


def test_torn_tail_is_always_a_gap_and_carries_bytes_and_digest(tmp_path: Path) -> None:
    _torn_crash(tmp_path)
    # restart straight away: well inside the threshold, so only the torn tail can force the gap
    with _open(tmp_path, "jsonl", after=0.0) as ledger:
        gaps = _gaps(ledger)
        assert len(gaps) == 1
        torn = RecordingGap.model_validate(gaps[0]["payload"]).torn_tail
        assert torn is not None
        assert torn.bytes == ledger.recovery.torn_bytes > 0
        assert ledger.recovery.saved_to is not None
        saved = ledger.recovery.saved_to.read_bytes()
        assert torn.digest == canonical.digest(saved.hex())
        assert len(saved) == torn.bytes
        # the torn tail stays visible: the file is kept and health stays degraded
        assert ledger.health.state == "degraded"
        assert ledger.health.reason == "torn_tail_recovered"


@pytest.mark.parametrize("sink", SINKS)
def test_clean_stop_and_first_start_write_no_gap(tmp_path: Path, sink: str) -> None:
    with _open(tmp_path, sink) as first:
        assert first.tip is not None
        assert first.tip.seq == 0  # first start: only the ledger's own genesis, no gap
        assert not first.stale_lock
        assert [r["type"] for r in _records(first)] == ["agentgovern.ledger.genesis.v1"]
        first.append("test.event.v1", {"i": 0})
    with _open(tmp_path, sink, after=3600.0) as second:  # an hour later, after a clean stop
        assert not second.stale_lock
        assert _gaps(second) == []
        assert len(_records(second)) == 2


@pytest.mark.parametrize("sink", SINKS)
def test_repeated_restarts_after_one_crash_write_one_gap(tmp_path: Path, sink: str) -> None:
    _crash(tmp_path, sink)
    for hours in (1, 2, 3):
        with _open(tmp_path, sink, after=3600.0 * hours) as ledger:
            assert len(_gaps(ledger)) == 1
            assert ledger.stale_lock is (hours == 1)


@pytest.mark.parametrize("sink", SINKS)
def test_a_second_crash_before_anything_else_is_written_does_not_repeat_the_gap(
    tmp_path: Path, sink: str
) -> None:
    """Design §7.1: the next start finds the earlier gap record and writes none (within the threshold)."""
    _crash(tmp_path, sink)
    # the second child (clock 60 s ahead) writes the gap, then dies before it writes anything else
    _kill_child(tmp_path, ["tests.ledger_gap_child", str(tmp_path), sink, "0", "60"])
    with _open(tmp_path, sink, after=62.0) as ledger:
        assert ledger.stale_lock
        assert len(_gaps(ledger)) == 1


@pytest.mark.parametrize("sink", SINKS)
def test_a_new_outage_after_a_recorded_gap_is_a_new_gap(tmp_path: Path, sink: str) -> None:
    _crash(tmp_path, sink)
    _kill_child(tmp_path, ["tests.ledger_gap_child", str(tmp_path), sink, "0", "60"])
    with _open(tmp_path, sink, after=660.0) as ledger:
        assert len(_gaps(ledger)) == 2


@pytest.mark.parametrize(
    ("after", "threshold", "expected"),
    [(2.0, 5, 0), (4.0, 5, 0), (6.0, 5, 1), (600.0, 5, 1), (6.0, 10, 0), (11.0, 10, 1)],
)
def test_a_stale_lock_needs_a_silence_longer_than_the_threshold(
    tmp_path: Path, after: float, threshold: int, expected: int
) -> None:
    _crash(tmp_path, "jsonl")
    with _open(tmp_path, "jsonl", after=after, threshold=threshold) as ledger:
        assert ledger.stale_lock
        assert len(_gaps(ledger)) == expected


def test_a_stale_lock_on_an_empty_ledger_writes_no_gap(tmp_path: Path) -> None:
    """A writer that died before it wrote anything (a stale lock, no record) has no span to name."""
    lock = {"pid": 999999, "started_at": "", "state": "running", "host": ""}
    (tmp_path / "writer.lock").write_text(json.dumps(lock))
    (tmp_path / "writer.lock").chmod(0o600)
    with _open(tmp_path, "jsonl") as ledger:
        assert ledger.stale_lock
        assert ledger.tip is not None
        assert ledger.tip.seq == 0  # only the ledger's own genesis; no gap follows it
        assert [r["type"] for r in _records(ledger)] == ["agentgovern.ledger.genesis.v1"]


def test_a_failed_gap_write_leaves_the_lock_stale_so_the_next_start_tries_again(tmp_path: Path) -> None:
    _crash(tmp_path, "jsonl")

    class Failing(JsonlSink):
        def append(self, lines: Any, *, sync: bool) -> None:
            raise OSError(5, "I/O error")

    clock = FakeClock(datetime.now(UTC) + timedelta(seconds=60))
    with pytest.raises(AgentgovernError) as err:
        Ledger.open(tmp_path, sink=Failing(), guard=TimeGuard(clock), is_registered=lambda _t: True)
    assert err.value.reason == "audit_sink_error"
    assert json.loads((tmp_path / "writer.lock").read_text())["state"] == "running"
    with _open(tmp_path, "jsonl") as ledger:
        assert ledger.stale_lock
        assert len(_gaps(ledger)) == 1


def test_open_ledger_reads_the_threshold_from_config(tmp_path: Path) -> None:
    store = tmp_path / "store"
    store.mkdir(mode=0o700)
    ledger_dir = store / "ledger"
    ledger_dir.mkdir(mode=0o700)
    _crash(ledger_dir, "jsonl")
    config = cfgmod.Config(ledger=cfgmod.Ledger(gap_threshold_seconds=3600))
    clock = FakeClock(datetime.now(UTC) + timedelta(seconds=600))
    with open_ledger(store, config, guard=TimeGuard(clock), is_registered=lambda _t: True) as ledger:
        assert ledger.stale_lock
        assert _gaps(ledger) == []  # 600 s is under the configured hour
