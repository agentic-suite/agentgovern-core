"""6.8 Deadlines, warnings and recovery: the Q3 clamp, one warning, exactly-once firing, recovery marker,
lazy expiry, clock jumps (AP-3, AP-4, AP-5; design §10)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.bus import Job
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.contract import State
from agentgovern.approve.lifecycle import EXPIRED_TYPE, cancel
from agentgovern.approve.scheduler import MARKER, WARNED_TYPE, Scheduler, plan_deadlines
from agentgovern.config import ApprovalRouting, ClassRouting, Tier, approval_routing
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import START, Env, make_request, open_env

pytestmark = pytest.mark.req("AP-3", "AP-4", "AP-5")

USER = """
[approval.roster.buddy]
members = ["alice", "bob"]

[approval.class.irreversible]
ttl = 300
roster = "buddy"
channels = ["terminal"]
"""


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


def lost(*_a: Any) -> None:
    raise AssertionError("the bus lost a job")


def make_bus(env: Env) -> InProcBus:
    return InProcBus(env.clock, lost)


def jobs(bus: InProcBus) -> list[Job]:
    return list(bus.consume())


def sched(env: Env, bus: InProcBus, routing: ApprovalRouting) -> Scheduler:
    return Scheduler(env.store, bus, routing, env.guard)


def new(env: Env, klass: ClassRouting, identity: str = "a") -> str:
    """A request created at START with the deadlines the plan gives (expires 00:05, warns 00:04)."""
    plan = plan_deadlines(klass, env.store.now())
    assert plan.warn_at is not None
    return env.store.create_or_get_by_identity(
        make_request(identity), warn_at=plan.warn_at.isoformat()
    ).request_id


def of_type(env: Env, kind: str) -> list[dict[str, Any]]:
    return [r for r in env.records() if r["type"] == kind]


# ---------------------------------------------------------------- the clamp (AP-4, Q3 (a))


def test_the_class_defaults_are_floor_120_ceiling_300(klass: ClassRouting) -> None:
    assert (klass.floor_s, klass.ceiling_s, klass.warning_s, klass.deadline_s) == (120, 300, 60, 300)


def test_an_internal_ask_gets_the_class_deadline_and_a_warning_60_s_before(klass: ClassRouting) -> None:
    plan = plan_deadlines(klass, START)
    assert plan.expires_at == START + timedelta(seconds=300)
    assert plan.warn_at == START + timedelta(seconds=240)
    assert plan.clamp is None


def test_a_producer_value_in_range_is_kept(klass: ClassRouting) -> None:
    plan = plan_deadlines(klass, START, START + timedelta(seconds=200))
    assert (plan.expires_at, plan.clamp) == (START + timedelta(seconds=200), None)
    assert plan.warn_at == START + timedelta(seconds=140)


def test_a_producer_value_below_the_floor_is_raised_and_the_clamp_is_returned(klass: ClassRouting) -> None:
    plan = plan_deadlines(klass, START, START + timedelta(seconds=10))
    assert plan.expires_at == START + timedelta(seconds=120)
    assert plan.clamp is not None
    assert (plan.clamp.requested_s, plan.clamp.applied_s, plan.clamp.bound) == (10, 120, "floor")
    assert (plan.clamp.floor_s, plan.clamp.ceiling_s) == (120, 300)


def test_a_producer_value_above_the_ceiling_is_lowered_never_rejected(klass: ClassRouting) -> None:
    plan = plan_deadlines(klass, START, START + timedelta(days=30))
    assert plan.expires_at == START + timedelta(seconds=300)
    assert plan.clamp is not None
    assert (plan.clamp.bound, plan.clamp.applied_s) == ("ceiling", 300)


def test_a_deadline_already_past_is_raised_to_the_floor(klass: ClassRouting) -> None:
    plan = plan_deadlines(klass, START, START - timedelta(minutes=5))
    assert plan.expires_at == START + timedelta(seconds=120)
    assert plan.clamp is not None
    assert plan.clamp.requested_s < 0


def test_a_fractional_second_rounds_up(klass: ClassRouting) -> None:
    plan = plan_deadlines(klass, START, START + timedelta(seconds=200, milliseconds=1))
    assert plan.expires_at == START + timedelta(seconds=201)


def test_when_the_ceiling_is_below_the_floor_the_ceiling_wins(klass: ClassRouting) -> None:
    odd = replace(klass, floor_s=400, ceiling_s=200)
    assert plan_deadlines(odd, START, START + timedelta(seconds=250)).expires_at == START + timedelta(
        seconds=200
    )


def test_a_class_with_no_warning_has_no_warn_time(klass: ClassRouting) -> None:
    assert plan_deadlines(replace(klass, warning_s=0), START).warn_at is None


def test_the_warning_is_never_before_the_request_exists(klass: ClassRouting) -> None:
    short = replace(klass, floor_s=30, ceiling_s=300, warning_s=60)
    plan = plan_deadlines(short, START, START + timedelta(seconds=30))
    assert plan.warn_at == START


# ---------------------------------------------------------------- warn once (AP-4)


def test_nothing_is_due_before_the_warning(env: Env, routing: ApprovalRouting, klass: ClassRouting) -> None:
    new(env, klass)
    env.advance(239)
    result = sched(env, make_bus(env), routing).tick()
    assert (result.warned, result.expired) == ((), ())


def test_the_warning_fires_once_with_an_event_and_a_job_per_active_channel(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    bus = make_bus(env)
    s = sched(env, bus, routing)
    env.advance(240)
    assert s.tick().warned == (rid,)
    (event,) = of_type(env, WARNED_TYPE)
    assert event["payload"] == {"request_id": rid}
    (job,) = jobs(bus)
    assert (job.kind, job.request_id, job.channel, job.tier) == ("warn", rid, "terminal", 1)
    assert s.tick().warned == ()
    assert len(of_type(env, WARNED_TYPE)) == 1
    assert len(jobs(bus)) == 1


def test_a_warning_goes_to_every_enabled_channel_of_the_tier_and_not_to_a_disabled_one(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    tier = Tier(1, 0, "buddy", ("alice", "bob"), ("terminal", "slack", "teams"))
    wide = replace(
        routing,
        classes={"irreversible": replace(klass, tiers=(tier,))},
        channels={"terminal": True, "slack": True, "teams": False},
    )
    rid = new(env, klass)
    bus = make_bus(env)
    env.advance(240)
    assert sched(env, bus, wide).tick().warned == (rid,)
    assert sorted(j.channel for j in jobs(bus)) == ["slack", "terminal"]


def test_two_schedulers_fire_a_warning_once_between_them(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    new(env, klass)
    bus = make_bus(env)
    env.advance(240)
    barrier = threading.Barrier(4)
    out: list[Any] = []

    def run() -> None:
        s = sched(env, bus, routing)
        barrier.wait()
        out.append(s.tick())

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(len(r.warned) for r in out) == 1
    assert len(of_type(env, WARNED_TYPE)) == 1


def test_a_resolved_request_is_not_warned(env: Env, routing: ApprovalRouting, klass: ClassRouting) -> None:
    rid = new(env, klass)
    rec = env.store.read(rid)
    assert rec is not None
    cancel(env.store, rid, run_id=rec.ctx.run_id)
    env.advance(240)
    assert sched(env, make_bus(env), routing).tick().warned == ()
    assert of_type(env, WARNED_TYPE) == []


# ---------------------------------------------------------------- expiry is a deny (AP-3)


def test_the_request_expires_at_its_deadline(env: Env, routing: ApprovalRouting, klass: ClassRouting) -> None:
    rid = new(env, klass)
    s = sched(env, make_bus(env), routing)
    env.advance(299)
    assert s.tick().expired == ()
    env.advance(1)
    assert s.tick().expired == (rid,)
    rec = env.store.read(rid)
    assert rec is not None
    assert rec.state is State.EXPIRED
    assert rec.resolution is not None
    assert (rec.resolution.outcome, rec.resolution.reason_code) == ("deny", "human_approval_timeout")
    (event,) = of_type(env, EXPIRED_TYPE)
    assert "marker" not in event["payload"]
    assert s.tick().expired == ()
    assert len(of_type(env, EXPIRED_TYPE)) == 1


def test_a_request_past_both_timers_is_expired_and_not_warned(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    env.advance(400)
    result = sched(env, make_bus(env), routing).tick()
    assert (result.expired, result.warned) == ((rid,), ())
    assert of_type(env, WARNED_TYPE) == []


def test_lazy_expiry_does_not_need_the_scheduler_and_the_scheduler_adds_no_second_event(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    env.advance(301)
    got = env.store.get(rid)  # no scheduler is running
    assert got is not None
    assert got.state is State.EXPIRED
    assert sched(env, make_bus(env), routing).tick().expired == ()
    assert len(of_type(env, EXPIRED_TYPE)) == 1


def test_a_down_ledger_still_expires_and_the_event_follows(
    env: Env, routing: ApprovalRouting, klass: ClassRouting, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_a: Any, **_k: Any) -> None:
        raise AgentgovernError("audit_sink_error", what="Down.", now="Nothing.", next_step="Fix it.")

    rid = new(env, klass)
    env.advance(300)
    monkeypatch.setattr(env.ledger, "append", down)
    s = sched(env, make_bus(env), routing)
    assert s.tick().expired == (rid,)
    assert of_type(env, EXPIRED_TYPE) == []
    monkeypatch.undo()
    s.tick()  # the pass also flushes what a deny queued
    assert len(of_type(env, EXPIRED_TYPE)) == 1


# ---------------------------------------------------------------- recovery on start (AP-5)


def test_a_timer_overdue_at_start_fires_once_with_the_recovered_marker(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    bus = make_bus(env)
    env.advance(250)  # the process was down: the warning is overdue, the deadline is not
    result = sched(env, bus, routing).recover()
    assert result.warned == (rid,)
    (event,) = of_type(env, WARNED_TYPE)
    assert event["payload"] == {"request_id": rid, "marker": MARKER}
    assert len(jobs(bus)) == 1


def test_an_overdue_request_at_start_is_expired_with_the_marker_and_not_warned(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    env.advance(500)
    result = sched(env, make_bus(env), routing).recover()
    assert (result.expired, result.warned) == ((rid,), ())
    (event,) = of_type(env, EXPIRED_TYPE)
    assert event["payload"]["marker"] == MARKER
    assert of_type(env, WARNED_TYPE) == []


def test_a_restart_does_not_fire_a_timer_again(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    new(env, klass, "a")
    new(env, klass, "b")
    env.advance(250)
    first = sched(env, make_bus(env), routing).recover()
    assert len(first.warned) == 2
    again = env.reopen()
    try:
        second = Scheduler(again.store, make_bus(again), routing, again.guard).recover()
        assert (second.warned, second.expired) == ((), ())
        assert len([r for r in again.records() if r["type"] == WARNED_TYPE]) == 2
    finally:
        again.close()


def test_a_normal_tick_does_not_carry_the_marker(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    new(env, klass)
    env.advance(240)
    sched(env, make_bus(env), routing).tick()
    assert "marker" not in of_type(env, WARNED_TYPE)[0]["payload"]


def test_the_next_wake_is_the_earliest_unfired_timer(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    s = sched(env, make_bus(env), routing)
    assert s.next_wake() is None
    new(env, klass)
    assert s.next_wake() == START + timedelta(seconds=240)
    env.advance(240)
    s.tick()
    assert s.next_wake() == START + timedelta(seconds=300)


# ---------------------------------------------------------------- clock jumps (AP-5, §10.4)


def test_a_backward_wall_jump_never_extends_a_deadline(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    env.advance(299)
    env.store.now()
    env.clock.jump_wall(timedelta(hours=-5))
    s = sched(env, make_bus(env), routing)
    assert s.tick().expired == ()  # not yet: effective time did not go back
    env.advance(1)
    # The wall clock is 5 h behind, but 300 s of real time have passed: the monotonic clock expires it
    # (design §10.4, M7-CR-4), not the wall clock catching up 5 h later.
    assert s.tick().expired == (rid,)


def test_after_a_backward_wall_jump_an_answer_past_the_real_deadline_is_late(env: Env) -> None:
    env.store.now()
    start = env.store.now()
    env.advance(10)
    env.clock.jump_wall(timedelta(hours=-1))
    env.advance(5)
    assert env.store.now() == start + timedelta(seconds=15)  # real time, not the frozen mark
    assert env.store.expiry_now() == start + timedelta(seconds=15)


def test_a_forward_wall_jump_expires_at_once_and_never_revives(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    env.clock.jump_wall(timedelta(days=2))
    s = sched(env, make_bus(env), routing)
    assert s.tick().expired == (rid,)
    env.clock.jump_wall(timedelta(days=-2))
    assert s.tick().expired == ()
    rec = env.store.read(rid)
    assert rec is not None
    assert rec.state is State.EXPIRED


def test_when_the_guard_cannot_persist_only_expiry_runs(
    env: Env, routing: ApprovalRouting, klass: ClassRouting, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> Any:
        raise OSError("cannot write the high-water mark")

    due_soon = new(env, klass, "a")
    env.advance(250)  # past the warning, before the deadline
    monkeypatch.setattr(env.store, "now", broken)
    s = sched(env, make_bus(env), routing)
    first = s.tick()
    assert first.degraded is True
    assert (first.warned, first.expired) == ((), ())
    env.advance(60)
    second = s.tick()
    assert (second.degraded, second.expired) == (True, (due_soon,))
    assert of_type(env, WARNED_TYPE) == []


# ---------------------------------------------------------------- the escalation hook (a later ticket)


def test_the_escalate_hook_is_called_once_per_due_timer_and_never_runs_a_ladder(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = env.store.create_or_get_by_identity(
        make_request("e"), escalate_at=(START + timedelta(seconds=100)).isoformat()
    ).request_id
    seen: list[tuple[str, str | None]] = []
    s = Scheduler(
        env.store, make_bus(env), routing, env.guard, escalate=lambda r, _n, m: seen.append((r.request_id, m))
    )
    env.advance(100)
    assert s.tick().escalated == (rid,)
    assert s.tick().escalated == ()
    assert seen == [(rid, None)]
    rec = env.store.read(rid)
    assert rec is not None
    assert (rec.state, rec.tier) == (State.PENDING, 1)  # the hook decides; the scheduler moved nothing


def test_without_a_hook_an_escalate_timer_is_left_alone(env: Env, routing: ApprovalRouting) -> None:
    env.store.create_or_get_by_identity(
        make_request("e"), escalate_at=(START + timedelta(seconds=100)).isoformat()
    )
    env.advance(100)
    assert sched(env, make_bus(env), routing).tick().escalated == ()
    assert env.store.due(env.store.now(), frozenset({"escalate"}))  # still due for whoever builds the ladder


# ---------------------------------------------------------------- the loop


def test_run_recovers_then_ticks_until_stopped(
    env: Env, routing: ApprovalRouting, klass: ClassRouting
) -> None:
    rid = new(env, klass)
    env.advance(500)
    stop = threading.Event()
    s = sched(env, make_bus(env), routing)
    thread = threading.Thread(target=s.run, args=(stop,), kwargs={"max_sleep_s": 0.05, "min_sleep_s": 0.01})
    thread.start()
    try:
        for _ in range(200):
            rec = env.store.read(rid)
            if rec is not None and rec.state is State.EXPIRED:
                break
            stop.wait(0.02)
    finally:
        stop.set()
        thread.join(5)
    assert not thread.is_alive()
    (event,) = of_type(env, EXPIRED_TYPE)
    assert event["payload"]["marker"] == MARKER
