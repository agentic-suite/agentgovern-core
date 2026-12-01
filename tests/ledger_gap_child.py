"""Child process for the recording-gap crash tests: hold the ledger open, say READY, wait for kill -9.

``python -m tests.ledger_gap_child <dir> <sink> <records> [offset]`` opens the ledger, appends genesis
plus ``records`` records when it is empty, prints ``READY`` and sleeps until the parent kills it. The pid
it had is the one the next writer reads from the stale lock.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path


def hold(ledger_dir: str, sink_name: str, records: int, offset: float = 0.0) -> None:
    """``offset`` seconds are added to the wall clock, so a later outage needs no sleeping."""
    from datetime import datetime, timedelta  # noqa: PLC0415

    from agentgovern.clock import SystemClock, TimeGuard  # noqa: PLC0415
    from agentgovern.record.ledger.envelope import GENESIS_TYPE  # noqa: PLC0415
    from agentgovern.record.ledger.sink import get_sink  # noqa: PLC0415
    from agentgovern.record.ledger.writer import Ledger  # noqa: PLC0415

    class Shifted(SystemClock):
        def now(self) -> datetime:
            return super().now() + timedelta(seconds=offset)

    ledger = Ledger.open(
        Path(ledger_dir),
        sink=get_sink(sink_name),
        guard=TimeGuard(Shifted()),
        is_registered=lambda _t: True,
    )
    if ledger.tip is None:
        ledger.append(GENESIS_TYPE, {"format": 1})
        for i in range(records):
            ledger.append("test.event.v1", {"i": i})
    sys.stdout.write("READY\n")
    sys.stdout.flush()
    time.sleep(120)


if __name__ == "__main__":
    hold(sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4]) if len(sys.argv) > 4 else 0.0)
