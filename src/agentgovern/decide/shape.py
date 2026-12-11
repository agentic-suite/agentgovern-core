"""The winning candidate becomes a Decision (design/decide.md §4.1, §4.4, §4.5).

:func:`shape` fills every field the engine owns: outcome, reason code, criticality, the one-sentence
explanation, factors, the matched rule, the policy reference, and the field each outcome needs
(``retry_after`` for ``rate_limit``, ``redactions`` for ``redact``, ``context_ids.stop_id`` for
``stop``). It refuses a candidate that lacks its outcome's field. ``shadow`` is set here and only here
(M4 shadow mode changes this one place). ``enforced_by``, ``record_phase`` and ``ledger_ref`` belong
to intake and record; ``ask_id`` belongs to approvals (M6).

The explanation is for the operator: it may name the rule, never argument text (§4.5). What the agent
sees is the refusal, rendered per reason code (§15).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentgovern.decide.candidate import Candidate, RuleKind
from agentgovern.decision import ContextIds, Criticality, Decision, Factor, Outcome, PolicyRef
from agentgovern.errors import reason


class ShapeError(ValueError):
    """A candidate cannot become a Decision (its outcome's field is missing). The engine fails closed."""


_VERB: dict[Outcome, str] = {
    Outcome.ALLOW: "Allowed",
    Outcome.DENY: "Denied",
    Outcome.ASK: "Asked",
    Outcome.RATE_LIMIT: "Rate limited",
    Outcome.REDACT: "Redacted",
    Outcome.STOP: "Stopped",
}

#: What went wrong, per engine failure code (§8.1). Other codes use the registry summary.
_FAILURE_TEXT: dict[str, str] = {
    "engine_unavailable": "the decision engine failed",
    "policy_unavailable": "the policy could not be loaded",
    "policy_evaluation_error": "a policy rule failed to evaluate",
    "evaluation_timeout": "the decision took longer than its budget",
    "session_store_unavailable": "the session store could not be read",
}

#: The DE-13 dimensions read from the request context, in factor order; then session, action and risk.
_CONTEXT_DIMENSIONS = ("tool_category", "action_class", "environment", "data_class", "agent_class")
_RISK_NAMES = tuple(c.value for c in Criticality)  # risk 0..4 in the Cedar context


def _environment(candidate: Candidate) -> str | None:
    if candidate.request is None:
        return None
    env = candidate.request.context.get("environment")
    return env if isinstance(env, str) else None


def _failure_text(candidate: Candidate) -> str:
    code = candidate.reason_code
    if code == "policy_evaluation_error" and not candidate.rule.startswith("engine."):
        return f"rule {candidate.rule} failed to evaluate"
    text = _FAILURE_TEXT.get(code)
    if text is None:
        summary = reason(code).summary
        text = summary[:1].lower() + summary[1:]
    return text


def explanation(candidate: Candidate) -> str:
    """One templated sentence per (outcome, kind of rule). No argument text."""
    verb = _VERB[candidate.outcome]
    pair = candidate.pair or "the action"
    kind = candidate.kind
    if kind is RuleKind.OWNER:
        env = _environment(candidate)
        where = f" in environment {env}" if env else ""
        text = f"{verb} by rule {candidate.rule} for {pair}{where}"
    elif kind in (RuleKind.GATE, RuleKind.CONTRIBUTOR):
        text = f"{verb} by {candidate.rule} for {pair}"
    elif kind is RuleKind.DEFAULT:
        if candidate.reason_code == "default_deny":
            text = f"{verb}: no rule permits {pair} (default deny)"
        else:
            text = f"{verb}: no rule decided {pair} (default ask)"
    elif kind is RuleKind.UNKNOWN:
        text = f"{verb}: {pair} is not a known action ({candidate.reason_code})"
    else:
        text = f"{verb}: {_failure_text(candidate)} ({candidate.reason_code})"
    return text + "."


def _risk_name(value: object) -> object:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(_RISK_NAMES):
        return _RISK_NAMES[value]
    return value


def factors(candidate: Candidate) -> list[Factor]:
    """The DE-13 dimensions of the deciding request; ``matched`` when the deciding rule reads one."""
    request = candidate.request
    if request is None:
        return []
    ctx = request.context

    def factor(dimension: str, value: Any) -> Factor:  # noqa: ANN401 - a context value
        contribution = "matched" if dimension in candidate.reads else "input"
        return Factor(dimension=dimension, value=value, contribution=contribution)

    out = [factor(dim, ctx[dim]) for dim in _CONTEXT_DIMENSIONS if dim in ctx]
    session = ctx.get("session")
    if isinstance(session, Mapping):
        out.append(factor("session_state", {k: session[k] for k in sorted(session)}))
    out.append(factor("action", request.pair))
    if "risk" in ctx:
        out.append(factor("risk", _risk_name(ctx["risk"])))
    return out


def _require(candidate: Candidate) -> None:
    outcome = candidate.outcome
    if outcome is Outcome.RATE_LIMIT and candidate.retry_after is None:
        raise ShapeError("a rate_limit decision needs retry_after")
    if outcome is Outcome.REDACT and not candidate.redactions:
        raise ShapeError("a redact decision needs at least one redaction")
    if outcome is Outcome.STOP and not candidate.stop_id:
        raise ShapeError("a stop decision needs context_ids.stop_id")


def shape(winner: Candidate, *, policy: PolicyRef | None, shadow: bool = False) -> Decision:
    """The Decision for ``winner``. Raises :class:`ShapeError` when its outcome's field is missing.

    ``shadow`` marks a decision a shadow policy did not enforce (4.3); the caller decides it."""
    _require(winner)
    outcome = winner.outcome
    return Decision(
        outcome=outcome,
        reason_code=winner.reason_code,
        criticality=winner.criticality,
        explanation=explanation(winner),
        factors=factors(winner),
        matched_rule=winner.rule,
        policy=policy,
        retry_after=winner.retry_after if outcome is Outcome.RATE_LIMIT else None,
        redactions=list(winner.redactions) if outcome is Outcome.REDACT else [],
        context_ids=ContextIds(stop_id=winner.stop_id) if outcome is Outcome.STOP else None,
        shadow=shadow,
    )
