"""The idempotent consumer of design/approve.md §17.3 (AP-95): the queue moves, the store decides.

The approval store does not exist yet, so the consumer takes injected callables.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agentgovern.approve.bus import (
    DEFAULT_TERMINAL_STATES,
    Job,
    consume_once,
    new_job,
)
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.clock import FakeClock

pytestmark = pytest.mark.req("AP-95")

T0 = datetime(2026, 1, 1, tzinfo=UTC)


class Harness:
    def __init__(self) -> None:
        self.clock = FakeClock(T0)
        self.bus = InProcBus(self.clock, self._loss)
        self.states: dict[str, str] = {}
        self.delivered: set[tuple[str, str, int, str, int]] = set()
        self.tiers: dict[str, int] = {}
        self.handled: list[Job] = []
        self.losses: list[tuple[str, str, str]] = []
        self.noops: list[tuple[str, str]] = []
        self.raise_in_handler = False

    def _loss(self, kind: str, request_id: str, cause: str) -> None:
        self.losses.append((kind, request_id, cause))

    def job(self, request_id: str = "req_01", kind: str = "deliver", **kw: Any) -> Job:
        job = new_job(self.clock, kind=kind, request_id=request_id, tier=0, channel="terminal", **kw)  # type: ignore[arg-type]
        self.bus.publish(job)
        return job

    def handler(self, job: Job) -> None:
        if self.raise_in_handler:
            raise RuntimeError("channel exploded with secret-ish text")
        self.handled.append(job)

    def run(self, **kw: Any) -> Any:
        return consume_once(
            self.bus,
            self.handler,
            state_of=self.states.get,
            already_delivered=lambda key: key in self.delivered,
            on_loss=self._loss,
            on_noop=lambda job, why: self.noops.append((job.request_id, why)),
            **kw,
        )


def test_a_pending_request_is_handled_and_acked() -> None:
    h = Harness()
    job = h.job()
    h.states["req_01"] = "pending"
    results = h.run()
    assert h.handled == [job]
    assert [r.status for r in results] == ["handled"]
    assert list(h.bus.consume()) == []


@pytest.mark.parametrize("state", sorted(DEFAULT_TERMINAL_STATES))
def test_a_redelivered_job_against_a_resolved_request_is_a_logged_no_op(state: str) -> None:
    """AP-95, PRD 15 §4: no handler call, a logged no-op, and the job is acked."""
    h = Harness()
    job = h.job()
    h.states["req_01"] = "pending"
    assert list(h.bus.consume()) == [job]  # delivered once, never acked: a redelivery is coming
    h.states["req_01"] = state
    results = h.run()
    assert h.handled == []
    assert [r.status for r in results] == ["noop"]
    assert h.noops == [("req_01", f"terminal:{state}")]
    assert list(h.bus.consume()) == []
    assert h.losses == []


def test_the_five_terminal_states_of_graph_version_1() -> None:
    assert (
        frozenset({"approved", "denied", "expired", "cancelled", "flood_denied"}) == DEFAULT_TERMINAL_STATES
    )


def test_an_unknown_request_is_a_loss_and_the_job_is_acked() -> None:
    h = Harness()
    h.job("req_ghost", kind="warn")
    results = h.run()
    assert h.losses == [("warn", "req_ghost", "request_unknown")]
    assert [r.status for r in results] == ["lost"]
    assert list(h.bus.consume()) == []


def test_an_already_delivered_key_is_not_delivered_twice() -> None:
    h = Harness()
    job = h.job()
    h.states["req_01"] = "pending"
    h.delivered.add(("req_01", "deliver", 0, "terminal", 1))
    results = h.run()
    assert h.handled == []
    assert [r.status for r in results] == ["noop"]
    assert h.noops == [("req_01", "already_delivered")]
    assert job.key in h.delivered
    assert list(h.bus.consume()) == []


def test_another_attempt_is_a_different_key() -> None:
    h = Harness()
    h.states["req_01"] = "pending"
    h.delivered.add(("req_01", "deliver", 0, "terminal", 1))
    retry = h.job(attempt=2)
    h.run()
    assert h.handled == [retry]


def test_a_deliver_job_for_a_tier_the_request_has_left_is_a_no_op() -> None:
    """§17.3: a deliver job for a request that has since escalated delivers only for the current tier."""
    h = Harness()
    h.job()
    h.states["req_01"] = "pending"
    h.tiers["req_01"] = 1
    results = h.run(tier_of=h.tiers.get)
    assert h.handled == []
    assert [r.status for r in results] == ["noop"]
    assert h.noops == [("req_01", "stale_tier")]


def test_the_tier_check_does_not_apply_to_other_kinds() -> None:
    h = Harness()
    h.job(kind="expire")
    h.states["req_01"] = "pending"
    h.tiers["req_01"] = 1
    h.run(tier_of=h.tiers.get)
    assert len(h.handled) == 1


def test_a_failing_handler_leaves_the_job_for_redelivery() -> None:
    """At-least-once (AP-95): an error is not an ack, and its text is not kept."""
    h = Harness()
    job = h.job()
    h.states["req_01"] = "pending"
    h.raise_in_handler = True
    results = h.run()
    assert [(r.status, r.cause) for r in results] == [("failed", "RuntimeError")]
    assert list(h.bus.consume()) == [job]
    h.raise_in_handler = False
    h.run()
    assert h.handled == [job]


def test_a_store_that_cannot_answer_leaves_the_job_for_redelivery() -> None:
    h = Harness()
    job = h.job()

    def down(_request_id: str) -> str | None:
        raise OSError("store down")

    results = consume_once(
        h.bus,
        h.handler,
        state_of=down,
        already_delivered=lambda _k: False,
        on_loss=h._loss,
    )
    assert [(r.status, r.cause) for r in results] == [("failed", "OSError")]
    assert list(h.bus.consume()) == [job]
    assert h.handled == []


def test_a_job_not_yet_due_is_left_alone() -> None:
    h = Harness()
    h.job(not_before=T0 + timedelta(seconds=5))
    h.states["req_01"] = "pending"
    assert h.run() == []
    h.clock.advance(5)
    assert [r.status for r in h.run()] == ["handled"]
