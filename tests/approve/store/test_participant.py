"""6.5 The store as a ledger transaction participant: prepare, finalize, abort, pending (AP-8; §8.4)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.contract import Answer, Quorum, State
from agentgovern.approve.lifecycle import DECIDED_TYPE
from agentgovern.approve.store import PrepareRefusedError
from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.transaction import FinalizeError, recover_transactions
from tests.approve.store.support import Env, make_answer, make_request, open_env

pytestmark = pytest.mark.req("AP-8", "AP-1")


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def commit(env: Env, rid: str, answer: Answer, answer_id: str = "ans_0000000000000001", **extra: Any) -> None:
    """The answer commit of §8.4: prepare, the decided record as the commit marker, finalize."""
    record = env.store.read(rid)
    assert record is not None
    key = (DECIDED_TYPE, answer_id)
    with env.ledger.transaction(env.store, key=key) as tx:
        tx.stage(rid, answer, key)
        tx.append(
            DECIDED_TYPE,
            {"request_id": rid, "answer_id": answer_id, "value": answer.value, **extra},
            ctx=record.ctx.model_dump(mode="json"),
        )


def new(env: Env, quorum: Quorum | None = None, **over: Any) -> str:
    return env.store.create_or_get_by_identity(make_request(**over), quorum=quorum).request_id


def state_of(env: Env, rid: str) -> State:
    got = env.store.read(rid)
    assert got is not None
    return got.state


def test_an_approve_commits_approved_with_the_answer_logged(env: Env) -> None:
    rid = new(env)
    commit(env, rid, make_answer())
    got = env.store.read(rid)
    assert got is not None
    assert got.state is State.APPROVED
    assert got.tx_pending is None
    assert [(a.principal, a.value) for a in got.answers] == [("alice", "approve")]
    assert got.resolution is not None
    assert (got.resolution.status, got.resolution.answered_by) == ("approved", "alice")
    assert got.decided_at == got.resolution.decided_at
    assert list(env.store.pending()) == []


def test_a_deny_commits_denied(env: Env) -> None:
    rid = new(env)
    commit(env, rid, make_answer(value="deny"))
    got = env.store.read(rid)
    assert got is not None
    assert (got.state, got.resolution.reason_code if got.resolution else None) == (
        State.DENIED,
        "deny_denied",
    )


def test_prepare_reserves_the_request_and_lists_the_change(env: Env) -> None:
    rid = new(env)
    key = (DECIDED_TYPE, "ans_a")
    env.store.prepare("tx1", rid, make_answer(), key)
    got = env.store.read(rid)
    assert got is not None
    assert (got.state, got.tx_pending, got.answers) == (State.PENDING, "tx1", [])  # durable, not visible
    assert list(env.store.pending()) == [("tx1", key)]


def test_first_answer_wins_across_prepare(env: Env) -> None:
    rid = new(env)
    env.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))
    with pytest.raises(PrepareRefusedError) as err:
        env.store.prepare("tx2", rid, make_answer(principal="bob"), (DECIDED_TYPE, "ans_b"))
    assert err.value.reason == "reserved"
    assert [tx for tx, _k in env.store.pending()] == ["tx1"]


def test_a_loser_is_told_who_won_and_when(env: Env) -> None:
    rid = new(env)
    commit(env, rid, make_answer(principal="alice"))
    with pytest.raises(PrepareRefusedError) as err:
        env.store.prepare("tx2", rid, make_answer(principal="bob"), (DECIDED_TYPE, "ans_b"))
    assert (err.value.reason, err.value.state, err.value.winner) == ("late", "approved", "alice")
    assert err.value.decided_at == env.store.now().isoformat()


def test_prepare_refuses_an_answer_after_the_deadline_and_for_unknown_requests(env: Env) -> None:
    rid = new(env)
    env.advance(300)
    with pytest.raises(PrepareRefusedError) as err:
        env.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))
    assert err.value.reason == "late"
    with pytest.raises(PrepareRefusedError) as err2:
        env.store.prepare("tx2", "req_ffffffffffffffff", make_answer(), (DECIDED_TYPE, "ans_b"))
    assert err2.value.reason == "unknown"
    assert list(env.store.pending()) == []


def test_a_principal_cannot_answer_twice(env: Env) -> None:
    rid = new(env, quorum=Quorum(required=2, of=3))
    commit(env, rid, make_answer(principal="alice"), "ans_0000000000000001")
    with pytest.raises(PrepareRefusedError) as err:
        env.store.prepare("tx2", rid, make_answer(principal="alice"), (DECIDED_TYPE, "ans_b"))
    assert err.value.reason == "repeat"


def test_finalize_is_idempotent_and_harmless_for_an_unknown_id(env: Env) -> None:
    rid = new(env)
    commit(env, rid, make_answer())
    before = env.store.read(rid)
    env.store.finalize("no-such-tx")
    env.store.finalize("no-such-tx")
    assert env.store.read(rid) == before


def test_abort_denies_with_crash_recovered_and_records_it(env: Env) -> None:
    rid = new(env)
    env.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))
    env.store.abort("tx1")
    env.store.abort("tx1")  # idempotent
    got = env.store.read(rid)
    assert got is not None
    assert got.state is State.DENIED
    assert got.tx_pending is None
    assert got.answers == []  # the lost answer is not replayed
    assert got.resolution is not None
    assert (got.resolution.reason_code, got.resolution.answered_by) == ("crash_recovered", None)
    assert list(env.store.pending()) == []
    assert env.store.flush_outbox() == 0
    decided = [r for r in env.records() if r["type"] == DECIDED_TYPE]
    assert [(r["payload"]["status"], r["payload"]["reason_code"]) for r in decided] == [
        ("denied", "crash_recovered")
    ]


def test_a_failed_append_in_process_ends_the_same_way_as_a_crash(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = new(env)

    def broken(_records: Any) -> Any:
        raise AgentgovernError(
            "audit_sink_error", what="The sink failed.", now="Nothing was written.", next_step="Fix it."
        )

    monkeypatch.setattr(env.ledger, "append_batch", broken)
    with pytest.raises(AgentgovernError):
        commit(env, rid, make_answer())
    monkeypatch.undo()
    got = env.store.read(rid)
    assert got is not None
    assert got.state is State.DENIED
    assert got.resolution is not None
    assert got.resolution.reason_code == "crash_recovered"
    assert got.tx_pending is None


def test_recovery_aborts_a_prepared_answer_whose_marker_is_not_in_the_ledger(env: Env) -> None:
    rid = new(env)
    env.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))  # the process died here
    result = recover_transactions(env.ledger, env.store)
    assert result.aborted == ("tx1",)
    assert state_of(env, rid) is State.DENIED


def test_recovery_finalizes_an_answer_whose_marker_is_in_the_ledger(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = new(env)

    def dies(_tx: str) -> None:
        raise OSError("killed before finalize")

    monkeypatch.setattr(env.store, "finalize", dies)
    with pytest.raises(FinalizeError):  # the ledger has the record, the store was not told
        commit(env, rid, make_answer())
    monkeypatch.undo()
    assert state_of(env, rid) is State.PENDING
    assert recover_transactions(env.ledger, env.store).finalized != ()
    assert state_of(env, rid) is State.APPROVED


def test_the_reservation_survives_a_reopen_and_recovery_resolves_it(tmp_path: Path) -> None:
    e = open_env(tmp_path)
    rid = new(e)
    e.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))
    e2 = e.reopen()
    assert [tx for tx, _k in e2.store.pending()] == ["tx1"]
    recover_transactions(e2.ledger, e2.store)
    assert state_of(e2, rid) is State.DENIED
    e2.close()


# ---------------------------------------------------------------- the quorum (§7.4)


def test_a_quorum_of_two_stays_pending_after_the_first_approve(env: Env) -> None:
    rid = new(env, quorum=Quorum(required=2, of=2))
    commit(env, rid, make_answer(principal="alice"), "ans_0000000000000001")
    got = env.store.read(rid)
    assert got is not None
    assert (got.state, [a.principal for a in got.answers]) == (State.PENDING, ["alice"])
    commit(env, rid, make_answer(principal="bob"), "ans_0000000000000002")
    got = env.store.read(rid)
    assert got is not None
    assert got.state is State.APPROVED
    assert [a.principal for a in got.answers] == ["alice", "bob"]
    assert got.resolution is not None
    assert got.resolution.answered_by == "bob"


def test_a_deny_after_a_first_approve_denies_at_once(env: Env) -> None:
    rid = new(env, quorum=Quorum(required=2, of=2))
    commit(env, rid, make_answer(principal="alice"), "ans_0000000000000001")
    commit(env, rid, make_answer(principal="bob", value="deny"), "ans_0000000000000002")
    assert state_of(env, rid) is State.DENIED


# ---------------------------------------------------------------- deny holds against a reservation


def test_a_cancel_during_a_reservation_wins_and_the_answer_cannot_approve(env: Env) -> None:
    rid = new(env)
    env.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))
    assert env.store.cas_status(rid, "pending", "cancelled")
    env.store.finalize("tx1")
    got = env.store.read(rid)
    assert got is not None
    assert (got.state, got.tx_pending) == (State.CANCELLED, None)


def test_an_approve_prepared_in_time_and_finalized_late_stays_approved(env: Env) -> None:
    """I8: finalize commits what prepare decided under the commit lock, so the store agrees with the
    ledger's final decision. The deadline is enforced where the approval is used: ``consume`` denies it
    ``human_approval_timeout`` (AP-3, §9.2; tests/approve/test_lifecycle.py proves that leg)."""
    rid = new(env)
    env.store.prepare("tx1", rid, make_answer(), (DECIDED_TYPE, "ans_a"))
    env.advance(300)
    env.store.finalize("tx1")
    got = env.store.read(rid)
    assert got is not None
    assert got.state is State.APPROVED
    assert [a.principal for a in got.answers] == ["alice"]
