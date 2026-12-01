"""Pure verification of a record stream (design/ledger.md §13.2, steps 1-7 and 10).

Works on raw parsed dicts, never on models, and does no I/O: a sink (or a vector directory) feeds it
lines or dicts. Checkpoint and signature steps (8, 9) belong to ``record/verify.py``.

A break never stops the scan. After a break the scan carries on from what the record itself says, so
one edit reports one break and the report can still list gaps and tombstones further on.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from agentgovern import canonical
from agentgovern.errors import ExitCode, reason
from agentgovern.record.ledger.envelope import (
    DIGEST_RE,
    GAP_TYPE,
    GENESIS_PREV,
    GENESIS_TYPE,
    PURGED_TYPE,
    REQUIRED_FIELDS,
    TOMBSTONED_TYPE,
    TS_RE,
    hash_of_record,
)
from agentgovern.record.ledger.format import is_supported, unsupported_text

#: Break kinds (design §13.2) and the registered reason code each one reports under.
BREAK_REASONS: dict[str, str] = {
    "invalid_record": "chain_broken",
    "seq_gap": "chain_broken",
    "seq_duplicate": "chain_broken",
    "prev_hash_mismatch": "chain_broken",
    "hash_mismatch": "chain_broken",
    "payload_mismatch": "chain_broken",
    "tombstone_invalid": "chain_broken",
    "tombstone_without_event": "chain_broken",
    "genesis_invalid": "chain_broken",
    "store_format_unsupported": "store_format_unsupported",
}

#: A raw record: a parsed dict, or a stored line to parse.
RawRecord = Mapping[str, Any] | bytes | str

#: Hook the event registry (1.16) plugs into: True when a type is registered.
TypeCheck = Callable[[str], bool]


@dataclass(frozen=True)
class Break:
    """One verification failure at a ``seq`` position."""

    seq: int
    kind: str
    detail: str


@dataclass
class ChainResult:
    """What a pass over a record stream found. Holds seq, type, hashes and counts, never payloads."""

    records: int = 0
    first_seq: int | None = None
    last_seq: int | None = None
    head_hash: str | None = None
    breaks: list[Break] = field(default_factory=list)
    tombstones: list[int] = field(default_factory=list)
    purges: list[int] = field(default_factory=list)
    gaps: list[int] = field(default_factory=list)
    warnings: list[Break] = field(default_factory=list)

    @property
    def intact(self) -> bool:
        """No break in steps 1 to 7 (checkpoints and signatures are checked elsewhere)."""
        return not self.breaks

    @property
    def first_bad_seq(self) -> int | None:
        """Lowest ``seq`` that fails; ``None`` when intact."""
        return min((b.seq for b in self.breaks), default=None)

    @property
    def complete(self) -> str:
        """``no`` when a recording gap was recorded, else ``unknown`` (the chain has no ground truth)."""
        return "no" if self.gaps else "unknown"

    @property
    def exit_code(self) -> ExitCode:
        """Worst applicable exit: INTEGRITY > FAIL_CLOSED > INCOMPLETE > OK (PRD 19 §2)."""
        codes = [reason(BREAK_REASONS[b.kind]).exit for b in self.breaks]
        if self.gaps:
            codes.append(reason("verify_incomplete").exit)
        known = [c for c in codes if c is not None]
        order = (ExitCode.INTEGRITY, ExitCode.FAIL_CLOSED, ExitCode.INCOMPLETE)
        return next((c for c in order if c in known), ExitCode.OK)


def parse_line(raw: bytes | str) -> Mapping[str, Any] | None:
    """Parse one stored line to a dict; ``None`` when it is not a JSON object."""
    try:
        value = json.loads(raw)
    except ValueError:  # includes JSONDecodeError and UnicodeDecodeError
        return None
    return value if isinstance(value, dict) else None


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _shape_problem(rec: Mapping[str, Any]) -> str | None:  # noqa: PLR0911 - one return per rule
    """Why a record is not a well-formed envelope, or ``None``."""
    missing = [name for name in REQUIRED_FIELDS if name not in rec]
    if missing:
        return f"missing field(s): {', '.join(missing)}"
    if not _is_int(rec["seq"]) or rec["seq"] < 0:
        return "seq is not a non-negative integer"
    if not isinstance(rec["ts"], str) or not TS_RE.match(rec["ts"]):
        return "ts is not YYYY-MM-DDTHH:MM:SS.ffffffZ"
    if not isinstance(rec["type"], str) or not rec["type"]:
        return "type is not a non-empty string"
    if rec["ctx"] is not None and not isinstance(rec["ctx"], dict):
        return "ctx is neither an object nor null"
    for name in ("payload_digest", "prev_hash", "hash"):
        if not isinstance(rec[name], str) or not DIGEST_RE.match(rec[name]):
            return f"{name} is not sha256:<64 hex>"
    if rec["payload"] is not None and not isinstance(rec["payload"], dict):
        return "payload is neither an object nor null"
    tomb = rec["tombstone"]
    if tomb is not None and not (isinstance(tomb, dict) and {"reason", "at", "hold_checked"} <= tomb.keys()):
        return "tombstone is neither null nor {reason, at, hold_checked}"
    return None


def _named_seqs(payload: object) -> list[int]:
    """Seq numbers a tombstoned or purged event names (``seq`` or ``seqs``)."""
    if not isinstance(payload, dict):
        return []
    named: list[int] = []
    if _is_int(payload.get("seq")):
        named.append(payload["seq"])
    seqs = payload.get("seqs")
    if isinstance(seqs, list):
        named.extend(s for s in seqs if _is_int(s))
    return named


class _Scan:
    """Mutable state of one pass; keeps ``verify_chain`` readable."""

    def __init__(self, first_seq: int, prev_hash: str, is_registered: TypeCheck | None) -> None:
        self.result = ChainResult()
        self.expected_seq = first_seq
        self.prev_hash = prev_hash
        self.is_registered = is_registered
        self.last_ts: str | None = None
        self.tombstoned: set[int] = set()
        self.named: dict[int, int] = {}  # tombstoned seq -> latest event seq naming it

    def break_(self, seq: int, kind: str, detail: str) -> None:
        self.result.breaks.append(Break(seq, kind, detail))

    def step(self, item: RawRecord) -> None:
        res = self.result
        rec = item if isinstance(item, Mapping) else parse_line(item)
        position = self.expected_seq
        if rec is None:
            self.break_(position, "invalid_record", "line is not a JSON object")
            self.expected_seq += 1
            res.records += 1
            return
        problem = _shape_problem(rec)
        if problem is not None:
            seq = rec["seq"] if _is_int(rec.get("seq")) else position
            self.break_(seq, "invalid_record", problem)
            self.expected_seq = seq + 1
            res.records += 1
            return
        self._check(rec)

    def _check(self, rec: Mapping[str, Any]) -> None:
        res = self.result
        seq: int = rec["seq"]
        res.records += 1
        if res.first_seq is None:
            res.first_seq = seq
        if seq != self.expected_seq:
            kind = "seq_duplicate" if seq < self.expected_seq else "seq_gap"
            self.break_(seq, kind, f"expected seq {self.expected_seq}, found {seq}")
        if rec["prev_hash"] != self.prev_hash:
            self.break_(seq, "prev_hash_mismatch", "prev_hash is not the previous record's hash")
        if hash_of_record(rec) != rec["hash"]:
            self.break_(seq, "hash_mismatch", "hash does not match the six covered fields")
        self._check_payload(rec, seq)
        if seq == 0:
            self._check_genesis(rec, seq)
        self._collect(rec, seq)
        self.expected_seq = seq + 1
        self.prev_hash = rec["hash"]
        res.last_seq = seq
        res.head_hash = rec["hash"]

    def _check_payload(self, rec: Mapping[str, Any], seq: int) -> None:
        payload, tomb = rec["payload"], rec["tombstone"]
        if tomb is None:
            if payload is None:
                self.break_(seq, "payload_mismatch", "payload is null but the record is not tombstoned")
            elif canonical.digest(payload) != rec["payload_digest"]:
                self.break_(seq, "payload_mismatch", "payload does not match payload_digest")
        else:
            self.tombstoned.add(seq)
            self.result.tombstones.append(seq)
            if payload is not None:
                self.break_(seq, "tombstone_invalid", "a tombstoned record must have payload null")

    def _check_genesis(self, rec: Mapping[str, Any], seq: int) -> None:
        if rec["type"] != GENESIS_TYPE:
            self.break_(seq, "genesis_invalid", f"seq 0 must be {GENESIS_TYPE}")
            return
        if rec["prev_hash"] != GENESIS_PREV:
            self.break_(seq, "genesis_invalid", "genesis prev_hash is not all zeros")
        payload = rec["payload"]
        if rec["tombstone"] is not None or not isinstance(payload, dict) or set(payload) != {"format"}:
            self.break_(seq, "genesis_invalid", 'genesis payload must be exactly {"format": N}')
        elif not _is_int(payload["format"]):
            self.break_(seq, "genesis_invalid", "genesis format is not an integer")
        elif not is_supported(payload["format"]):
            self.break_(seq, "store_format_unsupported", unsupported_text(payload["format"]))

    def _collect(self, rec: Mapping[str, Any], seq: int) -> None:
        res = self.result
        kind = rec["type"]
        if kind == GAP_TYPE:
            res.gaps.append(seq)
        elif kind in {TOMBSTONED_TYPE, PURGED_TYPE}:
            if kind == PURGED_TYPE:
                res.purges.append(seq)
            for target in _named_seqs(rec["payload"]):
                self.named[target] = max(seq, self.named.get(target, seq))
        if self.is_registered is not None and not self.is_registered(kind):
            res.warnings.append(Break(seq, "unregistered_type", f"event type {kind!r} is not registered"))
        if self.last_ts is not None and rec["ts"] < self.last_ts:
            res.warnings.append(Break(seq, "ts_regression", "ts is earlier than the previous record's"))
        self.last_ts = rec["ts"]

    def finish(self) -> ChainResult:
        for seq in sorted(self.tombstoned):
            if self.named.get(seq, -1) <= seq:
                self.break_(
                    seq, "tombstone_without_event", "no later tombstoned or purged event names this seq"
                )
        self.result.breaks.sort(key=lambda b: b.seq)
        return self.result


def verify_chain(
    records: Iterable[RawRecord],
    *,
    first_seq: int = 0,
    prev_hash: str = GENESIS_PREV,
    is_registered: TypeCheck | None = None,
) -> ChainResult:
    """Verify a stream of records in order.

    ``first_seq`` and ``prev_hash`` start a segment later than the genesis (the seal supplies them).
    ``is_registered`` is the hook the event registry (1.16) plugs into; ``None`` skips the check.
    An unregistered type is a warning, not a break (design §14, ``unregistered-type``).
    """
    scan = _Scan(first_seq, prev_hash, is_registered)
    for item in records:
        scan.step(item)
    return scan.finish()
