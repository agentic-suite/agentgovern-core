"""Library ``ask()``, ``wait()`` and ``cancel()`` (6.24; design/approve.md §5.8, §6.3, §9, Q6).

The SDK reaches the approval stage through library frames; ``FakeStage`` answers them in memory with the
rules of the design (``tests/approve/frames.py``). What is proved here: a policy deny is never upgraded
(Q6), a request is bound to the action and not to the call id (AP-2, Q4), ``wait()`` returns the
``resolution/1.0`` document (AP-6), expiry is a deny with no retry (AP-3, AP-6) and a cancel never leaves a
request pending (AP-7).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from agentgovern import sdk
from agentgovern.approve.contract import Resolution
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.sdk import ApprovalResolution
from tests.approve.frames import PRINCIPAL, FakeStage, ask_decision
from tests.approve.support import make_action

pytestmark = pytest.mark.req("IN-63", "AP-2", "AP-6", "AP-7")


class _Wake:
    """Stands in for the poll sleep: each wait moves the fake clock on and may run a step (a person
    answering)."""

    def __init__(self, stage: FakeStage, steps: list[Callable[[], None]]) -> None:
        self.stage, self.steps = stage, steps
        self.waits = 0

    def wait(self, seconds: float) -> None:
        self.waits += 1
        self.stage.clock.advance(seconds)
        if self.steps:
            self.steps.pop(0)()


@pytest.fixture
def stage(monkeypatch: pytest.MonkeyPatch) -> FakeStage:
    fake = FakeStage()
    monkeypatch.setattr(sdk, "_engine", lambda: fake)
    monkeypatch.setattr(sdk, "_CLOCK", fake.clock)
    monkeypatch.setattr(sdk, "_WAKE", _Wake(fake, []))
    return fake


def denying(code: str = "policy_deny") -> Decision:
    return Decision(
        outcome=Outcome.DENY, reason_code=code, criticality=Criticality.HIGH, explanation="Policy says no."
    )


# ---- Q6(a): ask evaluates first --------------------------------------------------------------


def test_a_policy_deny_returns_a_deny_resolution_and_raises_no_request(stage: FakeStage) -> None:
    stage.decision = denying("destructive_shell")
    request = sdk.ask(make_action())
    assert request.has_request is False
    assert request.request_id == "unrecorded"
    assert (request.resolution.outcome, request.resolution.reason_code) == ("deny", "destructive_shell")
    assert request.resolution.request_id is None
    assert stage.rows == {}  # a deny is never upgraded: the stage refused the ask
    assert request.wait_sync() == request.resolution
    assert request.cancel() == request.resolution  # nothing to cancel, nothing sent
    assert stage.count("cancel") == 0


@pytest.mark.parametrize("outcome", [Outcome.ASK, Outcome.ALLOW])
def test_any_other_outcome_raises_one_request_because_the_caller_asked_for_a_human(
    stage: FakeStage, outcome: Outcome
) -> None:
    stage.decision = stage.decision.model_copy(update={"outcome": outcome})
    request = sdk.ask(make_action(), expires_in=120)
    assert request.has_request
    assert request.request_id.startswith("req_")
    assert stage.count("ask") == 1
    sent = next(body for name, body in stage.calls if name == "ask")
    assert sent["expires_in"] == 120
    assert "decision" not in sent  # the stage decides the action itself; the caller sends none (IN-62)


def test_a_request_starts_pending_and_a_pending_resolution_is_still_a_deny(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    res = request.resolution
    assert (res.status, res.outcome, res.reason_code) == ("pending", "deny", "human_approval_required")
    assert res.decided_at is None
    assert res.resolved is False
    assert request.action_identity is not None
    assert request.action_identity.startswith("sha256:")
    assert request.run_id == make_action().ctx.run_id
    assert request.expires_at is not None


def test_a_failure_in_the_stage_is_a_deny_and_no_request(stage: FakeStage) -> None:
    stage.failing = {"ask"}
    request = sdk.ask(make_action())
    assert request.has_request is False
    assert (request.resolution.outcome, request.resolution.reason_code) == ("deny", "audit_sink_error")


def test_a_reply_the_contract_refuses_is_a_deny(stage: FakeStage, monkeypatch: pytest.MonkeyPatch) -> None:
    real = stage._op_ask

    def broken(**body: Any) -> dict[str, Any]:
        reply = real(**body)
        reply["resolution"] = {**reply["resolution"], "outcome": "allow"}  # allow while pending
        return reply

    monkeypatch.setattr(stage, "_op_ask", broken)
    request = sdk.ask(make_action())
    assert (request.resolution.outcome, request.has_request) == ("deny", False)


@pytest.mark.parametrize("bad", [0, -1, 1.5, True])
def test_expires_in_is_a_positive_int(stage: FakeStage, bad: Any) -> None:
    with pytest.raises(ValueError, match="expires_in"):
        sdk.ask(make_action(), expires_in=bad)


def test_a_value_that_is_not_an_action_is_a_deny(stage: FakeStage) -> None:
    request = sdk.ask({"tool": "x"}, expires_in=60)  # type: ignore[arg-type]
    assert (request.resolution.outcome, request.resolution.reason_code) == ("deny", "intake_adapter_failed")
    assert stage.calls == []


# ---- AP-2 and Q4: bound to the action, not to the call id ------------------------------------


def test_the_same_call_asked_again_is_the_same_request_whatever_its_call_id(stage: FakeStage) -> None:
    action = make_action()
    again = action.model_copy(update={"id": "call-2"})  # a retried call carries a new id (Q4, Q5)
    first, second = sdk.ask(action), sdk.ask(again)
    assert first.request_id == second.request_id
    assert first.action_identity == second.action_identity
    assert len(stage.rows) == 1  # IN-63: one request


def test_a_changed_argument_is_a_new_request_with_a_new_identity(stage: FakeStage) -> None:
    first = sdk.ask(make_action({"sql": "drop table t"}))
    second = sdk.ask(make_action({"sql": "drop table u"}))
    assert first.request_id != second.request_id
    assert first.action_identity != second.action_identity


# ---- wait: the resolution/1.0 document (AP-6) ------------------------------------------------


def test_wait_returns_the_approval_with_who_answered(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    stage.answer(request.request_id, "approve")
    resolved = request.wait_sync()
    assert resolved.status == "approved"
    assert (resolved.outcome, resolved.reason_code, resolved.answered_by) == (
        "allow",
        "allow_approved",
        PRINCIPAL,
    )
    assert resolved.action_identity == request.action_identity
    assert resolved.decided_at is not None
    Resolution.model_validate(resolved.model_dump(mode="json"))  # it is a resolution/1.0 document


# ---- M6-CR-REV-1: only consume yields an allow (AP-2, G7, §9.2) -----------------------------


@pytest.mark.req("G7")
def test_wait_consumes_the_approval_once_and_a_second_wait_is_a_deny(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    stage.answer(request.request_id, "approve")
    first = request.wait_sync()
    assert (first.outcome, first.status) == ("allow", "approved")
    assert stage.count("consume") == 1
    assert stage.rows[request.request_id].consumed
    second = request.wait_sync()
    assert (second.outcome, second.reason_code) == ("deny", "request_not_decisionable")
    assert request.wait_sync().outcome == "deny"


@pytest.mark.req("G7")
def test_an_approval_waited_on_after_its_deadline_is_a_deny_and_not_consumed(stage: FakeStage) -> None:
    request = sdk.ask(make_action(), expires_in=60)
    stage.answer(request.request_id, "approve")  # approved at once, then nobody waits
    stage.expire(request.request_id)
    late = request.wait_sync()
    assert (late.outcome, late.reason_code, late.status) == ("deny", "human_approval_timeout", "expired")
    assert not stage.rows[request.request_id].consumed
    assert request.wait_sync().outcome == "deny"


@pytest.mark.req("G7")
def test_a_wait_after_another_path_used_the_approval_is_a_deny(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    stage.answer(request.request_id, "approve")
    stage.rows[request.request_id].consumed = True  # the enforcer ran the call
    resolved = request.wait_sync()
    assert (resolved.outcome, resolved.reason_code) == ("deny", "request_not_decisionable")


@pytest.mark.req("G7")
def test_a_request_that_holds_no_action_to_consume_never_yields_an_allow(stage: FakeStage) -> None:
    real = sdk.ask(make_action())
    stage.answer(real.request_id, "approve")
    unbound = sdk.ApprovalRequest(
        request_id=real.request_id,
        action_id=real.action_id,
        expires_in=real.expires_in,
        resolution=real.resolution,
        action_identity=real.action_identity,
        expires_at=real.expires_at,
        run_id=real.run_id,
    )
    assert unbound.wait_sync().outcome == "deny"
    assert stage.count("consume") == 0


def test_wait_polls_until_a_person_answers(stage: FakeStage, monkeypatch: pytest.MonkeyPatch) -> None:
    request = sdk.ask(make_action())

    def deny() -> None:
        stage.answer(request.request_id, "deny")

    wake = _Wake(stage, [lambda: None, deny])
    monkeypatch.setattr(sdk, "_WAKE", wake)
    resolved = request.wait_sync()
    assert (resolved.status, resolved.outcome, resolved.reason_code) == ("denied", "deny", "deny_denied")
    assert wake.waits == 2


def test_expiry_is_a_deny_that_is_not_retryable_with_a_rescope_hint(stage: FakeStage) -> None:
    request = sdk.ask(make_action(), expires_in=60)
    stage.expire(request.request_id)
    resolved = request.wait_sync()
    assert (resolved.status, resolved.outcome) == ("expired", "deny")
    assert resolved.reason_code == "human_approval_timeout"
    assert resolved.retryable is False
    assert resolved.rescope_hint
    assert resolved.answered_by is None  # no person answered: never a made-up name


def test_a_store_that_did_not_expire_the_request_still_ends_in_a_deny_at_the_deadline(
    stage: FakeStage, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = sdk.ask(make_action(), expires_in=60)
    pending = stage._document(stage.rows[request.request_id], "status")
    monkeypatch.setattr(stage, "_op_resolve", lambda **_b: {"resolution": pending})  # never says expired
    resolved = request.wait_sync()
    assert (resolved.outcome, resolved.reason_code, resolved.retryable) == (
        "deny",
        "human_approval_timeout",
        False,
    )
    assert (
        stage.clock.now() >= stage.rows[request.request_id].expires_at
    )  # it waited out the deadline, no more


def test_an_unreadable_store_while_waiting_is_a_deny(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    stage.failing = {"resolve"}
    resolved = request.wait_sync()
    assert (resolved.outcome, resolved.reason_code) == ("deny", "audit_sink_error")


def test_the_async_twins(stage: FakeStage) -> None:
    async def flow() -> tuple[ApprovalResolution, ApprovalResolution]:
        request = await sdk.aask(make_action())
        stage.answer(request.request_id, "approve")
        other = await sdk.aask(make_action({"sql": "drop table u"}))
        return await request.wait(), await other.acancel()

    approved, cancelled = asyncio.run(flow())
    assert (approved.status, cancelled.status) == ("approved", "cancelled")


# ---- cancel (AP-7) ---------------------------------------------------------------------------


def test_cancel_ends_a_pending_request_as_cancelled_never_orphaned(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    cancelled = request.cancel()
    assert (cancelled.status, cancelled.outcome, cancelled.reason_code) == (
        "cancelled",
        "deny",
        "request_cancelled",
    )
    assert cancelled.retryable is False
    assert stage.rows[request.request_id].state == "cancelled"
    assert request.wait_sync().status == "cancelled"  # a waiter learns the same
    assert stage.answer(request.request_id) is False  # terminal is terminal: a late answer changes nothing


def test_cancel_names_the_run_that_raised_the_request(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    request.cancel()
    sent = next(body for name, body in stage.calls if name == "cancel")
    assert sent["run_id"] == make_action().ctx.run_id


def test_cancel_after_the_answer_returns_the_answer_and_changes_nothing(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    stage.answer(request.request_id, "approve")
    assert request.cancel().status == "approved"
    assert stage.rows[request.request_id].state == "approved"


def test_a_cancel_the_stage_refuses_is_a_deny_not_a_cancelled_request(stage: FakeStage) -> None:
    request = sdk.ask(make_action())
    stage.failing = {"cancel"}
    refused = request.cancel()
    assert (refused.outcome, refused.reason_code) == ("deny", "audit_sink_error")
    assert stage.rows[request.request_id].state == "pending"


def test_ask_is_listed_in_the_public_surface() -> None:
    assert {"ApprovalRequest", "ApprovalResolution", "ask", "aask"} <= set(sdk.__all__)
    assert ask_decision().outcome is Outcome.ASK
