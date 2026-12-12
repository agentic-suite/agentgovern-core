"""6.21 The escalation ladder (AP-42, J4, K21; design/approve.md §15, §10, §12.1, §17).

The 3 a.m. fixture runs on ``FakeClock`` with one ``MemoryChannel`` per ladder tier: tier 1 stays silent,
tier 2 is asked at ``escalate_at``, tier 1's claim is revoked, and then either tier 2 answers or the request
expires at the original deadline. No run ends ``pending``.

``LadderStore`` is the real SQLite store, which carries ``advance_tier`` (approve/store/sqlite.py).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from agentgovern import layout
from agentgovern.approve import escalation
from agentgovern.approve.bus import Bus, Job, consume_once, new_job
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.card import format_text, render
from agentgovern.approve.contract import ApprovalRecord, State
from agentgovern.approve.escalation import (
    ESCALATED_TYPE,
    RECOVERED,
    Escalated,
    escalate,
    escalate_at_for,
    ladder_preview,
    make_escalate_hook,
    reachable_tiers,
    roster_version,
    shows_exact_time_left,
    terminal_only_ladders,
    tier_starts,
)
from agentgovern.approve.lifecycle import DECIDED_TYPE
from agentgovern.approve.scheduler import Scheduler
from agentgovern.approve.store import Claim, Event
from agentgovern.approve.store.sqlite import SqliteApprovalStore
from agentgovern.clock import FakeClock, TimeGuard
from agentgovern.config import ApprovalRouting, ClassRouting, Tier, approval_routing
from agentgovern.doctor import CHECKS, DoctorContext, build_context, check_approval_ladder, run_checks
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import START, Env, make_answer, make_request, open_ledger

pytestmark = pytest.mark.req("AP-42", "J4", "K21")

ON_CALL = "carol"
USER = """
[approval.roster.buddy]
members = ["alice", "bob"]

[approval.roster.oncall]
members = ["carol"]

[approval.class.irreversible]
ttl = 300
roster = "buddy"
channels = ["terminal"]

[[approval.class.irreversible.ladder]]
delay = 120
roster = "oncall"
channels = ["terminal"]
"""
USER3 = (
    USER
    + """
[approval.roster.exec]
members = ["dana"]

[[approval.class.irreversible.ladder]]
delay = 240
roster = "exec"
channels = ["terminal"]
"""
)
TERMINAL = MappingProxyType({"terminal": True})


# ---------------------------------------------------------------- the store, plus the one new method


# The store's own ``advance_tier`` (approve/store/sqlite.py) is what escalation uses.
LadderStore = SqliteApprovalStore


def make_env(tmp_path: Path, clock: FakeClock | None = None) -> Env:
    root = tmp_path / "store"
    layout.ensure_store(root)
    clk = clock if clock is not None else FakeClock(START)
    guard = TimeGuard(clk)
    ledger = open_ledger(root, guard)
    return Env(root, clk, guard, ledger, LadderStore(root, ledger, guard))


def routing(tmp_path: Path, user: str = USER, project: str | None = None) -> ApprovalRouting:
    user_dir = tmp_path / "user"
    user_dir.mkdir(exist_ok=True)
    (user_dir / "config.toml").write_text(user, encoding="utf-8")
    proj = None
    if project is not None:
        proj = tmp_path / "project.toml"
        proj.write_text(project, encoding="utf-8")
    return approval_routing(system=None, user_dir=user_dir, project=proj, env={})


# ---------------------------------------------------------------- a channel per tier


@dataclass
class MemoryChannel:
    """A fake answering channel for one ladder tier. It records what it was asked and holds its claim."""

    env: Env
    tiers: Sequence[Tier]
    asked: list[str] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)
    claim: Claim | None = None

    def present(self, job: Job) -> None:
        record = self.env.store.get(job.request_id)
        assert record is not None
        self.asked.append(job.request_id)
        self.claim = self.env.store.issue_claim(job.request_id, job.channel, job.tier)
        card = render(
            record,
            now=self.env.store.now(),
            can_answer=True,
            exact_time_left=shows_exact_time_left(record, self.tiers),
        )
        self.cards.append(format_text(card))


class Scene:
    """One request on a ladder, a bus, a channel per tier and a scheduler stand-in."""

    def __init__(self, tmp_path: Path, user: str = USER, *, deadline_s: int = 300) -> None:
        self.tmp_path = tmp_path
        self.env = make_env(tmp_path)
        self.routing = routing(tmp_path, user)
        self.klass: ClassRouting = self.routing.classes["irreversible"]
        self.tiers = self.klass.tiers
        self.lost: list[tuple[str, str, str]] = []
        self.bus: Bus = InProcBus(self.env.clock, self.on_loss)
        self.channels = {t.number: MemoryChannel(self.env, self.tiers) for t in self.tiers}
        expires = START + timedelta(seconds=deadline_s)
        first = escalate_at_for(START, expires, self.tiers)
        record = self.env.store.create_or_get_by_identity(
            make_request(expires_at=expires.isoformat()), escalate_at=first
        )
        self.rid = record.request_id
        self.expires_at = expires.isoformat()
        first_job = new_job(self.env.clock, kind="deliver", request_id=self.rid, tier=1, channel="terminal")
        self.bus.publish(first_job)
        self.drain()

    def on_loss(self, kind: str, request_id: str, cause: str) -> None:
        self.lost.append((kind, request_id, cause))

    def restart(self) -> None:
        """Stop the process and start it again over the same files: a new store, a new bus, the same clock."""
        self.env.close()
        self.env = make_env(self.tmp_path, self.env.clock)
        self.bus = InProcBus(self.env.clock, self.on_loss)
        for channel in self.channels.values():
            channel.env = self.env

    @property
    def store(self) -> LadderStore:
        store = self.env.store
        assert isinstance(store, LadderStore)
        return store

    def record(self) -> ApprovalRecord:
        got = self.store.read(self.rid)
        assert got is not None
        return got

    def handle(self, job: Job) -> None:
        """A bus consumer: a deliver job reaches the channel of its tier; a warn job needs no claim here."""
        if job.kind == "deliver":
            self.channels[job.tier].present(job)

    def drain(self) -> None:
        def state_of(rid: str) -> str | None:
            got = self.store.read(rid)
            return None if got is None else got.state.value

        def tier_of(rid: str) -> int | None:
            got = self.store.read(rid)
            return None if got is None else got.tier

        results = consume_once(
            self.bus,
            self.handle,
            state_of=state_of,
            already_delivered=lambda _key: False,
            on_loss=self.on_loss,
            tier_of=tier_of,
        )
        assert all(r.status in ("handled", "noop") for r in results)

    def at(self, seconds: float) -> None:
        """Move the fake clock to ``seconds`` after creation."""
        now = self.env.clock.now()
        target = START + timedelta(seconds=seconds)
        assert target >= now
        self.env.clock.advance(target - now)

    def escalate(
        self,
        request_id: str,
        *,
        marker: escalation.Marker | None = None,
        channels: Mapping[str, bool] = TERMINAL,
    ) -> Escalated | None:
        return escalate(
            self.store, self.bus, self.env.clock, self.klass, request_id, channels=channels, marker=marker
        )

    def tick(self, *, marker: str | None = None) -> list[Escalated]:
        """One pass of the real :class:`Scheduler` with the ladder's hook; the tier moves it made, in order.

        ``marker=RECOVERED`` is the first pass after a start (``recover``). The jobs it queued are consumed.
        """
        moves: list[Escalated] = []
        hook = make_escalate_hook(
            self.store, self.bus, self.env.clock, self.routing, on_escalated=moves.append
        )
        scheduler = Scheduler(self.store, self.bus, self.routing, self.env.guard, escalate=hook)
        if marker == RECOVERED:
            scheduler.recover()
        else:
            scheduler.tick()
        self.drain()
        return moves

    def answer(self, claim: Claim, principal: str, value: str = "approve") -> None:
        """The answer commit of §8.4, with the claim consumed first (the pipeline's step 6)."""
        result = self.store.consume_claim(claim.claim_id, claim.secret)
        assert result.ok
        record = self.record()
        answer = make_answer(
            claim_id=claim.claim_id,
            principal=principal,
            value=value,
            tier=claim.tier,
            channel=claim.channel,
            at=self.store.now().isoformat(),
        )
        key = (DECIDED_TYPE, "ans_0000000000000001")
        with self.env.ledger.transaction(self.store, key=key) as tx:
            tx.stage(self.rid, answer, key)
            tx.append(
                DECIDED_TYPE,
                {"request_id": self.rid, "answer_id": key[1], "value": value},
                ctx=record.ctx.model_dump(mode="json"),
            )

    def escalated_events(self) -> list[dict[str, Any]]:
        return [r["payload"] for r in self.env.records() if r["type"] == ESCALATED_TYPE]

    def close(self) -> None:
        self.env.close()


@pytest.fixture
def scene(tmp_path: Path) -> Iterator[Scene]:
    s = Scene(tmp_path)
    yield s
    s.close()


def claim_of(channel: MemoryChannel) -> Claim:
    assert channel.claim is not None
    return channel.claim


# ---------------------------------------------------------------- the 3 a.m. fixture (J4)


def test_tier_1_is_asked_at_creation_and_tier_2_is_not(scene: Scene) -> None:
    assert scene.channels[1].asked == [scene.rid]
    assert scene.channels[2].asked == []
    assert scene.record().tier == 1
    assert scene.record().escalate_at == (START + timedelta(seconds=120)).isoformat()


def test_nothing_happens_before_escalate_at(scene: Scene) -> None:
    scene.at(119)
    assert scene.tick() == []
    assert scene.record().tier == 1
    assert scene.channels[2].asked == []
    assert scene.escalated_events() == []


def test_3am_tier_2_is_asked_tier_1_claim_is_revoked_and_tier_2_answers(scene: Scene) -> None:
    old = claim_of(scene.channels[1])
    assert scene.store.check_claim(old.claim_id, old.secret).ok
    scene.at(120)
    (moved,) = scene.tick()
    assert (moved.from_tier, moved.to_tier) == (1, 2)
    assert moved.revoked_claim_ids == (old.claim_id,)
    assert [(j.kind, j.tier, j.channel) for j in moved.jobs] == [("deliver", 2, "terminal")]
    # tier 2 was asked, and tier 1's claim no longer answers (an answer with it fails step 2)
    assert scene.channels[2].asked == [scene.rid]
    assert scene.store.check_claim(old.claim_id, old.secret).status == "revoked"
    assert scene.store.consume_claim(old.claim_id, old.secret).status == "revoked"
    new = claim_of(scene.channels[2])
    assert new.tier == 2
    assert scene.store.check_claim(new.claim_id, new.secret).ok
    # who is asked changed; the outcome and the deadline did not
    record = scene.record()
    assert (record.state, record.tier, record.expires_at) == (State.PENDING, 2, scene.expires_at)
    assert record.resolution is None
    # tier 2 answers
    scene.answer(new, ON_CALL)
    done = scene.record()
    assert done.state is State.APPROVED
    assert done.resolution is not None
    assert done.resolution.answered_by == ON_CALL
    assert done.expires_at == scene.expires_at


def test_3am_nobody_answers_and_the_request_expires_at_the_original_deadline(scene: Scene) -> None:
    scene.at(120)
    scene.tick()
    new = claim_of(scene.channels[2])
    scene.at(299)
    assert scene.tick() == []
    assert scene.record().state is State.PENDING
    scene.at(300)
    scene.tick()
    record = scene.record()
    assert record.state is State.EXPIRED
    assert record.expires_at == scene.expires_at
    assert record.resolution is not None
    assert record.resolution.reason_code == "human_approval_timeout"
    assert not scene.store.check_claim(new.claim_id, new.secret).ok
    assert len(scene.escalated_events()) == 1


@pytest.mark.parametrize("ending", ["approve", "deny", "silence"])
def test_no_run_ends_pending(tmp_path: Path, ending: str) -> None:
    s = Scene(tmp_path)
    try:
        s.at(120)
        s.tick()
        if ending == "silence":
            s.at(300)
            s.tick()
        else:
            s.answer(claim_of(s.channels[2]), ON_CALL, value=ending)
        assert s.record().state in {State.APPROVED, State.DENIED, State.EXPIRED}
        assert s.record().expires_at == s.expires_at
    finally:
        s.close()


def test_the_escalation_event_names_the_tiers_the_revoked_claims_and_the_roster_version(scene: Scene) -> None:
    old = claim_of(scene.channels[1])
    scene.at(120)
    scene.tick()
    (payload,) = scene.escalated_events()
    assert payload == {
        "request_id": scene.rid,
        "from_tier": 1,
        "to_tier": 2,
        "revoked_claim_ids": [old.claim_id],
        "roster_version": roster_version(scene.tiers[1]),
    }
    assert "marker" not in payload


def test_a_second_tick_does_not_escalate_again(scene: Scene) -> None:
    scene.at(120)
    assert len(scene.tick()) == 1
    assert scene.tick() == []
    scene.at(200)
    assert scene.tick() == []
    assert len(scene.escalated_events()) == 1
    assert scene.channels[2].asked == [scene.rid]


def test_two_callers_at_once_escalate_once(scene: Scene) -> None:
    scene.at(120)
    results: list[Escalated | None] = [None] * 4
    gate = threading.Barrier(4)

    def run(i: int) -> None:
        gate.wait()
        results[i] = scene.escalate(scene.rid)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(r is not None for r in results) == 1
    assert len(scene.escalated_events()) == 1
    assert scene.record().tier == 2


def test_the_store_move_is_a_compare_and_set_on_the_tier(scene: Scene) -> None:
    def build(_ids: Sequence[str]) -> Event:
        return Event(ESCALATED_TYPE, {}, None)

    assert scene.store.advance_tier(scene.rid, from_tier=2, to_tier=3, escalate_at=None, event=build) is None
    assert scene.record().tier == 1


# ---------------------------------------------------------------- a crash around the move (AP-5, AP-42)


class Crash(BaseException):  # a process dying, not an error anyone handles
    """Stands for the process dying at one line: nothing the scheduler does can catch it."""


def crash_once(target: Any, name: str) -> None:
    """Make ``target.name`` raise :class:`Crash` the first time it is called, and work after that."""
    real = getattr(target, name)
    state = {"armed": True}

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if state["armed"]:
            state["armed"] = False
            raise Crash
        return real(*args, **kwargs)

    setattr(target, name, wrapper)


def test_a_crash_before_the_move_does_not_lose_the_escalation(scene: Scene) -> None:
    """The timer is marked fired only after the hook, so a crash before the move leaves it due."""
    scene.at(120)
    crash_once(scene.store, "advance_tier")
    with pytest.raises(Crash):
        scene.tick()
    assert scene.record().tier == 1  # the crash came before the move
    scene.restart()
    (moved,) = scene.tick(marker=RECOVERED)  # the first pass after the restart
    assert (moved.from_tier, moved.to_tier) == (1, 2)
    assert scene.tick() == []
    assert len(scene.escalated_events()) == 1
    assert scene.channels[2].asked == [scene.rid]


def test_a_crash_after_the_move_before_the_mark_escalates_exactly_once(tmp_path: Path) -> None:
    """The move rewrote the timer, so the late mark has nothing to mark and the next tier's timer survives."""
    s = Scene(tmp_path, USER3)
    try:
        s.at(120)
        crash_once(s.store, "mark_fired")
        with pytest.raises(Crash):
            s.tick()
        assert s.record().tier == 2  # the crash came after the move
        s.restart()
        assert s.tick(marker=RECOVERED) == []  # nothing is due: tier 3 starts at 240 s
        assert len(s.escalated_events()) == 1
        s.at(240)
        (moved,) = s.tick()
        assert (moved.from_tier, moved.to_tier) == (2, 3)
        assert len(s.escalated_events()) == 2
        assert s.channels[3].asked == [s.rid]  # tier 2's job died with the old bus (§17.3 rebuilds it)
    finally:
        s.close()


def test_a_hook_that_fails_leaves_the_timer_due_and_the_next_pass_escalates(scene: Scene) -> None:
    scene.at(120)
    real = scene.store.advance_tier
    calls: list[int] = []

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise OSError("the store is busy")
        return real(*args, **kwargs)

    scene.store.advance_tier = flaky  # type: ignore[method-assign]
    hook = make_escalate_hook(scene.store, scene.bus, scene.env.clock, scene.routing)
    scheduler = Scheduler(scene.store, scene.bus, scene.routing, scene.env.guard, escalate=hook)
    first = scheduler.tick()
    assert first.escalated == ()
    assert first.failed == (scene.rid,)
    assert scene.record().tier == 1
    assert scheduler.tick().escalated == (scene.rid,)
    assert scene.record().tier == 2
    assert len(scene.escalated_events()) == 1


# ---------------------------------------------------------------- the outcome and the deadline do not move


def test_escalating_leaves_the_state_the_resolution_and_the_deadline_alone(scene: Scene) -> None:
    before = scene.record()
    scene.at(120)
    scene.tick()
    after = scene.record()
    assert (after.state, after.resolution, after.expires_at, after.created_at) == (
        before.state,
        before.resolution,
        before.expires_at,
        before.created_at,
    )


def test_a_request_past_its_deadline_is_not_escalated(scene: Scene) -> None:
    scene.at(300)  # the scheduler was late: expiry wins over escalation
    assert scene.escalate(scene.rid) is None
    assert scene.record().tier == 1
    assert scene.channels[2].asked == []


def test_a_resolved_request_is_not_escalated(scene: Scene) -> None:
    scene.at(60)
    scene.answer(claim_of(scene.channels[1]), "alice", value="deny")
    scene.at(120)
    assert scene.tick() == []
    assert scene.record().state is State.DENIED
    assert scene.record().tier == 1


def test_an_unknown_request_is_not_escalated(scene: Scene) -> None:
    assert scene.escalate("req_00000000deadbeef") is None


def test_no_delivery_job_is_queued_when_no_channel_of_the_tier_is_enabled(scene: Scene) -> None:
    scene.at(120)
    got = scene.escalate(scene.rid, channels=MappingProxyType({"terminal": False}))
    assert got is not None
    assert got.jobs == ()
    assert list(scene.bus.consume()) == []
    assert scene.record().tier == 2  # who is asked moved; delivery is a doctor finding, not a block


# ---------------------------------------------------------------- restart (AP-5)


def test_after_a_restart_the_overdue_escalation_fires_once_with_the_marker(tmp_path: Path) -> None:
    s = Scene(tmp_path)
    s.at(100)
    try:
        s.env.clock.advance(timedelta(seconds=80))  # the process is down; it starts again past 120 s
        s.restart()
        (moved,) = s.tick(marker=RECOVERED)
        assert moved.to_tier == 2
        (payload,) = s.escalated_events()
        assert payload["marker"] == RECOVERED
        assert s.tick(marker=RECOVERED) == []
        assert len(s.escalated_events()) == 1
        assert s.record().expires_at == s.expires_at
    finally:
        s.close()


def test_several_overdue_tiers_are_moved_through_one_at_a_time(tmp_path: Path) -> None:
    s = Scene(tmp_path, USER3)
    try:
        s.at(250)  # tiers 2 (120 s) and 3 (240 s) are both overdue
        first = s.tick(marker=RECOVERED)
        assert [(e.from_tier, e.to_tier) for e in first] == [(1, 2)]
        second = s.tick(marker=RECOVERED)
        assert [(e.from_tier, e.to_tier) for e in second] == [(2, 3)]
        assert [(p["from_tier"], p["to_tier"], p["marker"]) for p in s.escalated_events()] == [
            (1, 2, RECOVERED),
            (2, 3, RECOVERED),
        ]
        assert s.record().tier == 3
    finally:
        s.close()


# ---------------------------------------------------------------- three tiers, and the last tier's card


def test_a_three_tier_ladder_moves_in_turn_and_each_move_revokes_the_one_before(tmp_path: Path) -> None:
    s = Scene(tmp_path, USER3)
    try:
        assert s.record().escalate_at == (START + timedelta(seconds=120)).isoformat()
        s.at(120)
        (one,) = s.tick()
        assert one.next_escalate_at == (START + timedelta(seconds=240)).isoformat()
        assert s.record().escalate_at == one.next_escalate_at
        two = claim_of(s.channels[2])
        s.at(240)
        (moved,) = s.tick()
        assert (moved.from_tier, moved.to_tier, moved.revoked_claim_ids) == (2, 3, (two.claim_id,))
        assert moved.next_escalate_at is None
        assert s.store.check_claim(two.claim_id, two.secret).status == "revoked"
        three = claim_of(s.channels[3])
        assert s.store.check_claim(three.claim_id, three.secret).ok
        assert s.record().escalate_at is None
        s.at(299)
        assert s.tick() == []
        s.at(300)
        s.tick()
        assert s.record().state is State.EXPIRED
    finally:
        s.close()


def test_only_the_last_tier_shows_the_exact_time_left(tmp_path: Path) -> None:
    s = Scene(tmp_path, USER3)
    try:
        assert "time left: 5m 00s" in s.channels[1].cards[0]
        s.at(120)
        s.tick()
        assert "time left: 3m 00s" in s.channels[2].cards[0]  # tier 2 of 3 is not the last
        s.at(250)
        s.tick()
        assert "time left: 50 s" in s.channels[3].cards[0]  # the last tier: exact seconds
        assert "time left: 0m 50s" not in s.channels[3].cards[0]
    finally:
        s.close()


def test_the_card_helper_follows_the_tier_the_request_is_on(scene: Scene) -> None:
    assert not shows_exact_time_left(scene.record(), scene.tiers)
    scene.at(120)
    scene.tick()
    assert shows_exact_time_left(scene.record(), scene.tiers)
    assert "time left: 180 s" in scene.channels[2].cards[0]


# ---------------------------------------------------------------- a shortened deadline drops tiers (§15.4)


def test_a_deadline_before_the_first_escalate_at_never_reaches_tier_2(tmp_path: Path) -> None:
    s = Scene(tmp_path, deadline_s=100)
    try:
        assert s.record().escalate_at is None  # tier 2 would start at 120 s, after the 100 s deadline
        s.at(99)
        assert s.tick() == []
        assert not shows_exact_time_left(s.record(), s.tiers)
        s.at(100)
        s.tick()
        assert s.record().state is State.EXPIRED
        assert s.channels[2].asked == []
        assert s.escalated_events() == []
        assert s.escalate(s.rid) is None  # even a stray call changes nothing
    finally:
        s.close()


def test_a_deadline_at_exactly_a_tiers_start_drops_that_tier(tmp_path: Path) -> None:
    s = Scene(tmp_path, deadline_s=120)
    try:
        assert s.record().escalate_at is None
        s.at(120)
        s.tick()
        assert s.record().state is State.EXPIRED
        assert s.escalated_events() == []
    finally:
        s.close()


def test_a_shortened_deadline_drops_the_later_tier_and_the_last_reached_tier_shows_the_time_left(
    tmp_path: Path,
) -> None:
    s = Scene(tmp_path, USER3, deadline_s=200)  # tier 2 at 120 s is reached, tier 3 at 240 s is not
    try:
        assert reachable_tiers(START, s.expires_at, s.tiers) == 2
        s.at(120)
        (moved,) = s.tick()
        assert moved.next_escalate_at is None
        assert shows_exact_time_left(s.record(), s.tiers)  # tier 2 is the last this request can reach
        assert "time left: 80 s" in s.channels[2].cards[0]
        s.at(200)
        s.tick()
        assert s.record().state is State.EXPIRED
        assert s.channels[3].asked == []
        assert [(p["from_tier"], p["to_tier"]) for p in s.escalated_events()] == [(1, 2)]
    finally:
        s.close()


def test_a_dropped_tier_timer_that_is_still_stored_is_retired(tmp_path: Path) -> None:
    s = Scene(tmp_path, deadline_s=100)
    try:
        # intake gave the request an escalate_at that the deadline makes unreachable (a stale row)
        stale = make_request("stale", expires_at=(START + timedelta(seconds=100)).isoformat())
        at_120 = (START + timedelta(seconds=120)).isoformat()
        rec = s.store.create_or_get_by_identity(stale, escalate_at=at_120)
        s.at(60)
        assert s.escalate(rec.request_id) is None
        s.at(120)  # the timer was retired, so it is not listed as due even though its instant has passed
        assert s.store.due(s.store.now(), frozenset({"escalate"})) == []
    finally:
        s.close()


# ---------------------------------------------------------------- when each tier starts


def test_tier_starts_run_from_creation_and_keep_only_tiers_before_the_deadline(tmp_path: Path) -> None:
    tiers = routing(tmp_path, USER3).classes["irreversible"].tiers
    end = START + timedelta(seconds=300)
    assert [(t.tier, (t.at - START).total_seconds()) for t in tier_starts(START, end, tiers)] == [
        (2, 120),
        (3, 240),
    ]
    assert [t.tier for t in tier_starts(START, START + timedelta(seconds=200), tiers)] == [2]
    assert tier_starts(START, START + timedelta(seconds=120), tiers) == ()  # at, not before


def test_escalate_at_is_the_start_of_the_next_reachable_tier(tmp_path: Path) -> None:
    tiers = routing(tmp_path, USER3).classes["irreversible"].tiers
    end = START + timedelta(seconds=300)

    def at(seconds: int) -> str:
        return (START + timedelta(seconds=seconds)).isoformat()

    assert escalate_at_for(START, end, tiers) == at(120)
    assert escalate_at_for(START, end.isoformat(), tiers, after_tier=2) == at(240)
    assert escalate_at_for(START.isoformat(), end, tiers, after_tier=3) is None
    assert escalate_at_for(START, START + timedelta(seconds=100), tiers) is None


def test_a_naive_instant_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        tier_starts(datetime(2030, 1, 1), START, ())


def test_the_roster_version_changes_with_the_roster(tmp_path: Path) -> None:
    tiers = routing(tmp_path).classes["irreversible"].tiers
    assert roster_version(tiers[1]) == roster_version(replace(tiers[1]))
    assert roster_version(tiers[1]) != roster_version(tiers[0])
    assert roster_version(tiers[1]) != roster_version(replace(tiers[1], members=("carol", "erin")))
    assert roster_version(replace(tiers[0], members=("bob", "alice"))) == roster_version(tiers[0])
    assert roster_version(tiers[1]).startswith("sha256:")


# ---------------------------------------------------------------- ladder validation (K21)


def test_a_valid_ladder_passes(tmp_path: Path) -> None:
    routing(tmp_path, USER3).validate("irreversible")


@pytest.mark.parametrize("delays", [(0,), (120, 120), (240, 120)])
def test_delays_that_are_not_positive_and_strictly_increasing_are_refused(
    tmp_path: Path, delays: tuple[int, ...]
) -> None:
    tiers = "".join(
        f'[[approval.class.irreversible.ladder]]\ndelay = {d}\nroster = "oncall"\n' for d in delays
    )
    head = '[approval.roster.oncall]\nmembers = ["carol"]\n[approval.class.irreversible]\nttl = 300\n'
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, head + tiers)
    assert info.value.reason == "config_invalid"


def test_a_tier_with_an_empty_roster_is_refused(tmp_path: Path) -> None:
    user = USER + "\n[approval.roster.nobody]\nmembers = []\n"
    user = user.replace('delay = 120\nroster = "oncall"', 'delay = 120\nroster = "nobody"')
    with pytest.raises(AgentgovernError, match="roster member"):
        routing(tmp_path, user).validate("irreversible")


def test_a_ladder_that_names_no_roster_is_refused(tmp_path: Path) -> None:
    user = USER.replace('roster = "oncall"\n', "")
    with pytest.raises(AgentgovernError):
        routing(tmp_path, user)


def test_a_tier_with_no_enabled_answering_channel_is_refused(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError) as info:
        routing(tmp_path, USER + "\n[channels.terminal]\nenabled = false\n").validate("irreversible")
    assert info.value.reason == "channel_not_configured"


def test_the_last_tier_must_start_before_the_class_deadline(tmp_path: Path) -> None:
    with pytest.raises(AgentgovernError, match="300"):
        routing(tmp_path, USER.replace("delay = 120", "delay = 300")).validate("irreversible")


def test_a_project_file_cannot_add_a_tier(tmp_path: Path) -> None:
    project = '[[approval.class.irreversible.ladder]]\ndelay = 30\nroster = "oncall"\n'
    view = routing(tmp_path, USER, project=project)
    assert [t.delay_s for t in view.classes["irreversible"].tiers] == [0, 120]


# ---------------------------------------------------------------- doctor: the ladder preview (K21, Q14 (b))


def doctor_ctx(tmp_path: Path, user: str | None) -> DoctorContext:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    store = tmp_path / "store"
    store.mkdir(mode=0o700, exist_ok=True)
    if user is not None:
        (store / "config.toml").write_text(user, encoding="utf-8")
    env = {"AGENTGOVERN_HOME": str(store), "XDG_RUNTIME_DIR": str(tmp_path / "run")}
    return build_context(env=env, cwd=tmp_path, home=home, clock=FakeClock(), system=None)


def test_doctor_runs_the_ladder_check() -> None:
    assert "approve.ladder" in [c.id for c in CHECKS]


def test_doctor_with_no_ladder_says_so(tmp_path: Path) -> None:
    status, detail, _fix = check_approval_ladder(doctor_ctx(tmp_path, None))
    assert status == "ok"
    assert "no approval class has an escalation ladder" in detail


def test_doctor_previews_who_what_channel_what_delay_and_what_deadline(tmp_path: Path) -> None:
    status, detail, fix = check_approval_ladder(doctor_ctx(tmp_path, USER))
    assert "irreversible: tier 1 buddy (alice, bob) via terminal at 0 s" in detail
    assert "tier 2 oncall (carol) via terminal at 120 s" in detail
    assert "deadline 300 s, never extended" in detail
    assert (status, fix is not None) == ("warn", True)


def test_doctor_warns_that_every_tier_reaches_the_same_terminal(tmp_path: Path) -> None:
    status, detail, fix = check_approval_ladder(doctor_ctx(tmp_path, USER3))
    assert status == "warn"  # Q14 (b): the ladder is accepted and built; the warning is honest about it
    assert "every tier of irreversible reaches the same terminal" in detail
    assert fix is not None
    assert "second answering channel" in fix


def test_doctor_does_not_warn_when_the_tiers_reach_different_channels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tier_2 = 'roster = "oncall"\nchannels = ["terminal"]'
    user = USER.replace(tier_2, tier_2.replace("terminal", "chat"))
    view = routing(tmp_path, user)
    view = replace(view, channels=MappingProxyType({"terminal": True, "chat": True}))
    assert terminal_only_ladders(view) == ["irreversible"]  # only one channel can answer today
    monkeypatch.setattr(escalation, "ANSWERING_CHANNELS", frozenset({"terminal", "chat"}))
    assert terminal_only_ladders(view) == []
    assert "tier 2 oncall (carol) via chat at 120 s" in ladder_preview(view)[0]


def test_doctor_fails_a_ladder_that_cannot_finish_inside_the_deadline(tmp_path: Path) -> None:
    ctx = doctor_ctx(tmp_path, USER.replace("delay = 120", "delay = 300"))
    status, detail, fix = check_approval_ladder(ctx)
    assert status == "fail"
    assert "300" in detail
    assert fix is not None


def test_doctor_fails_a_ladder_with_an_undefined_roster(tmp_path: Path) -> None:
    ctx = doctor_ctx(tmp_path, USER.replace('"oncall"\nchannels', '"ghost"\nchannels'))
    status, detail, _fix = check_approval_ladder(ctx)
    assert status == "fail"
    assert "ghost" in detail


def test_doctor_skips_the_preview_when_the_config_does_not_load(tmp_path: Path) -> None:
    status, detail, _fix = check_approval_ladder(doctor_ctx(tmp_path, "[approval\n"))
    assert status == "warn"
    assert "config does not load" in detail


def test_doctor_reads_the_trusted_layers_only(tmp_path: Path) -> None:
    ctx = doctor_ctx(tmp_path, None)
    project = tmp_path / ".agentgovern"
    project.mkdir(mode=0o700)
    (project / "config.toml").write_text(USER3, encoding="utf-8")
    status, detail, _fix = check_approval_ladder(ctx)
    assert status == "ok"  # a project file cannot add a roster, a tier or a channel (Q7)
    assert "no approval class has an escalation ladder" in detail


def test_the_check_is_registered_and_runs_through_doctor(tmp_path: Path) -> None:
    only = [c for c in CHECKS if c.id == "approve.ladder"]
    (res,) = run_checks(doctor_ctx(tmp_path, USER3), only)
    assert (res.id, res.status) == ("approve.ladder", "warn")


def test_doctor_shows_that_the_default_roster_is_in_use(tmp_path: Path) -> None:
    """Owner decision 2026-12-10: with no roster configured, the store owner answers (AP-79)."""
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415
    from agentgovern.doctor import check_approval_roster  # noqa: PLC0415

    status, detail, fix = check_approval_roster(doctor_ctx(tmp_path, None))
    assert status == "ok"
    assert f"default roster: the store owner `{principal_name(os.getuid())}`" in detail
    assert "irreversible" in detail
    assert fix is not None
    assert "approval.roster" in fix


def test_doctor_names_only_the_classes_that_use_the_default(tmp_path: Path) -> None:
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415
    from agentgovern.doctor import check_approval_roster  # noqa: PLC0415

    me = principal_name(os.getuid())  # a roster of anyone else is a warning in 0.1.0 (AP-79)
    user = f'[approval.roster.buddy]\nmembers = ["{me}"]\n[approval.class.irreversible]\nroster = "buddy"\n'
    status, detail, _fix = check_approval_roster(doctor_ctx(tmp_path, user))
    assert status == "ok"
    assert "irreversible" not in detail
    assert "bulk" in detail


def test_doctor_says_so_when_every_class_has_a_configured_roster(tmp_path: Path) -> None:
    from agentgovern.approve.channels.terminal import principal_name  # noqa: PLC0415
    from agentgovern.doctor import check_approval_roster  # noqa: PLC0415

    me = principal_name(os.getuid())  # a roster of anyone else is a warning in 0.1.0 (AP-79)
    user = "".join(f'[approval.class.{name}]\nroster = "buddy"\n' for name in routing(tmp_path, USER).classes)
    status, detail, fix = check_approval_roster(
        doctor_ctx(tmp_path, f'[approval.roster.buddy]\nmembers = ["{me}"]\n' + user)
    )
    assert (status, fix) == ("ok", None)
    assert "every approval class names a configured roster" in detail


def test_doctor_skips_the_roster_check_when_the_config_does_not_load(tmp_path: Path) -> None:
    from agentgovern.doctor import check_approval_roster  # noqa: PLC0415

    status, detail, _fix = check_approval_roster(doctor_ctx(tmp_path, "[approval\n"))
    assert status == "warn"
    assert "config does not load" in detail
