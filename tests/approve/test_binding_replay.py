"""6.7 Binding: the action identity, single use, mismatch at resolve is a deny, and the replay matrix (AP-2;
G6; design §9, Q4 (c), Q20)."""

from __future__ import annotations

import random
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern.action import Action, ActionName, Producer, keyed_args_digest
from agentgovern.approve.contract import Quorum, RequestRejected, State, resolution_for, validate_request
from agentgovern.approve.lifecycle import (
    DECIDED_TYPE,
    action_identity,
    commit_answer,
    consume,
    transition,
    verify_request_identity,
)
from agentgovern.context import new_ulid
from tests.approve.store.support import Env, open_env
from tests.approve.support import good_request, make_ctx

pytestmark = pytest.mark.req("AP-2", "AP-3", "AP-8")

DIGEST = "sha256:" + "11" * 32


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


def act(  # noqa: PLR0913 - one keyword per field that can change the identity
    args: dict[str, Any] | None = None,
    *,
    tool: str = "psql",
    server: str | None = None,
    verb: str = "drop",
    session: str = "s1",
    run: int = 1,
    declaration: str | None = None,
    call_id: str = "call-1",
) -> Action:
    resource: dict[str, Any] = {"tool": tool, "server": server, "target": "prod", "environment": "prod"}
    if declaration is not None:
        resource["attributes"] = {"declaration": {"digest": declaration}}
    ctx = make_ctx(session_id=session, run_id=new_ulid(1_700_000_000_000 + run, random.Random(run)))  # noqa: S311
    return Action.build(
        id=call_id,
        principal={"agent_id": "agent-a", "agent_class": "unknown"},
        action=ActionName(domain="db", verb=verb),
        resource=resource,
        arguments=args if args is not None else {"sql": "drop table t"},
        ctx=ctx,
        producer=Producer(kind="hook", name="claude", version="1"),
    )


def ask(env: Env, action: Action) -> str:
    """The request an ask would raise for ``action``: its computed identity and its own context."""
    body = good_request(
        action_identity=action_identity(action),
        tool=action.resource.tool,
        server=action.resource.server,
        action={"domain": action.action.domain, "verb": action.action.verb},
        ctx=action.ctx.model_dump(mode="json"),
    )
    return env.store.create_or_get_by_identity(validate_request(body).request).request_id


def approve(env: Env, rid: str) -> None:
    res = commit_answer(
        env.store,
        rid,
        principal="alice",
        value="approve",
        channel="terminal",
        tier=1,
        claim_id="cl_0123456789ab",
    )
    assert res.outcome == "committed"


def types(env: Env) -> list[str]:
    return env.types()


# ---------------------------------------------------------------- the identity (Q4 (c), §9.1)


def test_the_identity_is_the_digest_of_the_seven_fields() -> None:
    a = act(declaration=DIGEST, server="srv")
    assert action_identity(a) == canonical.digest(
        ["psql", "srv", ["db", "drop"], a.args_digest, a.ctx.run_id, a.ctx.session_id, DIGEST]
    )
    assert action_identity(a).startswith("sha256:")


def test_a_tool_without_a_declaration_has_a_null_digest_field() -> None:
    a = act()
    assert action_identity(a) == canonical.digest(
        ["psql", None, ["db", "drop"], a.args_digest, a.ctx.run_id, a.ctx.session_id, None]
    )


def test_the_call_id_is_not_an_input() -> None:
    """Q5: a retried call carries a new tool_use_id and must find its approval."""
    assert action_identity(act(call_id="toolu_1")) == action_identity(act(call_id="toolu_2"))


@pytest.mark.parametrize(
    "changed",
    [
        {"args": {"sql": "drop table other"}},
        {"tool": "mysql"},
        {"server": "srv"},
        {"verb": "delete"},
        {"session": "s2"},
        {"run": 2},
        {"declaration": DIGEST},
    ],
    ids=["arguments", "tool", "server", "verb", "session", "run", "declaration"],
)
def test_each_field_changes_the_identity(changed: dict[str, Any]) -> None:
    assert action_identity(act(**changed)) != action_identity(act())


def test_two_secrets_that_redact_alike_have_different_identities() -> None:
    """The binding input is the digest of the unredacted arguments, never the redacted copy (§9.1)."""
    key = b"k" * 32
    with keyed_args_digest(key):
        one = act({"token": "secret-value-one"})
        two = act({"token": "secret-value-two"})
    assert one.arguments == two.arguments or one.args_digest != two.args_digest
    assert action_identity(one) != action_identity(two)


def test_a_keyed_digest_gives_another_identity_than_an_unkeyed_one() -> None:
    with keyed_args_digest(b"k" * 32):
        keyed = act()
    assert action_identity(keyed) != action_identity(act())


def test_a_producer_supplied_identity_that_differs_is_request_invalid() -> None:
    a = act()
    req = validate_request(good_request(ctx=a.ctx.model_dump(mode="json"))).request  # the fixture identity
    with pytest.raises(RequestRejected) as err:
        verify_request_identity(req, a)
    assert err.value.reason == "request_invalid"
    assert err.value.field == "action_identity"
    ok = validate_request(good_request(action_identity=action_identity(a))).request
    assert verify_request_identity(ok, a) == action_identity(a)


# ---------------------------------------------------------------- single use and the allow (§9.2)


def test_an_approved_matching_call_is_allowed_once(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    approve(env, rid)
    first = consume(env.store, rid, a)
    assert (first.allow, first.reason_code, first.request_id) == (True, "allow_approved", rid)
    assert first.resolution is not None
    assert first.resolution.status == "approved"
    rec = env.store.read(rid)
    assert rec is not None
    assert rec.consumed_at == env.store.now().isoformat()


def test_a_second_consume_is_a_deny_request_not_decisionable(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    approve(env, rid)
    assert consume(env.store, rid, a).allow
    second = consume(env.store, rid, a)
    assert (second.allow, second.reason_code) == (False, "request_not_decisionable")


def test_many_consumes_at_once_allow_exactly_one(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    approve(env, rid)
    out: list[bool] = []
    gate = threading.Barrier(8)

    def run() -> None:
        gate.wait()
        out.append(consume(env.store, rid, a).allow)

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert out.count(True) == 1


def test_an_approval_is_not_usable_after_its_deadline_even_with_no_scheduler(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    approve(env, rid)
    env.advance(300)
    got = consume(env.store, rid, a)
    assert (got.allow, got.reason_code) == (False, "human_approval_timeout")
    assert env.store.read(rid).consumed_at is None  # type: ignore[union-attr]


def test_a_pending_request_denies_with_deny_request_pending(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    got = consume(env.store, rid, a)
    assert (got.allow, got.reason_code) == (False, "deny_request_pending")
    assert got.resolution == resolution_for("pending", request_id=rid, action_identity=action_identity(a))


@pytest.mark.parametrize(
    ("edge", "code"),
    [("deny", "deny_denied"), ("cancel", "request_cancelled"), ("expire", "human_approval_timeout")],
)
def test_a_request_resolved_without_approval_denies_with_its_stored_code(
    env: Env, edge: str, code: str
) -> None:
    a = act()
    rid = ask(env, a)
    transition(env.store, rid, edge)
    got = consume(env.store, rid, a)
    assert (got.allow, got.reason_code) == (False, code)
    assert got.resolution is not None


def test_an_unknown_request_denies_and_echoes_no_id(env: Env) -> None:
    got = consume(env.store, "req_ffffffffffffffff", act())
    assert got.allow is False
    assert got.request_id is None
    assert got.resolution is not None
    assert got.resolution.status == "unknown"


# ---------------------------------------------------------------- mismatch at resolve is a deny (§9.3), G6


REPLAYS: dict[str, dict[str, Any]] = {
    "changed arguments": {"args": {"sql": "drop table users"}},
    "changed tool": {"tool": "mysql"},
    "changed server": {"server": "other"},
    "changed verb": {"verb": "delete"},
    "changed session": {"session": "s2"},
    "changed run": {"run": 3},
    "changed declaration digest": {"declaration": DIGEST},
}


@pytest.mark.parametrize("name", list(REPLAYS))
def test_the_replay_matrix_resolves_to_deny(env: Env, name: str) -> None:
    """G6: an approval is not usable for a different action. The approval survives to be used by the
    right call, and the wrong call changes nothing."""
    a = act()
    rid = ask(env, a)
    approve(env, rid)
    got = consume(env.store, rid, act(**REPLAYS[name]))
    assert (got.allow, got.reason_code) == (False, "deny_action_identity_mismatch")
    rec = env.store.read(rid)
    assert rec is not None
    assert (rec.state, rec.consumed_at) == (State.APPROVED, None)
    assert consume(env.store, rid, a).allow is True


def test_a_reused_approval_denies(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    approve(env, rid)
    assert consume(env.store, rid, a).allow
    assert not consume(env.store, rid, a).allow


def test_an_approval_of_another_request_does_not_cover_this_one(env: Env) -> None:
    a, b = act(), act({"sql": "delete from t"})
    rid_a, rid_b = ask(env, a), ask(env, b)
    approve(env, rid_a)
    assert consume(env.store, rid_b, b).reason_code == "deny_request_pending"
    assert consume(env.store, rid_b, a).reason_code == "deny_action_identity_mismatch"
    assert consume(env.store, rid_a, b).reason_code == "deny_action_identity_mismatch"


def test_a_retried_call_with_a_new_call_id_finds_its_approval(env: Env) -> None:
    rid = ask(env, act(call_id="toolu_1"))
    approve(env, rid)
    assert consume(env.store, rid, act(call_id="toolu_2")).allow is True


# ---------------------------------------------------------------- the ledger cross-check (Q20)


def test_a_store_row_flipped_to_approved_without_a_ledger_record_is_a_deny(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    rec = env.store.read(rid)
    assert rec is not None
    flipped = resolution_for(
        "approved",
        request_id=rid,
        action_identity=rec.action_identity,
        decided_at=env.store.now().isoformat(),
    )
    assert env.store.cas_status(rid, "pending", "approved", resolution=flipped, decided_at=flipped.decided_at)
    got = consume(env.store, rid, a)
    assert (got.allow, got.reason_code) == (False, "request_not_decisionable")
    assert env.store.read(rid).consumed_at is None  # type: ignore[union-attr]
    assert DECIDED_TYPE not in types(env)


def test_the_cross_check_finds_the_record_without_the_remembered_seq(env: Env) -> None:
    a = act()
    rid = ask(env, a)
    approve(env, rid)
    env.store.close()
    con = sqlite3.connect(env.root / "approvals" / "approvals.db")
    try:
        con.execute("UPDATE requests SET decided_seq = NULL WHERE request_id = ?", (rid,))
        con.commit()
    finally:
        con.close()
    again = env.reopen()
    try:
        assert consume(again.store, rid, a).allow is True
    finally:
        again.close()


def test_a_quorum_of_two_needs_the_final_record_for_the_allow(env: Env) -> None:
    a = act()
    body = good_request(action_identity=action_identity(a), ctx=a.ctx.model_dump(mode="json"))
    rid = env.store.create_or_get_by_identity(
        validate_request(body).request, quorum=Quorum(required=2, of=2)
    ).request_id
    approve(env, rid)  # alice, final False
    assert consume(env.store, rid, a).reason_code == "deny_request_pending"
    res = commit_answer(
        env.store,
        rid,
        principal="bob",
        value="approve",
        channel="terminal",
        tier=1,
        claim_id="cl_0123456789ab",
    )
    assert res.record is not None
    assert res.record.state is State.APPROVED
    assert consume(env.store, rid, a).allow is True
