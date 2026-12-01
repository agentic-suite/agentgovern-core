"""Builds the golden ledger chain vectors under ``schemas/vectors/ledger/`` (design/ledger.md §14).

Run ``uv run python -m tests.ledger_vectors`` to regenerate them. Everything is deterministic: a
``FakeClock`` at a fixed start, no randomness. ``expected.json`` is written from the hand-stated
``Spec`` of each vector, never from what the verifier returns, so a verifier bug cannot bless itself.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentgovern import canonical
from agentgovern.clock import FakeClock
from agentgovern.record.ledger.checkpoint import Checkpoint, checkpoint_name
from agentgovern.record.ledger.envelope import (
    GAP_TYPE,
    GENESIS_PREV,
    GENESIS_TYPE,
    PURGED_TYPE,
    STORE_FORMAT,
    TOMBSTONED_TYPE,
    Envelope,
)

ROOT = Path(__file__).resolve().parents[1]
VECTOR_DIR = ROOT / "schemas" / "vectors" / "ledger"
START = datetime(2026, 1, 1, tzinfo=UTC)
CTX = {"run_id": "01JVECTORRUN000000000000AA", "agent": "vector-agent"}

Record = dict[str, Any]


def build_chain(
    count: int = 12,
    *,
    genesis_format: int = STORE_FORMAT,
    types: dict[int, str] | None = None,
    extra: Callable[[int], dict[str, Any]] | None = None,
) -> list[Record]:
    """A valid chain of ``count`` records: genesis then events. ``types`` overrides a record's type."""
    clock = FakeClock(START)
    records: list[Record] = []
    prev = GENESIS_PREV
    for seq in range(count):
        clock.advance(1)
        kind = (types or {}).get(seq, GENESIS_TYPE if seq == 0 else "agentgovern.decision.v1")
        if seq == 0:
            payload: dict[str, Any] = {"format": genesis_format}
        else:
            payload = {"n": seq, "note": f"event {seq}", **(extra(seq) if extra else {})}
        env = Envelope.build(
            seq=seq,
            ts=clock.now(),
            type=kind,
            payload=payload,
            prev_hash=prev,
            ctx=None if seq == 0 or kind in {GAP_TYPE, TOMBSTONED_TYPE, PURGED_TYPE} else CTX,
        )
        records.append(env.to_dict())
        prev = env.hash
    return records


def _tombstone(rec: Record, at: str) -> None:
    rec["payload"] = None
    rec["tombstone"] = {"reason": "retention", "at": at, "hold_checked": True}


def _append_event(records: list[Record], kind: str, payload: dict[str, Any]) -> None:
    """Append a sealed event after the last record, one second later."""
    clock = FakeClock(START)
    clock.advance(len(records) + 1)
    env = Envelope.build(
        seq=len(records), ts=clock.now(), type=kind, payload=payload, prev_hash=records[-1]["hash"]
    )
    records.append(env.to_dict())


@dataclass(frozen=True)
class Spec:
    """A vector: how to build it and the hand-stated verdict."""

    records: Callable[[], list[Record]]
    exit: int
    intact: bool = True
    breaks: list[tuple[int, str]] = field(default_factory=list)
    tombstones: list[int] = field(default_factory=list)
    purges: list[int] = field(default_factory=list)
    gaps: list[int] = field(default_factory=list)
    warnings: list[tuple[int, str]] = field(default_factory=list)
    registered: list[str] | None = None
    note: str = ""

    @property
    def first_bad_seq(self) -> int | None:
        return min((seq for seq, _ in self.breaks), default=None)

    @property
    def complete(self) -> str:
        return "no" if self.gaps else "unknown"


def _valid() -> list[Record]:
    return build_chain()


def _tampered_payload() -> list[Record]:
    chain = build_chain()
    chain[5]["payload"]["note"] = "edited after the fact"
    return chain


def _tampered_hashed_field() -> list[Record]:
    chain = build_chain()
    chain[4]["ts"] = "2026-01-01T00:00:00.000000Z"
    return chain


def _reordered() -> list[Record]:
    chain = build_chain()
    chain[3], chain[4] = chain[4], chain[3]
    return chain


def _deleted_middle() -> list[Record]:
    chain = build_chain()
    del chain[5]
    return chain


def _tombstoned() -> list[Record]:
    chain = build_chain()
    _append_event(chain, TOMBSTONED_TYPE, {"seq": 4, "reason": "retention"})
    _tombstone(chain[4], chain[-1]["ts"])
    return chain


def _tombstone_forged() -> list[Record]:
    chain = build_chain()
    _tombstone(chain[4], "2026-01-02T00:00:00.000000Z")
    return chain


def _purged() -> list[Record]:
    chain = build_chain()
    _append_event(chain, PURGED_TYPE, {"seqs": [3, 4], "session_id": "vector-session"})
    for seq in (3, 4):
        _tombstone(chain[seq], chain[-1]["ts"])
    return chain


def _gap() -> list[Record]:
    return build_chain(types={6: GAP_TYPE})


def _unknown_format() -> list[Record]:
    return build_chain(genesis_format=2)


def _unregistered_type() -> list[Record]:
    return build_chain(types={7: "agentgovern.future-thing.v9"})


KNOWN_TYPES = [GENESIS_TYPE, "agentgovern.decision.v1", GAP_TYPE, TOMBSTONED_TYPE, PURGED_TYPE]

SPECS: dict[str, Spec] = {
    "valid": Spec(_valid, exit=0, note="genesis plus 11 events; intact"),
    "tampered-payload": Spec(
        _tampered_payload,
        exit=6,
        intact=False,
        breaks=[(5, "payload_mismatch")],
        note="payload edited, digest and hash untouched",
    ),
    "tampered-hashed-field": Spec(
        _tampered_hashed_field,
        exit=6,
        intact=False,
        breaks=[(4, "hash_mismatch")],
        warnings=[(4, "ts_regression")],
        note="ts edited, hash untouched",
    ),
    "reordered": Spec(
        _reordered,
        exit=6,
        intact=False,
        breaks=[
            (3, "prev_hash_mismatch"),
            (3, "seq_duplicate"),
            (4, "prev_hash_mismatch"),
            (4, "seq_gap"),
            (5, "prev_hash_mismatch"),
            (5, "seq_gap"),
        ],
        warnings=[(3, "ts_regression")],
        note="records 3 and 4 swapped",
    ),
    "deleted-middle": Spec(
        _deleted_middle,
        exit=6,
        intact=False,
        breaks=[(6, "prev_hash_mismatch"), (6, "seq_gap")],
        note="record 5 removed",
    ),
    "tombstoned": Spec(
        _tombstoned,
        exit=0,
        tombstones=[4],
        note="payload of 4 nulled, named by a later ledger.tombstoned event; still verifies",
    ),
    "tombstone-forged": Spec(
        _tombstone_forged,
        exit=6,
        intact=False,
        breaks=[(4, "tombstone_without_event")],
        tombstones=[4],
        note="tombstone set on 4 with no event naming it (Q9)",
    ),
    "purged": Spec(
        _purged,
        exit=0,
        tombstones=[3, 4],
        purges=[12],
        note="a session.purged event names two tombstoned records",
    ),
    "gap": Spec(_gap, exit=7, gaps=[6], note="a recording-gap record; intact but not complete"),
    "unknown-format": Spec(
        _unknown_format,
        exit=4,
        intact=False,
        breaks=[(0, "store_format_unsupported")],
        note="genesis format 2 is refused, naming it",
    ),
    "unregistered-type": Spec(
        _unregistered_type,
        exit=0,
        warnings=[(7, "unregistered_type")],
        registered=KNOWN_TYPES,
        note="a type this build does not know: intact, a warning",
    ),
}


# --- vectors that need more than a chain: checkpoint files or a torn last line ----------------------
#
# They live next to the chain vectors but are kept apart in ``STORE_SPECS``: a chain-only verifier
# (``chain.verify_chain``) cannot see a checkpoint or a torn tail, so the chain-only tests must not
# run them. Each holds ``ledger.jsonl``, ``checkpoints/cp-<seq>.json`` (unsigned, attestation self)
# and ``expected.json``, and is read by ``agentgovern verify`` through a store (``tests/verify_support.py``).

#: a partial last line, cut mid-record, with no newline: what a crash during an append leaves (§5.4)
TORN_TAIL = b'{"seq": 12, "ts": "2026-01-01T00:'


def _cp(records: list[Record], seq: int) -> Checkpoint:
    return Checkpoint(seq=seq, head_hash=records[seq]["hash"], count=seq + 1, at=records[seq]["ts"])


def _store_files(records: list[Record], points: list[Checkpoint], tail: bytes = b"") -> dict[str, bytes]:
    files = {"ledger.jsonl": b"".join(canonical.canonical_bytes(r) + b"\n" for r in records) + tail}
    for point in points:
        files[f"checkpoints/{checkpoint_name(point.seq)}"] = point.to_body()
    return files


def _rewrite(records: list[Record], seq: int, note: str) -> list[Record]:
    """Edit the payload of record ``seq`` and recompute every hash from there: the chain still verifies."""
    out = [dict(r) for r in records[:seq]]
    prev = records[seq - 1]["hash"]
    for old in records[seq:]:
        payload = dict(old["payload"])
        if old["seq"] == seq:
            payload["note"] = note
        env = Envelope.build(
            seq=old["seq"], ts=old["ts"], type=old["type"], payload=payload, prev_hash=prev, ctx=old["ctx"]
        )
        out.append(env.to_dict())
        prev = env.hash
    return out


def _tampered_rewrite() -> dict[str, bytes]:
    original = build_chain()
    points = [_cp(original, seq) for seq in (3, 7, 11)]  # taken before the rewrite
    return _store_files(_rewrite(original, 5, "rewritten by someone with disk access"), points)


def _truncated_vs_checkpoint() -> dict[str, bytes]:
    original = build_chain()
    points = [_cp(original, seq) for seq in (7, 11)]
    return _store_files(original[:9], points)  # records 9..11 removed; the checkpoint at 11 remains


def _torn_tail() -> dict[str, bytes]:
    return _store_files(build_chain(), [], TORN_TAIL)


def _valid_checkpointed() -> dict[str, bytes]:
    records = build_chain(2500, types=dict.fromkeys(range(1, 2500), "agentgovern.hook-error.v1"))
    return _store_files(records, [_cp(records, 999), _cp(records, 1999)])


@dataclass(frozen=True)
class StoreSpec:
    """A store vector: its files and the hand-stated verdict of ``agentgovern verify``."""

    files: Callable[[], dict[str, bytes]]
    exit: int
    intact: bool
    complete: str
    signature_result: str
    #: ``(seq, kind, window)``; ``window`` is ``(after_seq, through_seq)`` for a rewrite, else ``None``
    breaks: list[tuple[int, str, tuple[int | None, int] | None]] = field(default_factory=list)
    truncated_tail: int | None = None
    note: str = ""

    @property
    def first_bad_seq(self) -> int | None:
        return min((seq for seq, _, _ in self.breaks), default=None)


STORE_SPECS: dict[str, StoreSpec] = {
    "valid-checkpointed": StoreSpec(
        _valid_checkpointed,
        exit=0,
        intact=True,
        complete="unknown",
        signature_result="unsigned",
        note="2500 records of a registered type with checkpoints at 999 and 1999",
    ),
    "tampered-rewrite": StoreSpec(
        _tampered_rewrite,
        exit=6,
        intact=False,
        complete="unknown",
        signature_result="invalid",
        breaks=[(7, "checkpoint_head_mismatch", (3, 7)), (11, "checkpoint_head_mismatch", (3, 11))],
        note="record 5 edited and every later hash recomputed; only the checkpoints taken before see it",
    ),
    "truncated-vs-checkpoint": StoreSpec(
        _truncated_vs_checkpoint,
        exit=6,
        intact=False,
        complete="unknown",
        signature_result="invalid",
        breaks=[(11, "chain_shorter_than_checkpoint", None)],
        note="the chain ends at seq 8 but a checkpoint names seq 11",
    ),
    "torn-tail": StoreSpec(
        _torn_tail,
        exit=7,
        intact=True,
        complete="no",
        signature_result="unsigned",
        truncated_tail=len(TORN_TAIL),
        note="the last line is cut mid-record; the intact prefix verifies (Q27: exit 7)",
    ),
}


def store_expected_json(spec: StoreSpec) -> dict[str, Any]:
    return {
        "note": spec.note,
        "intact": spec.intact,
        "complete": spec.complete,
        "first_bad_seq": spec.first_bad_seq,
        "breaks": [
            [seq, kind, None if window is None else {"after_seq": window[0], "through_seq": window[1]}]
            for seq, kind, window in sorted(spec.breaks, key=lambda b: (b[0], b[1]))
        ],
        "signature_result": spec.signature_result,
        "truncated_tail": spec.truncated_tail,
        "exit": spec.exit,
    }


def store_vector_files(name: str) -> dict[str, bytes]:
    """Every file of one store vector, ``expected.json`` included."""
    files = STORE_SPECS[name].files()
    files["expected.json"] = (
        canonical.sorted_json(store_expected_json(STORE_SPECS[name]), indent=2) + "\n"
    ).encode()
    return files


def expected_json(spec: Spec) -> dict[str, Any]:
    """The ``expected.json`` content for a spec."""
    out: dict[str, Any] = {
        "note": spec.note,
        "intact": spec.intact,
        "complete": spec.complete,
        "first_bad_seq": spec.first_bad_seq,
        "breaks": [[seq, kind] for seq, kind in sorted(spec.breaks)],
        "tombstones": spec.tombstones,
        "purges": spec.purges,
        "gaps": spec.gaps,
        "warnings": [[seq, kind] for seq, kind in spec.warnings],
        "exit": spec.exit,
    }
    if spec.registered is not None:
        out["registered_types"] = spec.registered
    return out


def vector_files(name: str) -> dict[str, bytes]:
    """The files of one vector: ``ledger.jsonl`` (canonical lines) and ``expected.json``."""
    spec = SPECS[name]
    ledger = b"".join(canonical.canonical_bytes(r) + b"\n" for r in spec.records())
    expected = (canonical.sorted_json(expected_json(spec), indent=2) + "\n").encode()
    return {"ledger.jsonl": ledger, "expected.json": expected}


def write_vectors(root: Path = VECTOR_DIR) -> None:
    """Write every vector (chain vectors and store vectors) under ``root``."""
    for name in SPECS:
        target = root / name
        target.mkdir(parents=True, exist_ok=True)
        for filename, data in vector_files(name).items():
            (target / filename).write_bytes(data)
    for name in STORE_SPECS:
        for relative, data in store_vector_files(name).items():
            target = root / name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def load_vector(directory: Path) -> tuple[list[bytes], dict[str, Any]]:
    """The stored lines and the expected verdict of one vector directory."""
    lines = (directory / "ledger.jsonl").read_bytes().splitlines()
    return lines, json.loads((directory / "expected.json").read_text())


if __name__ == "__main__":
    write_vectors()
    sys.stdout.write(f"wrote {len(SPECS) + len(STORE_SPECS)} vectors to {VECTOR_DIR}\n")
