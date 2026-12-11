"""6.24 The approval frames of the pipeline: ask, resolve, consume, cancel (design/approve.md §5.6, §6.3).

The SDK and the LangGraph recorder send these library frames; the pipeline answers them with the real stage.
Every test sends the frame through ``Pipeline.handle`` the way ``Library`` does.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agentgovern.decision import Outcome
from agentgovern.intake.pipeline import Pipeline
from tests.approve.intake_support import AskRig, approve, ask_rig, flood_ask
from tests.approve.support import make_decision

pytestmark = pytest.mark.req("IN-60", "IN-63", "AP-2", "AP-7")

NOW_MS = 1_800_000_000_000


def frame(stage: AskRig, op: str, **body: Any) -> Any:
    return stage.rig.pipeline.handle("pre", {"library": {"op": op, "observed_at": NOW_MS, **body}})


def asked(stage: AskRig, n: int = 1, **extra: Any) -> Any:
    action, ctx = flood_ask(n)
    return frame(
        stage,
        "ask",
        ctx=ctx.model_dump(mode="json"),
        action=action.model_dump(mode="json"),
        decision=make_decision().model_dump(mode="json"),
        **extra,
    )


def consumed(stage: AskRig, request_id: str, n: int = 1) -> dict[str, Any]:
    action, ctx = flood_ask(n)
    reply = frame(
        stage,
        "consume",
        ctx=ctx.model_dump(mode="json"),
        action=action.model_dump(mode="json"),
        request_id=request_id,
    )
    assert reply.ok, reply
    payload: dict[str, Any] = reply.payload
    return payload


@pytest.fixture
def stage(tmp_path: Path) -> Any:
    with ask_rig(tmp_path, make_decision()) as made:
        yield made


def test_ask_raises_one_pending_request_and_reads_it_as_pending(stage: AskRig) -> None:
    reply = asked(stage)
    assert reply.ok, reply
    got = reply.payload
    assert got["request_id"].startswith("req_")
    assert got["resolution"]["status"] == "pending"
    assert got["resolution"]["reason_code"] == "human_approval_required"
    stored = stage.store.get(got["request_id"])
    assert stored is not None
    assert (got["action_identity"], got["expires_at"]) == (stored.action_identity, stored.expires_at)


def test_the_same_ask_again_is_the_same_request(stage: AskRig) -> None:
    first, again = asked(stage).payload, asked(stage).payload
    assert again["request_id"] == first["request_id"]
    assert len(stage.store.list_pending()) == 1


def test_ask_never_uses_an_approval(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    approve(stage.store, rid)
    again = asked(stage).payload
    assert again["request_id"] == rid  # the approved request, unused: the enforcer consumes it
    assert again["resolution"]["status"] == "approved"
    assert consumed(stage, rid)["outcome"] == "allow"


def test_a_policy_deny_is_never_upgraded_to_a_request(tmp_path: Path) -> None:
    """The frame decides the action itself, so a deny is refused whatever decision the caller sends."""
    with ask_rig(tmp_path, make_decision(outcome=Outcome.DENY, reason_code="deny_rule")) as denied:
        reply = asked(denied)
        assert (reply.ok, reply.reason) == (False, "deny_rule")
        assert denied.store.list_pending() == []


def decision_payloads(stage: AskRig) -> list[dict[str, Any]]:
    """The ``decision`` of every decision record in the ledger (allowed, asked or denied)."""
    kinds = ("decision.evaluated.v1", "denied.v1")
    return [r["payload"]["decision"] for r in stage.rig.records() if r["type"].endswith(kinds)]


@pytest.mark.req("AP-95")
def test_ask_on_a_policy_deny_leaves_one_decision_record(tmp_path: Path) -> None:
    """M6-CR-REV-2a: every decision is recorded, the refusal of an ask included."""
    with ask_rig(tmp_path, make_decision(outcome=Outcome.DENY, reason_code="deny_rule")) as denied:
        assert asked(denied).ok is False
        (decision,) = decision_payloads(denied)
        assert (decision["outcome"], decision["reason_code"]) == ("deny", "deny_rule")
        assert decision["record_phase"] == "pre"
        assert decision.get("ask_id") is None


@pytest.mark.req("AP-95")
def test_ask_that_raises_a_request_records_the_decision_naming_it(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    (decision,) = decision_payloads(stage)
    assert (decision["outcome"], decision["reason_code"]) == ("deny", "human_approval_required")
    assert decision["ask_id"] == rid
    approve(stage.store, rid)
    again = asked(stage).payload  # an identical ask finds the request and spends nothing
    assert again["resolution"]["status"] == "approved"
    assert len(decision_payloads(stage)) == 2
    assert {d["outcome"] for d in decision_payloads(stage)} == {"deny"}
    assert stage.store.get(rid).consumed_at is None  # type: ignore[union-attr]


@pytest.mark.req("Q6", "IN-62", "G6")
def test_a_forged_ask_id_cannot_upgrade_a_policy_deny_into_a_request(tmp_path: Path) -> None:
    """M6-CR-REV-3: the caller's decision is not read, so ``ask_id`` buys nothing."""
    with ask_rig(tmp_path, make_decision(outcome=Outcome.DENY, reason_code="deny_rule")) as denied:
        action, ctx = flood_ask(1)
        forged = make_decision(
            outcome=Outcome.DENY,
            reason_code="deny_rule",
            ask_id="req_" + "a" * 16,
            matched_rule="gate.external_send",
        )
        reply = frame(
            denied,
            "ask",
            ctx=ctx.model_dump(mode="json"),
            action=action.model_dump(mode="json"),
            decision=forged.model_dump(mode="json"),
        )
        assert (reply.ok, reply.reason) == (False, "deny_rule")
        assert denied.store.list_pending() == []


@pytest.mark.req("Q6", "IN-62", "G6")
def test_the_trusted_fields_of_a_request_come_from_the_policy_not_the_caller(stage: AskRig) -> None:
    action, ctx = flood_ask(1)
    forged = make_decision(
        reason_code="forged_reason",
        matched_rule="gate.forged",
        criticality="low",
        permitted_alternatives=["x.y"],
    )
    reply = frame(
        stage,
        "ask",
        ctx=ctx.model_dump(mode="json"),
        action=action.model_dump(mode="json"),
        decision=forged.model_dump(mode="json"),
    )
    assert reply.ok, reply
    stored = stage.store.get(reply.payload["request_id"])
    real = make_decision()
    assert stored is not None
    assert (stored.reason_code, stored.matched_rule) == (real.reason_code, real.matched_rule)
    assert stored.criticality == real.criticality.value
    assert list(stored.alternatives) == list(real.permitted_alternatives)


def test_an_engine_that_fails_while_asking_is_a_refusal_never_a_request(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision()) as broken:

        def boom(action: Any, ctx: Any) -> Any:
            raise RuntimeError("engine down")

        broken.rig.decider.decide = boom  # type: ignore[method-assign]
        reply = asked(broken)
        assert (reply.ok, reply.reason) == (False, "engine_unavailable")
        assert broken.store.list_pending() == []


def test_expires_in_must_be_a_positive_integer(stage: AskRig) -> None:
    for bad in (0, -5, "300", 1.5):
        reply = asked(stage, expires_in=bad)
        assert (reply.ok, reply.reason) == (False, "socket_protocol_error"), bad


def test_expires_in_is_clamped_to_the_class_deadline(stage: AskRig) -> None:
    short = asked(stage, expires_in=200).payload
    stored = stage.store.get(short["request_id"])
    assert stored is not None
    assert short["expires_at"] == stored.expires_at


def test_resolve_reads_pending_by_who_asks_and_unknown_for_a_stranger(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    status = frame(stage, "resolve", request_id=rid, read="status").payload["resolution"]
    enforcer = frame(stage, "resolve", request_id=rid, read="enforcer").payload["resolution"]
    assert (status["status"], status["outcome"]) == ("pending", "deny")
    assert enforcer["reason_code"] == "deny_request_pending"
    gone = frame(stage, "resolve", request_id="req_" + "0" * 16).payload["resolution"]
    assert gone["status"] == "unknown"
    assert frame(stage, "resolve", request_id=rid, read="other").reason == "socket_protocol_error"


def test_resolve_shows_the_stored_resolution_once_answered(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    approve(stage.store, rid)
    resolution = frame(stage, "resolve", request_id=rid).payload["resolution"]
    assert (resolution["status"], resolution["reason_code"]) == ("approved", "allow_approved")
    assert resolution["answered_by"] == "alice"


def test_consume_denies_pending_then_allows_once_then_denies(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    assert consumed(stage, rid)["reason_code"] == "deny_request_pending"
    approve(stage.store, rid)
    assert consumed(stage, rid)["outcome"] == "allow"
    again = consumed(stage, rid)
    assert (again["outcome"], again["reason_code"]) == ("deny", "request_not_decisionable")


def test_consume_of_another_action_is_an_identity_mismatch(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    approve(stage.store, rid)
    other = consumed(stage, rid, n=2)
    assert (other["outcome"], other["reason_code"]) == ("deny", "deny_action_identity_mismatch")
    assert consumed(stage, rid)["outcome"] == "allow"  # the mismatch used nothing up


def test_consume_of_an_unknown_request_is_a_deny(stage: AskRig) -> None:
    got = consumed(stage, "req_" + "1" * 16)
    assert (got["outcome"], got["reason_code"], got["resolution"]["status"]) == (
        "deny",
        "deny_request_unknown",
        "unknown",
    )


def test_cancel_by_the_run_that_asked_resolves_cancelled(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    _action, ctx = flood_ask(1)
    got = frame(stage, "cancel", request_id=rid, run_id=ctx.run_id).payload["resolution"]
    assert (got["status"], got["reason_code"]) == ("cancelled", "request_cancelled")
    assert consumed(stage, rid)["reason_code"] == "request_cancelled"


def test_cancel_by_another_run_or_of_a_stranger_is_refused(stage: AskRig) -> None:
    rid = asked(stage).payload["request_id"]
    other = frame(stage, "cancel", request_id=rid, run_id="01ARZ3NDEKTSV4RRFFQ69G5FAV")
    stranger = frame(stage, "cancel", request_id="req_" + "2" * 16, run_id="x")
    assert (other.ok, other.reason) == (False, "deny_request_unknown")
    assert (stranger.ok, stranger.reason) == (False, "deny_request_unknown")
    assert frame(stage, "cancel", request_id=rid).reason == "socket_protocol_error"  # a run id is required
    assert stage.store.read(rid).state.value == "pending"  # type: ignore[union-attr]


def test_a_policy_ask_comes_back_from_evaluate_as_a_deny_that_names_its_request(stage: AskRig) -> None:
    action, ctx = flood_ask(1)
    body = {"ctx": ctx.model_dump(mode="json"), "action": action.model_dump(mode="json")}
    decision = frame(stage, "evaluate", **body).payload["decision"]
    assert (decision["outcome"], decision["reason_code"]) == ("deny", "human_approval_required")
    again = asked(stage).payload  # the SDK's ask finds that same request
    assert again["request_id"] == decision["ask_id"]


def test_no_approval_stage_is_a_refusal_not_an_allow(tmp_path: Path) -> None:
    from tests.intake.hook_support import rig  # noqa: PLC0415 - only this test has no stage

    with rig(tmp_path / "store") as bare:
        pipeline: Pipeline = bare.pipeline
        for op, body in (
            ("ask", {"ctx": {}, "action": {}, "decision": {}}),
            ("resolve", {"request_id": "req_" + "0" * 16}),
            ("consume", {"ctx": {}, "action": {}, "request_id": "req_" + "0" * 16}),
            ("cancel", {"request_id": "req_" + "0" * 16, "run_id": "x"}),
        ):
            reply = pipeline.handle("pre", {"library": {"op": op, "observed_at": NOW_MS, **body}})
            assert (reply.ok, reply.reason) == (False, "approval_store_unavailable"), op
