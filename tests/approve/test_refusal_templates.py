"""The refusal templates cover every approval code the stage returns (6.9; design/approve.md §6.2, §20.1).

An agent reads the refusal, so a code with no template would show only its registry summary and the generic
hint. Each code below is one the approval stage answers with; each has a curated sentence, shows no request
text, and is not retryable (`RETRYABLE` holds no approve code, §6.2).
"""

from __future__ import annotations

import pytest

from agentgovern.decide.refusal import RETRYABLE, TEMPLATES, refusal_for, render_text
from agentgovern.decision import Criticality, Decision, Outcome

pytestmark = pytest.mark.req("AP-6", "AP-7", "AP-43")

#: §6.2 and §6.3: what the stage answers a caller with, besides ``allow_approved`` and the human's own deny.
APPROVAL_CODES = (
    "human_approval_required",
    "human_approval_timeout",
    "deny_request_pending",
    "deny_request_unknown",
    "deny_action_identity_mismatch",
    "flood_throttled",
    "request_cancelled",
    "crash_recovered",
    "request_not_decisionable",
)
REQUEST = "req_0123456789abcdef"


def refused(code: str, *, ask_id: str | None = None) -> Decision:
    return Decision(
        outcome=Outcome.DENY,
        reason_code=code,
        criticality=Criticality.HIGH,
        explanation="Denied by rule gate.secret_rule with CANARYargument77.",
        matched_rule="gate.secret_rule",
        ask_id=ask_id,
    )


@pytest.mark.parametrize("code", APPROVAL_CODES)
def test_every_approval_code_has_its_own_template(code: str) -> None:
    assert code in TEMPLATES
    message, hint = TEMPLATES[code]
    assert message.endswith(".")
    assert hint.endswith(".")
    got = refusal_for(refused(code))
    assert (got.message, got.hint) == (message, hint)
    assert got.retryable is False
    assert code not in RETRYABLE


@pytest.mark.parametrize("code", APPROVAL_CODES)
def test_the_text_names_the_code_and_nothing_from_the_rule_or_the_call(code: str) -> None:
    text = render_text(refusal_for(refused(code)))
    assert f"({code})" in text
    assert "gate.secret_rule" not in text
    assert "CANARYargument77" not in text
    assert text.endswith("retryable=false")


@pytest.mark.parametrize("code", ["human_approval_required", "deny_request_pending"])
def test_a_pending_request_still_says_stop_and_ask_the_user_to_approve_it(code: str) -> None:
    """Q5(a): the model cannot know when the human answered, so it is told to stop and ask, not to retry."""
    text = render_text(refusal_for(refused(code, ask_id=REQUEST)))
    want = f"Stop and ask the user to approve {REQUEST} with `agentgovern pending`, then retry the same call."
    assert want in text


@pytest.mark.parametrize(
    "code",
    [
        "deny_request_unknown",
        "request_not_decisionable",
        "request_cancelled",
        "flood_throttled",
        "crash_recovered",
        "deny_action_identity_mismatch",
        "human_approval_timeout",
    ],
)
def test_a_resolved_request_never_tells_the_agent_to_wait_for_an_approval(code: str) -> None:
    """Only a pending request is approved by asking the user; the others say what to do instead."""
    text = render_text(refusal_for(refused(code, ask_id=REQUEST)))
    assert "Stop and ask the user to approve" not in text
    assert REQUEST not in text
