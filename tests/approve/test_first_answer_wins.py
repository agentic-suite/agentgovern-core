"""6.14 First answer wins, the roster at answer time, self-review and the quorum of 2 (AP-23, AP-24, D-51;
design/approve.md §7.4, §8.4, §12.4, §12.5, Q2 (a), Q24 (a)).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.answer import AnswerPipeline, AnswerResult, ConfigRoster
from agentgovern.approve.contract import Quorum, State
from agentgovern.approve.lifecycle import quorum_for
from agentgovern.config import approval_routing
from tests.approve.answer_support import LATE_TYPE, Rig, StaticRoster, open_rig, terminal
from tests.approve.store.test_sqlite_store import race

pytestmark = pytest.mark.req("AP-23", "AP-24", "D-51")

THREADS = 8


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    r = open_rig(tmp_path)
    yield r
    r.env.close()


def crowd(count: int = THREADS) -> tuple[str, ...]:
    return tuple(f"p{i}" for i in range(count))


# ---------------------------------------------------------------- compare-and-set: one winner (AP-23)


def test_concurrent_answers_have_one_winner_and_the_rest_are_late(tmp_path: Path) -> None:
    """The acceptance fixture: N approvers answer at once; exactly one ``approval.decided``."""
    people = crowd()
    rig = open_rig(tmp_path, roster=StaticRoster(default=people))
    try:
        record = rig.request()
        claims = [rig.claim(record) for _ in people]

        def answer(i: int) -> AnswerResult:
            value = "approve" if i % 2 == 0 else "deny"
            return rig.pipeline.answer(rig.answer(record, claims[i], value), terminal(people[i]))

        results = race(answer)
        assert all(isinstance(r, AnswerResult) for r in results), results
        winners = [i for i, r in enumerate(results) if r.accepted]
        assert len(winners) == 1
        first = winners[0]
        assert [r.status for i, r in enumerate(results) if i != first] == ["late"] * (THREADS - 1)

        got = rig.store.read(record.request_id)
        assert got is not None
        assert got.state is (State.APPROVED if first % 2 == 0 else State.DENIED)
        assert [a.principal for a in got.answers] == [people[first]]
        assert len(rig.decided()) == 1
        assert len(rig.of_type(LATE_TYPE)) == THREADS - 1
        assert len(rig.rejections()) == THREADS - 1
        for i, r in enumerate(results):
            if i != first:  # AP-23: the loser is told who won and when
                assert r.winner == people[first]
                assert r.decided_at == got.decided_at
        assert sum(1 for c in rig.approval_state()["claims"] if c[1] is not None) == 1
        assert rig.approval_state()["answers"][0][5] == "committed"
    finally:
        rig.env.close()


def test_the_loser_is_told_who_answered_and_when(rig: Rig) -> None:
    record = rig.request()
    mine, theirs = rig.claim(record), rig.claim(record)
    assert rig.pipeline.answer(rig.answer(record, theirs), terminal("bob")).status == "approved"
    got = rig.store.read(record.request_id)
    assert got is not None
    late = rig.pipeline.answer(rig.answer(record, mine), terminal("alice"))
    assert (late.status, late.reason_code, late.step) == ("late", "late", 4)
    assert (late.winner, late.decided_at) == ("bob", got.decided_at)
    assert "bob" in late.what
    assert got.decided_at is not None
    assert got.decided_at in late.what
    (observation,) = rig.of_type(LATE_TYPE)
    assert observation["payload"]["winner"] == "bob"
    assert observation["payload"]["principal"] == "alice"
    assert observation["payload"]["request_id"] == record.request_id
    assert len(rig.decided()) == 1  # a late answer is an observation, never a second decision


def test_the_losers_claim_is_left_valid_and_inert(rig: Rig) -> None:
    """§12.4: the loser's claim stays valid for step 2 so they can be told who won; step 4 stops it."""
    record = rig.request()
    mine, theirs = rig.claim(record), rig.claim(record)
    rig.pipeline.answer(rig.answer(record, theirs), terminal("bob"))
    for _ in range(2):
        assert rig.pipeline.answer(rig.answer(record, mine), terminal("alice")).status == "late"
    (row,) = [c for c in rig.approval_state()["claims"] if c[0] == mine.claim_id]
    assert row[1] is None  # unused: the loser never consumed it


def test_an_answer_after_the_deadline_is_told_when_it_expired(rig: Rig) -> None:
    record = rig.request()
    claim = rig.claim(record)
    rig.env.advance(301)
    late = rig.pipeline.answer(rig.answer(record, claim), terminal())
    assert (late.status, late.winner) == ("late", None)
    assert record.expires_at in late.what
    assert rig.decided() == []


# ---------------------------------------------------------------- the roster, checked at answer time (AP-24)


def test_the_roster_is_read_at_answer_time_in_both_directions(rig: Rig) -> None:
    rig.roster.default = ("bob",)
    record = rig.request()
    claim = rig.claim(record)
    rig.roster.default = ("bob", "dave")  # a person is added after the request was raised
    assert rig.pipeline.answer(rig.answer(record, claim), terminal("dave")).status == "approved"
    other = rig.request(identity="second")
    second = rig.claim(other)
    rig.roster.default = ("bob",)  # and removed again before the next answer
    refused = rig.pipeline.answer(rig.answer(other, second), terminal("dave"))
    assert (refused.status, refused.reason_code, refused.step) == ("rejected", "off_roster", 5)


def test_there_is_one_roster_per_class(rig: Rig) -> None:
    rig.roster.by_class = {"irreversible": ("alice",), "external-send": ("bob",)}
    destructive = rig.request()
    outbound = rig.request_of_class("external-send", identity="send")

    def go(record: Any, who: str) -> AnswerResult:
        return rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal(who))

    assert go(destructive, "bob").reason_code == "off_roster"
    assert go(outbound, "alice").reason_code == "off_roster"
    assert go(destructive, "alice").accepted
    assert go(outbound, "bob").accepted


def test_a_class_with_nobody_on_its_roster_cannot_be_answered(rig: Rig) -> None:
    rig.roster.by_class = {"irreversible": ()}
    record = rig.request()
    result = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    assert result.reason_code == "off_roster"


def test_the_trusted_config_roster_is_the_one_in_force(rig: Rig, tmp_path: Path) -> None:
    user = tmp_path / "user"
    user.mkdir()
    config = user / "config.toml"
    config.write_text(
        '[approval.roster.buddy]\nmembers = ["alice", "bob"]\n[approval.roster.oncall]\nmembers = ["carol"]\n'
        '[approval.class.irreversible]\nttl = 300\nroster = "buddy"\n'
        '[[approval.class.irreversible.ladder]]\ndelay = 120\nroster = "oncall"\n',
        encoding="utf-8",
    )

    def routing() -> Any:
        return approval_routing(system=None, user_dir=user, project=None, env={})

    roster = ConfigRoster(routing)
    assert roster.members("irreversible", 1) == ("alice", "bob")
    assert roster.members("irreversible", 2) == ("carol",)
    assert roster.members("irreversible", 3) is None
    assert roster.members("no-such-class", 1) is None
    pipeline = AnswerPipeline(rig.store, roster, claims=rig.claims)
    record = rig.request()

    def code_for(who: str) -> str:
        return pipeline.answer(rig.answer(record, rig.claim(record)), terminal(who)).reason_code

    assert code_for("carol") == "off_roster"
    config.write_text(
        '[approval.roster.buddy]\nmembers = ["bob"]\n'
        '[approval.class.irreversible]\nttl = 300\nroster = "buddy"\n',
        encoding="utf-8",
    )
    assert code_for("alice") == "off_roster"
    config.write_text("[approval.roster.buddy]\nmmbers = []\n", encoding="utf-8")  # unreadable config
    assert roster.members("irreversible", 1) is None  # nobody is on the roster, so nobody can answer
    assert code_for("bob") == "off_roster"


# ---------------------------------------------------------------- self-review (Q24 (a))


def test_the_agent_run_is_the_requester_so_the_human_at_the_terminal_is_not(rig: Rig) -> None:
    """Q24 (a): the person who owns the store answers an irreversible ask; self-review does not fire."""
    record = rig.request()
    assert record.class_ == "irreversible"
    result = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    assert (result.status, result.reason_code) == ("approved", "allow_approved")


def test_a_named_requester_cannot_approve_an_irreversible_request_of_their_own(tmp_path: Path) -> None:
    rig = open_rig(
        tmp_path,
        requester_of=lambda _record: "alice",
        self_review_allowed=frozenset({"irreversible"}),
    )
    try:
        record = rig.request()
        result = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
        assert (result.reason_code, result.step) == ("self_review", 5)  # config cannot allow this class
        other = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("bob"))
        assert other.status == "approved"
    finally:
        rig.env.close()


def test_self_review_elsewhere_is_allowed_only_by_config(tmp_path: Path) -> None:
    refused = open_rig(tmp_path, requester_of=lambda _record: "alice", name="refused")
    allowed = open_rig(
        tmp_path,
        requester_of=lambda _record: "alice",
        self_review_allowed=frozenset({"external-send"}),
        name="allowed",
    )
    try:
        for rig, expected in ((refused, "self_review"), (allowed, "allow_approved")):
            record = rig.request_of_class("external-send")
            result = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
            assert result.reason_code == expected
    finally:
        refused.env.close()
        allowed.env.close()


# ---------------------------------------------------------------- the quorum of 2 (D-51, §7.4)


def quorum() -> Quorum:
    return Quorum(required=2, of=3)


def test_the_first_of_two_approvals_is_recorded_and_the_request_stays_pending(rig: Rig) -> None:
    record = rig.request(quorum=quorum())
    result = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    assert (result.status, result.state) == ("recorded", "pending")
    assert result.accepted
    got = rig.store.read(record.request_id)
    assert got is not None
    assert got.state is State.PENDING
    assert [a.principal for a in got.answers] == ["alice"]
    (first,) = rig.decided()
    assert (first["payload"]["final"], first["payload"]["status"]) == (False, "pending")
    assert rig.store.consume(record.request_id, record.action_identity) is False  # nothing to run yet


def test_the_second_distinct_approval_commits_approved(rig: Rig) -> None:
    record = rig.request(quorum=quorum())
    rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    result = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("bob"))
    assert (result.status, result.state) == ("approved", "approved")
    got = rig.store.read(record.request_id)
    assert got is not None
    assert [a.principal for a in got.answers] == ["alice", "bob"]
    assert got.resolution is not None
    assert got.resolution.answered_by == "bob"
    assert [d["payload"]["final"] for d in rig.decided()] == [False, True]


def test_the_same_principal_twice_is_not_two_approvers(rig: Rig) -> None:
    record = rig.request(quorum=quorum())
    rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    again = rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    assert (again.reason_code, again.step) == ("request_not_decisionable", 5)
    assert state_of(rig, record) is State.PENDING


def test_a_deny_cannot_be_out_voted(rig: Rig) -> None:
    record = rig.request(quorum=quorum())
    rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    carol = rig.claim(record)  # issued while pending: no claim is issued for a resolved request (§12.2)
    result = rig.pipeline.answer(rig.answer(record, rig.claim(record), "deny"), terminal("bob"))
    assert (result.status, result.state) == ("denied", "denied")
    late = rig.pipeline.answer(rig.answer(record, carol), terminal("carol"))
    assert late.status == "late"
    assert state_of(rig, record) is State.DENIED


def test_an_unmet_quorum_at_the_deadline_expires(rig: Rig) -> None:
    record = rig.request(quorum=quorum())
    rig.pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice"))
    claim = rig.claim(record)
    rig.env.advance(300)
    late = rig.pipeline.answer(rig.answer(record, claim), terminal("bob"))
    assert late.status == "late"
    got = rig.store.get(record.request_id)
    assert got is not None
    assert got.state is State.EXPIRED  # one approval of two is not an approval
    assert got.resolution is not None
    assert got.resolution.outcome == "deny"


def test_concurrent_approvals_on_a_quorum_of_2_commit_exactly_two(tmp_path: Path) -> None:
    people = crowd(6)
    rig = open_rig(tmp_path, roster=StaticRoster(default=people))
    try:
        record = rig.request(quorum=Quorum(required=2, of=6))
        claims = [rig.claim(record) for _ in people]
        results = race(
            lambda i: rig.pipeline.answer(rig.answer(record, claims[i]), terminal(people[i])), n=len(people)
        )
        assert sorted(r.status for r in results) == ["approved", "late", "late", "late", "late", "recorded"]
        got = rig.store.read(record.request_id)
        assert got is not None
        assert got.state is State.APPROVED
        assert len({a.principal for a in got.answers}) == 2
        assert len(rig.decided()) == 2
    finally:
        rig.env.close()


def test_a_critical_class_in_config_carries_a_quorum_of_two_distinct_principals(
    rig: Rig, tmp_path: Path
) -> None:
    """Q2 (a): only explicit config makes a class critical, and the roster must hold two people."""
    user = tmp_path / "user"
    user.mkdir()
    (user / "config.toml").write_text(
        '[approval.roster.buddy]\nmembers = ["alice", "bob"]\n'
        '[approval.class.irreversible]\nttl = 300\nroster = "buddy"\ncritical = true\n',
        encoding="utf-8",
    )
    routing = approval_routing(system=None, user_dir=user, project=None, env={})
    needed = quorum_for(routing.classes["irreversible"])
    assert needed == Quorum(required=2, of=2)
    pipeline = AnswerPipeline(rig.store, ConfigRoster(lambda: routing), claims=rig.claims)
    record = rig.request(quorum=needed)
    assert pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice")).status == "recorded"
    assert pipeline.answer(rig.answer(record, rig.claim(record)), terminal("alice")).reason_code == (
        "request_not_decisionable"
    )
    assert pipeline.answer(rig.answer(record, rig.claim(record)), terminal("bob")).status == "approved"
    # the default class, with no ``critical`` key, needs one
    defaults = approval_routing(system=None, user_dir=None, project=None, env={})
    assert quorum_for(defaults.classes["bulk"]) is None


def state_of(rig: Rig, record: Any) -> State:
    got = rig.store.read(record.request_id)
    assert got is not None
    return got.state
