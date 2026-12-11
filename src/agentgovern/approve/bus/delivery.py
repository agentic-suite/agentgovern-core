"""Delivery with bounded retry, then failover (6.23, AP-44, design/approve.md §17.4, Q16(a)).

One call handles one ``deliver`` job: it tries the job's channel, records the attempt, and returns what
should happen next as a new job with a ``not_before`` computed from the clock. Nothing sleeps; the bus
holds the job until it is due. With no channel left the failure is reported and the request is left
alone: it stays pending until its deadline (IN-65).

Q16(a): 3 attempts per channel; the wait after failed attempt ``n`` is ``backoff_s[n - 1]`` (1 s, 5 s,
25 s), the wait after the last attempt being the wait before the failover.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from agentgovern.approve.bus import Bus, Job, new_job
from agentgovern.clock import Clock

__all__ = [
    "Attempt",
    "DeliveryStep",
    "RetryPolicy",
    "deliver_and_requeue",
    "deliver_step",
]

#: ``on_attempt(channel, attempt, ok, cause)``: one call per attempt, the source of the delivery events.
OnAttempt = Callable[[str, int, bool, str | None], None]


@dataclass(frozen=True)
class RetryPolicy:
    """Q16(a) defaults; the caller passes the ``[bus]`` config values."""

    attempts: int = 3
    backoff_s: tuple[float, ...] = (1, 5, 25)

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError("attempts must be 1 or more")
        if len(self.backoff_s) < self.attempts or any(wait < 0 for wait in self.backoff_s):
            raise ValueError("backoff_s needs one non-negative wait per attempt")


@dataclass(frozen=True)
class Attempt:
    """What one delivery try returned. ``cause`` is a short code, never message text."""

    ok: bool
    cause: str | None = None


@dataclass(frozen=True)
class DeliveryStep:
    #: ``delivered``; ``retry`` (same channel, next attempt); ``failover`` (next channel, attempt 1);
    #: ``exhausted`` (nothing left to try: the failure is reported, the request is left alone).
    status: Literal["delivered", "retry", "failover", "exhausted"]
    next_job: Job | None = None
    cause: str | None = None


def deliver_step(  # noqa: PLR0913 - the injected pieces of §17.4
    job: Job,
    *,
    channels: Sequence[str],
    deliver: Callable[[Job], Attempt],
    on_attempt: OnAttempt,
    clock: Clock,
    policy: RetryPolicy | None = None,
) -> DeliveryStep:
    """Run one delivery attempt for ``job`` on ``job.channel``; ``channels`` is the tier's ordered list.

    ``deliver`` that raises is a failed attempt; only the exception class is recorded. If ``on_attempt``
    raises, nothing is returned and the caller leaves the job unacked, so it is tried again.
    """
    if job.kind != "deliver":
        raise ValueError(f"only deliver jobs are delivered, not {job.kind!r}")
    pol = policy if policy is not None else RetryPolicy()
    order = tuple(channels)
    if job.channel not in order:
        on_attempt(job.channel, job.attempt, False, "channel_not_configured")
        return DeliveryStep("exhausted", None, "channel_not_configured")
    try:
        result = deliver(job)
    except Exception as exc:  # any channel failure is a failed attempt
        result = Attempt(ok=False, cause=type(exc).__name__)
    if result.ok:
        on_attempt(job.channel, job.attempt, True, None)
        return DeliveryStep("delivered")
    cause = result.cause or "delivery_failed"
    on_attempt(job.channel, job.attempt, False, cause)
    due = clock.now() + timedelta(seconds=pol.backoff_s[min(job.attempt, pol.attempts) - 1])
    if job.attempt < pol.attempts:
        return DeliveryStep("retry", _next(job, clock, job.channel, job.attempt + 1, due), cause)
    position = order.index(job.channel)
    if position + 1 < len(order):
        return DeliveryStep("failover", _next(job, clock, order[position + 1], 1, due), cause)
    return DeliveryStep("exhausted", None, cause)


def _next(job: Job, clock: Clock, channel: str, attempt: int, not_before: datetime) -> Job:
    """The follow-up job: a new id (one file per job), same request and tier."""
    return new_job(
        clock,
        kind="deliver",
        request_id=job.request_id,
        tier=job.tier,
        channel=channel,
        attempt=attempt,
        not_before=not_before,
    )


def deliver_and_requeue(  # noqa: PLR0913 - the injected pieces of §17.4
    bus: Bus,
    job: Job,
    *,
    channels: Sequence[str],
    deliver: Callable[[Job], Attempt],
    on_attempt: OnAttempt,
    clock: Clock,
    policy: RetryPolicy | None = None,
) -> DeliveryStep:
    """:func:`deliver_step`, then publish the next job. The caller acks ``job`` afterwards.

    Publishing before the ack means a crash in between leaves two jobs, never none; the idempotency key
    keeps a repeated delivery from being sent twice (§17.3).
    """
    step = deliver_step(
        job, channels=channels, deliver=deliver, on_attempt=on_attempt, clock=clock, policy=policy
    )
    if step.next_job is not None:
        bus.publish(step.next_job)
    return step
