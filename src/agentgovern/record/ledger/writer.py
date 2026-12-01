"""The single ledger writer: append and health (design/ledger.md §5, WBS 1.2).

One ``Ledger`` per store holds the writer lock for its whole life. ``append`` is the only way a record
reaches a sink: redact (I9), digest, seal against the in-memory tip, check the size ceiling, then write
with the configured durability. Transactions live in ``transaction.py`` (1.4; ``Ledger.transaction``
only starts one), gap records and tombstone completion in ``recovery.py`` (1.7, §3.6).
"""

from __future__ import annotations

import errno
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal

from agentgovern import layout
from agentgovern.clock import TimeGuard
from agentgovern.config import Config
from agentgovern.errors import AgentgovernError
from agentgovern.record.events.registry import EventValidationError, Registry
from agentgovern.record.ledger import checkpoint, recovery
from agentgovern.record.ledger.envelope import (
    GAP_TYPE,
    GENESIS_PREV,
    GENESIS_TYPE,
    PURGED_TYPE,
    STORE_FORMAT,
    TOMBSTONED_TYPE,
    Envelope,
    check_size,
    ts_text,
)
from agentgovern.record.ledger.lock import WriterLock
from agentgovern.record.ledger.sink import (
    RecoveryReport,
    Requirements,
    Sink,
    Tip,
    check_requirements,
    get_sink,
)
from agentgovern.redact import DEFAULT, Redactor

if TYPE_CHECKING:
    from agentgovern.record.ledger.transaction import Key, Participant, Transaction

LOCK_NAME = "writer.lock"
DEFAULT_MAX_RECORD_BYTES = 65536
DEFAULT_GAP_THRESHOLD_SECONDS = 5
#: Types the ledger's own code writes (``append_reserved``); a caller's ``append`` refuses them.
RESERVED_TYPES = frozenset({TOMBSTONED_TYPE, PURGED_TYPE, GAP_TYPE})
#: ``record/sign/rotation.py`` appends this one through ``append``: only a signed record is accepted.
KEY_ROTATED_TYPE = "agentgovern.key.rotated.v1"
#: Sink errors that mean "this write failed": the writer is degraded, not stopped.
_SINK_FAILURES = frozenset({"store_full", "audit_sink_error"})

HealthState = Literal["recording", "degraded", "stopped"]


@dataclass(frozen=True)
class Health:
    """The writer's state and why (design §5.5). ``reason`` is empty while ``recording``."""

    state: HealthState = "recording"
    reason: str = ""
    detail: str = ""


@dataclass(frozen=True)
class NewRecord:
    """One record to append: the writer adds ``seq``, ``ts``, digests and hashes."""

    type: str
    payload: Mapping[str, Any]
    ctx: Mapping[str, Any] | None = None


class Ledger:
    """The one writer. Build it with :meth:`open` (or :func:`open_ledger`), use it, ``close`` it."""

    def __init__(  # noqa: PLR0913 - built by open(), which is the public constructor
        self,
        *,
        sink: Sink,
        lock: WriterLock,
        guard: TimeGuard,
        is_registered: Callable[[str], bool],
        registry: Registry | None,
        max_record_bytes: int,
        sync: bool,
        redactor: Redactor,
    ) -> None:
        self.sink = sink
        self._lock = lock
        self._guard = guard
        self._is_registered = is_registered
        self._registry = registry  # None: the caller injected a hook and opted out of validation
        self._max_record_bytes = max_record_bytes
        self._sync = sync
        self._redactor = redactor
        self._tip: Tip | None = None
        self._health = Health()
        self._open = False
        self._monitor: checkpoint.Monitor | None = None  # continuous verify (1.6); None for MemorySink
        self.recovery = RecoveryReport()

    # ------------------------------------------------------------------ opening and closing

    @classmethod
    def open(  # noqa: PLR0913 - one keyword per injected collaborator
        cls,
        ledger_dir: Path,
        *,
        sink: Sink,
        guard: TimeGuard,
        is_registered: Callable[[str], bool] | None = None,
        registry: Registry | None = None,
        max_record_bytes: int = DEFAULT_MAX_RECORD_BYTES,
        durability: str = "per-record",
        redactor: Redactor = DEFAULT,
        sink_name: str | None = None,
        gap_threshold_seconds: float = DEFAULT_GAP_THRESHOLD_SECONDS,
        checkpoint_every: int = 1000,
        segment_checkpoints: int = 10,
        full_verify_every: int = 100_000,
        checkpoint_signer: checkpoint.CheckpointSigner | None = None,
    ) -> Ledger:
        """Take the writer lock, recover a torn tail, read the tip and record a gap, or raise.

        ``ledger_locked`` when another writer holds the lock, ``ledger_unsupported`` when the sink
        cannot be written by a single locked writer, ``chain_broken`` when the last complete record
        cannot be read. On any failure the lock is released and nothing is changed beyond the
        torn-tail truncation (Q8).

        ``registry`` makes the ledger validate every append against it (design §12, Q4): ``ctx`` null
        only for a type that allows it, and the payload against the type's model. ``is_registered``
        alone is the injected path for tests with ad-hoc types: only the type name is checked. With
        both, ``is_registered`` decides what is registered and ``registry`` what is valid. At least
        one is required.
        """
        if is_registered is None:
            if registry is None:
                raise ValueError("Ledger.open needs a registry or is_registered")
            is_registered = registry.is_registered
        check_requirements(sink_name or type(sink).__name__, sink.capabilities, Requirements())
        lock = WriterLock(ledger_dir / LOCK_NAME, guard.clock)
        lock.acquire()
        ledger = cls(
            sink=sink,
            lock=lock,
            guard=guard,
            is_registered=is_registered,
            registry=registry,
            max_record_bytes=max_record_bytes,
            sync=durability == "per-record",
            redactor=redactor,
        )
        try:
            sink.open(ledger_dir)
            ledger._tip, ledger.recovery = recovery.start_up(sink)
            ledger._monitor = checkpoint.Monitor.attach(
                sink,
                guard=guard,
                every=checkpoint_every,
                segment_checkpoints=segment_checkpoints,
                full_verify_every=full_verify_every,
                signer=checkpoint_signer,
            )
            if ledger.recovery.torn_bytes:
                ledger._health = Health(
                    "degraded",
                    "torn_tail_recovered",
                    f"{ledger.recovery.torn_bytes} bytes of an incomplete final line were saved aside",
                )
            if ledger._monitor is not None:  # full verify of the whole ledger, then finish what a crash left
                ledger._apply(ledger._monitor.start())
            if recovery.finish_tombstones(sink) and ledger._monitor is not None:  # §3.6, our own replace
                ledger._monitor.rebaseline()
        except BaseException:  # not a clean stop: the next start must still see a stale lock
            sink.close()
            lock.abandon()
            raise
        ledger._open = True
        ledger._first_appends(lock, gap_threshold_seconds)
        return ledger

    def _first_appends(self, lock: WriterLock, threshold_seconds: float) -> None:
        """The ledger's own first records: the genesis of an empty store (§3.7), else the gap (§7.1).

        A failure leaves the lock stale, as a crash would.
        """
        try:
            if self._tip is None:
                self._commit([NewRecord(GENESIS_TYPE, {"format": STORE_FORMAT})])
            recovery.record_gap(
                self, previous=lock.previous, now=self._guard.now(), threshold_seconds=threshold_seconds
            )
        except BaseException:
            self._open = False
            self.sink.close()
            lock.abandon()
            raise

    def close(self) -> None:
        """Close the sink and write a clean stop to the lock. Safe to call twice."""
        if not self._open:
            return
        self._open = False
        try:
            self.sink.close()
        finally:
            self._lock.release()

    def __enter__(self) -> Ledger:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ read-only state

    @property
    def tip(self) -> Tip | None:
        """``(seq, hash)`` of the last record this writer knows is stored; ``None`` when empty."""
        return self._tip

    @property
    def health(self) -> Health:
        return self._health

    @property
    def stale_lock(self) -> bool:
        """True when the previous writer died without a clean stop (design §5.2)."""
        return self._lock.stale

    # ------------------------------------------------------------------ append

    def append(
        self, type: str, payload: Mapping[str, Any], *, ctx: Mapping[str, Any] | None = None
    ) -> Envelope:
        """Append one record and return it as stored."""
        return self.append_batch([NewRecord(type, payload, ctx)])[0]

    def append_batch(self, records: Sequence[NewRecord]) -> list[Envelope]:
        """Append records in order as one sink write; all or none is written by this method.

        The batch shares one timestamp. Nothing is written when any record is refused.
        """
        self._require_writable()
        if not records:
            return []
        checked: list[NewRecord] = []
        for record in records:
            self._require_registered(record.type)
            _require_not_reserved(record)
            checked.append(self._validated(record))
        return self._commit(checked)

    def append_reserved(self, type: str, payload: Mapping[str, Any]) -> Envelope:
        """Append one of the ledger's own records (``RESERVED_TYPES``). For ledger internals only.

        Tombstoning, gap recording and purging do their own checks first. The genesis is never written
        this way.
        """
        if type not in RESERVED_TYPES:
            raise ValueError(f"{type} is not a reserved ledger type")
        self._require_writable()
        self._require_registered(type)
        return self._commit([self._validated(NewRecord(type, payload))])[0]

    def _require_writable(self) -> None:
        if not self._open:
            raise RuntimeError("the ledger is closed")
        if self._health.state == "stopped":
            raise _stopped(self._health)

    def _commit(self, records: Sequence[NewRecord]) -> list[Envelope]:
        """Seal ``records`` against the tip and write them as one batch (the checks are the caller's)."""
        self._check_tip()
        self._check_tripwire()
        stamp = ts_text(self._guard.now())
        built: list[Envelope] = []
        lines: list[bytes] = []
        seq = 0 if self._tip is None else self._tip.seq + 1
        prev = GENESIS_PREV if self._tip is None else self._tip.hash
        for record in records:
            env = Envelope.build(
                seq=seq,
                ts=stamp,
                type=record.type,
                payload=self._redactor.value(record.payload).value,
                prev_hash=prev,
                ctx=self._redact_ctx(record.ctx),
            )
            line = env.to_line()
            check_size(line, self._max_record_bytes)
            built.append(env)
            lines.append(line)
            seq, prev = seq + 1, env.hash
        self._write(lines)
        self._tip = Tip(seq=built[-1].seq, hash=built[-1].hash)
        if self._monitor is not None:  # record check, checkpoint, rotation, periodic full verify (§8.3)
            self._apply(self._monitor.after_append(built, lines))
        return built

    # ------------------------------------------------------------------ tombstone (design §3.6)

    def tombstone(self, seq: int, reason: str, hold_checked: bool) -> Envelope:
        """Null the payload of record ``seq`` and say so in the chain; returns the naming event.

        Two steps under the writer lock, in this order (PRD 21 §2 rule 4): append the
        ``ledger.tombstoned`` event, then replace the stored line with ``payload`` null and
        ``tombstone = {reason, at, hold_checked}`` (``at`` is the event's ``ts``). A crash between them
        leaves the event and a live payload; the next :meth:`open` finishes the nulling, and it does the
        same thing twice. The reverse order could leave a tombstone with no event, which verify reports
        as an integrity break. Refused with ``tombstone_refused`` (nothing written) for a record that
        does not exist, the genesis, a record that names others, or one already tombstoned.
        """
        self._require_writable()
        problem = self._why_not_tombstonable(seq)
        if problem is not None:
            raise AgentgovernError(
                "tombstone_refused",
                what=f"Record {seq} cannot be tombstoned: {problem}.",
                now="Nothing was written.",
                next_step="Name a live record that exists, other than the genesis.",
            )
        event = self.append_reserved(
            TOMBSTONED_TYPE, {"seq": seq, "reason": reason, "hold_checked": hold_checked}
        )
        try:
            recovery.null_target(self.sink, event.to_dict())
        except (OSError, AgentgovernError) as exc:
            if isinstance(exc, AgentgovernError) and exc.reason not in _SINK_FAILURES:
                raise
            reason_code, why = _sink_failure(exc)
            self._degrade(reason_code, f"a tombstone was not applied ({why})")
            raise AgentgovernError(
                reason_code,
                what=f"The ledger sink could not null record {seq} ({why}).",
                now=f"The tombstone event is recorded at seq {event.seq}; the payload is still stored.",
                next_step="Fix the store and start the writer again; start-up finishes the nulling.",
            ) from exc
        if self._monitor is not None:  # our own replace is not an edit behind the writer (§8.4)
            self._monitor.rebaseline()
        return event

    def _why_not_tombstonable(self, seq: int) -> str | None:
        if (
            isinstance(seq, bool)
            or not isinstance(seq, int)
            or self._tip is None
            or not 0 <= seq <= self._tip.seq
        ):
            return f"there is no record {seq}"
        stored = next(iter(self.sink.read(seq, seq)), None)
        return recovery.why_not_tombstonable(None if stored is None else recovery.load_record(stored), seq)

    # ------------------------------------------------------------------ transactions (1.4)

    def transaction(self, participant: Participant, *, key: Key) -> Transaction:
        """Start an atomic append with an external participant (design §6; see ``transaction.py``)."""
        from agentgovern.record.ledger import transaction  # noqa: PLC0415 - transaction imports this module

        return transaction.begin(self, participant, key)

    # ------------------------------------------------------------------ steps

    def _require_registered(self, name: str) -> None:
        if not self._is_registered(name):
            raise AgentgovernError(
                "event_type_unregistered",
                what=f"The event type {name!r} is not in the registry.",
                now="Nothing was written.",
                next_step="Register the event type, or fix the name the emitter uses.",
            )

    def _validated(self, record: NewRecord) -> NewRecord:
        """Check ``ctx`` and payload against the registry; return the record as it will be stored.

        Design §12 and §7.3. A decision record without ``record_phase`` or ``enforced_by`` is normalized
        (stored with ``unknown``, RE-13a) rather than refused: a producer that did not observe the phase
        has told the truth, and refusing would drop the record of the decision itself. A value that is
        present but wrong is refused. Without a registry nothing is checked.
        """
        if self._registry is None:
            return record
        try:
            self._registry.check_ctx(record.type, record.ctx)
            payload = self._registry.normalize_payload(record.type, record.payload)
        except EventValidationError as exc:
            raise AgentgovernError(
                "event_invalid",
                what=f"The {record.type} event is not valid: {str(exc)[:300]}",
                now="Nothing was written.",
                next_step="Fix the event the emitter builds, or its registered schema.",
            ) from exc
        return NewRecord(record.type, payload, record.ctx)

    def _redact_ctx(self, ctx: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
        if ctx is None or "labels" not in ctx:
            return ctx
        return {**ctx, "labels": self._redactor.value(ctx["labels"]).value}

    def _check_tip(self) -> None:
        """Compare the in-memory tip with the sink's (design §5.3 step 3). A mismatch stops the writer."""
        stored = self.sink.tip()
        if stored == self._tip:
            return
        self._health = Health(
            "stopped", "chain_broken", "the stored tip is not the tip this writer last wrote"
        )
        raise _stopped(self._health)

    def _check_tripwire(self) -> None:
        """Has anything but this writer touched the ledger since the last check? (design §8.4)"""
        if self._monitor is None:
            return
        self._apply(self._monitor.before_append())
        if self._health.state == "stopped":
            raise _stopped(self._health)

    def _apply(self, finding: checkpoint.Finding | None) -> None:
        """Health only gets worse here: ``stopped`` is never lowered, ``degraded`` never replaces it."""
        if finding is None or self._health.state == "stopped":
            return
        if finding.state == "degraded" and self._health.state == "degraded":
            return
        self._health = Health(finding.state, finding.reason, finding.detail)

    def _degrade(self, reason: str, detail: str) -> None:
        if self._health.state != "stopped":
            self._health = Health("degraded", reason, detail)

    def _write(self, lines: list[bytes]) -> None:
        try:
            self.sink.append(lines, sync=self._sync)
        except AgentgovernError as exc:  # the built sinks raise these, not OSError
            if exc.reason in _SINK_FAILURES:
                reason, why = _sink_failure(exc)
                self._degrade(reason, f"an append failed ({why})")
            raise
        except OSError as exc:
            reason, why = _sink_failure(exc)
            self._degrade(reason, f"an append failed ({why})")
            raise AgentgovernError(
                reason,
                what=f"The ledger sink could not write ({why}).",
                now="The record was not written and the chain did not advance.",
                next_step="Fix the store (disk space, permissions) and try again.",
            ) from exc


def _sink_failure(exc: OSError | AgentgovernError) -> tuple[str, str]:
    """``(reason code, short cause)`` of a failed sink write, from either kind of exception."""
    cause = exc.__cause__ if isinstance(exc, AgentgovernError) else exc
    why = (cause.strerror if isinstance(cause, OSError) else None) or "I/O error"
    if isinstance(exc, AgentgovernError):
        return exc.reason, why
    return ("store_full" if exc.errno in (errno.ENOSPC, errno.EDQUOT) else "audit_sink_error"), why


def _require_not_reserved(record: NewRecord) -> None:
    if record.type == GENESIS_TYPE:
        raise AgentgovernError(
            "genesis_reserved",
            what="The ledger writes the genesis record itself, once, when it creates the store.",
            now="Nothing was written.",
            next_step="Append the caller's own event types; never the genesis type.",
        )
    forged = record.type == KEY_ROTATED_TYPE and not _is_signed_rotation(record.payload)
    if record.type in RESERVED_TYPES or forged:
        raise AgentgovernError(
            "event_type_reserved",
            what=f"The ledger writes {record.type} records itself; a caller may not append one.",
            now="Nothing was written.",
            next_step="Use the operation that writes it (tombstone, key rotation).",
        )


def _is_signed_rotation(payload: Mapping[str, Any]) -> bool:
    """A well-formed rotation record that the new key signed (the old key is verify's check)."""
    from agentgovern.record.sign import rotation  # noqa: PLC0415 - lazy: signing is not needed to record
    from agentgovern.record.sign.keys import b64u_decode  # noqa: PLC0415

    if rotation._shape_problem(payload) is not None:
        return False
    subject = {name: payload[name] for name in rotation._SUBJECT_FIELDS}
    new_key = b64u_decode(str(payload["new_public_key"]))
    data = rotation.rotation_signing_input(subject)
    return rotation._check(new_key, data, payload["sig_new"])


def _stopped(health: Health) -> AgentgovernError:
    return AgentgovernError(
        health.reason,
        what=f"The ledger writer is stopped ({health.detail}).",
        now="Nothing was written.",
        next_step="Run `agentgovern verify` to find the break; the writer does not repair a chain.",
    )


def open_ledger(  # noqa: PLR0913 - the standard way to open the store's ledger
    store: Path,
    config: Config,
    *,
    guard: TimeGuard,
    is_registered: Callable[[str], bool] | None = None,
    sink: Sink | None = None,
    redactor: Redactor = DEFAULT,
    checkpoint_signer: checkpoint.CheckpointSigner | None = None,
) -> Ledger:
    """Open the ledger of ``store`` as ``config`` says: sink by name, durability, record ceiling.

    ``sink`` replaces the configured one (tests, embedding). The ``ledger/`` directory is created
    lazily and ``0700`` (``layout.ensure_dir``). ``is_registered`` defaults to the one event
    registry (1.16). Checkpoints and seals are signed by ``checkpoint_signer``, else by the store's
    ``ledger`` key when it has one (1.13); with no key they are written unsigned (Q19), and a key that
    cannot be used fails closed.
    """
    if checkpoint_signer is None:
        from agentgovern.record.sign.checkpoints import ledger_checkpoint_signer  # noqa: PLC0415 - lazy

        checkpoint_signer = ledger_checkpoint_signer(store)
    checked = None
    if is_registered is None:
        from agentgovern.record.events import registry  # noqa: PLC0415 - lazy (design base §2.2)

        checked = registry.default_registry()  # the default registry validates; an injected hook does not
    chosen = sink if sink is not None else get_sink(config.ledger.sink)
    return Ledger.open(
        layout.ensure_dir(store, "ledger"),
        sink=chosen,
        guard=guard,
        is_registered=is_registered,
        registry=checked,
        max_record_bytes=config.capture.max_record_bytes,
        durability=config.ledger.durability,
        redactor=redactor,
        sink_name=config.ledger.sink if sink is None else None,
        gap_threshold_seconds=config.ledger.gap_threshold_seconds,
        checkpoint_every=config.ledger.checkpoint_every,
        segment_checkpoints=config.ledger.segment_checkpoints,
        full_verify_every=config.ledger.full_verify_every,
        checkpoint_signer=checkpoint_signer,
    )
