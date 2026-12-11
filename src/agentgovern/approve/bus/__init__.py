"""The job bus: movement, never truth (6.23, AP-95, design/approve.md §17, PRD 15 §3).

"The queue moves, the store decides." Delivery, warning, escalation, digest and expiry jobs move through a
:class:`Bus`. Delivery is at-least-once, so every consumer is idempotent (:func:`consume_once` reads the
request state first). A job holds ids and a time only: no card text and no claim secret.

Two drivers: :mod:`~agentgovern.approve.bus.inproc` (the default) and
:mod:`~agentgovern.approve.bus.spool` (one file per job, one machine, one owner).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, get_args

from agentgovern import canonical
from agentgovern.clock import Clock
from agentgovern.context import new_ulid
from agentgovern.layout import is_safe_identifier
from agentgovern.log import get_logger

__all__ = [
    "DEFAULT_TERMINAL_STATES",
    "JOB_KINDS",
    "TERMINAL_OK_KINDS",
    "Bus",
    "ConsumeResult",
    "DeliveryKey",
    "Job",
    "JobFormatError",
    "JobKind",
    "LossFn",
    "consume_once",
    "new_job",
]

JobKind = Literal["deliver", "warn", "escalate", "digest", "expire"]
JOB_KINDS: tuple[JobKind, ...] = get_args(JobKind)

#: ``(request_id, kind, tier, channel, attempt)``: the idempotency key of §17.3.
DeliveryKey = tuple[str, str, int, str, int]
#: ``on_loss(job_kind, request_id, cause)``: called for every job the bus loses (AP-95).
LossFn = Callable[[str, str, str], None]

#: Terminal states of graph version 1 (design §7.1). Passed to :func:`consume_once`, so a later graph
#: version changes one argument, not this module.
DEFAULT_TERMINAL_STATES: frozenset[str] = frozenset(
    {"approved", "denied", "expired", "cancelled", "flood_denied"}
)

#: Job kinds that are still handled when their request is terminal (§16.3, §17.3). A digest is tied to the
#: request that tripped the flood control, and that request is ``flood_denied`` from the moment it is
#: stored, so a terminal-state check would make the digest a no-op every time. The digest is a notification
#: about the trip, not about the request; its own claim (:meth:`ApprovalStore.claim_digest`) is what keeps
#: it to one.
TERMINAL_OK_KINDS: frozenset[str] = frozenset({"digest"})

_FIELDS = frozenset({"job_id", "kind", "request_id", "tier", "channel", "attempt", "not_before"})
_log = get_logger("approve.bus")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T[\d:.]+\+00:00", re.ASCII)


class JobFormatError(ValueError):
    """A job, or the bytes of a job file, is not valid."""


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Job:
    """One unit of bus work. ``channel`` is ``""`` for a job that is not channel-specific."""

    job_id: str
    kind: JobKind
    request_id: str
    tier: int
    channel: str
    attempt: int
    not_before: datetime

    def __post_init__(self) -> None:
        if self.kind not in JOB_KINDS:
            raise JobFormatError(f"job kind {self.kind!r} is not one of {', '.join(JOB_KINDS)}")
        for name in ("job_id", "request_id"):
            if not isinstance(getattr(self, name), str) or not is_safe_identifier(getattr(self, name)):
                raise JobFormatError(f"{name} must match [a-zA-Z0-9_-]+")
        if not isinstance(self.channel, str) or (self.channel != "" and not is_safe_identifier(self.channel)):
            raise JobFormatError("channel must be empty or match [a-zA-Z0-9_-]+")
        if not _is_int(self.tier) or self.tier < 0:
            raise JobFormatError("tier must be an integer of 0 or more")
        if not _is_int(self.attempt) or self.attempt < 1:
            raise JobFormatError("attempt must be an integer of 1 or more")
        if (
            not isinstance(self.not_before, datetime)
            or self.not_before.tzinfo is None
            or self.not_before.utcoffset() is None
        ):
            raise JobFormatError("not_before must be an aware datetime")

    @property
    def key(self) -> DeliveryKey:
        return (self.request_id, self.kind, self.tier, self.channel, self.attempt)

    def to_bytes(self) -> bytes:
        return canonical.canonical_bytes(
            {
                "job_id": self.job_id,
                "kind": self.kind,
                "request_id": self.request_id,
                "tier": self.tier,
                "channel": self.channel,
                "attempt": self.attempt,
                "not_before": self.not_before.astimezone(UTC).isoformat(),
            }
        )

    @classmethod
    def from_bytes(cls, data: bytes) -> Job:
        """Parse a job file. Any other field than the seven is refused (no card text, no secret)."""
        try:
            raw: Any = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise JobFormatError("job file is not valid JSON") from exc
        if not isinstance(raw, dict) or set(raw) != _FIELDS:
            raise JobFormatError("job file does not have exactly the job fields")
        stamp = raw["not_before"]
        if not isinstance(stamp, str) or _ISO.fullmatch(stamp) is None:
            raise JobFormatError("not_before is not an ISO UTC instant")
        try:
            not_before = datetime.fromisoformat(stamp)
        except ValueError as exc:
            raise JobFormatError("not_before is not an ISO UTC instant") from exc
        return cls(
            job_id=raw["job_id"],
            kind=raw["kind"],
            request_id=raw["request_id"],
            tier=raw["tier"],
            channel=raw["channel"],
            attempt=raw["attempt"],
            not_before=not_before,
        )


def new_job(  # noqa: PLR0913 - the seven job fields, all named
    clock: Clock,
    *,
    kind: JobKind,
    request_id: str,
    tier: int,
    channel: str,
    attempt: int = 1,
    not_before: datetime | None = None,
) -> Job:
    """A job with a fresh id; ``not_before`` defaults to now on ``clock``."""
    now = clock.now()
    return Job(
        job_id=new_ulid(int(now.timestamp() * 1000)),
        kind=kind,
        request_id=request_id,
        tier=tier,
        channel=channel,
        attempt=attempt,
        not_before=now if not_before is None else not_before,
    )


class Bus(Protocol):
    """Movement, never truth (PRD 15 §3). ``consume`` yields due jobs; a job stays until ``ack``."""

    def publish(self, job: Job) -> None:
        """Queue a job. Never blocks and never raises on a full or failing bus: it reports a loss."""
        ...

    def consume(self) -> Iterator[Job]:
        """Yield every job whose ``not_before`` has passed and that has not been acked (at-least-once)."""
        ...

    def ack(self, job: Job) -> None:
        """The job is finished. Acking a job twice, or one already gone, is harmless."""
        ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class ConsumeResult:
    job: Job
    #: ``handled`` (handler ran, acked), ``noop`` (logged and acked), ``lost`` (reported and acked),
    #: ``failed`` (not acked; redelivered on the next consume).
    status: Literal["handled", "noop", "lost", "failed"]
    cause: str | None = None


def consume_once(  # noqa: PLR0913 - the injected store callables of §17.3
    bus: Bus,
    handler: Callable[[Job], None],
    *,
    state_of: Callable[[str], str | None],
    already_delivered: Callable[[DeliveryKey], bool],
    on_loss: LossFn,
    on_noop: Callable[[Job, str], None] | None = None,
    tier_of: Callable[[str], int | None] | None = None,
    terminal_states: frozenset[str] = DEFAULT_TERMINAL_STATES,
    terminal_ok: frozenset[str] = TERMINAL_OK_KINDS,
) -> list[ConsumeResult]:
    """Drain the due jobs once, each idempotently (§17.3): the store decides, the job only asks.

    Order per job: read the request state; a terminal state (except for a job kind in ``terminal_ok``: the
    ``digest``, whose request is ``flood_denied`` by design), an already-delivered key, or (for a
    ``deliver`` job, when ``tier_of`` is given) a tier the request has left is a logged no-op and the job
    is acked. An unknown request is a loss (``request_unknown``) and the job is acked. Anything that
    raises (the store, the handler) leaves the job unacked, so it comes back; only the exception class
    is kept, never its text.
    """

    def one(job: Job) -> ConsumeResult:
        def noop(why: str) -> ConsumeResult:
            _log.info("job no-op", extra={"job_kind": job.kind, "request_id": job.request_id, "why": why})
            if on_noop is not None:
                on_noop(job, why)
            bus.ack(job)
            return ConsumeResult(job, "noop", why)

        try:
            state = state_of(job.request_id)
            if state is None:
                on_loss(job.kind, job.request_id, "request_unknown")
                bus.ack(job)
                return ConsumeResult(job, "lost", "request_unknown")
            if state in terminal_states and job.kind not in terminal_ok:
                return noop(f"terminal:{state}")
            if job.kind == "deliver" and tier_of is not None:
                current = tier_of(job.request_id)
                if current is not None and current != job.tier:
                    return noop("stale_tier")
            if already_delivered(job.key):
                return noop("already_delivered")
            handler(job)
            bus.ack(job)
        except Exception as exc:  # at-least-once: any failure leaves the job for redelivery
            _log.warning(
                "job left for redelivery",
                extra={"job_kind": job.kind, "request_id": job.request_id, "cause": type(exc).__name__},
            )
            return ConsumeResult(job, "failed", type(exc).__name__)
        return ConsumeResult(job, "handled")

    return [one(job) for job in bus.consume()]
