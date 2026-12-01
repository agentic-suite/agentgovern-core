"""Child process for the tombstone crash test: stop between the event and the nulling, wait for kill -9.

``python -m tests.ledger_tombstone_child <dir> <sink> <records> <seq>`` opens the ledger, appends
``records`` events and tombstones record ``seq``. The sink's ``replace_line`` is the second step of the
tombstone, so it says ``READY`` there (the ``ledger.tombstoned`` event is already stored) and sleeps until
the parent sends SIGKILL.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path


def hold(ledger_dir: str, sink_name: str, records: int, seq: int) -> None:
    from agentgovern.clock import SystemClock, TimeGuard  # noqa: PLC0415
    from agentgovern.record.ledger.sink import get_sink  # noqa: PLC0415
    from agentgovern.record.ledger.writer import Ledger  # noqa: PLC0415

    ledger = Ledger.open(
        Path(ledger_dir),
        sink=get_sink(sink_name),
        guard=TimeGuard(SystemClock()),
        is_registered=lambda _t: True,
    )
    for i in range(records):
        ledger.append("test.event.v1", {"i": i})

    def die_here(_seq: int, _line: bytes) -> None:
        sys.stdout.write("READY\n")
        sys.stdout.flush()
        time.sleep(120)

    ledger.sink.replace_line = die_here  # type: ignore[method-assign, assignment]
    ledger.tombstone(seq, "retention", hold_checked=True)


if __name__ == "__main__":
    hold(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
