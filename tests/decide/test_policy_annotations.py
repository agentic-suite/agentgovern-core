"""Rule annotations (design/decide.md §9.3, DE-10, Q20; 3.6).

``@id`` and ``@reason_code`` are required, ``@criticality`` and ``@human_gate`` are optional and
checked, anything else is kept as a tag. The input is Cedar's parsed JSON form of one policy.
"""

from __future__ import annotations

from typing import Any

import pytest

from agentgovern.decide.policy.annotations import REASON_CODES, AnnotationError, RuleMeta, read_rule
from agentgovern.decision import Criticality

pytestmark = pytest.mark.req("DE-10", "DE-11")


def _policy(effect: str = "permit", **annotations: str | None) -> dict[str, Any]:
    return {
        "effect": effect,
        "principal": {"op": "All"},
        "action": {"op": "All"},
        "resource": {"op": "All"},
        "conditions": [],
        "annotations": annotations,
    }


def _problems(policy: dict[str, Any], *, gate: bool = False) -> list[tuple[str | None, str]]:
    with pytest.raises(AnnotationError) as caught:
        read_rule(policy, gate=gate)
    return [(p.annotation, p.message) for p in caught.value.problems]


def test_a_complete_rule_is_read() -> None:
    meta = read_rule(
        _policy(id="allow.reads", reason_code="policy_match", criticality="low", owner="team-a", note=None)
    )
    assert meta == RuleMeta(
        id="allow.reads",
        effect="permit",
        reason_code="policy_match",
        criticality=Criticality.LOW,
        human_gate=False,
        tags=(("note", None), ("owner", "team-a")),
    )


def test_human_gate_required_on_a_permit_is_kept() -> None:
    meta = read_rule(_policy(id="ask.refund", reason_code="human_gate_required", human_gate="required"))
    assert meta.human_gate is True
    assert meta.criticality is None  # the engine falls back to the pair's effective risk (§4.4)


def test_the_allowed_reason_codes_are_the_four_registered_decide_codes() -> None:
    assert REASON_CODES == ("policy_match", "irreversible_action", "human_gate_required", "agent_probation")
    for code in REASON_CODES:
        assert read_rule(_policy(id="r", reason_code=code)).reason_code == code


def test_missing_id_and_reason_code_are_both_reported() -> None:
    assert _problems(_policy()) == [
        ("@id", "a rule has no @id"),
        ("@reason_code", "rule (no @id) has no @reason_code"),
    ]


def test_missing_reason_code_names_the_rule() -> None:
    assert _problems(_policy(id="allow.reads")) == [("@reason_code", "rule allow.reads has no @reason_code")]


@pytest.mark.parametrize(
    "rule_id", ["Allow", "-x", ".x", "a b", "a/b", "", "a" * 65, "allow.reads!", "ünïcode"]
)
def test_a_malformed_id_is_refused(rule_id: str) -> None:
    ((where, message),) = _problems(_policy(id=rule_id, reason_code="policy_match"))
    assert where == "@id"
    assert "[a-z0-9][a-z0-9._-]{0,63}" in message


@pytest.mark.parametrize("rule_id", ["a", "0", "allow.reads", "x-1_2.3", "a" * 64])
def test_a_well_formed_id_is_kept(rule_id: str) -> None:
    assert read_rule(_policy(id=rule_id, reason_code="policy_match")).id == rule_id


@pytest.mark.parametrize("rule_id", ["engine.default_deny", "gate.money"])
def test_reserved_ids_are_refused_in_owner_files(rule_id: str) -> None:
    ((where, message),) = _problems(_policy(id=rule_id, reason_code="policy_match"))
    assert where == "@id"
    assert "reserved" in message


def test_gate_rules_must_use_the_gate_prefix() -> None:
    assert (
        read_rule(_policy(id="gate.money", reason_code="human_gate_required"), gate=True).id == "gate.money"
    )
    ((where, message),) = _problems(_policy(id="money", reason_code="human_gate_required"), gate=True)
    assert where == "@id"
    assert "gate." in message


def test_an_id_with_no_value_is_refused() -> None:
    ((where, _),) = _problems(_policy(id=None, reason_code="policy_match"))
    assert where == "@id"


@pytest.mark.parametrize("code", ["my_code", "default_deny", "policy_unavailable", "", None])
def test_custom_or_engine_reason_codes_are_refused(code: str | None) -> None:
    ((where, message),) = _problems(_policy(id="r", reason_code=code))
    assert where == "@reason_code"
    assert "policy_match" in message


@pytest.mark.parametrize("level", ["severe", "HIGH", "", None])
def test_an_unknown_criticality_is_refused(level: str | None) -> None:
    ((where, _),) = _problems(_policy(id="r", reason_code="policy_match", criticality=level))
    assert where == "@criticality"


@pytest.mark.parametrize("level", [c.value for c in Criticality])
def test_every_criticality_level_is_accepted(level: str) -> None:
    assert read_rule(_policy(id="r", reason_code="policy_match", criticality=level)).criticality == level


@pytest.mark.parametrize("value", ["default", "yes", "", None])
def test_human_gate_takes_only_required(value: str | None) -> None:
    ((where, _),) = _problems(_policy(id="r", reason_code="policy_match", human_gate=value))
    assert where == "@human_gate"


def test_human_gate_on_a_forbid_is_refused() -> None:
    ((where, message),) = _problems(
        _policy("forbid", id="no.drop", reason_code="policy_match", human_gate="required")
    )
    assert where == "@human_gate"
    assert "permit" in message


def test_a_policy_without_annotations_key_is_read_as_none() -> None:
    policy = _policy()
    del policy["annotations"]
    assert [where for where, _ in _problems(policy)] == ["@id", "@reason_code"]
