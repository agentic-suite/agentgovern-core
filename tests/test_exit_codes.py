"""0.3 Exit-code registry + resolver (X-1, PRD 19 §2)."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from agentgovern.errors import (
    CAPABILITY_TABLE,
    OUTCOME_RANK,
    ExitCode,
    exit_code_doc,
    precedence,
    resolve,
)

pytestmark = pytest.mark.req("X-1")

ROOT = Path(__file__).resolve().parents[1]

PRD19_CODES = {
    0: "OK",
    1: "INTERNAL",
    2: "USAGE",
    3: "DENIED",
    4: "FAIL_CLOSED",
    5: "PENDING",
    6: "INTEGRITY",
    7: "INCOMPLETE",
    10: "ATTACK_MISSED",
    11: "ATTACK_CRITICAL_MISS",
    12: "ATTACK_DIVERGENCE",
    13: "ORACLE_ERROR",
    14: "LINT_FINDINGS",
    15: "RATE_LIMITED",
    16: "STOP_PARTIAL_LAYER",
}


def test_codes_match_prd19_and_are_never_renumbered() -> None:
    assert {c.value: c.name for c in ExitCode} == PRD19_CODES


def test_outcome_codes_are_in_range_and_ranked_uniquely() -> None:
    outcome = [c for c in ExitCode if c.value >= 10]
    assert all(10 <= c.value <= 29 for c in outcome)
    assert set(OUTCOME_RANK) == set(outcome)
    assert len(set(OUTCOME_RANK.values())) == len(OUTCOME_RANK)
    assert OUTCOME_RANK[ExitCode.ATTACK_CRITICAL_MISS] > OUTCOME_RANK[ExitCode.ATTACK_MISSED]


def test_empty_resolves_to_ok() -> None:
    assert resolve([]) is ExitCode.OK


# The PRD 19 order, worst first; outcome codes sit between DENIED and PENDING.
ORDER = [
    ExitCode.INTEGRITY,
    ExitCode.FAIL_CLOSED,
    ExitCode.INCOMPLETE,
    ExitCode.DENIED,
    *sorted(OUTCOME_RANK, key=lambda c: -OUTCOME_RANK[c]),
    ExitCode.PENDING,
    ExitCode.OK,
]


@pytest.mark.parametrize(("a", "b"), list(itertools.permutations(list(ExitCode), 2)))
def test_every_ordered_pair(a: ExitCode, b: ExitCode) -> None:
    got = resolve([a, b])
    if ExitCode.INTERNAL in (a, b):
        assert got is ExitCode.INTERNAL
    elif ExitCode.USAGE in (a, b):
        assert got is ExitCode.USAGE
    else:
        assert got is min(a, b, key=ORDER.index)


def test_precedence_is_a_total_order_over_outcomes() -> None:
    ranks = [precedence(c) for c in ORDER]
    assert ranks == sorted(ranks, reverse=True)
    assert len(set(ranks)) == len(ranks)


def test_resolve_accepts_many() -> None:
    codes = [ExitCode.OK, ExitCode.PENDING, ExitCode.DENIED, ExitCode.LINT_FINDINGS]
    assert resolve(codes) is ExitCode.DENIED


def test_capability_table_matches_prd19() -> None:
    caps = {row.capability for row in CAPABILITY_TABLE}
    assert caps == {
        "Decide",
        "Approve",
        "Credentials",
        "Stop",
        "Record",
        "Attack",
        "Supply chain",
        "Files",
        "Policy",
    }
    lookup = {(r.capability, r.outcome): r.code for r in CAPABILITY_TABLE}
    assert lookup[("Decide", "rate_limit")] is ExitCode.RATE_LIMITED
    assert lookup[("Stop", "partial-layer")] is ExitCode.STOP_PARTIAL_LAYER
    assert lookup[("Record", "integrity or signature failure; TAMPERED")] is ExitCode.INTEGRITY
    assert lookup[("Credentials", "unknown revoke target")] is ExitCode.USAGE


def test_docs_table_is_generated_not_hand_edited() -> None:
    doc = ROOT / "docs/reference/exit-codes.md"
    assert doc.read_text() == exit_code_doc(), "stale: run `make generate`"
