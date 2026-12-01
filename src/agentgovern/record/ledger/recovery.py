"""Writer start-up recovery (design/ledger.md §5.4 and §7).

1.2 put the torn-tail handling here, 1.4 the recovery of pending transactions (``recover_pending``)
1.7 the recording-gap record (``record_gap``, §7.1) and the finishing of a half-done tombstone
(``finish_tombstones``, §3.6).

Q8: the writer truncates an incomplete final line and nothing else, always after the sink has saved the
fragment aside. Any other damage (a complete line that does not parse, a hash mismatch, a ``seq`` gap)
is never repaired: the writer refuses to start.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agentgovern import canonical
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.envelope import GAP_TYPE, GENESIS_TYPE, PURGED_TYPE, TOMBSTONED_TYPE
from agentgovern.record.ledger.lock import LockOwner
from agentgovern.record.ledger.sink import RecoveryReport, Sink, Tip

if TYPE_CHECKING:
    from agentgovern.record.ledger.transaction import Participant
    from agentgovern.record.ledger.writer import Ledger

GAP_CAUSE = "unclean-stop"
_TS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def start_up(sink: Sink) -> tuple[Tip | None, RecoveryReport]:
    """Recover an incomplete final line, then read the tip of the last complete record.

    Returns the tip (``None`` for an empty ledger) and what was recovered. A tip that cannot be read
    from the last complete record is ``chain_broken``: the writer does not repair it.
    """
    report = sink.recover()
    try:
        return sink.tip(), report
    except (ValueError, KeyError, TypeError) as exc:
        raise AgentgovernError(
            "chain_broken",
            what=f"The last complete ledger record cannot be read ({exc.__class__.__name__}).",
            now="The ledger did not start and nothing was changed.",
            next_step="Run `agentgovern verify` to find the damage; the writer never repairs it.",
        ) from exc


def _unreadable_record(why: str) -> AgentgovernError:
    return AgentgovernError(
        "chain_broken",
        what=f"A stored ledger record cannot be read ({why}).",
        now="Nothing was changed.",
        next_step="Run `agentgovern verify` to find the damage; the writer never repairs it.",
    )


def load_record(line: bytes) -> dict[str, Any]:
    """A stored line as a dict, or ``chain_broken``: no raw JSON error leaves the ledger."""
    try:
        record = json.loads(line)
    except (ValueError, RecursionError) as exc:
        raise _unreadable_record(exc.__class__.__name__) from exc
    if not isinstance(record, dict):
        raise _unreadable_record("not a JSON object")
    return record


@dataclass(frozen=True)
class TransactionRecovery:
    """What :func:`recover_pending` did: ``tx_id`` of each change finalized, aborted or left pending."""

    finalized: tuple[str, ...] = ()
    aborted: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()


def recover_pending(
    sink: Sink, participant: Participant, *, skip: Collection[str] = ()
) -> TransactionRecovery:
    """Resolve every change ``participant`` left pending (design §6.2 step 4), lock held.

    A change whose key ``(type, domain id)`` is in the ledger is finalized, any other is aborted.
    ``skip`` names changes that belong to a transaction still open. The ledger is read only when
    something is pending. ``finalize`` and ``abort`` are idempotent, so running this twice, or after a
    crash during a first run, ends in the same state.

    Limitation: a tombstoned commit marker has lost its payload, and the ``ledger.tombstoned`` event
    names only its ``seq``, so its domain id cannot be recovered. A change that is not found while a
    record of its marker type is tombstoned may be that transaction: it is neither finalized nor aborted
    (``unresolved``) and stays pending.
    """
    pending = [(tx_id, key) for tx_id, key in participant.pending() if tx_id not in skip]
    if not pending:
        return TransactionRecovery()
    wanted = {key for _tx, key in pending}
    types = {t for t, _id in wanted}
    found: set[tuple[str, str]] = set()
    erased: set[str] = set()  # marker types with a tombstoned record
    for line in sink.read():
        record = load_record(line)
        kind, payload = record.get("type"), record.get("payload")
        if not isinstance(kind, str) or kind not in types:
            continue
        if isinstance(payload, dict):
            found.update((kind, v) for v in payload.values() if isinstance(v, str))
        elif record.get("tombstone") is not None:
            erased.add(kind)
    finalized: list[str] = []
    aborted: list[str] = []
    unresolved: list[str] = []
    for tx_id, key in pending:
        if key in found:
            participant.finalize(tx_id)
            finalized.append(tx_id)
        elif key[0] in erased:
            unresolved.append(tx_id)
        else:
            participant.abort(tx_id)
            aborted.append(tx_id)
    return TransactionRecovery(tuple(finalized), tuple(aborted), tuple(unresolved))


def _parse_ts(text: str) -> datetime:
    return datetime.strptime(text, _TS_FORMAT).replace(tzinfo=UTC)


def _torn_tail(report: RecoveryReport) -> dict[str, Any] | None:
    """``{bytes, digest}`` of the fragment saved aside.

    The digest is of the fragment as hex text (as the saved file's name is); ``unknown`` if unreadable.
    """
    if not report.torn_bytes:
        return None
    digest = "unknown"
    if report.saved_to is not None:
        with contextlib.suppress(OSError):
            digest = canonical.digest(report.saved_to.read_bytes().hex())
    return {"bytes": report.torn_bytes, "digest": digest}


def record_gap(
    ledger: Ledger, *, previous: LockOwner | None, now: datetime, threshold_seconds: float
) -> bool:
    """Append one ``recording-gap`` when the previous writer stopped uncleanly (design §7.1).

    Call once after :func:`start_up`, lock held, before any caller append. A gap is written when the
    ledger has a record and either a torn tail was recovered (always, whatever the age) or the lock
    was stale and the last record is older than ``threshold_seconds``. First start, a clean stop, an
    empty ledger and a restart inside the threshold write nothing. A previous gap that is itself the
    last record and still inside the threshold is the same outage: nothing is repeated. True when
    written.
    """
    tip = ledger.tip
    torn = ledger.recovery.torn_bytes > 0
    if tip is None or not (torn or ledger.stale_lock):
        return False
    last = load_record(next(iter(ledger.sink.read(tip.seq, tip.seq)), b""))
    try:
        age = (now - _parse_ts(last["ts"])).total_seconds()
    except (KeyError, TypeError, ValueError) as exc:
        raise _unreadable_record("its ts is not a ledger timestamp") from exc
    if not torn and age <= threshold_seconds:
        return False
    ledger.append_reserved(
        GAP_TYPE,
        {
            "from": last["ts"],
            "to": now.astimezone(UTC).strftime(_TS_FORMAT),
            "last_seq": tip.seq,
            "cause": GAP_CAUSE,
            "torn_tail": _torn_tail(ledger.recovery),
            "previous_pid": None if previous is None else previous.pid,
        },
    )
    return True


# ------------------------------------------------------------------------------------------ tombstones


def _naming(event: Mapping[str, Any]) -> tuple[int, str, bool] | None:
    """``(seq, reason, hold_checked)`` of a well-formed ``ledger.tombstoned`` event, else ``None``."""
    payload = event.get("payload")
    if event.get("type") != TOMBSTONED_TYPE or not isinstance(payload, dict):
        return None
    seq, why, held = payload.get("seq"), payload.get("reason"), payload.get("hold_checked")
    if not isinstance(seq, int) or isinstance(seq, bool) or not isinstance(why, str):
        return None
    if not isinstance(held, bool):
        return None
    return seq, why, held


def why_not_tombstonable(target: Mapping[str, Any] | None, seq: int) -> str | None:
    """Why record ``seq`` may not be tombstoned, or ``None`` when it may (design §3.6).

    The genesis keeps its payload (the verifier reads the format from it). An event that names other
    records keeps its payload too: a verifier reads ``seq`` and ``seqs`` from it, and nulling it would
    leave the records it names tombstones with no event. A record is tombstoned once.
    """
    if target is None:
        return f"there is no record {seq}"
    if target.get("type") == GENESIS_TYPE:
        return "the genesis record holds the store format and is never tombstoned"
    if target.get("type") in {TOMBSTONED_TYPE, PURGED_TYPE}:
        return "an event that names tombstoned records keeps its payload"
    if target.get("tombstone") is not None or target.get("payload") is None:
        return f"record {seq} is already tombstoned"
    return None


def null_target(sink: Sink, event: Mapping[str, Any]) -> bool:
    """Null the payload of the record a stored ``ledger.tombstoned`` ``event`` names. Idempotent.

    Sets ``tombstone = {reason, at, hold_checked}`` with ``at`` the event's ``ts``, so the result is the
    same whether the writer or a later start does it. True when the sink was changed; False when the
    event is malformed, names a record at or after itself, or the target is already done or not allowed.
    """
    named = _naming(event)
    if named is None:
        return False
    seq, why, held = named
    own = event.get("seq")
    if not isinstance(own, int) or not isinstance(event.get("ts"), str) or not 0 <= seq < own:
        return False
    stored = next(iter(sink.read(seq, seq)), None)
    record = None if stored is None else load_record(stored)
    if record is None or why_not_tombstonable(record, seq) is not None:
        return False
    record["payload"] = None
    record["tombstone"] = {"reason": why, "at": event["ts"], "hold_checked": held}
    try:
        line = canonical.canonical_bytes(record) + b"\n"
    except (TypeError, ValueError, RecursionError) as exc:
        raise _unreadable_record(exc.__class__.__name__) from exc
    sink.replace_line(seq, line)
    return True


def finish_tombstones(sink: Sink) -> list[int]:
    """Finish every tombstone a crash left half done (design §3.6): event stored, payload not yet nulled.

    Run once at start-up with the lock held. Reads the ledger once; the first event that names a record
    decides ``reason``, ``at`` and ``hold_checked``. Returns the ``seq`` of each record it nulled.
    """
    marker = TOMBSTONED_TYPE.encode()
    events: dict[int, dict[str, Any]] = {}
    for line in sink.read():
        if marker not in line:
            continue
        event = load_record(line)
        named = _naming(event)
        if named is not None:
            events.setdefault(named[0], event)
    return [seq for seq in sorted(events) if null_target(sink, events[seq])]
