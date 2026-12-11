"""6.2 Intake from the decision stage: an ``ask`` raises one request (IN-60; design/approve.md §5.6, Q5).

The deny-then-retry flow of Q5(a) is tested here at the stage and through the real pipeline: the first ask
raises a request and is denied, a retry while pending is denied ``deny_request_pending``, a retry after
approval is allowed once.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentgovern.approve.card import render
from agentgovern.approve.contract import State, Trust
from agentgovern.approve.intake import REQUESTED_TYPE, ApprovalIntake
from agentgovern.decide.refusal import refusal_for, render_text
from agentgovern.decision import Outcome
from agentgovern.errors import AgentgovernError
from tests.approve.intake_support import Asker, approve, ask_rig, count, deny, make_intake, make_routing
from tests.approve.store.support import Env, open_env
from tests.approve.support import make_action, make_ctx, make_decision
from tests.intake.hook_support import payload, rig, tool_raw

pytestmark = pytest.mark.req("IN-60")

DECISION = "agentgovern.decision.evaluated.v1"
DENIED = "agentgovern.denied.v1"


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    e = open_env(tmp_path)
    yield e
    e.close()


@pytest.fixture
def stage(env: Env) -> ApprovalIntake:
    return make_intake(env)


# ---------------------------------------------------------------- the first ask


def test_an_ask_raises_one_pending_request_and_names_it_in_ask_id(env: Env, stage: ApprovalIntake) -> None:
    raised = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert raised.kind == "raised"
    assert raised.decision.ask_id == raised.request_id
    assert raised.decision.outcome is Outcome.DENY
    assert raised.decision.reason_code == "human_approval_required"
    stored = env.store.get(raised.request_id)
    assert stored is not None
    assert stored.state is State.PENDING
    assert [r.request_id for r in env.store.list_pending()] == [raised.request_id]
    assert count(env, "approval.requested.v1") == 1


def test_the_matched_rule_is_filled_from_the_decision_and_trusted(env: Env, stage: ApprovalIntake) -> None:
    raised = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert raised.record.matched_rule == "gate.destructive_shell"
    assert raised.record.trust["matched_rule"] is Trust.TRUSTED
    line = next(
        ln
        for blk in render(raised.record).blocks
        if blk.name == "Policy"
        for ln in blk.lines
        if ln.label == "matched rule"
    )
    assert (line.value, line.unknown) == ("gate.destructive_shell", False)


def test_a_decision_with_no_matched_rule_shows_unknown_on_the_card(env: Env, stage: ApprovalIntake) -> None:
    raised = stage.raise_request(make_action(), make_ctx(), make_decision(matched_rule=None))
    assert raised.record.matched_rule is None
    lines = [ln for blk in render(raised.record).blocks for ln in blk.lines if ln.label == "matched rule"]
    assert [ln.unknown for ln in lines] == [True]


def test_every_field_the_decision_stage_vouches_for_is_trusted(env: Env, stage: ApprovalIntake) -> None:
    got = stage.raise_request(make_action(), make_ctx(), make_decision()).record
    for name in ("reason_code", "policy_ref", "criticality", "class", "environment", "data_class"):
        assert got.trust[name] is Trust.TRUSTED, name
    assert (got.class_, got.criticality.value, got.alternatives) == ("irreversible", "high", ["fs.read"])
    assert got.blast_radius.reversibility == "irreversible"
    assert got.trust["blast_radius"] is Trust.TRUSTED
    assert got.trust["arguments"] is Trust.UNTRUSTED


def test_the_deadline_is_the_class_deadline_and_the_warning_is_before_it(
    env: Env, stage: ApprovalIntake
) -> None:
    got = stage.raise_request(make_action(), make_ctx(), make_decision()).record
    assert got.expires_at == "2030-01-01T00:05:00+00:00"
    assert got.warn_at == "2030-01-01T00:04:00+00:00"
    assert got.escalate_at is None


def test_the_requested_event_names_the_request_the_class_and_no_clamp(
    env: Env, stage: ApprovalIntake
) -> None:
    raised = stage.raise_request(make_action(), make_ctx(), make_decision())
    event = next(r for r in env.records() if r["type"] == REQUESTED_TYPE)
    body = event["payload"]
    assert body["request_id"] == raised.request_id
    assert (body["class"], body["tier"]) == ("irreversible", 1)
    assert body["matched_rule"] == "gate.destructive_shell"
    assert body["clamp"] is None
    assert event["ctx"]["session_id"] == "s1"


def test_the_session_tail_is_the_last_five_decisions_of_the_session(env: Env, stage: ApprovalIntake) -> None:
    for n in range(7):
        env.ledger.append(
            DECISION,
            {
                "action": {
                    "action": {"domain": "fs", "verb": f"v{'abcdefg'[n]}"},
                    "resource": {"tool": "Read"},
                },
                "decision": {"outcome": "allow"},
            },
            ctx=make_ctx().model_dump(mode="json"),
        )
    got = stage.raise_request(make_action(), make_ctx(), make_decision()).record
    assert [t.title for t in got.session_tail] == [f"fs.v{c} (Read)" for c in "cdefg"]
    assert {t.outcome for t in got.session_tail} == {"allow"}


def test_a_session_with_no_decision_on_record_has_an_empty_tail(env: Env, stage: ApprovalIntake) -> None:
    assert stage.raise_request(make_action(), make_ctx(), make_decision()).record.session_tail == []


# ---------------------------------------------------------------- the refusal text (Q5)


def test_the_refusal_tells_the_agent_to_stop_and_ask_the_user_to_approve_the_request(
    stage: ApprovalIntake,
) -> None:
    raised = stage.raise_request(make_action(), make_ctx(), make_decision())
    text = render_text(refusal_for(raised.decision))
    assert raised.request_id in text
    assert "Stop and ask the user to approve" in text
    assert "agentgovern pending" in text
    assert "then retry" in text
    assert "retryable=false" in text


def test_a_refusal_without_a_request_keeps_the_old_text(stage: ApprovalIntake) -> None:
    text = render_text(refusal_for(make_decision(outcome=Outcome.ASK)))
    assert "No approval can be requested yet" in text
    assert "agentgovern pending" not in text


# ---------------------------------------------------------------- deny-then-retry (Q5(a))


def test_a_retry_while_pending_is_denied_pending_with_the_same_text_and_asks_nobody(
    env: Env, stage: ApprovalIntake
) -> None:
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    again = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert again.kind == "pending"
    assert again.request_id == first.request_id
    assert again.decision.reason_code == "deny_request_pending"
    assert again.decision.outcome is Outcome.DENY
    assert first.request_id in render_text(refusal_for(again.decision))
    assert count(env, "approval.requested.v1") == 1
    assert len(env.store.list_pending()) == 1


def test_a_retry_after_approval_consumes_it_and_is_allowed_once(env: Env, stage: ApprovalIntake) -> None:
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    approve(env.store, first.request_id)
    retry = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert retry.kind == "consumed"
    assert retry.request_id == first.request_id
    assert (retry.decision.outcome, retry.decision.reason_code) == (Outcome.ALLOW, "allow_approved")
    assert retry.decision.ask_id == first.request_id
    stored = env.store.read(first.request_id)
    assert stored is not None
    assert stored.consumed_at is not None


def test_the_approval_is_single_use_a_second_retry_is_a_new_request(env: Env, stage: ApprovalIntake) -> None:
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    approve(env.store, first.request_id)
    assert stage.raise_request(make_action(), make_ctx(), make_decision()).kind == "consumed"
    third = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert third.kind == "raised"
    assert third.request_id != first.request_id
    assert third.decision.outcome is Outcome.DENY
    assert count(env, "approval.requested.v1") == 2


def test_a_retry_with_other_arguments_is_a_new_request_never_the_approved_one(
    env: Env, stage: ApprovalIntake
) -> None:
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    approve(env.store, first.request_id)
    other = stage.raise_request(make_action({"sql": "drop table other"}), make_ctx(), make_decision())
    assert other.kind == "raised"
    assert other.request_id != first.request_id
    assert other.decision.outcome is Outcome.DENY


def test_a_retry_in_another_session_does_not_use_the_approval(env: Env, stage: ApprovalIntake) -> None:
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    approve(env.store, first.request_id)
    ctx = make_ctx(session_id="s2")
    action = make_action().model_copy(update={"ctx": ctx})
    other = stage.raise_request(action, ctx, make_decision())
    assert other.kind == "raised"
    assert other.decision.outcome is Outcome.DENY


def test_an_approval_past_its_deadline_is_not_used(env: Env, stage: ApprovalIntake) -> None:
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    approve(env.store, first.request_id)
    env.advance(301)
    again = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert again.kind == "raised"
    assert again.request_id != first.request_id
    assert again.decision.outcome is Outcome.DENY


def test_a_retry_after_a_human_deny_returns_the_same_denied_request_and_asks_nobody(
    env: Env, stage: ApprovalIntake
) -> None:
    first = stage.raise_request(make_action(), make_ctx(), make_decision())
    deny(env.store, first.request_id)
    again = stage.raise_request(make_action(), make_ctx(), make_decision())
    assert again.kind == "resolved"
    assert again.request_id == first.request_id
    assert (again.decision.outcome, again.decision.reason_code) == (Outcome.DENY, "deny_denied")
    assert count(env, "approval.requested.v1") == 1


def test_an_ask_that_the_failure_path_made_keeps_its_failure_code(env: Env, stage: ApprovalIntake) -> None:
    ask = make_decision(reason_code="engine_unavailable", matched_rule=None)
    raised = stage.raise_request(make_action(), make_ctx(), ask)
    assert raised.record.reason_code == "engine_unavailable"
    assert raised.decision.reason_code == "engine_unavailable"
    assert raised.decision.ask_id == raised.request_id


# ---------------------------------------------------------------- failure is never an allow


def test_a_ledger_that_refuses_the_requested_event_leaves_no_pending_request(
    env: Env, stage: ApprovalIntake, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(event: Any) -> int:
        raise AgentgovernError(
            "audit_sink_error", what="The ledger refused.", now="Nothing.", next_step="Retry."
        )

    monkeypatch.setattr(env.store, "append_event", refuse)
    with pytest.raises(AgentgovernError) as err:
        stage.raise_request(make_action(), make_ctx(), make_decision())
    assert err.value.reason == "audit_sink_error"
    assert env.store.list_pending() == []


def test_an_unknown_class_is_a_config_error_and_stores_nothing(env: Env) -> None:
    routing = make_routing()
    broken = type(routing)(  # a routing whose class table lacks the fall-back class
        {}, routing.rosters, routing.channels, routing.mapping, routing.max_request_bytes
    )
    with pytest.raises(AgentgovernError) as err:
        ApprovalIntake(env.store, broken).raise_request(make_action(), make_ctx(), make_decision())
    assert err.value.reason == "config_invalid"
    assert env.store.list_pending() == []


# ---------------------------------------------------------------- through the real pipeline


def test_an_ask_through_the_pipeline_raises_one_request_and_records_its_id(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision()) as a:
        answer = a.send(1)["answer"]
        assert a.denied_with(answer) == "human_approval_required"
        pending = a.store.list_pending()
        assert len(pending) == 1
        denied = a.rig.of_type("denied.v1")
        assert len(denied) == 1
        assert denied[0]["payload"]["request_id"] == pending[0].request_id
        assert denied[0]["payload"]["decision"]["ask_id"] == pending[0].request_id
        assert len(a.rig.of_type("approval.requested.v1")) == 1


def test_the_pipeline_retry_is_denied_pending_then_allowed_once_after_approval(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision()) as a:
        a.send(1, tool_use_id="tu-1")
        rid = a.store.list_pending()[0].request_id
        pending = a.send(1, tool_use_id="tu-2")["answer"]  # a retry carries a new tool_use_id (Q5)
        assert a.denied_with(pending) == "deny_request_pending"
        approve(a.store, rid)
        allowed = a.send(1, tool_use_id="tu-3")["answer"]
        assert allowed == ""  # the hook prints nothing for an allow
        decided = [r for r in a.rig.of_type("decision.evaluated.v1") if r["payload"].get("request_id") == rid]
        assert len(decided) == 1
        assert decided[0]["payload"]["decision"]["reason_code"] == "allow_approved"
        assert decided[0]["payload"]["authorization"] == {
            "source": "human-once",
            "taxonomy": 1,
            "request_id": rid,
        }
        again = a.send(1, tool_use_id="tu-4")["answer"]  # single use: the approval is gone
        assert a.denied_with(again) == "human_approval_required"
        assert len(a.store.list_pending()) == 1
        assert a.store.list_pending()[0].request_id != rid


def test_a_shadow_ask_raises_no_request(tmp_path: Path) -> None:
    with ask_rig(tmp_path, make_decision(shadow=True)) as a:
        assert a.send(1)["answer"] == ""  # shadow lets the call run
        assert a.store.list_pending() == []
        assert a.rig.of_type("approval.requested.v1") == []
        recorded = a.rig.of_type("decision.evaluated.v1")
        assert recorded[0]["payload"]["decision"]["outcome"] == "ask"
        assert "request_id" not in recorded[0]["payload"]


def test_a_stage_that_fails_is_a_deny_never_an_allow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with ask_rig(tmp_path, make_decision()) as a:

        def boom(*args: object, **kw: object) -> None:
            raise RuntimeError("the store fell over")

        monkeypatch.setattr(a.intake, "raise_request", boom)
        answer = a.send(1)["answer"]
        assert a.denied_with(answer) == "approval_store_unavailable"


def test_without_an_approval_stage_an_ask_is_only_denied(tmp_path: Path) -> None:
    with rig(tmp_path / "store", decider=Asker(make_decision())) as r:
        reply = r.pipeline.handle("pre", payload(tool_raw(1)))
        assert json.loads(reply.payload["answer"])["deny"] == "human_approval_required"
        assert r.of_type("approval.requested.v1") == []
        assert "request_id" not in r.of_type("denied.v1")[0]["payload"]
