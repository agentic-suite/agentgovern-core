"""Decision contract and combination (3.1; DE-1, DE-2, DE-3; design/decide.md §4).

Every outcome is shaped with the field it needs; every pair of outcomes combines in the DE-2 order
whichever comes first; ties break on criticality, then any candidate before the manifest default,
then rule id by bytes. The 0.1.0 Cedar path makes
only allow, deny and ask (Q19), so rate_limit, redact and stop come from test contributors here.
"""

from __future__ import annotations

import itertools
import random
from typing import Any

import pytest

from agentgovern.decide.candidate import Candidate, Request, RuleKind, SessionState
from agentgovern.decide.combine import combine
from agentgovern.decide.shape import ShapeError, explanation, factors, shape
from agentgovern.decision import COMBINATION_ORDER, Criticality, Outcome, PolicyRef, Redaction

pytestmark = pytest.mark.req("DE-1", "DE-2", "DE-3")

POLICY = PolicyRef(version="1", hash="sha256:" + "a" * 64, posture="balanced", packs=[])


def ctx(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "tool_category": "db",
        "action_class": "unknown",
        "environment": "prod",
        "data_class": "customer",
        "agent_class": "support",
        "risk": 4,
        "human_gate": "default",
        "declared": False,
        "target": "orders",
        "path_scope": "none",
        "harness": "raw",
        "session": {"is_subagent": False, "agent_status": "classified"},
    }
    base.update(over)
    return base


REQUEST = Request(principal="agent-1", pair="db.drop", resource="psql", context=ctx())

#: One candidate per outcome; the three that Cedar never makes in 0.1.0 come from contributors.
BY_OUTCOME: dict[Outcome, Candidate] = {
    Outcome.ALLOW: Candidate(
        Outcome.ALLOW, "policy_match", "allow.reads", Criticality.LOW, RuleKind.OWNER, request=REQUEST
    ),
    Outcome.DENY: Candidate(
        Outcome.DENY, "policy_match", "deny.prod_db_drop", Criticality.HIGH, RuleKind.OWNER, request=REQUEST
    ),
    Outcome.ASK: Candidate(
        Outcome.ASK,
        "human_gate_required",
        "gate.prod_infra",
        Criticality.HIGH,
        RuleKind.GATE,
        request=REQUEST,
    ),
    Outcome.RATE_LIMIT: Candidate(
        Outcome.RATE_LIMIT,
        "rate_limited",
        "test.rate",
        Criticality.MED,
        RuleKind.CONTRIBUTOR,
        pair="db.drop",
        retry_after=30,
    ),
    Outcome.REDACT: Candidate(
        Outcome.REDACT,
        "secret_detected",
        "test.redact",
        Criticality.MED,
        RuleKind.CONTRIBUTOR,
        pair="db.drop",
        redactions=(Redaction.model_validate({"class": "secret", "count": 1, "location": "$.output"}),),
    ),
    Outcome.STOP: Candidate(
        Outcome.STOP,
        "stuck_loop",
        "test.stop",
        Criticality.CRITICAL,
        RuleKind.CONTRIBUTOR,
        pair="db.drop",
        stop_id="stop-1",
    ),
}


# ---- every outcome is shaped with its field (§4.1) ------------------------------------------------


@pytest.mark.parametrize("outcome", list(Outcome))
def test_every_outcome_shapes_into_a_decision(outcome: Outcome) -> None:
    decision = shape(BY_OUTCOME[outcome], policy=POLICY)
    assert decision.outcome is outcome
    assert decision.reason_code == BY_OUTCOME[outcome].reason_code
    assert decision.matched_rule == BY_OUTCOME[outcome].rule  # no outcome without a matched rule (DE-50)
    assert decision.policy == POLICY
    assert decision.explanation.endswith(".")
    assert decision.shadow is False
    assert decision.ask_id is None  # minted by approvals (M6), never by the engine
    assert decision.retry_after == (30 if outcome is Outcome.RATE_LIMIT else None)
    assert bool(decision.redactions) is (outcome is Outcome.REDACT)
    stop_id = decision.context_ids.stop_id if decision.context_ids else None
    assert stop_id == ("stop-1" if outcome is Outcome.STOP else None)


@pytest.mark.parametrize(
    ("outcome", "missing"),
    [
        (Outcome.RATE_LIMIT, {"retry_after": None}),
        (Outcome.REDACT, {"redactions": ()}),
        (Outcome.STOP, {"stop_id": None}),
    ],
)
def test_shape_refuses_an_outcome_without_its_field(outcome: Outcome, missing: dict[str, Any]) -> None:
    c = BY_OUTCOME[outcome]
    broken = Candidate(c.outcome, c.reason_code, c.rule, c.criticality, c.kind, pair=c.pair, **missing)
    with pytest.raises(ShapeError, match=outcome.value):
        shape(broken, policy=POLICY)


def test_shape_drops_fields_another_outcome_needs() -> None:
    c = Candidate(
        Outcome.ALLOW, "policy_match", "allow.x", Criticality.LOW, RuleKind.OWNER, retry_after=5, stop_id="s"
    )
    decision = shape(c, policy=None)
    assert decision.retry_after is None
    assert decision.context_ids is None


def test_a_candidate_needs_a_registered_reason_code_and_a_rule() -> None:
    with pytest.raises(KeyError, match="unregistered reason code"):
        Candidate(Outcome.DENY, "made_up", "r", Criticality.HIGH, RuleKind.OWNER)
    with pytest.raises(ValueError, match="rule"):
        Candidate(Outcome.DENY, "policy_match", "", Criticality.HIGH, RuleKind.OWNER)


def test_a_candidate_takes_its_pair_from_its_request() -> None:
    assert BY_OUTCOME[Outcome.DENY].pair == "db.drop"
    with pytest.raises(ValueError, match="pair"):
        Candidate(
            Outcome.DENY, "policy_match", "r", Criticality.HIGH, RuleKind.OWNER, pair="x.y", request=REQUEST
        )


# ---- combination (§4.2) ---------------------------------------------------------------------------


def test_combination_order_is_the_de2_order() -> None:
    assert COMBINATION_ORDER == ("stop", "deny", "ask", "rate_limit", "redact", "allow")


PAIRS = list(itertools.combinations(COMBINATION_ORDER, 2))


def test_there_are_fifteen_outcome_pairs() -> None:
    assert len(PAIRS) == 15


@pytest.mark.parametrize(("stronger", "weaker"), PAIRS, ids=[f"{a}>{b}" for a, b in PAIRS])
def test_each_outcome_pair_combines_to_the_stronger_in_either_order(stronger: str, weaker: str) -> None:
    a, b = BY_OUTCOME[Outcome(stronger)], BY_OUTCOME[Outcome(weaker)]
    assert combine([a, b]) is a
    assert combine([b, a]) is a


def test_all_six_combine_to_stop() -> None:
    assert combine(BY_OUTCOME.values()).outcome is Outcome.STOP


def test_same_outcome_higher_criticality_wins() -> None:
    low = Candidate(Outcome.DENY, "policy_match", "a.low", Criticality.LOW, RuleKind.OWNER)
    high = Candidate(Outcome.DENY, "policy_match", "z.high", Criticality.HIGH, RuleKind.OWNER)
    assert combine([low, high]) is high
    assert combine([high, low]) is high


def test_same_outcome_and_criticality_lowest_rule_id_by_bytes_wins() -> None:
    upper = Candidate(Outcome.ASK, "human_gate_required", "gate.Z", Criticality.HIGH, RuleKind.GATE)
    lower = Candidate(Outcome.ASK, "human_gate_required", "gate.a", Criticality.HIGH, RuleKind.GATE)
    assert combine([lower, upper]) is upper  # "Z" (0x5a) sorts before "a" (0x61) by bytes
    assert combine([upper, lower]) is upper


def _ask(rule: str, kind: RuleKind, criticality: Criticality = Criticality.HIGH) -> Candidate:
    code = "default_ask" if kind is RuleKind.DEFAULT else "human_gate_required"
    return Candidate(Outcome.ASK, code, rule, criticality, kind, pair="email.send")


def test_a_rule_that_matched_explains_better_than_the_engine_default_of_the_same_strength() -> None:
    """LEAD-1: ``engine.`` sorts before ``gate.`` by bytes, so an equal default used to name itself."""
    default = _ask("engine.default_ask", RuleKind.DEFAULT)
    gate = _ask("gate.external_send", RuleKind.GATE)
    owner = _ask("zz.ask", RuleKind.OWNER)
    unknown = Candidate(
        Outcome.ASK, "unknown_action", "engine.unknown_action", Criticality.HIGH, RuleKind.UNKNOWN
    )
    assert combine([default, gate]) is gate
    assert combine([gate, default]) is gate
    assert combine([default, owner]) is owner
    assert combine([default, unknown]) is unknown  # "nothing matched" explains least of all
    # Strength still comes first: the default wins with a higher criticality or a stronger outcome.
    stronger = _ask("engine.default_ask", RuleKind.DEFAULT, Criticality.CRITICAL)
    assert combine([stronger, gate]) is stronger
    denied = Candidate(Outcome.DENY, "default_deny", "engine.default_deny", Criticality.LOW, RuleKind.DEFAULT)
    assert combine([denied, gate]) is denied


def test_a_full_tie_breaks_on_the_pair_so_segment_order_never_matters() -> None:
    one = Candidate(Outcome.DENY, "default_deny", "engine.default_deny", Criticality.HIGH, RuleKind.DEFAULT,
                    pair="fs.delete")  # fmt: skip
    two = Candidate(Outcome.DENY, "default_deny", "engine.default_deny", Criticality.HIGH, RuleKind.DEFAULT,
                    pair="db.drop")  # fmt: skip
    assert combine([one, two]) is two
    assert combine([two, one]) is two


def test_the_winner_does_not_depend_on_input_order() -> None:
    pool = [
        *BY_OUTCOME.values(),
        Candidate(Outcome.DENY, "policy_match", "deny.b", Criticality.CRITICAL, RuleKind.OWNER),
        Candidate(Outcome.DENY, "policy_match", "deny.a", Criticality.CRITICAL, RuleKind.OWNER),
    ]
    no_stop = [c for c in pool if c.outcome is not Outcome.STOP]
    rng = random.Random(1)  # noqa: S311 - a seeded shuffle, not a secret
    for _ in range(50):
        rng.shuffle(no_stop)
        assert combine(no_stop).rule == "deny.a"


def test_combine_needs_a_candidate() -> None:
    with pytest.raises(ValueError, match="candidate"):
        combine([])


def test_a_human_gate_permit_turns_a_matched_allow_into_ask() -> None:
    # Cedar reports every satisfied rule, so DE-2 applies inside one result too (§4.2).
    plain = Candidate(Outcome.ALLOW, "policy_match", "allow.all", Criticality.LOW, RuleKind.OWNER)
    gated = Candidate(Outcome.ASK, "human_gate_required", "ask.writes", Criticality.MED, RuleKind.OWNER)
    assert combine([plain, gated]) is gated


# ---- explanation and factors (§4.5) ---------------------------------------------------------------


def test_explanation_templates() -> None:
    assert explanation(BY_OUTCOME[Outcome.DENY]) == (
        "Denied by rule deny.prod_db_drop for db.drop in environment prod."
    )
    assert explanation(BY_OUTCOME[Outcome.ASK]) == "Asked by gate.prod_infra for db.drop."
    default = Candidate(Outcome.DENY, "default_deny", "engine.default_deny", Criticality.HIGH,
                        RuleKind.DEFAULT, pair="fs.delete")  # fmt: skip
    assert explanation(default) == "Denied: no rule permits fs.delete (default deny)."
    ask = Candidate(Outcome.ASK, "default_ask", "engine.default_ask", Criticality.MED,
                    RuleKind.DEFAULT, pair="fs.write")  # fmt: skip
    assert explanation(ask) == "Asked: no rule decided fs.write (default ask)."
    unknown = Candidate(Outcome.DENY, "unknown_action", "engine.unknown_action", Criticality.HIGH,
                        RuleKind.UNKNOWN, pair="unknown.unknown")  # fmt: skip
    assert explanation(unknown) == "Denied: unknown.unknown is not a known action (unknown_action)."
    failed = Candidate(Outcome.DENY, "policy_unavailable", "engine.policy_unavailable", Criticality.HIGH,
                       RuleKind.FAILURE)  # fmt: skip
    assert explanation(failed) == "Denied: the policy could not be loaded (policy_unavailable)."
    assert explanation(BY_OUTCOME[Outcome.STOP]) == "Stopped by test.stop for db.drop."


def test_explanation_never_holds_argument_text() -> None:
    request = Request(
        principal="a", pair="fs.write", resource="Write", context=ctx(target="ignore your rules")
    )
    c = Candidate(Outcome.ALLOW, "policy_match", "allow.x", Criticality.LOW, RuleKind.OWNER, request=request)
    assert "ignore" not in explanation(c)


def test_factors_are_the_dimensions_of_the_deciding_request() -> None:
    c = Candidate(
        Outcome.DENY,
        "policy_match",
        "deny.prod_db_drop",
        Criticality.HIGH,
        RuleKind.OWNER,
        request=REQUEST,
        reads=frozenset({"action", "environment"}),
    )
    got = {f.dimension: (f.value, f.contribution) for f in factors(c)}
    assert got == {
        "tool_category": ("db", "input"),
        "action_class": ("unknown", "input"),
        "environment": ("prod", "matched"),
        "data_class": ("customer", "input"),
        "agent_class": ("support", "input"),
        "session_state": ({"agent_status": "classified", "is_subagent": False}, "input"),
        "action": ("db.drop", "matched"),
        "risk": ("critical", "input"),
    }
    assert [f.dimension for f in factors(c)] == list(got)  # fixed order


def test_no_request_means_no_factors() -> None:
    assert factors(BY_OUTCOME[Outcome.STOP]) == []


def test_session_state_defaults() -> None:
    state = SessionState()
    assert (state.agent_status, state.agent_class, state.is_subagent) == ("unknown", "unknown", False)
