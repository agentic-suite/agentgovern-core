"""Q1: how an `ask` decision maps to an approval class (design/approve.md §24 Q1, owner decision (b)).

The shipped mapping: `irreversible_action` and the declared classes `irreversible` and `money` to
`irreversible`, `gate.external_send` to `external-send`, every other ask to `irreversible`. Owner config
overrides the shipped table key by key. One function holds all of it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentgovern.approve.contract import DEFAULT_CLASS_MAP, FALLBACK_CLASS, approval_class_for

pytestmark = pytest.mark.req("IN-61", "AP-4")


def owner(**tables: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(
        rule=tables.get("rule", {}),
        reason_code=tables.get("reason_code", {}),
        declared_class=tables.get("declared_class", {}),
    )


def test_the_fallback_is_irreversible_the_strictest_class() -> None:
    assert FALLBACK_CLASS == "irreversible"
    assert approval_class_for(rule_id=None, reason_code="default_ask", declared_class=None) == "irreversible"
    assert (
        approval_class_for(rule_id="gate.iam", reason_code="human_gate_required", declared_class=None)
        == "irreversible"
    )
    assert approval_class_for(rule_id="gate.prod_infra", reason_code="x", declared_class="read") == (
        "irreversible"
    )


@pytest.mark.parametrize(
    ("rule", "reason", "declared", "expected"),
    [
        ("gate.destructive_shell", "irreversible_action", None, "irreversible"),
        (None, "irreversible_action", None, "irreversible"),
        (None, "human_gate_required", "irreversible", "irreversible"),
        ("gate.money", "human_gate_required", "money", "irreversible"),
        ("gate.external_send", "human_gate_required", None, "external-send"),
        ("gate.external_send", "human_gate_required", "external_send", "external-send"),
    ],
)
def test_the_shipped_mapping(rule: str | None, reason: str, declared: str | None, expected: str) -> None:
    assert approval_class_for(rule_id=rule, reason_code=reason, declared_class=declared) == expected


def test_the_shipped_table_is_data() -> None:
    assert DEFAULT_CLASS_MAP.rule == {"gate.external_send": "external-send"}
    assert DEFAULT_CLASS_MAP.reason_code == {"irreversible_action": "irreversible"}
    assert DEFAULT_CLASS_MAP.declared_class == {"irreversible": "irreversible", "money": "irreversible"}


def test_bulk_is_reachable_only_through_owner_mapping() -> None:
    assert approval_class_for(rule_id="gate.bulk", reason_code="x", declared_class=None) != "bulk"
    got = approval_class_for(
        rule_id="gate.bulk", reason_code="x", declared_class=None, owner=owner(rule={"gate.bulk": "bulk"})
    )
    assert got == "bulk"


def test_the_owner_wins_over_the_shipped_entry_for_the_same_key() -> None:
    got = approval_class_for(
        rule_id="gate.external_send",
        reason_code="human_gate_required",
        declared_class=None,
        owner=owner(rule={"gate.external_send": "bulk"}),
    )
    assert got == "bulk"
    got = approval_class_for(
        rule_id=None,
        reason_code="x",
        declared_class="money",
        owner=owner(declared_class={"money": "external-send"}),
    )
    assert got == "external-send"


def test_the_rule_beats_the_reason_which_beats_the_declared_class() -> None:
    tables = owner(
        rule={"gate.a": "bulk"},
        reason_code={"human_gate_required": "external-send"},
        declared_class={"write": "irreversible"},
    )
    assert (
        approval_class_for(
            rule_id="gate.a", reason_code="human_gate_required", declared_class="write", owner=tables
        )
        == "bulk"
    )
    assert (
        approval_class_for(
            rule_id="gate.b", reason_code="human_gate_required", declared_class="write", owner=tables
        )
        == "external-send"
    )
    assert approval_class_for(
        rule_id="gate.b", reason_code="other", declared_class="write", owner=tables
    ) == ("irreversible")


def test_an_owner_entry_that_matches_nothing_changes_nothing() -> None:
    got = approval_class_for(
        rule_id=None, reason_code="default_ask", declared_class=None, owner=owner(rule={"gate.zzz": "bulk"})
    )
    assert got == FALLBACK_CLASS
