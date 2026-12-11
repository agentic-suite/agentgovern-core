"""Refusals the agent can read and replan around (3.23, BX-4, EN-1; design/decide.md §15).

One renderer for every adapter. A refused :class:`~agentgovern.decision.Decision` becomes a
:class:`Refusal`, and :func:`render_text` turns that into the one line an agent reads::

    agentgovern refused this action ({code}). {message} {hint} retryable={true|false}

Rules this module keeps:

* The message and the hint come from a template per reason code (Q21), never from the operator
  explanation or the matched rule, so the agent never sees a rule id or policy text.
* No refusal holds argument text from the refused call: every part is a fixed sentence, a registered
  summary, a number (``retry_after``), or for a deny the curated vocabulary description of a permitted
  alternative (4.14).
* ``retryable`` comes from one table, :data:`RETRYABLE` (§15.2). The hook client's static deny is a
  literal with no imports from here; a test checks it agrees with this table.
* An ``ask`` is refused as ``human_approval_required``, except an ask that ``[policy] on_error = ask`` made
  from a failure: it keeps the failure code (Q18). When the approval stage raised a request, the decision
  carries its id (``ask_id``) and the hint tells the agent to stop and ask the user to approve that id (Q5).

This module imports no policy loading, no intake and no Cedar (``decide.failure`` is plain data and
models), so the adapters may use it and ``agentgovern.Refused`` stays cheap to import.
"""

from __future__ import annotations

import re
from typing import Final

from pydantic import Field

from agentgovern._model import Model
from agentgovern.action import load_vocabulary
from agentgovern.decide.failure import ON_ERROR_CODES
from agentgovern.decision import Decision, Outcome
from agentgovern.errors import REASON_CODES

__all__ = [
    "RETRYABLE",
    "TEMPLATES",
    "Refusal",
    "Refused",
    "refusal_code",
    "refusal_for",
    "render_text",
]

#: §15.2: the same call may succeed later with no change. Every other code is not retryable.
RETRYABLE: Final = frozenset(
    {
        "rate_limited",
        "engine_unavailable",
        "evaluation_timeout",
        "session_store_unavailable",
        "daemon_unreachable",
        "daemon_timeout",
    }
)

_APPROVAL_CODE = "human_approval_required"
#: An identical ask while its request is still pending (Q5(a)): same hint, same request id.
_PENDING_CODE = "deny_request_pending"
_REQUEST_ID = re.compile(r"req_[0-9a-f]{16}")
_FALLBACK_MESSAGE = "The action was refused."
_GENERIC_HINT = "Use a narrower action or ask the owner to change the policy."
_FIX_POLICY = "Ask the owner to fix the policy; agentgovern check names the problem."
_DOCTOR = "Ask the owner to run agentgovern doctor."
_DAEMON = (
    "The hook could not get a decision in time.",
    "Check that the agentgovern daemon is running (agentgovern doctor), then retry.",
)

#: Reason code -> (message, hint): one curated sentence each, written for the agent (Q21). A registered
#: code with no entry shows its registry summary and the generic hint.
TEMPLATES: Final[dict[str, tuple[str, str]]] = {
    # the policy refused the action itself
    "policy_match": (
        "The policy does not allow this action.",
        "Choose a different action or a narrower target, or ask the owner to change the policy.",
    ),
    "default_deny": (
        "No policy rule allows this action.",
        "Choose an action the policy allows, or ask the owner to add a rule for this one.",
    ),
    "default_ask": (
        "No policy rule decides this action, so a human must approve it.",
        "Continue without this action, or ask the user to run it.",
    ),
    "unknown_action": (
        "This action or tool is not one agentgovern knows, so it is not allowed.",
        "Use a known tool for the task, or ask the owner to declare this tool.",
    ),
    "irreversible_action": (
        "The action cannot be undone, so it may not run without a human.",
        "Choose a reversible action, or ask the user to run this one.",
    ),
    "human_gate_required": (
        "A human must confirm this kind of action before it can run.",
        "Continue without this action, or ask the user to run it.",
    ),
    "agent_probation": (
        "This agent is on probation, so stricter rules apply to it.",
        "Use a read-only or narrower action, or ask the owner to classify the agent.",
    ),
    "rate_limited": ("The action was rate limited.", "Wait, then retry the same call."),
    # agentgovern could not decide, so it failed closed
    "engine_unavailable": (
        "agentgovern could not reach a decision, so the action is refused.",
        "Retry the same call shortly; if it keeps failing, ask the owner to run agentgovern doctor.",
    ),
    "policy_unavailable": ("No valid policy is loaded, so every action is refused.", _FIX_POLICY),
    "policy_evaluation_error": ("A policy rule failed to evaluate, so the action is refused.", _FIX_POLICY),
    "evaluation_timeout": ("The decision took too long, so the action is refused.", "Retry the same call."),
    "session_store_unavailable": (
        "agentgovern could not read the session state, so the action is refused.",
        "Retry the same call shortly.",
    ),
    # approvals
    "human_approval_required": (
        "A human must approve this action before it can run.",
        "No approval can be requested yet; continue without this action, or ask the user to run it.",
    ),
    "human_approval_timeout": (
        "No approval arrived in time, so the action is refused.",
        "Continue without this action, or ask the user.",
    ),
    "deny_request_pending": (
        "An approval request for this exact action is still pending, so it is refused.",
        "Stop and ask the user to approve the request with `agentgovern pending`, then retry the same call.",
    ),
    "deny_request_unknown": (
        "No approval request with that id exists, so the action is refused.",
        "Make the call again to raise a new request, or continue without this action.",
    ),
    "deny_denied": ("A human denied this action.", "Do not repeat it; choose a different approach."),
    "deny_action_identity_mismatch": (
        "The approved action differs from this one, so it is refused.",
        "Make exactly the call that was approved, or ask for a new approval.",
    ),
    "request_not_decisionable": (
        "The approval for this action was already used or can no longer be decided, so it is refused.",
        "Make the call again to raise a new request, or ask the user.",
    ),
    "request_cancelled": (
        "The approval request was withdrawn, so the action is refused.",
        "Make the call again if it is still needed, or continue without this action.",
    ),
    "flood_throttled": (
        "Too many approval requests came in at once, so this one was denied.",
        "Stop repeating requests; wait, then make a different call or ask the user.",
    ),
    "crash_recovered": (
        "The approval could not be recorded, so nothing was approved and the action is refused.",
        "Make the call again to raise a new request, or ask the owner to run agentgovern doctor.",
    ),
    # intake and record
    "daemon_unreachable": _DAEMON,
    "daemon_timeout": _DAEMON,
    "intake_adapter_failed": ("agentgovern could not read this call, so it is refused.", _DOCTOR),
    "adapter_degraded": (
        "The agent framework version is outside the range agentgovern was tested with, so every call "
        "is refused.",
        "Ask the owner to install a tested version; agentgovern doctor names it.",
    ),
    "already_executed": (
        "This tool call already ran, so it is not run again.",
        "Do not repeat it; its result is in the record.",
    ),
    "outcome_unknown": (
        "This tool call started before but its outcome was not recorded, so it is not run again.",
        "Check the state of the target before making a new call.",
    ),
    "tool_call_id_reused": (
        "This tool call id was used before for a different call, so the call is not run.",
        "Make the call again with a new id.",
    ),
    "audit_sink_error": ("The decision could not be recorded, so the action is refused.", _DOCTOR),
}


class Refusal(Model):
    """What the agent is told about a refused call (§15.1). It never names a rule or an argument."""

    code: str
    #: ``deny``, ``ask``, ``rate_limit`` or ``stop``: the decision's own outcome.
    outcome: str
    message: str
    hint: str
    retryable: bool
    retry_after: int | None = None
    #: ``Decision.permitted_alternatives`` of a ``deny`` (4.14, C15); empty for every other outcome.
    alternatives: list[str] = Field(default_factory=list)


def refusal_code(decision: Decision) -> str:
    """The reason code a refusal of ``decision`` shows.

    An ``ask`` is refused as ``human_approval_required`` until approvals exist, unless it came from a
    failure under ``on_error = ask`` (a code in ``failure.ON_ERROR_CODES``, §8.2): then it keeps the
    failure code, so the operator still sees what failed (Q18). Any other outcome shows its own code.
    """
    code = decision.reason_code
    if decision.outcome is Outcome.ASK and code not in ON_ERROR_CODES:
        return _APPROVAL_CODE
    return code


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def refusal_for(decision: Decision) -> Refusal:
    """The refusal for a decision that does not let the call run. ``allow`` and ``redact`` raise."""
    if decision.outcome in (Outcome.ALLOW, Outcome.REDACT):
        raise ValueError(f"a {decision.outcome.value} decision is not a refusal")
    code = refusal_code(decision)
    retryable = code in RETRYABLE
    known = REASON_CODES.get(code)
    message, hint = TEMPLATES.get(
        code, (_sentence(known.summary) if known is not None else _FALLBACK_MESSAGE, _GENERIC_HINT)
    )
    if retryable and decision.retry_after is not None:
        hint = f"Retry after {decision.retry_after} seconds."
    if code in (_APPROVAL_CODE, _PENDING_CODE) and decision.ask_id and _REQUEST_ID.fullmatch(decision.ask_id):
        # Q5(a): the model cannot know when the human answered, so it is told to stop and ask, not to retry.
        hint = (
            f"Stop and ask the user to approve {decision.ask_id} with `agentgovern pending`, "
            "then retry the same call."
        )
    return Refusal(
        code=code,
        outcome=decision.outcome.value,
        message=message,
        hint=hint,
        retryable=retryable,
        retry_after=decision.retry_after,
        alternatives=list(decision.permitted_alternatives) if decision.outcome is Outcome.DENY else [],
    )


def _alternatives_line(refusal: Refusal) -> str:
    """``Allowed instead: <description> (<domain.verb>); ...`` for a deny, or ``""`` (4.14, C15, §6.5).

    The text is the vocabulary's curated verb description and the pair id, nothing from the policy or the
    call. A pair the vocabulary does not know is left out, so no text is ever made up for it.
    """
    if refusal.outcome != Outcome.DENY.value:
        return ""
    vocabulary = load_vocabulary()
    shown: list[str] = []
    for pair in refusal.alternatives:
        domain, _, verb = pair.partition(".")
        if vocabulary.is_known(domain, verb):
            shown.append(f"{vocabulary.verb_description(domain, verb).strip().rstrip('.')} ({pair})")
    return f" Allowed instead: {'; '.join(shown)}." if shown else ""


def render_text(refusal: Refusal) -> str:
    """The one line the agent reads (§15.1); the hook answer and the LangGraph tool error carry it.

    A denied call with permitted alternatives adds ``Allowed instead: ...`` before ``retryable=`` (§6.5).
    """
    retryable = "true" if refusal.retryable else "false"
    return (
        f"agentgovern refused this action ({refusal.code}). {refusal.message} {refusal.hint}"
        f"{_alternatives_line(refusal)} retryable={retryable}"
    )


class Refused(Exception):  # noqa: N818 - the public name of the custom-loop API (Q22)
    """Raised by :func:`agentgovern.enforce` when a decision does not let the call run (BX-4).

    ``decision`` is the full Decision; ``refusal`` is what the agent may be shown, and ``str(exc)`` is its
    text, so a custom loop can hand ``str(exc)`` to the model as the tool result.
    """

    def __init__(self, decision: Decision) -> None:
        self.decision = decision
        self.refusal = refusal_for(decision)
        super().__init__(render_text(self.refusal))

    def __reduce__(self) -> tuple[type[Refused], tuple[Decision]]:
        """Rebuild from the Decision, not the text: copies and pickles (a worker process) keep working."""
        return (type(self), (self.decision,))
