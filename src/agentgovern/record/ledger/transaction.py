"""Ledger transactions: one atomic append with an external participant (design/ledger.md §6, WBS 1.4, RE-4).

The one API for credential issuance (0.1.1) and approval commit (M6)::

    with ledger.transaction(approvals, key=("agentgovern.approval.decided.v1", request_id)) as tx:
        tx.stage(request_id, answer)          # approvals.prepare(tx_id, ...): pending, durable
        tx.append("agentgovern.approval.decided.v1", {"request_id": request_id, ...})
    # exit: the ledger append is the commit point; then approvals.finalize(tx_id)

Protocol: the participant makes its change durable as *pending*; the ledger appends the records in one
write and one fsync (the commit point); the participant is told to finalize. A crash anywhere leaves a
pending change on the participant's side. :func:`recover_transactions` (run before a transaction starts
and callable at writer start, lock held) looks for each pending change's key in the ledger: present means
``finalize``, absent means ``abort``. Both are idempotent, so a crash during recovery is recovered the
same way. Nothing is added to the envelope: the key is ``(commit-marker type, domain id)`` and the domain
id is already a value in the marker's payload.

A transaction may hold several records. They are one contiguous write, but a torn tail could keep a
prefix. So the **last** record is the commit marker, recovery keys off it, its type must differ from the
others, and every record must be a valid event on its own (Q10).
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Iterable, Mapping
from types import TracebackType
from typing import TYPE_CHECKING, Any, Protocol
from weakref import WeakKeyDictionary

from agentgovern.record.ledger import recovery
from agentgovern.record.ledger.envelope import Envelope
from agentgovern.record.ledger.recovery import TransactionRecovery
from agentgovern.record.ledger.sink import Requirements, check_requirements

if TYPE_CHECKING:
    from agentgovern.record.ledger.writer import Ledger, NewRecord

__all__ = [
    "FinalizeError",
    "Key",
    "Participant",
    "Transaction",
    "TransactionRecovery",
    "begin",
    "recover_transactions",
]

#: ``(commit-marker event type, domain id)``: the id is a string value of the marker's payload.
Key = tuple[str, str]


class Participant(Protocol):
    """The external side of a transaction (an approvals store, a credential store).

    ``prepare`` writes the change durably and invisibly to readers; its first argument is the ledger's
    ``tx_id`` and the rest is the participant's own (whatever ``Transaction.stage`` is called with).
    ``finalize`` and ``abort`` must be idempotent and harmless for an unknown ``tx_id``. ``pending``
    lists every change that is prepared and neither finalized nor aborted, with its key.
    """

    def prepare(self, tx_id: str, /, *args: Any, **kwargs: Any) -> None: ...  # noqa: ANN401
    def finalize(self, tx_id: str) -> None: ...
    def abort(self, tx_id: str) -> None: ...
    def pending(self) -> Iterable[tuple[str, Key]]: ...


class FinalizeError(RuntimeError):
    """The records are committed but the participant's ``finalize`` raised.

    The transaction **happened**: ``records`` are in the ledger. The change stays pending on the
    participant and the next :func:`recover_transactions` finalizes it.
    """

    def __init__(self, tx_id: str, records: tuple[Envelope, ...]) -> None:
        super().__init__(
            f"transaction {tx_id} is committed to the ledger but the participant did not finalize it; "
            "recovery will finalize it"
        )
        self.tx_id = tx_id
        self.records = records


# One open transaction at a time per ledger, and recovery must not touch it.
_ACTIVE: WeakKeyDictionary[Ledger, str] = WeakKeyDictionary()


def begin(ledger: Ledger, participant: Participant, key: Key) -> Transaction:
    """Start a transaction on ``ledger`` (``Ledger.transaction``). Refuses a sink without ``atomic_issue``."""
    check_requirements(type(ledger.sink).__name__, ledger.sink.capabilities, Requirements(atomic_issue=True))
    return Transaction(ledger, participant, key)


def recover_transactions(ledger: Ledger, participant: Participant) -> TransactionRecovery:
    """Finish or roll back every change ``participant`` left pending. Idempotent.

    Call it at writer start, before the first append, with the lock held; ``Ledger.transaction`` also
    calls it before each new transaction. A change whose key is in the ledger is finalized, any other
    is aborted.
    """
    active = _ACTIVE.get(ledger)
    return recovery.recover_pending(
        ledger.sink, participant, skip=frozenset() if active is None else frozenset({active})
    )


class Transaction:
    """One transaction. Use it as a context manager from ``Ledger.transaction``."""

    def __init__(self, ledger: Ledger, participant: Participant, key: Key) -> None:
        self._ledger = ledger
        self._participant = participant
        self.key = key
        self.tx_id = ""
        self.records: tuple[Envelope, ...] = ()
        self._new: list[NewRecord] = []
        self._state = "new"

    # ------------------------------------------------------------------ the with block

    def __enter__(self) -> Transaction:
        if self._state != "new":
            raise RuntimeError("this transaction was already used")
        if self._ledger in _ACTIVE:
            raise RuntimeError("a transaction is already open on this ledger")
        recover_transactions(self._ledger, self._participant)
        self.tx_id = uuid.uuid4().hex
        _ACTIVE[self._ledger] = self.tx_id
        self._state = "open"
        return self

    def stage(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401 - the participant's own arguments
        """Make the participant's change durable as pending (``participant.prepare(tx_id, ...)``)."""
        self._require_open()
        self._participant.prepare(self.tx_id, *args, **kwargs)

    def append(self, type: str, payload: Mapping[str, Any], *, ctx: Mapping[str, Any] | None = None) -> None:
        """Queue a record. Records are written at the end of the block, in this order, as one batch."""
        from agentgovern.record.ledger.writer import NewRecord  # noqa: PLC0415 - writer imports this module lazily

        self._require_open()
        self._new.append(NewRecord(type, payload, ctx))

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        try:
            if exc_type is not None:
                self._abort()
                return
            self._commit()
        finally:
            self._state = "finished"
            _ACTIVE.pop(self._ledger, None)

    # ------------------------------------------------------------------ steps

    def _require_open(self) -> None:
        if self._state != "open":
            raise RuntimeError("this transaction is not open (it has not started or has finished)")

    def _commit(self) -> None:
        try:
            self._check_marker()
        except ValueError:
            self._abort()
            raise
        try:
            self.records = tuple(self._ledger.append_batch(self._new))
        except BaseException:
            self._settle_after_failed_append()
            raise
        try:
            self._participant.finalize(self.tx_id)
        except Exception as exc:
            raise FinalizeError(self.tx_id, self.records) from exc

    def _check_marker(self) -> None:
        if not self._new:
            raise ValueError("a transaction has no records to append")
        marker_type, marker_id = self.key
        last = self._new[-1]
        if last.type != marker_type or marker_id not in last.payload.values():
            raise ValueError(
                f"the last record is the commit marker: it must be {marker_type!r} with {marker_id!r} "
                "as a payload value"
            )
        if any(r.type == marker_type for r in self._new[:-1]):
            raise ValueError("the commit marker's type must be distinct from the other records' types")

    def _abort(self) -> None:
        # a failed abort leaves the change pending for recovery; it must not mask the real error
        with contextlib.suppress(Exception):
            self._participant.abort(self.tx_id)

    def _settle_after_failed_append(self) -> None:
        """The append raised, so the record may or may not be stored: let the ledger decide."""
        with contextlib.suppress(Exception):  # otherwise left pending for the next recovery
            recovery.recover_pending(self._ledger.sink, self._participant)
