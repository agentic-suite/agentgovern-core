"""Fail-closed table, ``on_error`` and the total wrapper (DE-7, R-1; design/decide.md §8).

The full fault matrix and the fuzz run are 3.5 (T7); these tests pin the seam they build on.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import pytest

from agentgovern.clock import FakeClock
from agentgovern.decide import failure
from agentgovern.decide.candidate import RuleKind
from agentgovern.decision import Criticality, Decision, Outcome, PolicyRef

pytestmark = pytest.mark.req("DE-7")

POLICY = PolicyRef(version="1", hash="sha256:" + "a" * 64, posture="balanced", packs=[])
ENGINE_CODES = (
    "engine_unavailable",
    "policy_unavailable",
    "policy_evaluation_error",
    "evaluation_timeout",
    "session_store_unavailable",
)


def test_the_fail_closed_codes() -> None:
    assert frozenset(ENGINE_CODES) == failure.FAILURE_CODES
    assert frozenset({*ENGINE_CODES, "unknown_action"}) == failure.ON_ERROR_CODES


@pytest.mark.parametrize("code", [*ENGINE_CODES, "unknown_action"])
def test_every_failure_denies_by_default(code: str) -> None:
    c = failure.candidate(code)
    assert c.outcome is Outcome.DENY
    assert c.reason_code == code
    assert c.rule == f"engine.{code}"
    assert c.criticality is Criticality.HIGH
    assert c.kind is (RuleKind.UNKNOWN if code == "unknown_action" else RuleKind.FAILURE)


@pytest.mark.parametrize("code", [*ENGINE_CODES, "unknown_action"])
def test_on_error_ask_asks_and_keeps_the_failure_code(code: str) -> None:
    c = failure.candidate(code, on_error="ask")
    assert c.outcome is Outcome.ASK
    assert c.reason_code == code  # Q18: the operator still sees what failed


def test_on_error_never_applies_to_other_codes() -> None:
    assert failure.candidate("stop_store_unavailable", on_error="ask").outcome is Outcome.DENY


def test_a_failure_may_name_the_failing_rule_and_pair() -> None:
    c = failure.candidate("policy_evaluation_error", rule="deny.overflow", pair="fs.write")
    assert (c.rule, c.pair) == ("deny.overflow", "fs.write")
    assert failure.decision("policy_evaluation_error", rule="deny.overflow", policy=POLICY).explanation == (
        "Denied: rule deny.overflow failed to evaluate (policy_evaluation_error)."
    )


def test_policy_ref_before_any_load() -> None:
    ref = failure.unavailable_policy("strict")
    assert ref == PolicyRef(version="unavailable", hash="none", posture="strict", packs=[])  # Q14


def test_failure_decision_is_shaped() -> None:
    d = failure.decision("policy_unavailable", on_error="deny", policy=failure.unavailable_policy("balanced"))
    assert d.outcome is Outcome.DENY
    assert d.reason_code == "policy_unavailable"
    assert d.matched_rule == "engine.policy_unavailable"
    assert d.explanation == "Denied: the policy could not be loaded (policy_unavailable)."
    assert d.policy is not None
    assert d.policy.version == "unavailable"


# ---- the total wrapper ----------------------------------------------------------------------------


def _fail(on_error: str = "deny") -> Callable[[str], Decision]:
    return lambda code: failure.decision(code, on_error="ask" if on_error == "ask" else "deny", policy=POLICY)


def _allow() -> Decision:
    return Decision(outcome=Outcome.ALLOW, reason_code="policy_match", criticality="low", explanation="ok.")


def _run(result: Decision, clock: FakeClock, spend: timedelta = timedelta()) -> Callable[[], Decision]:
    def run() -> Decision:
        clock.advance(spend)
        return result

    return run


def test_total_returns_the_result_within_budget() -> None:
    clock = FakeClock()
    run = _run(_allow(), clock, timedelta(milliseconds=50))
    assert failure.total(run, clock=clock, on_failure=_fail()) == _allow()


def test_an_exception_becomes_engine_unavailable() -> None:
    def boom() -> Decision:
        raise RuntimeError("bug")

    d = failure.total(boom, clock=FakeClock(), on_failure=_fail())
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "engine_unavailable")
    d = failure.total(boom, clock=FakeClock(), on_failure=_fail("ask"))
    assert (d.outcome, d.reason_code) == (Outcome.ASK, "engine_unavailable")


def test_past_the_budget_is_evaluation_timeout() -> None:
    clock = FakeClock()
    run = _run(_allow(), clock, timedelta(milliseconds=50, microseconds=1))
    d = failure.total(run, clock=clock, on_failure=_fail())
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "evaluation_timeout")


def test_a_timeout_never_loosens_a_stronger_result() -> None:
    clock = FakeClock()
    denied = failure.decision("policy_unavailable", policy=POLICY)
    d = failure.total(_run(denied, clock, timedelta(seconds=1)), clock=clock, on_failure=_fail("ask"))
    assert d == denied  # an ask for the timeout must not replace a deny
    d = failure.total(_run(denied, clock, timedelta(seconds=1)), clock=clock, on_failure=_fail("deny"))
    assert d.reason_code == "evaluation_timeout"  # same strength: the timeout replaces it


def test_a_failing_failure_path_still_denies() -> None:
    def boom() -> Decision:
        raise RuntimeError("bug")

    def broken(code: str) -> Decision:
        raise RuntimeError("also broken")

    d = failure.total(boom, clock=FakeClock(), on_failure=broken)
    assert d == failure.LAST_RESORT
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "engine_unavailable")
    assert d.matched_rule == "engine.engine_unavailable"


def test_a_broken_clock_still_denies() -> None:
    class Broken(FakeClock):
        def monotonic_ns(self) -> int:
            raise OSError("no clock")

    d = failure.total(_allow, clock=Broken(), on_failure=_fail())
    assert (d.outcome, d.reason_code) == (Outcome.DENY, "engine_unavailable")


def test_the_budget_is_fifty_milliseconds() -> None:
    assert failure.BUDGET_NS == 50_000_000  # Q17: a constant in 0.1.0, not config
