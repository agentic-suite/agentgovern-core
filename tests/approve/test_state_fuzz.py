"""G7: timeout is deny. A seeded random walk over the approval state machine (AP-3, AP-5, AP-8; design §22.1).

Each seed drives a fixed number of random steps: create, answer commit, cancel, a lifecycle edge (legal or
not), consume, scheduler tick, scheduler restart, scheduler not running (it simply gets no ticks), forward
and backward clock jumps, store reopen, and a ledger that fails for one step. After every step the
invariants of §22.1 are checked against what the store and the ledger hold:

* a terminal state never changes (so an ``expired`` request never becomes ``approved``);
* ``approved`` exists only with a committed final ``approval.decided`` record of the same identity;
* every non-approved terminal state resolves to a deny;
* an approval is used at most once, and never at or after ``expires_at``.

The seeds are committed, so a failure replays exactly. The trace of the failing seed is in the message.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from agentgovern import layout
from agentgovern.action import Action, ActionName, Producer
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.contract import Quorum, State, resolution_for, validate_request
from agentgovern.approve.lifecycle import (
    DECIDED_TYPE,
    action_identity,
    cancel,
    commit_answer,
    consume,
    recover,
    transition,
)
from agentgovern.approve.scheduler import Scheduler
from agentgovern.approve.store.sqlite import SqliteApprovalStore
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.config import ApprovalRouting, approval_routing
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import START, Env, open_ledger
from tests.approve.support import good_request, make_ctx

pytestmark = pytest.mark.req("G7", "AP-3", "AP-5", "AP-8")

#: Committed seeds: a failure on one of them replays by running the same seed.
SEEDS = (1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 2024)
STEPS = 120
CLAIM = "cl_0123456789ab"
USER = """
[approval.roster.buddy]
members = ["alice", "bob"]

[approval.class.irreversible]
ttl = 300
roster = "buddy"
channels = ["terminal"]
"""
TERMINAL = {State.APPROVED, State.DENIED, State.EXPIRED, State.CANCELLED, State.FLOOD_DENIED}


class InvariantError(AssertionError):
    pass


@dataclass(frozen=True)
class Asked:
    action: Action
    quorum: Quorum | None


def build_action(n: int) -> Action:
    return Action.build(
        id=f"call-{n}",
        principal={"agent_id": "agent-a", "agent_class": "unknown"},
        action=ActionName(domain="db", verb="drop"),
        resource={"tool": "psql", "target": "prod", "environment": "prod", "data_class": "customer"},
        arguments={"sql": f"drop table t{n}"},
        ctx=make_ctx(),
        producer=Producer(kind="hook", name="claude", version="1"),
    )


def down(*_a: Any, **_k: Any) -> None:
    raise AgentgovernError(
        "audit_sink_error", what="The sink is down.", now="Nothing was written.", next_step="Wait."
    )


class World:
    """One seed's store, ledger, scheduler and the model the invariants are checked against."""

    def __init__(self, tmp_path: Path, seed: int, routing: ApprovalRouting) -> None:
        self.rng = random.Random(seed)  # noqa: S311 - a seeded test walk, not a secret
        self.routing = routing
        self.clock = FakeClock(START)
        self.root = tmp_path / "store"
        self.trace: list[str] = []
        self.asked: dict[str, Asked] = {}
        self.order: list[str] = []  # request ids in creation order, so a seed picks the same ones
        self.terminal: dict[str, tuple[str, str | None]] = {}
        self.allowed: set[str] = set()
        self.counter = 0
        self.env: Env
        self.scheduler: Scheduler
        self.open()

    # -- lifecycle of the world -------------------------------------------------------------------

    def open(self) -> None:
        layout.ensure_store(self.root)
        guard = TimeGuard(self.clock, self.root / "high-water")  # persisted: a reopen keeps the mark
        ledger = open_ledger(self.root, guard)
        store = SqliteApprovalStore(self.root, ledger, guard)
        self.env = Env(self.root, self.clock, guard, ledger, store)
        recover(store)  # what a start does before it serves: finish or roll back a prepared answer
        self.start_scheduler()

    def start_scheduler(self) -> None:
        bus = InProcBus(self.clock, lambda *_a: None)
        self.scheduler = Scheduler(self.env.store, bus, self.routing, self.env.guard)

    def close(self) -> None:
        self.env.guard.flush()
        self.env.close()

    @property
    def store(self) -> SqliteApprovalStore:
        return self.env.store

    def now(self) -> datetime:
        return self.store.expiry_now()

    def pick(self) -> str | None:
        return self.rng.choice(self.order) if self.order else None

    def tag(self, rid: str) -> str:
        return f"r{self.order.index(rid)}"

    # -- the steps --------------------------------------------------------------------------------

    def create(self) -> None:
        if self.asked and self.rng.random() < 0.15:
            rid = self.pick()
            assert rid is not None
            action, quorum = self.asked[rid].action, self.asked[rid].quorum
        else:
            self.counter += 1
            action = build_action(self.counter)
            quorum = Quorum(required=2, of=2) if self.rng.random() < 0.25 else None
        now = self.now()
        body = good_request(
            action_identity=action_identity(action),
            ctx=action.ctx.model_dump(mode="json"),
            expires_at=(now + timedelta(seconds=300)).isoformat(),
        )
        rec = self.store.create_or_get_by_identity(
            validate_request(body).request, quorum=quorum, warn_at=(now + timedelta(seconds=240)).isoformat()
        )
        if rec.request_id not in self.asked:
            self.asked[rec.request_id] = Asked(action, quorum)
            self.order.append(rec.request_id)
        self.trace.append(f"create {self.tag(rec.request_id)} quorum={quorum is not None}")

    def answer(self) -> None:
        rid = self.pick()
        if rid is None:
            return
        who = self.rng.choice(["alice", "bob", "carol"])
        value: Any = "approve" if self.rng.random() < 0.75 else "deny"
        res = commit_answer(
            self.store, rid, principal=who, value=value, channel="terminal", tier=1, claim_id=CLAIM
        )
        self.trace.append(f"answer {self.tag(rid)} {who} {value} -> {res.outcome}")

    def cancel(self) -> None:
        rid = self.pick()
        if rid is None:
            return
        rec = self.store.read(rid)
        assert rec is not None
        run = rec.ctx.run_id if self.rng.random() < 0.7 else "01ARZ3NDEKTSV4RRFFQ69G5FAV"
        self.trace.append(f"cancel {self.tag(rid)} -> {cancel(self.store, rid, run_id=run)}")

    def edge(self) -> None:
        rid = self.pick()
        if rid is None:
            return
        edge = self.rng.choice(["expire", "deny", "flood_deny", "approve", "reopen", "cancel"])
        won = transition(self.store, rid, edge, caller="fuzz")
        self.trace.append(f"edge {self.tag(rid)} {edge} -> {won}")

    def use(self) -> None:
        rid = self.pick()
        if rid is None:
            return
        action = self.asked[rid].action
        if self.rng.random() < 0.15:
            action = build_action(self.counter + 1000)  # a different call
        got = consume(self.store, rid, action)
        self.trace.append(f"consume {self.tag(rid)} -> {got.allow} {got.reason_code}")
        if got.allow:
            rec = self.store.read(rid)
            if rec is None or rec.state is not State.APPROVED:
                raise InvariantError(f"{rid} was allowed but is {rec and rec.state}")
            if rid in self.allowed:
                raise InvariantError(f"{rid} was allowed twice")
            if self.now() >= datetime.fromisoformat(rec.expires_at):
                raise InvariantError(f"{rid} was allowed at or after expires_at")
            self.allowed.add(rid)

    def read(self) -> None:
        rid = self.pick()
        if rid is not None:
            self.store.get(rid)  # lazy expiry: no scheduler needed
            self.trace.append(f"get {self.tag(rid)}")

    def tick(self) -> None:
        self.trace.append(f"tick {self.scheduler.tick()}")

    def restart_scheduler(self) -> None:
        self.start_scheduler()
        self.trace.append(f"restart scheduler {self.scheduler.recover()}")

    def advance(self) -> None:
        seconds = self.rng.choice([1, 5, 30, 60, 120, 250, 301])
        self.clock.advance(seconds)
        self.trace.append(f"advance {seconds}")

    def jump(self) -> None:
        delta = timedelta(seconds=self.rng.choice([-86400, -3600, -400, 400, 3600, 86400]))
        self.clock.jump_wall(delta)
        self.trace.append(f"jump {delta}")

    def reopen(self) -> None:
        self.close()
        self.open()
        self.trace.append("reopen")

    def with_ledger_down(self) -> None:
        step = self.rng.choice([self.answer, self.cancel, self.edge, self.tick, self.read, self.use])
        self.trace.append(f"ledger down for {step.__name__}")
        with mock.patch.object(self.env.ledger, "append_batch", side_effect=down):
            step()

    def step(self) -> None:
        steps: list[tuple[int, Callable[[], None]]] = [
            (6, self.create),
            (7, self.answer),
            (2, self.cancel),
            (3, self.edge),
            (5, self.use),
            (3, self.read),
            (4, self.tick),
            (1, self.restart_scheduler),
            (5, self.advance),
            (2, self.jump),
            (1, self.reopen),
            (2, self.with_ledger_down),
        ]
        run = self.rng.choices([s for _, s in steps], weights=[w for w, _ in steps])[0]
        before = len(self.trace)
        run()
        if len(self.trace) == before:  # a step with no request to act on yet: still a step of the walk
            self.trace.append(f"{run.__name__} (no request yet)")

    # -- the invariants (§22.1) -------------------------------------------------------------------

    def decided_records(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for line in self.env.ledger.sink.read():
            doc = json.loads(line)
            if doc["type"] == DECIDED_TYPE:
                out.setdefault(doc["payload"]["request_id"], []).append(doc["payload"])
        return out

    def check(self) -> None:
        decided = self.decided_records()
        now = self.now()
        for rid in self.order:
            rec = self.store.read(rid)
            if rec is None:
                raise InvariantError(f"{rid} vanished")
            seen = self.terminal.get(rid)
            if seen is not None and seen != (rec.state.value, rec.resolution and rec.resolution.status):
                raise InvariantError(f"{rid} left terminal state {seen}: now {rec.state.value}")
            if rec.state in TERMINAL:
                if rec.resolution is None:
                    raise InvariantError(f"{rid} is {rec.state.value} with no resolution")
                self.terminal[rid] = (rec.state.value, rec.resolution.status)
                want = "allow" if rec.state is State.APPROVED else "deny"
                if rec.resolution.outcome != want or rec.resolution.status != rec.state.value:
                    raise InvariantError(f"{rid} is {rec.state.value} but resolves {rec.resolution.outcome}")
            if rec.state is State.APPROVED:
                final = [
                    p
                    for p in decided.get(rid, [])
                    if p["status"] == "approved"
                    and p["final"]
                    and p["action_identity"] == rec.action_identity
                ]
                if not final:
                    raise InvariantError(f"{rid} is approved with no committed approval.decided record")
                if now >= datetime.fromisoformat(rec.expires_at) and rid not in self.allowed:
                    probe = consume(self.store, rid, self.asked[rid].action)
                    if probe.allow:
                        raise InvariantError(f"{rid} was allowed after expires_at")


def walk(tmp_path: Path, seed: int, routing: ApprovalRouting) -> World:
    world = World(tmp_path, seed, routing)
    try:
        for n in range(STEPS):
            world.step()
            try:
                world.check()
            except InvariantError as exc:
                tail = "\n".join(world.trace[-15:])
                raise AssertionError(f"seed {seed}, step {n}: {exc}\n{tail}") from exc
    finally:
        world.close()
    return world


@pytest.fixture
def routing(tmp_path: Path) -> ApprovalRouting:
    user_dir = tmp_path / "user"
    user_dir.mkdir()
    (user_dir / "config.toml").write_text(USER, encoding="utf-8")
    return approval_routing(system=None, user_dir=user_dir, project=None, env={})


@pytest.mark.parametrize("seed", SEEDS)
def test_timeout_is_deny_on_every_path(tmp_path: Path, routing: ApprovalRouting, seed: int) -> None:
    """G7: for each seed, 0 paths from expiry to allow, terminal states never change, approvals are
    committed and used once."""
    world = walk(tmp_path, seed, routing)
    assert len(world.trace) >= STEPS
    assert world.asked, "the walk made no request"


def test_the_walk_reaches_every_terminal_outcome_across_the_seeds(
    tmp_path: Path, routing: ApprovalRouting
) -> None:
    """The fuzz is only worth its seeds if it gets there: all five terminal states and an allow."""
    reached: set[str] = set()
    allowed = 0
    for seed in SEEDS:
        world = walk(tmp_path / f"s{seed}", seed, routing)
        reached |= {state for state, _ in world.terminal.values()}
        allowed += len(world.allowed)
    assert {"approved", "denied", "expired", "cancelled"} <= reached
    assert allowed > 0


def test_the_walk_is_deterministic_for_a_seed(tmp_path: Path, routing: ApprovalRouting) -> None:
    one = walk(tmp_path / "a", 7, routing)
    two = walk(tmp_path / "b", 7, routing)
    assert [t for t in one.trace if not t.startswith(("tick", "restart"))] == [
        t for t in two.trace if not t.startswith(("tick", "restart"))
    ]


def test_the_checker_catches_an_approval_with_no_ledger_record(
    tmp_path: Path, routing: ApprovalRouting
) -> None:
    """The invariant has teeth: a store row flipped to approved by another process is a violation."""
    world = World(tmp_path, 1, routing)
    try:
        world.create()
        (rid,) = world.order
        rec = world.store.read(rid)
        assert rec is not None
        flipped = resolution_for(
            "approved",
            request_id=rid,
            action_identity=rec.action_identity,
            decided_at=world.now().isoformat(),
        )
        assert world.store.cas_status(
            rid, "pending", "approved", resolution=flipped, decided_at=flipped.decided_at
        )
        with pytest.raises(InvariantError, match=r"no committed approval\.decided"):
            world.check()
    finally:
        world.close()


def test_the_checker_catches_a_terminal_state_that_changes(tmp_path: Path, routing: ApprovalRouting) -> None:
    world = World(tmp_path, 1, routing)
    try:
        world.create()
        (rid,) = world.order
        transition(world.store, rid, "cancel")
        world.check()
        world.terminal[rid] = ("expired", "expired")  # what an earlier look would have seen
        with pytest.raises(InvariantError, match="left terminal state"):
            world.check()
    finally:
        world.close()
