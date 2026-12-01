"""Crash safety: kill -9 mid-write verifies to the last complete record (design/ledger.md §5.4; WBS 1.2).

The kill -9 acceptance runs against both the real JSON Lines sink (1.3) and ``tests/ledger_file_sink.py``,
a test-local one-file sink. The writer under test is the real one; the process kill is a real SIGKILL.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.chain import verify_chain
from agentgovern.record.ledger.envelope import GENESIS_TYPE
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sink import Sink
from agentgovern.record.ledger.writer import Ledger
from tests.ledger_file_sink import NAME, FileSink

pytestmark = pytest.mark.req("RE-2")

ROOT = Path(__file__).resolve().parent.parent
TYPE = "agentgovern.test.event.v1"


SINKS: dict[str, tuple[type[Sink], str]] = {
    "file": (FileSink, NAME),
    "jsonl": (JsonlSink, "seg-00000001.jsonl"),
}


def _reopen(directory: Path, kind: str = "file") -> Ledger:
    return Ledger.open(
        directory, sink=SINKS[kind][0](), guard=TimeGuard(FakeClock()), is_registered=lambda _t: True
    )


def _kill_mid_write(directory: Path, complete: int, kind: str = "file") -> None:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "src")])}
    proc = subprocess.Popen(
        [sys.executable, "-m", "tests.ledger_file_sink", str(directory), str(complete), kind],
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


def _complete_lines(directory: Path, name: str = NAME) -> list[bytes]:
    data = (directory / name).read_bytes()
    return data[: data.rfind(b"\n") + 1].splitlines()


@pytest.mark.parametrize("kind", sorted(SINKS))
def test_kill_9_mid_write_verifies_to_the_last_complete_record(tmp_path: Path, kind: str) -> None:
    complete = 4  # genesis plus four records are whole; the sixth line is cut
    name = SINKS[kind][1]
    _kill_mid_write(tmp_path, complete, kind)

    data = (tmp_path / name).read_bytes()
    assert not data.endswith(b"\n"), "the kill must have left a partial final line"
    lines = _complete_lines(tmp_path, name)
    assert len(lines) == complete + 1
    result = verify_chain(lines)
    assert result.intact
    assert result.last_seq == complete  # verifies to the last complete record

    # The next writer start recovers: lock is stale, fragment saved aside, chain continues.
    fragment = data[len(b"".join(line + b"\n" for line in lines)) :]
    with _reopen(tmp_path, kind) as ledger:
        assert ledger.stale_lock is True
        assert ledger.health.state == "degraded"
        assert ledger.health.reason == "torn_tail_recovered"
        assert ledger.recovery.torn_bytes == len(fragment)
        assert ledger.recovery.saved_to is not None
        assert ledger.recovery.saved_to.read_bytes() == fragment
        env = ledger.append(TYPE, {"after": "crash"})
        assert env.seq == complete + 2  # a torn tail is always a recording gap (1.7): seq complete + 1
    final = (tmp_path / name).read_bytes()
    assert final.endswith(b"\n")
    assert verify_chain(final.splitlines()).intact


def test_a_cut_at_every_byte_of_the_last_line_recovers(tmp_path: Path) -> None:
    with _reopen(tmp_path) as ledger:
        ledger.append(GENESIS_TYPE, {"format": 1})
        ledger.append(TYPE, {"i": 1})
        last = ledger.append(TYPE, {"i": 2, "pad": "x" * 40})
    path = tmp_path / NAME
    whole = path.read_bytes()
    last_line = last.to_line()
    prefix = whole[: -len(last_line)]
    for cut in range(len(last_line)):  # 0 = the line never started, len-1 = only the newline missing
        path.write_bytes(prefix + last_line[:cut])
        with _reopen(tmp_path) as ledger:
            assert ledger.tip is not None
            assert ledger.tip.seq == (2 if cut > 0 else 1)  # a torn tail is followed by a gap record (1.7)
            assert (ledger.health.state == "degraded") == (cut > 0)
            assert ledger.append(TYPE, {"i": 2}).seq == (3 if cut > 0 else 2)
        assert verify_chain(path.read_bytes().splitlines()).intact


def test_a_complete_but_damaged_last_line_is_never_repaired(tmp_path: Path) -> None:
    with _reopen(tmp_path) as ledger:
        ledger.append(GENESIS_TYPE, {"format": 1})
    path = tmp_path / NAME
    path.write_bytes(path.read_bytes() + b"this is not json\n")
    before = path.read_bytes()
    with pytest.raises(AgentgovernError) as err:
        _reopen(tmp_path)
    assert err.value.reason == "chain_broken"
    assert path.read_bytes() == before
    assert not (tmp_path / "torn").exists()


def test_stale_lock_file_after_kill_does_not_block_the_next_writer(tmp_path: Path) -> None:
    _kill_mid_write(tmp_path, 1)
    info = json.loads((tmp_path / "writer.lock").read_text())
    assert info["state"] == "running"  # the killed writer never wrote "stopped"
    with _reopen(tmp_path) as ledger:
        assert ledger.stale_lock is True
