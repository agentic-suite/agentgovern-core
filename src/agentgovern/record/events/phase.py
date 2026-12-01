"""``record_phase`` and ``enforced_by`` on every decision record (design/ledger.md §7.3, RE-13a).

The ledger stores these as payload fields; it never computes them. The helpers here turn what a
producer actually observed into the field values, and anything not observed is ``unknown`` (I3):
a denial with no phase evidence is ``unknown``, never inferred (PRD 22 §4).
"""

from __future__ import annotations

from agentgovern.decision import EnforcedBy, RecordPhase
from agentgovern.record.events.registry import EventPayload

#: Every event type whose payload is a decision record. ``test_record_phase`` checks that exactly
#: these (and no others) declare the two fields.
DECISION_EVENT_TYPES: tuple[str, ...] = (
    "agentgovern.decision.evaluated.v1",
    "agentgovern.denied.v1",
    "agentgovern.decision-rejected.v1",
    "agentgovern.standing-rule-applied.v1",
    "agentgovern.approval.decided.v1",
    "agentgovern.approval.expired.v1",
)


class DecisionRecord(EventPayload):
    """Base of the decision events: both fields default to ``unknown`` when not observed."""

    record_phase: RecordPhase = RecordPhase.UNKNOWN
    enforced_by: EnforcedBy = EnforcedBy.UNKNOWN


def observe_phase(*, before_execution: bool | None = None) -> RecordPhase:
    """``pre`` or ``post`` only when the producer observed it; otherwise ``unknown``."""
    if before_execution is None:
        return RecordPhase.UNKNOWN
    return RecordPhase.PRE if before_execution else RecordPhase.POST


def observe_enforcer(layer: object = None) -> EnforcedBy:
    """The enforcing layer when the producer names one exactly; anything else is ``unknown``."""
    if isinstance(layer, str) and layer in {e.value for e in EnforcedBy}:
        return EnforcedBy(layer)
    return EnforcedBy.UNKNOWN


def phase_fields(*, before_execution: bool | None = None, layer: object = None) -> dict[str, str]:
    """Payload fragment ``{record_phase, enforced_by}`` for a decision event."""
    return {
        "record_phase": observe_phase(before_execution=before_execution).value,
        "enforced_by": observe_enforcer(layer).value,
    }
