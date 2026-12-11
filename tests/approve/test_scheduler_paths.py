"""6.8 The scheduler's losing and failing paths, and its wake-up arithmetic (AP-3, AP-4, AP-5; design §10.3).

``test_scheduler.py`` covers the clamp, warn-once, expiry and recovery. This file covers what a pass does when
the world changed under it: another pass or instance resolved the request first, the ledger refuses the
warning, the routing has no one to warn, and how long the loop sleeps before the next timer.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from agentgovern.approve.contract import State
from agentgovern.approve.lifecycle import EXPIRED_TYPE, cancel
from agentgovern.approve.scheduler import MARKER, WARNED_TYPE, Scheduler
from agentgovern.approve.store import Due, Event
from agentgovern.config import ApprovalRouting, ClassRouting, approval_routing
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import START, Env, make_request, open_env
from tests.approve.test_scheduler import USER, jobs, make_bus, new, of_type, sched

pytestmark = pytest.mark.req("AP-3", "AP-4", "AP-5")

GHOST = "req_0000000000000000"


@pytest.fixture
def routing(tmp_path: Path) -> ApprovalRouting:
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    (user_dir / "config.toml").write_text(USER, encoding="utf-8")
    return approval_routing(system=None, user_dir=user_dir, project=None, env={})


@pytest.fixture
def klass(routing: ApprovalRouting) -> ClassRouting:
    return routing.classes["irreversible"]


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def cancelled(env: Env, request_id: str) -> None:
    record = env.store.read(request_id)
    assert record is not None
    cancel(env.store, request_id, run_id=record.ctx.run_id)


def stale_due(monkeypatch: pytest.MonkeyPatch, env: Env, *items: Due) -> None:
    """The timers the scheduler read a moment before another pass resolved their requests."""
    monkeypatch.setattr(env.store, "due", lambda _now, _kinds=None: list(items))


# ---------------------------------------------------------------- another pass won the race (AP-5)


def test_an_expiry_another_pass_already_made_is_not_counted_again(
    env: Env, routing: ApprovalRouting, klass: ClassRouting, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = new(env, klass)
    cancelled(env, rid)
    stale_due(monkeypatch, env, Due(rid, "expire", START + timedelta(seconds=300)))
    env.advance(301)
    result = sched(env, make_bus(env), routing).tick()
    assert result.expired == ()
    assert of_type(env, EXPIRED_TYPE) == []
    record = env.store.read(rid)
    assert record is not None
    assert record.state is State.CANCELLED  # it is not revived or overwritten as expired


@pytest.mark.parametrize("gone", ["resolved", "unknown"])
def test_a_warning_for_a_request_that_is_no_longer_pending_is_skipped(
    env: Env, routing: ApprovalRouting, klass: ClassRouting, monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    bus = make_bus(env)
    if gone == "resolved":
        rid = new(env, klass)
        cancelled(env, rid)
    else:
        rid = GHOST
    stale_due(monkeypatch, env, Due(rid, "warn", START + timedelta(seconds=240)))
    env.advance(241)
    result = sched(env, bus, routing).tick()
    assert (result.warned, result.failed) == ((), ())
    assert of_type(env, WARNED_TYPE) == []
    assert jobs(bus) == []


def test_a_warning_another_instance_already_fired_is_skipped(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    assert env.store.mark_fired(rid, "warn") is True  # the other instance fired it
    env.advance(241)
    bus = make_bus(env)
    result = sched(env, bus, routing).tick()
    assert result.warned == ()
    assert of_type(env, WARNED_TYPE) == []
    assert jobs(bus) == []


# ---------------------------------------------------------------- a warning the ledger refuses


@pytest.mark.parametrize(
    "error",
    [
        OSError("disk full"),
        AgentgovernError("audit_sink_error", what="Down.", now="Nothing.", next_step="Fix it."),
    ],
    ids=["os-error", "agentgovern-error"],
)
def test_a_warning_the_ledger_refuses_is_reported_failed_and_never_retried(
    env: Env,
    routing: ApprovalRouting,
    klass: ClassRouting,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    """§10.3: a warning is advisory. The timer is marked fired, so the next pass does not try again."""
    rid = new(env, klass)
    bus = make_bus(env)
    real = env.store.append_event

    def refuse(event: Event) -> int:
        if event.type == WARNED_TYPE:
            raise error
        return real(event)

    monkeypatch.setattr(env.store, "append_event", refuse)
    env.advance(241)
    s = sched(env, bus, routing)
    first = s.tick()
    assert (first.warned, first.failed) == ((rid,), (rid,))
    assert jobs(bus) == []  # no event, so no job to deliver it
    second = s.tick()
    assert (second.warned, second.failed) == ((), ())


def test_a_failed_warning_does_not_stop_the_expiry_of_the_same_request(
    env: Env, routing: ApprovalRouting, klass: ClassRouting, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = new(env, klass)
    real = env.store.append_event

    def refuse(event: Event) -> int:
        if event.type == WARNED_TYPE:
            raise OSError("ledger down")
        return real(event)

    monkeypatch.setattr(env.store, "append_event", refuse)
    s = sched(env, make_bus(env), routing)
    env.advance(241)
    assert s.tick().failed == (rid,)
    env.advance(60)
    assert s.tick().expired == (rid,)


# ---------------------------------------------------------------- nobody routed for the warning


def test_a_warning_for_a_class_the_routing_no_longer_has_is_recorded_without_a_job(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    bus = make_bus(env)
    bare = replace(routing, classes=MappingProxyType({}))
    env.advance(241)
    assert sched(env, bus, bare).tick().warned == (rid,)
    assert [e["payload"]["request_id"] for e in of_type(env, WARNED_TYPE)] == [rid]
    assert jobs(bus) == []


def test_a_warning_for_a_tier_the_routing_no_longer_has_is_recorded_without_a_job(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    bus = make_bus(env)
    moved = replace(klass, tiers=tuple(replace(t, number=t.number + 1) for t in klass.tiers))
    renumbered = replace(routing, classes=MappingProxyType({"irreversible": moved}))
    env.advance(241)
    assert sched(env, bus, renumbered).tick().warned == (rid,)
    assert len(of_type(env, WARNED_TYPE)) == 1
    assert jobs(bus) == []


# ---------------------------------------------------------------- escalation timers that do not fire


def test_an_escalate_timer_of_a_resolved_or_unknown_request_does_not_call_the_hook(
    env: Env, routing: ApprovalRouting, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = env.store.create_or_get_by_identity(
        make_request("e"), escalate_at=(START + timedelta(seconds=100)).isoformat()
    ).request_id
    cancelled(env, rid)
    at = START + timedelta(seconds=100)
    stale_due(monkeypatch, env, Due(rid, "escalate", at), Due(GHOST, "escalate", at))
    seen: list[str] = []
    s = Scheduler(
        env.store, make_bus(env), routing, env.guard, escalate=lambda r, _n, _m: seen.append(r.request_id)
    )
    env.advance(100)
    assert s.tick().escalated == ()
    assert seen == []


def test_an_escalate_timer_another_instance_already_fired_does_not_call_the_hook_again(
    env: Env, routing: ApprovalRouting
) -> None:
    rid = env.store.create_or_get_by_identity(
        make_request("e"), escalate_at=(START + timedelta(seconds=100)).isoformat()
    ).request_id
    assert env.store.mark_fired(rid, "escalate") is True
    seen: list[str] = []
    s = Scheduler(
        env.store, make_bus(env), routing, env.guard, escalate=lambda r, _n, _m: seen.append(r.request_id)
    )
    env.advance(100)
    assert s.tick().escalated == ()
    assert seen == []


def test_an_escalate_timer_another_instance_marks_between_the_hook_and_the_mark_is_marked_once(
    env: Env, routing: ApprovalRouting, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hook runs before the mark (AP-5) and is safe to run twice (the tier move is a compare-and-set), so
    the per-timer ``escalate_fired`` column only retires the timer: the loser's mark finds it already set."""
    rid = env.store.create_or_get_by_identity(
        make_request("e"), escalate_at=(START + timedelta(seconds=100)).isoformat()
    ).request_id
    seen: list[str] = []
    s = Scheduler(
        env.store, make_bus(env), routing, env.guard, escalate=lambda r, _n, _m: seen.append(r.request_id)
    )
    env.advance(100)
    real = env.store.mark_fired
    marks: list[bool] = []

    def lose_the_race(request_id: str, kind: str, *, at: Any = None) -> bool:
        real(request_id, kind, at=at)  # the other instance's mark lands first
        marks.append(real(request_id, kind, at=at))  # so ours finds the column already set
        return marks[-1]

    monkeypatch.setattr(env.store, "mark_fired", lose_the_race)
    assert s.tick().escalated == (rid,)
    assert seen == [rid]
    assert marks == [False]
    assert env.store.due(env.store.now(), frozenset({"escalate"})) == []  # marked, once


def test_a_recovery_pass_hands_the_hook_the_marker(env: Env, routing: ApprovalRouting) -> None:
    rid = env.store.create_or_get_by_identity(
        make_request("e"), escalate_at=(START + timedelta(seconds=100)).isoformat()
    ).request_id
    seen: list[tuple[str, str | None]] = []
    s = Scheduler(
        env.store, make_bus(env), routing, env.guard, escalate=lambda r, _n, m: seen.append((r.request_id, m))
    )
    env.advance(100)
    assert s.recover().escalated == (rid,)
    assert seen == [(rid, MARKER)]


# ---------------------------------------------------------------- the loop's sleep (§10.3)


class StopSpy(threading.Event):
    """A stop event that records each wait the loop asks for, advances the fake clock, and stops itself."""

    def __init__(self, env: Env, steps: list[float]) -> None:
        super().__init__()
        self.env = env
        self.steps = steps
        self.waits: list[float | None] = []

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(timeout)
        if len(self.waits) > len(self.steps):
            self.set()
        else:
            self.env.advance(self.steps[len(self.waits) - 1])
        return self.is_set()


def test_the_loop_sleeps_until_the_next_timer_but_never_beyond_the_ceiling_or_below_the_floor(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    """The first timer is the warning at +240 s. Far off, the wait is the ceiling; near, what is left;
    nearer than the floor, the floor."""
    rid = new(env, klass)
    stop = StopSpy(env, [238, 1.99])
    sched(env, make_bus(env), routing).run(stop, max_sleep_s=5.0, min_sleep_s=0.05)
    assert stop.waits[0] == 5.0
    assert stop.waits[1] == pytest.approx(2.0)
    assert stop.waits[2] == 0.05
    assert of_type(env, WARNED_TYPE) == []  # nothing was due before 240 s
    record = env.store.read(rid)
    assert record is not None
    assert record.state is State.PENDING


def test_the_loop_fires_the_warning_on_the_pass_after_it_falls_due(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    stop = StopSpy(env, [241])
    sched(env, make_bus(env), routing).run(stop, max_sleep_s=5.0, min_sleep_s=0.05)
    (event,) = of_type(env, WARNED_TYPE)
    assert event["payload"] == {"request_id": rid}  # a normal tick: no recovery marker


def test_the_loop_waits_the_ceiling_when_no_timer_is_left(env: Env, routing: ApprovalRouting) -> None:
    stop = StopSpy(env, [])
    sched(env, make_bus(env), routing).run(stop, max_sleep_s=3.0)
    assert stop.waits == [3.0]
