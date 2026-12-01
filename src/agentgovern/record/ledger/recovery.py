"""Writer start-up recovery (design/ledger.md §5.4 and §7).

1.2 put the torn-tail handling here, 1.4 the recovery of pending transactions (``recover_pending``)
and 1.7 the recording-gap record (``record_gap``, §7.1).

Q8: the writer truncates an incomplete final line and nothing else, always after the sink has saved the
fragment aside. Any other damage (a complete line that does not parse, a hash mismatch, a ``seq`` gap)
is never repaired: the writer refuses to start.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agentgovern import canonical
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.envelope import GAP_TYPE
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


@dataclass(frozen=True)
class TransactionRecovery:
    """What :func:`recover_pending` did: ``tx_id`` of each change finalized and each aborted."""

    finalized: tuple[str, ...] = ()
    aborted: tuple[str, ...] = ()


def recover_pending(
    sink: Sink, participant: Participant, *, skip: Collection[str] = ()
) -> TransactionRecovery:
    """Resolve every change ``participant`` left pending (design §6.2 step 4), lock held.

    A change whose key ``(type, domain id)`` is in the ledger is finalized, any other is aborted.
    ``skip`` names changes that belong to a transaction still open. The ledger is read only when
    something is pending. ``finalize`` and ``abort`` are idempotent, so running this twice, or after a
    crash during a first run, ends in the same state.
    """
    pending = [(tx_id, key) for tx_id, key in participant.pending() if tx_id not in skip]
    if not pending:
        return TransactionRecovery()
    wanted = {key for _tx, key in pending}
    types = {t for t, _id in wanted}
    found: set[tuple[str, str]] = set()
    for line in sink.read():
        record = json.loads(line)
        payload = record.get("payload")
        if record.get("type") in types and isinstance(payload, dict):
            found.update((record["type"], v) for v in payload.values() if isinstance(v, str))
    finalized: list[str] = []
    aborted: list[str] = []
    for tx_id, key in pending:
        if key in found:
            participant.finalize(tx_id)
            finalized.append(tx_id)
        else:
            participant.abort(tx_id)
            aborted.append(tx_id)
    return TransactionRecovery(tuple(finalized), tuple(aborted))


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
    last = json.loads(next(iter(ledger.sink.read(tip.seq, tip.seq))))
    age = (now - _parse_ts(last["ts"])).total_seconds()
    if not torn and age <= threshold_seconds:
        return False
    ledger.append(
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
