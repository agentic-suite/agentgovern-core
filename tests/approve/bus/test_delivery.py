"""Delivery with bounded retry, then failover (AP-44, design/approve.md §17.4, Q16(a)).

Q16(a): 3 attempts per channel, backoff 1 s, 5 s, 25 s, then fail over. No test sleeps: the retry
times are computed from a ``FakeClock``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from agentgovern.approve.bus import Job, new_job
from agentgovern.approve.bus.delivery import (
    Attempt,
    DeliveryStep,
    RetryPolicy,
    deliver_and_requeue,
    deliver_step,
)
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.clock import FakeClock

pytestmark = pytest.mark.req("AP-44")

T0 = datetime(2026, 1, 1, tzinfo=UTC)
CHANNELS = ("slack", "email")
Record = list[tuple[str, int, bool, str | None]]


class Rig:
    def __init__(self, outcomes: dict[str, Callable[[int], Attempt]] | None = None) -> None:
        self.clock = FakeClock(T0)
        self.calls: list[tuple[str, int]] = []
        self.recorded: Record = []
        self.outcomes = outcomes or {}

    def deliver(self, job: Job) -> Attempt:
        self.calls.append((job.channel, job.attempt))
        return self.outcomes[job.channel](job.attempt)

    def on_attempt(self, channel: str, attempt: int, ok: bool, cause: str | None) -> None:
        self.recorded.append((channel, attempt, ok, cause))

    def first(self, channel: str = "slack") -> Job:
        return new_job(self.clock, kind="deliver", request_id="req_01", tier=0, channel=channel)

    def step(self, job: Job, channels: tuple[str, ...] = CHANNELS) -> DeliveryStep:
        return deliver_step(
            job,
            channels=channels,
            deliver=self.deliver,
            on_attempt=self.on_attempt,
            clock=self.clock,
            policy=RetryPolicy(),
        )


def _fail(cause: str = "http_503") -> Callable[[int], Attempt]:
    return lambda _attempt: Attempt(ok=False, cause=cause)


def _ok(_attempt: int) -> Attempt:
    return Attempt(ok=True)


def test_defaults_are_q16a() -> None:
    policy = RetryPolicy()
    assert policy.attempts == 3
    assert policy.backoff_s == (1, 5, 25)


def test_success_on_the_first_attempt_records_it_and_stops() -> None:
    rig = Rig({"slack": _ok})
    step = rig.step(rig.first())
    assert step.status == "delivered"
    assert step.next_job is None
    assert rig.recorded == [("slack", 1, True, None)]


def test_backoff_times_come_from_the_clock_1_5_25() -> None:
    rig = Rig({"slack": _fail(), "email": _ok})
    job = rig.first()
    expected_waits = [1, 5, 25]
    for n, wait in enumerate(expected_waits, start=1):
        step = rig.step(job)
        assert job.attempt == n
        assert step.next_job is not None
        assert step.next_job.not_before == rig.clock.now() + timedelta(seconds=wait)
        job = step.next_job
        rig.clock.advance(wait)
    assert rig.recorded[:3] == [("slack", n, False, "http_503") for n in (1, 2, 3)]


def test_three_failures_fail_over_to_the_next_channel_at_attempt_one() -> None:
    rig = Rig({"slack": _fail(), "email": _ok})
    job = rig.first()
    steps = []
    for _ in range(3):
        step = rig.step(job)
        steps.append(step.status)
        assert step.next_job is not None
        job = step.next_job
    assert steps == ["retry", "retry", "failover"]
    assert (job.channel, job.attempt, job.tier, job.kind, job.request_id) == (
        "email",
        1,
        0,
        "deliver",
        "req_01",
    )
    last = rig.step(job)
    assert last.status == "delivered"
    assert rig.calls == [("slack", 1), ("slack", 2), ("slack", 3), ("email", 1)]


def test_success_on_a_retry_stops_the_retries() -> None:
    rig = Rig({"slack": lambda attempt: Attempt(ok=attempt == 2, cause=None if attempt == 2 else "timeout")})
    first = rig.step(rig.first())
    assert first.next_job is not None
    second = rig.step(first.next_job)
    assert second.status == "delivered"
    assert rig.recorded == [("slack", 1, False, "timeout"), ("slack", 2, True, None)]


def test_no_channel_left_reports_failure_and_leaves_the_request_alone() -> None:
    """IN-65: a channel that is down still accepts the request; nothing is cancelled or denied."""
    rig = Rig({"slack": _fail("down")})
    job = rig.first()
    for _ in range(2):
        step = rig.step(job, channels=("slack",))
        assert step.next_job is not None
        job = step.next_job
    last = rig.step(job, channels=("slack",))
    assert last.status == "exhausted"
    assert last.next_job is None
    assert last.cause == "down"
    assert rig.recorded[-1] == ("slack", 3, False, "down")


def test_a_deliver_that_raises_is_a_failed_attempt_with_only_the_exception_class_recorded() -> None:
    def boom(_attempt: int) -> Attempt:
        raise ConnectionError("token=abc123 refused")

    rig = Rig({"slack": boom})
    step = rig.step(rig.first())
    assert step.status == "retry"
    assert rig.recorded == [("slack", 1, False, "ConnectionError")]


def test_a_failure_without_a_cause_gets_a_default_one() -> None:
    rig = Rig({"slack": lambda _a: Attempt(ok=False)})
    rig.step(rig.first())
    assert rig.recorded == [("slack", 1, False, "delivery_failed")]


def test_a_channel_that_is_not_in_the_tier_list_is_exhausted_without_calling_deliver() -> None:
    rig = Rig({"slack": _ok})
    step = rig.step(rig.first("pager"))
    assert step.status == "exhausted"
    assert step.cause == "channel_not_configured"
    assert rig.calls == []
    assert rig.recorded == [("pager", 1, False, "channel_not_configured")]


def test_only_deliver_jobs_are_delivered() -> None:
    rig = Rig()
    warn = new_job(rig.clock, kind="warn", request_id="req_01", tier=0, channel="slack")
    with pytest.raises(ValueError, match="deliver"):
        rig.step(warn)


def test_a_retry_job_keeps_request_tier_and_channel_and_has_a_new_id() -> None:
    rig = Rig({"slack": _fail()})
    job = new_job(rig.clock, kind="deliver", request_id="req_07", tier=2, channel="slack")
    step = rig.step(job)
    assert step.next_job is not None
    nxt = step.next_job
    assert nxt.job_id != job.job_id
    assert (nxt.request_id, nxt.tier, nxt.channel, nxt.attempt) == ("req_07", 2, "slack", 2)


def test_policy_validation() -> None:
    with pytest.raises(ValueError, match="attempts"):
        RetryPolicy(attempts=0)
    with pytest.raises(ValueError, match="backoff"):
        RetryPolicy(attempts=3, backoff_s=(1, 5))
    with pytest.raises(ValueError, match="backoff"):
        RetryPolicy(attempts=1, backoff_s=(-1,))


def test_deliver_and_requeue_publishes_the_next_job_on_the_bus() -> None:
    rig = Rig({"slack": _fail(), "email": _ok})
    bus = InProcBus(rig.clock, lambda *_: None)
    job = rig.first()
    bus.publish(job)
    step = deliver_and_requeue(
        bus,
        job,
        channels=CHANNELS,
        deliver=rig.deliver,
        on_attempt=rig.on_attempt,
        clock=rig.clock,
        policy=RetryPolicy(),
    )
    bus.ack(job)
    assert step.status == "retry"
    assert list(bus.consume()) == []  # not due yet: 1 s backoff
    rig.clock.advance(1)
    (due,) = list(bus.consume())
    assert (due.channel, due.attempt) == ("slack", 2)
