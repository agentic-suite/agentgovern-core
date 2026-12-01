"""Shared helpers for the checkpoint, segment and continuous-verify tests (WBS 1.6)."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.record.ledger.envelope import GENESIS_TYPE
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sink import Sink
from agentgovern.record.ledger.sqlite import DB_NAME, SqliteSink
from agentgovern.record.ledger.writer import Ledger

START = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
TYPE = "agentgovern.test.event.v1"
SINKS = ("jsonl", "sqlite")


def make_sink(kind: str) -> Sink:
    return JsonlSink() if kind == "jsonl" else SqliteSink()


def open_ledger(  # noqa: PLR0913 - one keyword per knob a test turns
    root: Path,
    kind: str = "jsonl",
    *,
    clock: FakeClock | None = None,
    every: int = 5,
    segment_checkpoints: int = 2,
    full_verify_every: int = 100_000,
    signer: Any = None,
    sink: Sink | None = None,
) -> Ledger:
    """A ledger with a tiny checkpoint cadence so tests need dozens of records, not thousands."""
    return Ledger.open(
        root,
        sink=sink if sink is not None else make_sink(kind),
        guard=TimeGuard(clock if clock is not None else FakeClock(START)),
        is_registered=lambda _t: True,
        checkpoint_every=every,
        segment_checkpoints=segment_checkpoints,
        full_verify_every=full_verify_every,
        checkpoint_signer=signer,
    )


def fill(ledger: Ledger, total: int) -> None:
    """Append records until the ledger holds ``total`` (genesis first)."""
    start = 0 if ledger.tip is None else ledger.tip.seq + 1
    for seq in range(start, total):
        if seq == 0:
            ledger.append(GENESIS_TYPE, {"format": 1})
        else:
            ledger.append(TYPE, {"n": seq})


def segment_file(root: Path, n: int = 1) -> Path:
    return root / f"seg-{n:08d}.jsonl"


def corrupt(root: Path, kind: str, seq: int, *, keep_stat: bool = False) -> None:
    """Seeded edit: change one payload digit of record ``seq`` in place, same length, hashes untouched.

    ``keep_stat`` restores the file's mtime, as an attacker who knows about the tripwire would.
    """
    if kind == "sqlite":
        con = sqlite3.connect(root / DB_NAME)
        try:
            (line,) = con.execute("SELECT line FROM records WHERE seq = ?", (seq,)).fetchone()
            con.execute("UPDATE records SET line = ? WHERE seq = ?", (_flip(bytes(line)), seq))
            con.commit()
        finally:
            con.close()
        return
    index = 0
    for path in sorted(root.glob("seg-*.jsonl")):
        lines = path.read_bytes().split(b"\n")
        if index <= seq < index + len(lines) - 1:
            info = path.stat()
            lines[seq - index] = _flip(lines[seq - index])
            path.write_bytes(b"\n".join(lines))
            if keep_stat:
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
            return
        index += len(lines) - 1
    raise AssertionError(f"no record {seq}")


def _flip(line: bytes) -> bytes:
    marker = b'"n":'
    at = line.index(marker) + len(marker) if marker in line else line.index(b'"format":') + 9
    digit = line[at : at + 1]
    return line[:at] + (b"7" if digit != b"7" else b"8") + line[at + 1 :]
