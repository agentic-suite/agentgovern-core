"""Refusals the agent can read and replan around (3.23, BX-4, EN-1; design/decide.md §15).

One renderer for every adapter: a per-code template, never the rule id or the operator explanation,
never argument text, and ``retryable`` from the §15.2 table.
"""

from __future__ import annotations

import copy
import json
import pickle
import re
from collections.abc import Callable

import pytest
from pydantic import ValidationError

from agentgovern.action import load_vocabulary
from agentgovern.decide import failure
from agentgovern.decide import refusal as rf
from agentgovern.decision import Criticality, Decision, Outcome
from agentgovern.errors import REASON_CODES
from agentgovern.intake import hookclient

pytestmark = pytest.mark.req("BX-4", "EN-1", "DE-7")

#: design/decide.md §15.2: the same call may succeed later with no change.
RETRYABLE = {
    "rate_limited",
    "engine_unavailable",
    "evaluation_timeout",
    "session_store_unavailable",
    "daemon_unreachable",
    "daemon_timeout",
}
#: §15.2 names these as not retryable.
NOT_RETRYABLE = {
    "policy_match",
    "default_deny",
    "irreversible_action",
    "human_gate_required",
    "agent_probation",
    "unknown_action",
    "policy_unavailable",
    "policy_evaluation_error",
    "human_approval_required",
    "human_approval_timeout",
}
#: The §15.1 text shape: ``agentgovern refused this action ({code}). {message} {hint} retryable=…``.
SHAPE = re.compile(
    r"^agentgovern refused this action \((?P<code>[a-z0-9_]+)\)\. (?P<body>.+) retryable=(?P<r>true|false)$"
)
REFUSING = (Outcome.DENY, Outcome.ASK, Outcome.RATE_LIMIT, Outcome.STOP)
RULE = "deny.secret_rule_name_42"
ARGUMENT = "CANARYargument77 rm -rf /srv/prod"


def decision(outcome: Outcome = Outcome.DENY, code: str = "policy_match", **extra: object) -> Decision:
    return Decision(
        outcome=outcome,
        reason_code=code,
        criticality=Criticality.HIGH,
        explanation=f"Denied by rule {RULE} for {ARGUMENT}.",  # operator text: never shown to the agent
        matched_rule=RULE,
        **extra,
    )


# ---- the model and the text -------------------------------------------------------------------


def test_a_refusal_carries_the_fields_of_section_15_1() -> None:
    got = rf.refusal_for(decision(Outcome.DENY, "default_deny"))
    assert got.model_dump() == {
        "code": "default_deny",
        "outcome": "deny",
        "message": "No policy rule allows this action.",
        "hint": "Choose an action the policy allows, or ask the owner to add a rule for this one.",
        "retryable": False,
        "retry_after": None,
        "alternatives": [],
    }


def test_the_text_keeps_the_shape_the_hook_answer_has_today() -> None:
    text = rf.render_text(rf.refusal_for(decision(Outcome.DENY, "default_deny")))
    assert text == (
        "agentgovern refused this action (default_deny). No policy rule allows this action. "
        "Choose an action the policy allows, or ask the owner to add a rule for this one. retryable=false"
    )


def test_an_unregistered_code_renders_the_generic_sentence_and_hint() -> None:
    # the golden corpus pins this text for its conformance probe; it must not move
    text = rf.render_text(rf.refusal_for(decision(Outcome.DENY, "conformance_probe")))
    assert text == (
        "agentgovern refused this action (conformance_probe). The action was refused. "
        "Use a narrower action or ask the owner to change the policy. retryable=false"
    )


def test_a_registered_code_without_a_template_uses_its_registry_summary() -> None:
    got = rf.refusal_for(decision(Outcome.DENY, "lock_drift"))
    assert got.message == "The supply-chain lock no longer matches what is installed."
    assert got.hint == "Use a narrower action or ask the owner to change the policy."


def test_allow_and_redact_are_not_refusals() -> None:
    for outcome in (Outcome.ALLOW, Outcome.REDACT):
        with pytest.raises(ValueError, match="not a refusal"):
            rf.refusal_for(decision(outcome))


def test_the_refusal_model_is_strict_and_frozen() -> None:
    got = rf.refusal_for(decision())
    with pytest.raises(ValidationError):
        rf.Refusal(**got.model_dump(), rule="x")
    with pytest.raises(ValidationError):
        got.code = "other"  # type: ignore[misc]


# ---- retryable (§15.2, Q21) ----------------------------------------------------------------------


def test_the_retryable_table_is_the_design_list() -> None:
    assert set(rf.RETRYABLE) == RETRYABLE


@pytest.mark.parametrize("code", sorted(RETRYABLE | NOT_RETRYABLE))
def test_retryable_follows_the_table(code: str) -> None:
    got = rf.refusal_for(decision(Outcome.DENY, code))
    assert got.retryable is (code in RETRYABLE)
    assert rf.render_text(got).endswith(f"retryable={str(code in RETRYABLE).lower()}")


def test_engine_unavailable_is_retryable_in_both_refusal_sources() -> None:
    """The disagreement §15.2 names: the hook client's static deny said true, the renderer said false."""
    static = json.loads(hookclient.STATIC_DENY)["hookSpecificOutput"]["permissionDecisionReason"]
    shown = SHAPE.match(static)
    assert shown is not None
    rendered = rf.refusal_for(decision(Outcome.DENY, shown["code"]))
    assert (shown["code"], shown["r"] == "true") == (rendered.code, rendered.retryable)
    assert rendered.code == "engine_unavailable"


def test_a_rate_limit_names_when_to_retry() -> None:
    got = rf.refusal_for(decision(Outcome.RATE_LIMIT, "rate_limited", retry_after=30))
    assert (got.outcome, got.retryable, got.retry_after) == ("rate_limit", True, 30)
    assert got.hint == "Retry after 30 seconds."
    assert rf.render_text(got).endswith("Retry after 30 seconds. retryable=true")


def test_retry_after_is_not_offered_for_a_code_that_is_not_retryable() -> None:
    got = rf.refusal_for(decision(Outcome.DENY, "policy_match", retry_after=30))
    assert got.retry_after == 30
    assert "Retry after" not in got.hint
    assert got.retryable is False


# ---- ask before approvals exist (intake Q2, decide Q18) -------------------------------------------


def test_a_policy_ask_is_refused_as_human_approval_required() -> None:
    for code in ("human_gate_required", "irreversible_action", "default_ask", "policy_match"):
        got = rf.refusal_for(decision(Outcome.ASK, code))
        assert (got.code, got.outcome, got.retryable) == ("human_approval_required", "ask", False)
        assert rf.refusal_code(decision(Outcome.ASK, code)) == "human_approval_required"


@pytest.mark.parametrize("code", sorted(failure.ON_ERROR_CODES))
def test_an_on_error_ask_keeps_its_failure_code(code: str) -> None:
    got = rf.refusal_for(decision(Outcome.ASK, code))
    assert (got.code, got.outcome) == (code, "ask")
    assert rf.refusal_code(decision(Outcome.ASK, code)) == code


def test_the_codes_that_keep_their_code_on_ask_are_the_on_error_cases() -> None:
    # design/decide.md §8.2: the five DE-7 cases and policy_evaluation_error, from the one table
    assert set(failure.ON_ERROR_CODES) == {
        "engine_unavailable",
        "policy_unavailable",
        "unknown_action",
        "evaluation_timeout",
        "session_store_unavailable",
        "policy_evaluation_error",
    }


def test_refusal_code_of_a_deny_is_its_own_code() -> None:
    assert rf.refusal_code(decision(Outcome.DENY, "default_deny")) == "default_deny"


# ---- no rule id, no explanation, no argument text (BX-4, Q21) ----------------------------------------


@pytest.mark.parametrize("code", [*sorted(REASON_CODES), "not_registered"])
def test_no_refusal_shows_the_rule_the_explanation_or_argument_text(code: str) -> None:
    for outcome in REFUSING:
        extra = {"retry_after": 5} if outcome is Outcome.RATE_LIMIT else {}
        got = rf.refusal_for(decision(outcome, code, **extra))
        text = rf.render_text(got)
        shown = json.dumps(got.model_dump(mode="json")) + text
        assert RULE not in shown
        assert "CANARYargument77" not in shown
        assert "Denied by rule" not in shown
        match = SHAPE.match(text)
        assert match is not None, text
        assert match["code"] == got.code


def test_every_template_is_one_sentence_each_for_message_and_hint() -> None:
    for code, (message, hint) in rf.TEMPLATES.items():
        assert code in REASON_CODES, code
        for part in (message, hint):
            assert part.endswith("."), (code, part)
            assert "{" not in part, (code, part)
            assert not part.startswith(" "), (code, part)


def test_alternatives_come_from_the_decision() -> None:
    got = rf.refusal_for(decision(Outcome.DENY, permitted_alternatives=["fs.read"]))
    assert got.alternatives == ["fs.read"]


# ---- permitted alternatives (4.14, C15, design/decision-controls.md §6.5) ----------------------------

DENY_TEXT = (
    "agentgovern refused this action (default_deny). No policy rule allows this action. "
    "Choose an action the policy allows, or ask the owner to add a rule for this one."
)


def test_a_deny_with_alternatives_adds_one_line_with_the_curated_verb_descriptions() -> None:
    got = rf.refusal_for(
        decision(Outcome.DENY, "default_deny", permitted_alternatives=["fs.read", "db.query"])
    )
    assert rf.render_text(got) == (
        f"{DENY_TEXT} Allowed instead: Read file contents (fs.read); "
        "Read rows with a SELECT or equivalent (db.query). retryable=false"
    )


def test_the_alternatives_line_reads_the_vocabulary_not_a_second_copy() -> None:
    vocabulary = load_vocabulary()
    got = rf.refusal_for(decision(Outcome.DENY, permitted_alternatives=["fs.stat"]))
    assert vocabulary.verb_description("fs", "stat").rstrip(".") in rf.render_text(got)


def test_no_alternatives_means_no_line() -> None:
    text = rf.render_text(rf.refusal_for(decision(Outcome.DENY, "default_deny")))
    assert "Allowed instead" not in text
    assert text == f"{DENY_TEXT} retryable=false"


@pytest.mark.parametrize("outcome", [Outcome.ASK, Outcome.RATE_LIMIT, Outcome.STOP])
def test_only_a_deny_offers_alternatives(outcome: Outcome) -> None:
    extra = {"retry_after": 5} if outcome is Outcome.RATE_LIMIT else {}
    got = rf.refusal_for(decision(outcome, "default_ask", permitted_alternatives=["fs.read"], **extra))
    assert got.alternatives == []
    assert "Allowed instead" not in rf.render_text(got)


def test_a_refusal_built_by_hand_for_a_non_deny_still_shows_no_line() -> None:
    got = rf.refusal_for(decision(Outcome.DENY, "default_deny", permitted_alternatives=["fs.read"]))
    other = got.model_copy(update={"outcome": "ask"})
    assert "Allowed instead" not in rf.render_text(other)


def test_a_pair_the_vocabulary_does_not_know_is_not_shown() -> None:
    got = rf.refusal_for(
        decision(
            Outcome.DENY, "default_deny", permitted_alternatives=["fs.shred", "fs.read", "nope", "a.b.c"]
        )
    )
    assert (
        rf.render_text(got) == f"{DENY_TEXT} Allowed instead: Read file contents (fs.read). retryable=false"
    )
    only_bad = rf.refusal_for(decision(Outcome.DENY, "default_deny", permitted_alternatives=["fs.shred"]))
    assert "Allowed instead" not in rf.render_text(only_bad)


@pytest.mark.parametrize("code", [*sorted(REASON_CODES), "not_registered"])
def test_the_alternatives_line_never_shows_the_rule_the_explanation_or_argument_text(code: str) -> None:
    got = rf.refusal_for(decision(Outcome.DENY, code, permitted_alternatives=["fs.read", "http.get"]))
    text = rf.render_text(got)
    assert RULE not in text
    assert "CANARYargument77" not in text
    assert "Denied by rule" not in text
    match = SHAPE.match(text)
    assert match is not None, text
    assert match["code"] == got.code
    assert "Allowed instead: Read file contents (fs.read); " in match["body"]


def test_the_text_of_a_refused_exception_carries_the_alternatives_line() -> None:
    exc = rf.Refused(decision(Outcome.DENY, "default_deny", permitted_alternatives=["fs.list"]))
    assert "Allowed instead: List directory entries (fs.list)." in str(exc)


# ---- the custom-loop exception (Q22) ------------------------------------------------------------


def test_refused_holds_the_decision_and_the_refusal_and_prints_the_text() -> None:
    denied = decision(Outcome.DENY, "default_deny")
    exc = rf.Refused(denied)
    assert exc.decision is denied
    assert exc.refusal == rf.refusal_for(denied)
    assert str(exc) == rf.render_text(exc.refusal)
    assert isinstance(exc, Exception)


def _through_pickle(exc: rf.Refused) -> rf.Refused:
    """What a worker process does with the exception it raised: pickle it, and the parent unpickles it."""
    back: rf.Refused = pickle.loads(pickle.dumps(exc))  # noqa: S301 - bytes this test just made
    return back


@pytest.mark.parametrize("copier", [copy.copy, copy.deepcopy, _through_pickle])
def test_refused_survives_a_copy_and_a_process_boundary(copier: Callable[[rf.Refused], rf.Refused]) -> None:
    """M3-CR-REF-8: a loop that runs ``enforce`` in a worker process gets the Refused back, not an error."""
    denied = decision(Outcome.DENY, "engine_unavailable")
    again = copier(rf.Refused(denied))
    assert type(again) is rf.Refused
    assert again.decision == denied
    assert again.refusal == rf.refusal_for(denied)
    assert str(again) == rf.render_text(again.refusal)
