"""The approval store contract (6.5, AP-1, AP-8; design/approve.md §8, PRD 15 §3).

The store is the only way the approval stage touches state: the request rows, the claims, the timers and
the answers a ledger transaction has prepared. "The queue moves, the store decides" (§17). It does not
decide the graph: :mod:`agentgovern.approve.lifecycle` owns the edge table and is the only caller of
:meth:`ApprovalStore.cas_status`.

What a driver must do (the store conformance suite, §8.6, checks each):

* **idempotent create** inside the dedup window (Q22): one request per ``(action_identity, session_id)``
  while ``now < expires_at``, in any state except approved and consumed;
* **compare-and-set status**: exactly one caller wins a change from the expected state;
* **atomic single-use claims**, hashed (Q21), never stored in the clear;
* **durable commit before ack**: a method that returns has committed with ``synchronous=FULL`` or better;
* **gapless events**: :meth:`append_event` writes to the ledger and returns its seq (Q17); the store has no
  event table;
* **admission inside the create transaction**: an ``admit`` hook (flood control, §16) sees the persisted
  bucket table in the same transaction that inserts the request, so a denied ask is stored once, resolved;
* **exactly-once timers**: :meth:`mark_fired` is a compare-and-set, so a restart cannot fire a timer twice;
* the **transaction participant** methods (``prepare``, ``finalize``, ``abort``, ``pending``) of
  :mod:`agentgovern.record.ledger.transaction`, with first answer wins across ``prepare`` (§8.4).

Capability flags are ``single_writer``, ``multi_writer`` and ``cluster_safe`` (PRD 15 §3). A driver that
declares a flag it does not keep, or that fails the conformance suite, is refused at load
(:func:`load_store`).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple, Protocol

from agentgovern.approve.contract import ApprovalRecord, Quorum, Request, Resolution, Trust
from agentgovern.errors import AgentgovernError

if TYPE_CHECKING:
    from agentgovern.clock import TimeGuard
    from agentgovern.record.ledger.transaction import Key
    from agentgovern.record.ledger.writer import Ledger

__all__ = [
    "CAPABILITIES",
    "SHIPPED_DRIVERS",
    "Admission",
    "Admit",
    "ApprovalStore",
    "Bucket",
    "BucketTx",
    "Claim",
    "ClaimResult",
    "ClaimStatus",
    "Created",
    "Due",
    "Event",
    "PrepareRefusedError",
    "StoreDriver",
    "StoreRequirements",
    "Trip",
    "check_capabilities",
    "load_store",
]

#: The flags a driver may declare (PRD 15 §3). ``cluster_safe`` is declared and not built in 0.1.0.
CAPABILITIES: Final = frozenset({"single_writer", "multi_writer", "cluster_safe"})
#: Drivers that ship with the product. Their conformance runs in CI; any other driver is checked at load.
SHIPPED_DRIVERS: Final = frozenset({"sqlite"})

ClaimStatus = Literal["ok", "unknown", "mismatch", "used", "revoked", "expired"]
TimerKind = Literal["warn", "escalate", "expire"]


@dataclass(frozen=True)
class Event:
    """One ledger event the store appends (Q17): its type, payload and the run context it is about."""

    type: str
    payload: Mapping[str, Any]
    ctx: Mapping[str, Any] | None = None
    #: The ledger seq, set on events read back by :meth:`ApprovalStore.export_session`.
    seq: int | None = None


@dataclass(frozen=True)
class Bucket:
    """One persisted flood bucket (§16.2). ``tokens_u`` is in units of 1/60,000,000 of a token and
    ``updated_us`` an absolute instant, so a refill is integer arithmetic and survives a restart. While
    ``held_until_us`` is in the future the key is tripped and every ask from it is denied."""

    key: str
    tokens_u: int
    updated_us: int
    trip_id: str | None = None
    held_until_us: int | None = None


@dataclass(frozen=True)
class Trip:
    """One flood trip (§16.3): the keys that tripped together, the ask that tripped them, what was denied
    while they were held, and whether its digest was claimed. Counts only; never request text."""

    trip_id: str
    keys: tuple[str, ...]
    #: The request the tripping ask was stored as (``flood_denied``).
    request_id: str
    started_us: int
    ends_us: int
    denied: int = 0
    #: Short hashes of the identities denied, capped by the caller; ``denied`` is the exact count.
    identities: tuple[str, ...] = ()
    #: ``"<tool> <domain.verb>"`` to a count, capped by the caller.
    pairs: Mapping[str, int] = field(default_factory=dict)
    digest_claimed: bool = False


class BucketTx(Protocol):
    """The bucket tables inside the create transaction. Only an ``admit`` hook sees it."""

    def buckets(self, keys: Sequence[str]) -> dict[str, Bucket]: ...
    def put_bucket(self, bucket: Bucket) -> None: ...
    def open_trip(self, trip: Trip) -> None: ...
    def get_trip(self, trip_id: str) -> Trip | None: ...
    def note_denied(
        self, trip_id: str, identity: str, pair: str, *, max_identities: int, max_pairs: int
    ) -> None:
        """Count one denied ask against a trip: ``denied`` up by one, the identity and the pair added up to
        their caps."""
        ...

    def enqueue(self, event: Event) -> None:
        """Queue an event in the same commit (the outbox): it holds when the ledger is down."""
        ...


@dataclass(frozen=True)
class Admission:
    """What an ``admit`` hook decided for one new request. ``trip`` is the trip a denial belongs to and
    ``opened`` says this ask opened it (so intake queues the one digest)."""

    admit: bool
    trip: Trip | None = None
    opened: bool = False


#: ``admit(tx, request, request_id, now)``: called inside the create transaction after the identity lookup
#: missed, before the request is inserted. A denial stores the request ``flood_denied``.
Admit = Callable[[BucketTx, Request, str, datetime], Admission]


class Created(NamedTuple):
    """The result of an idempotent create: the request, and whether this call created it.

    ``created`` is how intake writes ``approval.requested`` and queues delivery exactly once (IN-63).
    ``admission`` is what the ``admit`` hook said, ``None`` when none ran (an identity hit, or no hook).
    """

    record: ApprovalRecord
    created: bool
    admission: Admission | None = None


@dataclass(frozen=True)
class Due:
    """A timer whose instant has passed on a ``pending`` request."""

    request_id: str
    kind: TimerKind
    #: The persisted absolute instant the timer was set for.
    at: datetime


@dataclass(frozen=True)
class Claim:
    """A claim as issued (PRD 14 §4). The secret is in memory only: it is never stored, logged or put in
    an error, so it has no ``repr`` and no place in ``str``. Hand it to the channel and drop it."""

    claim_id: str
    request_id: str
    channel: str
    tier: int
    issued_at: str
    expires_at: str
    secret: bytes = field(repr=False)

    def wire(self) -> str:
        """``<claim_id>.<32 hex>``: the form between the daemon and a channel client (§12.1)."""
        return f"{self.claim_id}.{self.secret.hex()}"

    def __str__(self) -> str:
        return f"Claim({self.claim_id})"


@dataclass(frozen=True)
class ClaimResult:
    """What a claim check or consumption found. Only ``status == "ok"`` is a valid claim.

    The fields name the claim's scope for the binding step of the pipeline (§12.3 step 3); they are only
    set when the claim id exists and the secret matched.
    """

    status: ClaimStatus
    claim_id: str | None = None
    request_id: str | None = None
    channel: str | None = None
    tier: int | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


class PrepareRefusedError(Exception):
    """``prepare`` found the request unable to take this answer (§8.4). Nothing was reserved.

    ``reason`` is ``late`` (not pending, or past its deadline), ``reserved`` (another answer holds the
    reservation) or ``repeat`` (this principal already answered). ``winner`` and ``decided_at`` tell the
    loser who won and when (AP-23) when a person resolved the request.
    """

    def __init__(
        self,
        reason: Literal["late", "reserved", "repeat", "unknown"],
        *,
        state: str | None = None,
        winner: str | None = None,
        decided_at: str | None = None,
    ) -> None:
        super().__init__(f"the answer was refused: {reason}")
        self.reason = reason
        self.state = state
        self.winner = winner
        self.decided_at = decided_at


class ApprovalStore(Protocol):
    """The seven methods of PRD 15 §3 and the additions of design §8.1, all additive (PRD 15 §6)."""

    @property
    def capabilities(self) -> frozenset[str]: ...

    @property
    def ledger(self) -> Ledger:
        """The one ledger. Events and the answer commit go through it (Q17, §8.4)."""
        ...

    @property
    def commit_lock(self) -> AbstractContextManager[Any]:
        """Held across a whole answer commit: the ledger allows one open transaction, so commits go one at
        a time (§8.4). It also serialises every other use of the ledger by the store."""
        ...

    # -- requests ---------------------------------------------------------------------------------

    def create_or_get_by_identity(
        self,
        req: Request,
        *,
        trust: Mapping[str, Trust] | None = None,
        quorum: Quorum | None = None,
        warn_at: str | None = None,
        escalate_at: str | None = None,
    ) -> ApprovalRecord:
        """Idempotent within the dedup window (Q22). A hit returns the existing request, new or not."""
        ...

    def create(  # noqa: PLR0913 - one keyword per setting of a new request
        self,
        req: Request,
        *,
        trust: Mapping[str, Trust] | None = None,
        quorum: Quorum | None = None,
        warn_at: str | None = None,
        escalate_at: str | None = None,
        admit: Admit | None = None,
    ) -> Created:
        """:meth:`create_or_get_by_identity` that also says whether this call created the request.

        With ``admit``, a new request is first offered to the hook inside the same transaction; a denial
        stores it ``flood_denied`` with its resolution (§7.1, §16.1) and it is never ``pending``.
        """
        ...

    def get(self, request_id: str) -> ApprovalRecord | None:
        """The request, after lazy expiry (§10.3): a pending request past its deadline is ``expired``."""
        ...

    def read(self, request_id: str) -> ApprovalRecord | None:
        """The request as stored, with no lazy expiry. For the state machine and the scheduler."""
        ...

    def list_pending(self) -> list[ApprovalRecord]:
        """Pending requests still inside their deadline, oldest first."""
        ...

    def cas_status(  # noqa: PLR0913 - the CAS and what is written with it
        self,
        request_id: str,
        expect: str,
        new: str,
        *,
        resolution: Resolution | None = None,
        decided_at: str | None = None,
        event: Event | None = None,
    ) -> bool:
        """First answer wins. Only :func:`agentgovern.approve.lifecycle.transition` calls this.

        One atomic update: the state becomes ``new`` when it is ``expect``. ``resolution`` and
        ``decided_at`` are written with it, and ``event`` is queued in the same commit (the outbox), so a
        deny-direction change holds when the ledger is down (§7.3).
        """
        ...

    def consume(self, request_id: str, action_identity: str) -> bool:
        """Single use (§9.2): one atomic update that sets ``consumed_at`` only when the state is
        ``approved``, ``consumed_at`` is null, the identity matches and ``now < expires_at``."""
        ...

    # -- claims -----------------------------------------------------------------------------------

    def issue_claim(self, request_id: str, channel: str, tier: int) -> Claim: ...
    def check_claim(self, claim_id: str, secret: bytes) -> ClaimResult:
        """Read only (AP-21: steps 1 to 5 verify). Never changes a row."""
        ...

    def consume_claim(self, claim_id: str, secret: bytes) -> ClaimResult:
        """Atomic and single use: the one write of step 6."""
        ...

    def revoke_claims(self, request_id: str, *, tier: int | None = None) -> list[str]:
        """Revoke the unused claims of a request (of one ladder ``tier``, or all). Returns their ids."""
        ...

    # -- flood trips (§16) ---------------------------------------------------------------------------

    def flood_trip(self, trip_id: str) -> Trip | None: ...
    def digest_pending(self) -> list[Trip]:
        """Trips whose digest has not been claimed, oldest first: what a restart queues again."""
        ...

    def claim_digest(self, trip_id: str) -> bool:
        """Exactly once: true for one caller per trip, however often it is asked."""
        ...

    # -- timers -----------------------------------------------------------------------------------

    def due(self, now: datetime, kinds: frozenset[str] | None = None) -> list[Due]: ...
    def mark_fired(self, request_id: str, kind: str, *, at: datetime | None = None) -> bool:
        """Exactly-once timer firing: true for one caller per timer, however often it is asked.

        With ``at``, only the timer stored for that instant is marked: a timer rewritten since (a tier move
        sets the next tier's) is another timer and is left alone."""
        ...

    def next_timer(self) -> datetime | None:
        """The earliest unfired timer instant of a pending request, or ``None``."""
        ...

    def now(self) -> datetime:
        """Effective now (the store's :class:`~agentgovern.clock.TimeGuard`). Raises ``OSError`` when the
        guard cannot persist its mark: anything that can allow must then fail closed."""
        ...

    def expiry_now(self) -> datetime:
        """Now for a check that can only expire or deny: the in-memory mark when the guard cannot persist
        its file (§10.4)."""
        ...

    # -- events and the outbox --------------------------------------------------------------------

    def append_event(self, event: Event) -> int:
        """Append to the ledger and return its seq (monotonic, gapless; Q17)."""
        ...

    def export_session(self, session_id: str) -> Iterator[Event]: ...
    def flush_outbox(self) -> int:
        """Append the events a deny-direction change queued while the ledger was down. Returns how many
        are still queued (0 when the ledger took them all); never raises for a ledger failure."""
        ...

    def note_decided(self, request_id: str, seq: int) -> None:
        """Remember the ledger seq of the ``approval.decided`` record, for the cross-check (Q20)."""
        ...

    def decided_seq(self, request_id: str) -> int | None: ...

    # -- the transaction participant (§8.4) --------------------------------------------------------

    def prepare(self, tx_id: str, /, *args: Any, **kwargs: Any) -> None: ...  # noqa: ANN401
    def finalize(self, tx_id: str) -> None: ...
    def abort(self, tx_id: str) -> None: ...
    def pending(self) -> Iterator[tuple[str, Key]]: ...

    def close(self) -> None: ...


#: ``make(store_root, ledger, guard)``: a store over ``store_root`` (its ``approvals/`` directory) that
#: appends to ``ledger`` and reads time from ``guard``.
StoreFactory = Callable[["Path", "Ledger", "TimeGuard"], ApprovalStore]


@dataclass(frozen=True)
class StoreDriver:
    """What the store suite and the loader need to know about one driver."""

    name: str
    make: StoreFactory
    #: ``module:attribute`` that names this object, so the suite's kill child can import the driver.
    #: Empty means the module that defines ``make``.
    ref: str = ""


@dataclass(frozen=True)
class StoreRequirements:
    """What the approval stage asks of a store (as ``Requirements`` does for a ledger sink)."""

    multi_writer: bool = False
    cluster_safe: bool = False


def _unavailable(what: str, next_step: str) -> AgentgovernError:
    return AgentgovernError(
        "approval_store_unavailable",
        what=what,
        now="The approval store was not loaded, so every ask is denied",
        next_step=next_step,
    )


def check_capabilities(
    name: str, declared: frozenset[str], required: StoreRequirements | None = None
) -> None:
    """Refuse a driver whose declared flags do not satisfy the stage (``approval_store_unavailable``).

    Every driver must say it is ``single_writer`` or ``multi_writer`` (the stage keeps one commit lock
    either way), may only declare flags from :data:`CAPABILITIES`, and must declare what ``required`` asks.
    """
    wanted = required or StoreRequirements()
    unknown = sorted(declared - CAPABILITIES)
    short = [
        flag for flag in ("multi_writer", "cluster_safe") if getattr(wanted, flag) and flag not in declared
    ]
    if not declared & {"single_writer", "multi_writer"}:
        short.append("single_writer")
    if unknown or short:
        problem = []
        if unknown:
            problem.append(f"it declares unknown flags: {', '.join(unknown)}")
        if short:
            problem.append(f"it does not provide: {', '.join(short)}")
        raise _unavailable(
            f"The approval store driver {name!r} cannot be used ({'; '.join(problem)}).",
            "Choose a driver that declares these capabilities, or change the configuration",
        )


def load_store(  # noqa: PLR0913 - the driver, where, what it writes to, and the two checks
    driver: StoreDriver,
    store_root: Path,
    *,
    ledger: Ledger,
    guard: TimeGuard,
    require: StoreRequirements | None = None,
    conformance: bool | None = None,
) -> ApprovalStore:
    """Open a store and refuse it when its flags or its conformance fail (6.5 acceptance).

    ``conformance`` is ``None`` by default: a shipped driver is trusted (its suite runs in CI) and any
    other driver runs the whole store suite first (§8.5). ``True`` and ``False`` force it.
    """
    run = conformance if conformance is not None else driver.name not in SHIPPED_DRIVERS
    if run:
        from agentgovern.testing.conformance.approvals import run_store_suite  # noqa: PLC0415 - lazy

        report = run_store_suite(driver)
        if not report.passed:
            raise _unavailable(
                f"The approval store driver {driver.name!r} failed the conformance suite "
                f"({len(report.findings)} findings, first: {report.findings[0]}).",
                "Fix the driver and run `agentgovern conformance approvals`",
            )
    try:
        store = driver.make(store_root, ledger, guard)
    except AgentgovernError:
        raise
    except Exception as exc:  # a driver that cannot open is unavailable, never a crash
        raise _unavailable(
            f"The approval store driver {driver.name!r} could not be opened ({type(exc).__name__}).",
            "Run `agentgovern doctor` to check the store",
        ) from exc
    try:
        check_capabilities(driver.name, store.capabilities, require)
    except AgentgovernError:
        store.close()
        raise
    return store


def new_commit_lock() -> AbstractContextManager[Any]:
    """The re-entrant lock a driver hands out as ``commit_lock``."""
    return threading.RLock()
