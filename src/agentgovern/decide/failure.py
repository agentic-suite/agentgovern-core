"""Fail closed: the failure table, ``on_error`` and the total wrapper (DE-7, R-1; design/decide.md §8).

* Every engine failure has its own reason code (§8.1) and the reserved rule ``engine.<code>``.
* ``[policy] on_error = "ask"`` turns the five DE-7 cases and ``policy_evaluation_error`` into ``ask``
  and keeps the failure code, so the operator still sees what failed (Q18). It is never ``allow``.
* :func:`total` makes ``decide`` total: an exception is ``engine_unavailable``, and a decision that
  took longer than :data:`BUDGET_NS` on the monotonic clock is ``evaluation_timeout`` (Q17). The Cedar
  call is native code and cannot be interrupted, so the budget is checked after the fact.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from agentgovern.clock import Clock
from agentgovern.decide.candidate import Candidate, Request, RuleKind
from agentgovern.decide.shape import shape
from agentgovern.decision import COMBINATION_ORDER, Criticality, Decision, Outcome, PolicyRef

OnError = Literal["deny", "ask"]

#: The engine's own fail-closed codes (§8.1).
FAILURE_CODES: frozenset[str] = frozenset(
    {
        "engine_unavailable",
        "policy_unavailable",
        "policy_evaluation_error",
        "evaluation_timeout",
        "session_store_unavailable",
    }
)
#: The codes ``on_error`` applies to: DE-7's five (with ``unknown_action``) and ``policy_evaluation_error``.
ON_ERROR_CODES: frozenset[str] = FAILURE_CODES | {"unknown_action"}

#: ``decide`` budget on the monotonic clock (Q17): a constant in 0.1.0, not config.
BUDGET_NS = 50_000_000

#: The answer when even the failure path fails. Built once, so it cannot fail when needed.
LAST_RESORT = Decision(
    outcome=Outcome.DENY,
    reason_code="engine_unavailable",
    criticality=Criticality.HIGH,
    explanation="Denied: the decision engine failed (engine_unavailable).",
    matched_rule="engine.engine_unavailable",
)


def candidate(
    code: str,
    *,
    on_error: OnError = "deny",
    pair: str | None = None,
    rule: str | None = None,
    request: Request | None = None,
) -> Candidate:
    """The fail-closed candidate for ``code``: deny, or ask when ``on_error`` says so and may.

    ``rule`` names the failing rule when Cedar names one (``policy_evaluation_error``); otherwise the
    rule is the reserved ``engine.<code>`` (no deny without a matched rule, DE-50).
    """
    ask = on_error == "ask" and code in ON_ERROR_CODES
    return Candidate(
        outcome=Outcome.ASK if ask else Outcome.DENY,
        reason_code=code,
        rule=rule or f"engine.{code}",
        criticality=Criticality.HIGH,
        kind=RuleKind.UNKNOWN if code == "unknown_action" else RuleKind.FAILURE,
        pair=None if request is not None else pair,
        request=request,
    )


def unavailable_policy(posture: str, hash: str = "none") -> PolicyRef:
    """The ``PolicyRef`` of a decision made with no loaded policy (Q14)."""
    return PolicyRef(version="unavailable", hash=hash, posture=posture, packs=[])


def decision(
    code: str,
    *,
    on_error: OnError = "deny",
    policy: PolicyRef | None,
    pair: str | None = None,
    rule: str | None = None,
) -> Decision:
    """The shaped fail-closed Decision for ``code``."""
    return shape(candidate(code, on_error=on_error, pair=pair, rule=rule), policy=policy)


def _stronger(a: Decision, b: Decision) -> bool:
    """True when ``a`` beats ``b`` in the DE-2 order."""
    return COMBINATION_ORDER.index(a.outcome.value) < COMBINATION_ORDER.index(b.outcome.value)


def _failed(on_failure: Callable[[str], Decision], code: str) -> Decision:
    try:
        return on_failure(code)
    except Exception:  # the failure path itself failed: still never allow
        return LAST_RESORT


def total(
    run: Callable[[], Decision],
    *,
    clock: Clock,
    on_failure: Callable[[str], Decision],
    budget_ns: int = BUDGET_NS,
    excluded_ns: Callable[[], int] | None = None,
) -> Decision:
    """Run ``run`` so that it never raises and never allows on error.

    An exception gives ``on_failure("engine_unavailable")``. Past the budget, the result is replaced by
    ``on_failure("evaluation_timeout")``, unless the result is stronger (a slow ``deny`` is never
    loosened to the ``ask`` that ``on_error = "ask"`` gives the timeout). ``excluded_ns`` gives the
    time ``run`` spent loading settings and policy and opening its collaborators: that is not
    evaluation, so it does not count against the budget (a cold first decision is not a timeout).
    """
    try:
        start = clock.monotonic_ns()
        result = run()
        elapsed = clock.monotonic_ns() - start - (excluded_ns() if excluded_ns is not None else 0)
    except Exception:  # any failure inside the engine is a deny (R-1)
        return _failed(on_failure, "engine_unavailable")
    if elapsed > budget_ns:
        timeout = _failed(on_failure, "evaluation_timeout")
        return result if _stronger(result, timeout) else timeout
    return result
