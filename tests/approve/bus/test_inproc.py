"""The in-process bus driver (AP-95, design/approve.md §17.2): a bounded queue, the default."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentgovern.approve.bus import Job, new_job
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.clock import FakeClock

pytestmark = pytest.mark.req("AP-95")

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _job(clock: FakeClock, request_id: str = "req_01", not_before: datetime | None = None) -> Job:
    return new_job(
        clock, kind="deliver", request_id=request_id, tier=0, channel="terminal", not_before=not_before
    )


def _no_loss(kind: str, request_id: str, cause: str) -> None:
    raise AssertionError(f"unexpected loss {kind} {request_id} {cause}")


def test_publish_consume_ack_in_publish_order() -> None:
    clock = FakeClock(T0)
    bus = InProcBus(clock, _no_loss)
    jobs = [_job(clock, f"req_{i}") for i in range(3)]
    for j in jobs:
        bus.publish(j)
    got = list(bus.consume())
    assert got == jobs
    for j in got:
        bus.ack(j)
    assert list(bus.consume()) == []


def test_an_unacked_job_is_delivered_again() -> None:
    """At-least-once (AP-95): a consumer that does not ack sees the job on the next consume."""
    clock = FakeClock(T0)
    bus = InProcBus(clock, _no_loss)
    job = _job(clock)
    bus.publish(job)
    assert list(bus.consume()) == [job]
    assert list(bus.consume()) == [job]
    bus.ack(job)
    assert list(bus.consume()) == []


def test_ack_twice_is_harmless() -> None:
    clock = FakeClock(T0)
    bus = InProcBus(clock, _no_loss)
    job = _job(clock)
    bus.publish(job)
    bus.ack(job)
    bus.ack(job)


def test_a_job_is_not_visible_before_not_before() -> None:
    clock = FakeClock(T0)
    bus = InProcBus(clock, _no_loss)
    job = _job(clock, not_before=T0 + timedelta(seconds=5))
    bus.publish(job)
    assert list(bus.consume()) == []
    clock.advance(4.9)
    assert list(bus.consume()) == []
    clock.advance(0.1)
    assert list(bus.consume()) == [job]


def test_publishing_the_same_job_id_twice_keeps_one() -> None:
    clock = FakeClock(T0)
    bus = InProcBus(clock, _no_loss)
    job = _job(clock)
    bus.publish(job)
    bus.publish(job)
    assert list(bus.consume()) == [job]


def test_overflow_is_a_loss_and_never_blocks_or_raises() -> None:
    """Every loss is an event (AP-95): the full queue reports the job kind and request id."""
    losses: list[tuple[str, str, str]] = []
    clock = FakeClock(T0)
    bus = InProcBus(clock, lambda kind, rid, cause: losses.append((kind, rid, cause)), capacity=2)
    first, second, third = _job(clock, "req_1"), _job(clock, "req_2"), _job(clock, "req_3")
    for j in (first, second, third):
        bus.publish(j)
    assert losses == [("deliver", "req_3", "queue_overflow")]
    assert list(bus.consume()) == [first, second]


def test_capacity_must_be_positive() -> None:
    with pytest.raises(ValueError, match="capacity"):
        InProcBus(FakeClock(T0), _no_loss, capacity=0)


def test_close_is_a_no_op_and_safe_twice() -> None:
    bus = InProcBus(FakeClock(T0), _no_loss)
    bus.close()
    bus.close()
