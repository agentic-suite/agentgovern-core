"""6.6 The state machine: one versioned graph, illegal edges rejected and recorded, the answer commit as a
ledger transaction, abort to deny (AP-1, AP-3, AP-8; design §7 and §8.4)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import agentgovern
from agentgovern.approve import lifecycle
from agentgovern.approve.contract import Quorum, State
from agentgovern.approve.lifecycle import (
    DECIDED_TYPE,
    EDGE_NAMES,
    EDGES,
    EXPIRED_TYPE,
    GRAPH_VERSION,
    ILLEGAL_TYPE,
    action_identity,
    cancel,
    commit_answer,
    consume,
    expire_overdue,
    recover,
    target_of,
    transition,
)
from agentgovern.errors import AgentgovernError
from tests.approve.store.support import Env, make_answer, make_request, open_env
from tests.approve.support import make_action

pytestmark = pytest.mark.req("AP-1", "AP-3", "AP-8")

CLAIM = "cl_0123456789ab"


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def new(env: Env, quorum: Quorum | None = None, **over: Any) -> str:
    return env.store.create_or_get_by_identity(make_request(**over), quorum=quorum).request_id


def answer(env: Env, rid: str, principal: str = "alice", value: str = "approve") -> Any:
    return commit_answer(
        env.store,
        rid,
        principal=principal,
        value=value,  # type: ignore[arg-type]
        channel="terminal",
        tier=1,
        claim_id=CLAIM,
    )


def state_of(env: Env, rid: str) -> State:
    got = env.store.read(rid)
    assert got is not None
    return got.state


def of_type(env: Env, kind: str) -> list[dict[str, Any]]:
    return [r for r in env.records() if r["type"] == kind]


def ledger_down(*_a: Any, **_k: Any) -> None:
    raise AgentgovernError(
        "audit_sink_error", what="The sink is down.", now="Nothing was written.", next_step="Fix it."
    )


# ---------------------------------------------------------------- the graph (AP-1, §7.1)


def test_the_graph_has_exactly_five_edges_all_out_of_pending() -> None:
    """The exhaustive table: every (state, edge) pair, and only the five legal ones are in the graph."""
    edges = [*EDGE_NAMES, "pending", "reopen", "needs_changes", ""]
    legal = {(s, e) for s in State for e in edges if target_of(s, e) is not None}
    assert legal == {
        (State.PENDING, "approve"),
        (State.PENDING, "deny"),
        (State.PENDING, "expire"),
        (State.PENDING, "cancel"),
        (State.PENDING, "flood_deny"),
    }
    assert set(EDGE_NAMES) == {"approve", "deny", "expire", "cancel", "flood_deny"}


def test_the_graph_is_version_1_and_cannot_be_edited() -> None:
    assert GRAPH_VERSION == 1
    with pytest.raises(TypeError):
        EDGES[(State.APPROVED, "reopen")] = State.PENDING  # type: ignore[index]
    assert {s for (_f, _e), s in EDGES.items()} == set(State) - {State.PENDING}


def test_every_request_carries_the_graph_version(env: Env) -> None:
    got = env.store.read(new(env))
    assert got is not None
    assert got.graph_version == GRAPH_VERSION


def test_transition_is_the_only_caller_of_cas_status() -> None:
    """§7.1: no other code changes state through the store's compare-and-set."""
    src = Path(agentgovern.__file__).parent
    callers = {p.relative_to(src).as_posix() for p in src.rglob("*.py") if ".cas_status(" in p.read_text()}
    assert callers == {"approve/lifecycle.py", "testing/conformance/approvals.py"}


# ---------------------------------------------------------------- transition


@pytest.mark.parametrize(
    ("edge", "state", "code"),
    [
        ("expire", State.EXPIRED, "human_approval_timeout"),
        ("cancel", State.CANCELLED, "request_cancelled"),
        ("flood_deny", State.FLOOD_DENIED, "flood_throttled"),
        ("deny", State.DENIED, "deny_denied"),
    ],
)
def test_each_deny_edge_resolves_the_request_with_its_code(
    env: Env, edge: str, state: State, code: str
) -> None:
    rid = new(env)
    assert transition(env.store, rid, edge, principal="alice" if edge == "deny" else None) is True
    got = env.store.read(rid)
    assert got is not None
    assert got.state is state
    assert got.resolution is not None
    assert (got.resolution.outcome, got.resolution.reason_code) == ("deny", code)
    assert got.decided_at == got.resolution.decided_at == env.store.now().isoformat()
    assert got.resolution.answered_by == ("alice" if edge == "deny" else None)


def test_a_crash_deny_has_its_own_code_and_no_person(env: Env) -> None:
    rid = new(env)
    assert transition(env.store, rid, "deny", principal="alice", crash_recovered=True)
    got = env.store.read(rid)
    assert got is not None
    assert got.resolution is not None
    assert (got.resolution.reason_code, got.resolution.answered_by) == ("crash_recovered", None)


def test_the_edges_write_their_events(env: Env) -> None:
    ids = {e: new(env, identity=e) for e in ("expire", "cancel", "flood_deny")}
    for edge, rid in ids.items():
        transition(env.store, rid, edge, marker="scheduler-recovered" if edge == "expire" else None)
    expired = of_type(env, EXPIRED_TYPE)
    assert len(expired) == 1
    assert expired[0]["payload"]["request_id"] == ids["expire"]
    assert expired[0]["payload"]["marker"] == "scheduler-recovered"
    assert (expired[0]["payload"]["status"], expired[0]["payload"]["graph_version"]) == ("expired", 1)
    assert len(of_type(env, "agentgovern.approval.cancelled.v1")) == 1
    # a flood denial is one event per trip, not per request (§16.3): the transition writes none
    assert [r for r in env.records() if ids["flood_deny"] in str(r["payload"])] == []


def test_terminal_is_terminal_and_every_refused_edge_is_recorded(env: Env) -> None:
    """AP-1: any other transition is rejected and recorded. Drive every edge out of every terminal state."""
    for first in ("expire", "cancel", "flood_deny", "deny"):
        rid = new(env, identity=f"t-{first}")
        assert transition(env.store, rid, first)
        before = env.store.read(rid)
        marks = len(of_type(env, ILLEGAL_TYPE))
        for edge in (*EDGE_NAMES, "reopen"):
            assert transition(env.store, rid, edge, caller="fuzz") is False
        assert env.store.read(rid) == before
        got = of_type(env, ILLEGAL_TYPE)[marks:]
        assert len(got) == len(EDGE_NAMES) + 1
        assert {r["payload"]["edge"] for r in got} == {*EDGE_NAMES, "reopen"}
        for r in got:
            assert r["payload"]["request_id"] == rid
            assert r["payload"]["from"] == before.state.value  # type: ignore[union-attr]
            assert (r["payload"]["graph_version"], r["payload"]["caller"]) == (1, "fuzz")


def test_a_pending_request_refuses_an_edge_the_graph_does_not_have(env: Env) -> None:
    rid = new(env)
    assert transition(env.store, rid, "reopen", caller="test") is False
    assert transition(env.store, rid, "pending", caller="test") is False
    assert state_of(env, rid) is State.PENDING
    assert len(of_type(env, ILLEGAL_TYPE)) == 2


def test_approval_is_not_reachable_through_transition(env: Env) -> None:
    """§7.3: approved is reached by the answer commit only, because an approval needs the ledger."""
    rid = new(env)
    assert transition(env.store, rid, "approve", caller="test") is False
    assert state_of(env, rid) is State.PENDING
    (event,) = of_type(env, ILLEGAL_TYPE)
    assert "answer commit" in event["payload"]["why"]


def test_an_unknown_request_is_not_an_illegal_edge(env: Env) -> None:
    assert transition(env.store, "req_ffffffffffffffff", "expire") is False
    assert of_type(env, ILLEGAL_TYPE) == []


def test_only_one_of_many_racing_transitions_wins(env: Env) -> None:
    rid = new(env)
    wins: list[bool] = []
    gate = threading.Barrier(8)

    def run() -> None:
        gate.wait()
        wins.append(transition(env.store, rid, "expire"))

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert wins.count(True) == 1
    assert len(of_type(env, EXPIRED_TYPE)) == 1


# ---------------------------------------------------------------- deny holds when the ledger is down (§7.3)


@pytest.mark.parametrize("edge", ["expire", "cancel", "flood_deny", "deny"])
def test_a_deny_direction_edge_holds_when_the_ledger_is_down(
    env: Env, monkeypatch: pytest.MonkeyPatch, edge: str
) -> None:
    rid = new(env)
    monkeypatch.setattr(env.ledger, "append", ledger_down)
    assert transition(env.store, rid, edge) is True
    assert state_of(env, rid) is not State.PENDING
    monkeypatch.undo()
    assert env.store.flush_outbox() == 0  # the record is retried and lands once the ledger is back
    assert env.store.flush_outbox() == 0


def test_the_queued_record_reaches_the_ledger_when_it_is_back(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = new(env)
    monkeypatch.setattr(env.ledger, "append", ledger_down)
    transition(env.store, rid, "expire")
    assert of_type(env, EXPIRED_TYPE) == []
    monkeypatch.undo()
    env.store.flush_outbox()
    assert [r["payload"]["request_id"] for r in of_type(env, EXPIRED_TYPE)] == [rid]


def test_a_request_expires_by_a_read_with_a_down_ledger(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    rid = new(env)
    env.advance(300)
    monkeypatch.setattr(env.ledger, "append", ledger_down)
    got = env.store.get(rid)
    assert got is not None
    assert got.state is State.EXPIRED


@pytest.mark.req("I8")
@pytest.mark.parametrize("edge", ["expire", "cancel"])
def test_an_expire_or_cancel_cannot_land_between_the_commit_marker_and_the_finalize(
    env: Env, monkeypatch: pytest.MonkeyPatch, edge: str
) -> None:
    """M6-CR-REV-7: the ledger holds a final ``approved`` decision, so the store must end ``approved``."""
    rid = new(env)
    real = env.store.finalize
    raced: list[threading.Thread] = []

    def racing_finalize(tx_id: str) -> None:
        rival = threading.Thread(target=lambda: transition(env.store, rid, edge, caller="rival"))
        rival.start()
        rival.join(timeout=0.3)  # a rival that takes the commit lock waits here for the commit to end
        raced.append(rival)
        real(tx_id)

    monkeypatch.setattr(env.store, "finalize", racing_finalize)
    done = answer(env, rid)
    raced[0].join(timeout=5)
    assert done.outcome == "committed"
    assert state_of(env, rid) is State.APPROVED  # the rival lost: the edge is not pending any more
    decided = [r["payload"] for r in of_type(env, DECIDED_TYPE) if r["payload"]["request_id"] == rid]
    assert [(p["status"], p["final"]) for p in decided] == [("approved", True)]
    assert of_type(env, EXPIRED_TYPE) == []


@pytest.mark.req("I8", "G7")
def test_an_answer_prepared_before_the_deadline_and_finalized_after_it_stays_approved(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M6-CR-REV-7a: finalize commits what prepare decided, so the store agrees with the ledger. The
    deadline is enforced where it matters: ``consume`` denies ``human_approval_timeout``."""
    action = make_action()
    rid = new(env, action_identity=action_identity(action))
    real = env.store.finalize

    def finalize_after_the_deadline(tx_id: str) -> None:
        env.advance(10_000)  # the clock crosses the deadline between the commit marker and finalize
        real(tx_id)

    monkeypatch.setattr(env.store, "finalize", finalize_after_the_deadline)
    assert answer(env, rid).outcome == "committed"
    assert state_of(env, rid) is State.APPROVED
    decided = [r["payload"] for r in of_type(env, DECIDED_TYPE) if r["payload"]["request_id"] == rid]
    assert [(p["status"], p["final"]) for p in decided] == [("approved", True)]
    assert of_type(env, EXPIRED_TYPE) == []
    used = consume(env.store, rid, action)
    assert (used.allow, used.reason_code) == (False, "human_approval_timeout")
    assert env.store.read(rid).consumed_at is None  # type: ignore[union-attr]


# ---------------------------------------------------------------- cancel (AP-7, §7.5)


def test_only_the_producer_that_raised_the_request_can_cancel_it(env: Env) -> None:
    rid = new(env)
    rec = env.store.read(rid)
    assert rec is not None
    assert cancel(env.store, rid, run_id="01ARZ3NDEKTSV4RRFFQ69G5FAV") is False
    assert state_of(env, rid) is State.PENDING
    assert cancel(env.store, rid, run_id=rec.ctx.run_id) is True
    got = env.store.read(rid)
    assert got is not None
    assert got.resolution is not None
    assert got.resolution.status == "cancelled"
    assert cancel(env.store, rid, run_id=rec.ctx.run_id) is False  # terminal is terminal


def test_cancelling_an_unknown_request_does_nothing(env: Env) -> None:
    assert cancel(env.store, "req_ffffffffffffffff", run_id="x") is False


# ---------------------------------------------------------------- the answer commit (§8.4)


def test_an_approve_commits_the_record_and_the_state_together(env: Env) -> None:
    rid = new(env)
    res = answer(env, rid)
    assert res.outcome == "committed"
    assert res.record.state is State.APPROVED
    (decided,) = of_type(env, DECIDED_TYPE)
    assert env.records()[res.seq] == decided
    p = decided["payload"]
    assert (p["request_id"], p["status"], p["final"], p["principal"], p["claim_id"]) == (
        rid,
        "approved",
        True,
        "alice",
        CLAIM,
    )
    assert p["action_identity"] == res.record.action_identity
    assert env.store.decided_seq(rid) == res.seq
    assert list(env.store.pending()) == []


def test_a_deny_commits_denied(env: Env) -> None:
    rid = new(env)
    res = answer(env, rid, value="deny")
    assert (res.outcome, res.record.state) == ("committed", State.DENIED)
    assert of_type(env, DECIDED_TYPE)[0]["payload"]["status"] == "denied"


def test_the_loser_is_told_who_won_and_when(env: Env) -> None:
    rid = new(env)
    answer(env, rid, "alice")
    res = answer(env, rid, "bob")
    assert res.outcome == "lost"
    assert (res.lost.reason, res.lost.winner, res.lost.state) == ("late", "alice", "approved")
    assert res.lost.decided_at == env.store.now().isoformat()
    assert len(of_type(env, DECIDED_TYPE)) == 1


def test_an_answer_after_the_deadline_is_late_and_the_request_is_expired(env: Env) -> None:
    rid = new(env)
    env.advance(300)
    res = answer(env, rid)
    assert res.outcome == "lost"
    assert res.lost.reason == "late"
    assert state_of(env, rid) is State.EXPIRED
    assert of_type(env, DECIDED_TYPE) == []


def test_an_answer_for_an_unknown_request_is_lost(env: Env) -> None:
    res = answer(env, "req_ffffffffffffffff")
    assert (res.outcome, res.record, res.lost.reason) == ("lost", None, "unknown")


def test_many_answers_at_once_give_one_decision(env: Env) -> None:
    rid = new(env)
    out: list[Any] = []
    gate = threading.Barrier(8)

    def run(i: int) -> None:
        gate.wait()
        out.append(answer(env, rid, f"user{i}"))

    threads = [threading.Thread(target=run, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.outcome for r in out) == ["committed"] + ["lost"] * 7
    assert len(of_type(env, DECIDED_TYPE)) == 1
    assert state_of(env, rid) is State.APPROVED


# ---------------------------------------------------------------- the quorum (D-51, §7.4)


def test_a_quorum_of_two_needs_two_distinct_approvers(env: Env) -> None:
    rid = new(env, quorum=Quorum(required=2, of=2))
    first = answer(env, rid, "alice")
    assert (first.outcome, first.record.state) == ("committed", State.PENDING)
    assert of_type(env, DECIDED_TYPE)[0]["payload"]["final"] is False
    again = answer(env, rid, "alice")
    assert (again.outcome, again.lost.reason) == ("lost", "repeat")
    second = answer(env, rid, "bob")
    assert second.record.state is State.APPROVED
    decided = of_type(env, DECIDED_TYPE)
    assert [d["payload"]["final"] for d in decided] == [False, True]
    assert env.store.decided_seq(rid) == second.seq
    assert len({d["payload"]["answer_id"] for d in decided}) == 2


def test_a_deny_cannot_be_outvoted(env: Env) -> None:
    rid = new(env, quorum=Quorum(required=2, of=2))
    answer(env, rid, "alice")
    assert answer(env, rid, "bob", "deny").record.state is State.DENIED


def test_an_unmet_quorum_at_the_deadline_is_expired(env: Env) -> None:
    rid = new(env, quorum=Quorum(required=2, of=2))
    answer(env, rid, "alice")
    env.advance(300)
    got = env.store.get(rid)
    assert got is not None
    assert got.state is State.EXPIRED


# ---------------------------------------------------------------- abort is a deny, on both paths (§8.4)


@pytest.mark.parametrize("value", ["approve", "deny"])
def test_a_ledger_failure_during_an_answer_denies_with_crash_recovered(
    env: Env, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    rid = new(env)
    monkeypatch.setattr(env.ledger, "append_batch", ledger_down)
    res = answer(env, rid, value=value)
    assert res.outcome == "aborted"
    got = env.store.read(rid)
    assert got is not None
    assert got.state is State.DENIED
    assert got.resolution is not None
    assert (got.resolution.reason_code, got.resolution.answered_by) == ("crash_recovered", None)
    assert got.answers == []
    assert got.tx_pending is None
    assert list(env.store.pending()) == []
    monkeypatch.undo()
    env.store.flush_outbox()
    decided = of_type(env, DECIDED_TYPE)
    assert [(d["payload"]["status"], d["payload"]["reason_code"]) for d in decided] == [
        ("denied", "crash_recovered")
    ]


def test_recovery_aborts_a_prepared_answer_to_deny(env: Env) -> None:
    rid = new(env)
    env.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))  # the process died here
    result = recover(env.store)
    assert result.aborted == ("tx1",)
    got = env.store.read(rid)
    assert got is not None
    assert got.resolution is not None
    assert (got.state, got.resolution.reason_code) == (State.DENIED, "crash_recovered")
    assert len(of_type(env, DECIDED_TYPE)) == 1  # the denial is recorded


# ---------------------------------------------------------------- races and faults (7.C)


def test_lazy_expiry_leaves_a_resolved_request_and_one_not_yet_due(env: Env) -> None:
    rid = new(env)
    record = env.store.read(rid)
    assert record is not None
    assert expire_overdue(env.store, record) is record  # pending and not yet due
    assert transition(env.store, rid, "cancel")
    cancelled = env.store.read(rid)
    assert cancelled is not None
    env.advance(10_000)
    assert expire_overdue(env.store, cancelled) is cancelled  # terminal: never expired afterwards
    assert state_of(env, rid) is State.CANCELLED


def test_an_edge_that_loses_the_compare_and_swap_reports_it_and_writes_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = new(env)
    before = len(env.records())
    monkeypatch.setattr(env.store, "cas_status", lambda *_a, **_k: False)
    assert transition(env.store, rid, "cancel") is False
    assert state_of(env, rid) is State.PENDING
    assert len(env.records()) == before


def test_an_abort_with_nothing_prepared_still_denies_the_request(env: Env) -> None:
    rid = new(env)
    result = lifecycle._aborted(env.store, rid, "tx_none", "ans_none")
    assert result.outcome == "aborted"
    assert state_of(env, rid) is State.DENIED
    assert env.store.read(rid).resolution.reason_code == "crash_recovered"  # type: ignore[union-attr]


def test_a_ledger_that_cannot_be_read_never_lets_an_approval_through(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q20 (a): no readable ``approval.decided`` record, no allow."""
    action = make_action()
    rid = new(env, action_identity=action_identity(action))
    assert answer(env, rid).outcome == "committed"

    def unreadable(_request_id: str) -> int:
        raise OSError("disk gone")

    monkeypatch.setattr(env.store, "decided_seq", unreadable)
    used = consume(env.store, rid, action)
    assert (used.allow, used.reason_code) == (False, "request_not_decisionable")
    assert env.store.read(rid).consumed_at is None  # type: ignore[union-attr]
