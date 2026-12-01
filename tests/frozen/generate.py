"""Generate a frozen store: the committed bytes of one release's ledger format (design/ledger.md §3.7, RE-5).

    uv run python -m tests.frozen.generate 0.1.0          # writes tests/frozen/0.1.0/ (refuses to overwrite)

A frozen store is written once per release and never edited: later builds must keep reading it. The
bytes are a pure function of the fixed inputs below (``FakeClock``, fixed ids and payloads), and
``tests/test_frozen_stores.py`` proves a fresh generation is byte-identical to the committed one.
Each release adds one ``records_<version>`` here and registers it in ``BUILDERS``; the old ones stay.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentgovern import canonical
from agentgovern.clock import FakeClock
from agentgovern.record.ledger.envelope import (
    GAP_TYPE,
    GENESIS_PREV,
    GENESIS_TYPE,
    PURGED_TYPE,
    TOMBSTONED_TYPE,
    Envelope,
)
from agentgovern.record.ledger.jsonl import JsonlSink
from agentgovern.record.ledger.sink import Sink
from agentgovern.record.ledger.sqlite import SqliteSink

FROZEN_DIR = Path(__file__).resolve().parent

#: Store subdirectory -> the sink that wrote it and reads it back.
SINKS: dict[str, Callable[[], Sink]] = {"jsonl": JsonlSink, "sqlite": SqliteSink}

START = datetime(2026, 1, 1, tzinfo=UTC)
RUN = "01JFROZENRUN00000000000001"
CTX = {"run_id": RUN, "parent_run_id": None, "agent": "frozen-agent"}
NO_CTX_TYPES = {GAP_TYPE, TOMBSTONED_TYPE, PURGED_TYPE}


def records_0_1_0() -> list[dict[str, Any]]:
    """Format 1 as 0.1.0 writes it: genesis, events, a recording gap, a tombstone and its event."""
    clock = FakeClock(START)
    plan: list[tuple[str, dict[str, Any]]] = [
        (GENESIS_TYPE, {"format": 1}),
        *[("agentgovern.decision.v1", {"n": n, "note": f"decision {n}"}) for n in range(1, 6)],
        (GAP_TYPE, {"from_seq": 6, "reason": "frozen-fixture"}),
        *[("agentgovern.decision.v1", {"n": n, "note": f"decision {n}"}) for n in range(7, 10)],
        (TOMBSTONED_TYPE, {"seq": 4, "reason": "retention"}),
    ]
    out: list[dict[str, Any]] = []
    prev = GENESIS_PREV
    for seq, (kind, payload) in enumerate(plan):
        clock.advance(1)
        env = Envelope.build(
            seq=seq,
            ts=clock.now(),
            type=kind,
            payload=payload,
            prev_hash=prev,
            ctx=None if seq == 0 or kind in NO_CTX_TYPES else CTX,
        )
        out.append(env.to_dict())
        prev = env.hash
    out[4]["payload"] = None  # tombstoned: the hash covers payload_digest, so the chain still verifies
    out[4]["tombstone"] = {"reason": "retention", "at": out[-1]["ts"], "hold_checked": True}
    return out


BUILDERS: dict[str, Callable[[], list[dict[str, Any]]]] = {"0.1.0": records_0_1_0}


def write_store(version: str, target: Path) -> None:
    """Write the frozen store of ``version`` into ``target`` through each real sink."""
    lines = [canonical.canonical_bytes(rec) + b"\n" for rec in BUILDERS[version]()]
    target.mkdir(parents=True, exist_ok=True)
    for name, make in SINKS.items():
        sink = make()
        sink.open(target / name)
        sink.append(lines, sync=True)
        sink.close()


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in BUILDERS:
        print(f"usage: python -m tests.frozen.generate <{'|'.join(BUILDERS)}>", file=sys.stderr)
        return 2
    target = FROZEN_DIR / argv[0]
    if target.exists():
        print(f"{target} exists: a frozen store is never overwritten", file=sys.stderr)
        return 1
    try:
        write_store(argv[0], target)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
