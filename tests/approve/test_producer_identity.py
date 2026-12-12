"""AP-2, I9, §9.1: a producer's request binds a keyed digest that only the daemon can compute (7.14, #669).

The one path that takes a producer's own ``approval-request/1.0`` document is ``ApprovalIntake.submit``, which
the socket ``create`` op calls. The producer sends its ``arguments`` and no ``action_identity``: the daemon
computes the keyed ``args_digest`` (HMAC under the store key), builds the identity from it and stores that,
with the arguments redacted. ``consume`` takes the ``arguments`` again and recomputes. These tests pin:

* the stored identity cannot be recomputed without the store key (AP-2, I9);
* arguments that differ only in key order give the same identity;
* a ``create`` that carries an ``action_identity`` is ``request_invalid`` naming the field;
* a replay with other arguments is ``deny_action_identity_mismatch`` over the frame path (G6);
* create, approve and consume with the same arguments allows once (AP-2).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern import canonical
from agentgovern.approve.contract import RequestRejected, validate_request
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.approve.lifecycle import action_identity, arguments_digest, request_action
from agentgovern.intake.ask import AskService
from agentgovern.record.ledger.dedup import keyed_digest, local_key
from agentgovern.service import socket as svc
from tests.approve.intake_support import AskRig, approve, ask_rig, flood_ask, make_intake
from tests.approve.store.support import Env, open_env
from tests.approve.support import good_request, make_decision
from tests.canary import CANARIES

pytestmark = pytest.mark.req("AP-2", "G6")

NOW_MS = 1_800_000_000_000
SQL = {"sql": "drop table t1"}


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


@pytest.fixture
def stage(env: Env) -> ApprovalIntake:
    return make_intake(env)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[AskRig]:
    with ask_rig(tmp_path, make_decision()) as made:
        yield made


def document(**over: Any) -> dict[str, Any]:
    """A producer's document in the contract as it is now: the arguments, and no ``action_identity``."""
    body = good_request(**over)
    del body["action_identity"]
    return body


def identity_with(request_body: dict[str, Any], digest: str) -> str:
    """The identity the stage would store for ``request_body`` if its arguments digested to ``digest``."""
    request = validate_request(dict(request_body, action_identity="sha256:" + "0" * 64)).request
    return action_identity(request_action(request, digest))


# ---------------------------------------------------------------- create: the daemon computes the identity


def test_a_create_without_an_identity_is_stored_with_the_one_the_daemon_computes(
    env: Env, stage: ApprovalIntake
) -> None:
    """AP-2: the stored identity is the daemon's, built from the keyed digest of the producer's arguments."""
    body = document()
    record = stage.submit(body)
    assert record.action_identity == identity_with(body, arguments_digest(env.store, body["arguments"]))
    assert [r.request_id for r in env.store.list_pending()] == [record.request_id]


def test_the_stored_identity_of_a_producer_request_cannot_be_recomputed_without_the_store_key(
    env: Env, stage: ApprovalIntake
) -> None:
    """AP-2, I9: the arguments are guessable and the redacted copy is stored, but without the key a guess
    does not reproduce the identity, whether the guesser digests plain or keys with another key."""
    body = document(arguments={"pin": "1234"})
    record = stage.submit(body)
    exact = canonical.decimalize(body["arguments"])
    plain = canonical.digest(exact)
    assert record.action_identity != identity_with(body, plain)  # the old unkeyed form is not the identity
    assert record.action_identity != identity_with(body, keyed_digest(b"k" * 32, exact))  # nor another key
    key, _persistent = local_key(env.store.ledger)
    assert record.action_identity == identity_with(body, keyed_digest(key, exact))  # only the store key does


def test_arguments_that_differ_only_in_key_order_give_the_same_identity(
    env: Env, stage: ApprovalIntake
) -> None:
    """AP-2: the digest is over the canonical form, so key order is not a different action."""
    one = document(arguments={"a": 1, "b": {"x": "1", "y": "2"}})
    other = document(arguments={"b": {"y": "2", "x": "1"}, "a": 1})
    assert arguments_digest(env.store, one["arguments"]) == arguments_digest(env.store, other["arguments"])
    first = stage.submit(one)
    again = stage.submit(other)
    assert again.action_identity == first.action_identity
    assert again.request_id == first.request_id  # IN-63: the same action is the one request


def test_other_arguments_give_another_identity(env: Env, stage: ApprovalIntake) -> None:
    first = stage.submit(document(arguments={"sql": "drop table a"}))
    second = stage.submit(document(arguments={"sql": "drop table b"}))
    assert second.action_identity != first.action_identity
    assert len(env.store.list_pending()) == 2


def test_the_identity_binds_the_unredacted_arguments(env: Env, stage: ApprovalIntake) -> None:
    """I9: the stored arguments are redacted, but the identity was built from what the producer sent, so the
    redacted copy is a different action (two different secrets redact alike)."""
    secret = CANARIES[0]
    body = document(arguments={"note": secret.text})
    record = stage.submit(body)
    assert secret.marker not in str(record.arguments)
    redacted = stage.submit(dict(body, arguments=dict(record.arguments)))
    assert redacted.action_identity != record.action_identity
    assert redacted.request_id != record.request_id


# ---------------------------------------------------------------- an old-shape create is refused, by field


def test_a_create_that_carries_an_identity_is_request_invalid_naming_the_field(
    env: Env, stage: ApprovalIntake
) -> None:
    """The old contract sent an ``action_identity``. It is refused whatever the value, even a well-formed one,
    so an identity written for the old contract never matches and nothing is stored."""
    for value in (good_request()["action_identity"], "sha256:" + "0" * 64, "anything"):
        with pytest.raises(RequestRejected) as err:
            stage.submit(good_request(action_identity=value))
        assert err.value.reason == "request_invalid"
        assert err.value.field == "action_identity"
    assert env.store.list_pending() == []


def test_the_socket_create_op_refuses_an_old_shape_request_and_takes_the_new_one(
    env: Env, stage: ApprovalIntake
) -> None:
    service = AskService(env.store, raise_request=stage.submit)

    def create(body: dict[str, Any]) -> dict[str, Any]:
        frame = {"v": 1, "id": "t1", "phase": "ask", "payload": {"op": "create", "request": body}}
        with svc.peer_context(os.getuid()):
            return service.handle(frame)

    refused = create(good_request())
    assert refused["ok"] is False
    assert refused["error"]["reason"] == "request_invalid"
    assert "action_identity" in refused["error"]["message"]
    assert env.store.list_pending() == []
    accepted = create(document())
    assert accepted["ok"] is True
    assert accepted["payload"]["record"]["action_identity"].startswith("sha256:")
    assert len(env.store.list_pending()) == 1


# ---------------------------------------------------------------- consume: the same arguments, again (G6)


def producer_request(rig: AskRig, arguments: dict[str, Any]) -> str:
    """A producer's ``create`` for the call ``flood_ask(1)`` describes, with ``arguments``; the request id."""
    _action, ctx = flood_ask(1)
    return rig.intake.submit(document(ctx=ctx.model_dump(mode="json"), arguments=arguments)).request_id


def consume(rig: AskRig, request_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """The ``consume`` frame of a producer: the call it is about to run, and its arguments again."""
    action, ctx = flood_ask(1)
    reply = rig.rig.pipeline.handle(
        "pre",
        {
            "library": {
                "op": "consume",
                "observed_at": NOW_MS,
                "ctx": ctx.model_dump(mode="json"),
                "action": action.model_dump(mode="json"),
                "request_id": request_id,
                "arguments": arguments,
            }
        },
    )
    assert reply.ok, reply
    payload: dict[str, Any] = reply.payload
    return payload


def test_create_approve_consume_with_the_same_arguments_allows_once(rig: AskRig) -> None:
    """AP-2: the round trip of a producer. The approval is single use."""
    rid = producer_request(rig, SQL)
    assert consume(rig, rid, SQL)["reason_code"] == "deny_request_pending"
    approve(rig.store, rid)
    allowed = consume(rig, rid, SQL)
    assert (allowed["outcome"], allowed["reason_code"]) == ("allow", "allow_approved")
    again = consume(rig, rid, SQL)
    assert (again["outcome"], again["reason_code"]) == ("deny", "request_not_decisionable")


def test_a_replay_with_different_arguments_is_denied_over_the_frame_path_g6(rig: AskRig) -> None:
    """G6: an approval for one set of arguments is not an approval for another, and the refused replay uses
    nothing up."""
    rid = producer_request(rig, SQL)
    approve(rig.store, rid)
    replay = consume(rig, rid, {"sql": "drop table t2"})
    assert (replay["outcome"], replay["reason_code"]) == ("deny", "deny_action_identity_mismatch")
    assert rig.store.get(rid).consumed_at is None  # type: ignore[union-attr]
    assert consume(rig, rid, SQL)["outcome"] == "allow"


def test_the_arguments_of_consume_are_digested_by_the_daemon_not_taken_from_the_action(rig: AskRig) -> None:
    """The ``args_digest`` in the frame's ``action`` is ignored when ``arguments`` is sent, so a caller cannot
    supply the digest of other arguments (it has no key) and no digest of its own can match."""
    rid = producer_request(rig, SQL)
    approve(rig.store, rid)
    action, ctx = flood_ask(1)  # an action whose own digest is the plain digest of other arguments
    sent = {
        "op": "consume",
        "observed_at": NOW_MS,
        "ctx": ctx.model_dump(mode="json"),
        "action": action.model_dump(mode="json"),
        "request_id": rid,
    }
    without = rig.rig.pipeline.handle("pre", {"library": sent})  # no arguments: the action's own digest
    assert without.payload["reason_code"] == "deny_action_identity_mismatch"
    assert rig.store.get(rid).consumed_at is None  # type: ignore[union-attr]
    bad = rig.rig.pipeline.handle("pre", {"library": {**sent, "arguments": "not an object"}})
    assert bad.ok is False
    assert bad.reason == "socket_protocol_error"
    assert consume(rig, rid, SQL)["outcome"] == "allow"
