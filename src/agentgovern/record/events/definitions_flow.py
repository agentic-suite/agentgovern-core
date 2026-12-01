"""Flow events (RE-32): decision, approval, credential, stop, trigger, hold, grant and misc.

Minimal in 0.1.0-M1 (design/ledger.md §12.1): every type is registered with its release in ``since``
and an object payload that later milestones fill additively (PRD 16 §2). ``decision.evaluated`` and
``denied`` already carry ``record_phase`` and ``enforced_by``, each defaulting to ``unknown`` (RE-13a).
``credential.*``, ``stop.*`` and ``trigger.*`` are ``since 0.1.1``. ``ctx`` is required unless the
event is not about a run (holds, incident mode, self-test, attestation, systemic failure): a type may
later loosen to nullable, but never tighten, so the default is required.
"""

from __future__ import annotations

from agentgovern.decision import EnforcedBy, RecordPhase
from agentgovern.record.events.registry import EventPayload


class DecisionEvaluated(EventPayload):
    """A Decision was reached for an action. Carries phase and enforcer (RE-13a)."""

    SCHEMA_ID = "agentgovern.decision.evaluated.v1"

    record_phase: RecordPhase = RecordPhase.UNKNOWN
    enforced_by: EnforcedBy = EnforcedBy.UNKNOWN


class ApprovalRequested(EventPayload):
    """An approval was requested."""

    SCHEMA_ID = "agentgovern.approval.requested.v1"


class ApprovalDelivered(EventPayload):
    """An approval request reached the approver."""

    SCHEMA_ID = "agentgovern.approval.delivered.v1"


class ApprovalDeliveryFailed(EventPayload):
    """An approval request could not be delivered."""

    SCHEMA_ID = "agentgovern.approval.delivery-failed.v1"


class ApprovalWarned(EventPayload):
    """An approval is close to its timeout."""

    SCHEMA_ID = "agentgovern.approval.warned.v1"


class ApprovalEscalated(EventPayload):
    """An approval was escalated."""

    SCHEMA_ID = "agentgovern.approval.escalated.v1"


class ApprovalDecided(EventPayload):
    """An approver decided; bound to the exact action (I6)."""

    SCHEMA_ID = "agentgovern.approval.decided.v1"


class ApprovalExpired(EventPayload):
    """An approval timed out; timeout means deny (I6)."""

    SCHEMA_ID = "agentgovern.approval.expired.v1"


class ApprovalCancelled(EventPayload):
    """An approval was cancelled."""

    SCHEMA_ID = "agentgovern.approval.cancelled.v1"


class ApprovalFlood(EventPayload):
    """Approval requests exceeded the flood limit."""

    SCHEMA_ID = "agentgovern.approval.flood.v1"


class ApprovalClaimed(EventPayload):
    """An approver claimed an approval."""

    SCHEMA_ID = "agentgovern.approval.claimed.v1"


class ApprovalAssigned(EventPayload):
    """An approval was assigned to an approver."""

    SCHEMA_ID = "agentgovern.approval.assigned.v1"


class ApprovalHandoff(EventPayload):
    """An approval was handed to another approver."""

    SCHEMA_ID = "agentgovern.approval.handoff.v1"


class ApprovalNeedsChanges(EventPayload):
    """An approver asked for changes."""

    SCHEMA_ID = "agentgovern.approval.needs-changes.v1"


class DecisionRejected(EventPayload):
    """A decision was rejected before it took effect."""

    SCHEMA_ID = "agentgovern.decision-rejected.v1"

    record_phase: RecordPhase = RecordPhase.UNKNOWN
    enforced_by: EnforcedBy = EnforcedBy.UNKNOWN


class IllegalTransitionRejected(EventPayload):
    """A state transition that the state machine forbids was refused."""

    SCHEMA_ID = "agentgovern.illegal-transition-rejected.v1"


class IncidentModeChanged(EventPayload):
    """Incident mode was entered or left."""

    SCHEMA_ID = "agentgovern.incident-mode-changed.v1"
    CTX_NULLABLE = True


class GrantIssued(EventPayload):
    """A standing grant was issued."""

    SCHEMA_ID = "agentgovern.grant.issued.v1"


class GrantUsed(EventPayload):
    """A standing grant was used."""

    SCHEMA_ID = "agentgovern.grant.used.v1"


class GrantRevoked(EventPayload):
    """A standing grant was revoked."""

    SCHEMA_ID = "agentgovern.grant.revoked.v1"


class GrantExpired(EventPayload):
    """A standing grant expired."""

    SCHEMA_ID = "agentgovern.grant.expired.v1"


class StandingRuleApplied(EventPayload):
    """A standing rule decided an action."""

    SCHEMA_ID = "agentgovern.standing-rule-applied.v1"


class OutcomeDivergence(EventPayload):
    """What happened differed from what was decided."""

    SCHEMA_ID = "agentgovern.outcome-divergence.v1"


class SystemicCoverageFailure(EventPayload):
    """A coverage failure affecting the whole system."""

    SCHEMA_ID = "agentgovern.systemic-coverage-failure.v1"
    CTX_NULLABLE = True


class AttestationExported(EventPayload):
    """An attestation was exported."""

    SCHEMA_ID = "agentgovern.attestation-exported.v1"
    CTX_NULLABLE = True


class SelftestCompleted(EventPayload):
    """A self-test finished."""

    SCHEMA_ID = "agentgovern.selftest-completed.v1"
    CTX_NULLABLE = True


class WritebackFailed(EventPayload):
    """A write-back to the ledger or an external system failed."""

    SCHEMA_ID = "agentgovern.writeback-failed.v1"


class HoldPlaced(EventPayload):
    """A legal or retention hold was placed."""

    SCHEMA_ID = "agentgovern.hold.placed.v1"
    CTX_NULLABLE = True


class HoldReleased(EventPayload):
    """A hold was released."""

    SCHEMA_ID = "agentgovern.hold.released.v1"
    CTX_NULLABLE = True


class CredentialReferenceResolved(EventPayload):
    """A credential reference was resolved (never the secret)."""

    SCHEMA_ID = "agentgovern.credential.reference-resolved.v1"
    SINCE = "0.1.1"


class CredentialIssuance(EventPayload):
    """A credential issuance started."""

    SCHEMA_ID = "agentgovern.credential.issuance.v1"
    SINCE = "0.1.1"


class CredentialIssued(EventPayload):
    """A credential was issued."""

    SCHEMA_ID = "agentgovern.credential.issued.v1"
    SINCE = "0.1.1"


class CredentialUse(EventPayload):
    """A credential was used."""

    SCHEMA_ID = "agentgovern.credential.use.v1"
    SINCE = "0.1.1"


class CredentialExchangeRejected(EventPayload):
    """A credential exchange was rejected."""

    SCHEMA_ID = "agentgovern.credential.exchange-rejected.v1"
    SINCE = "0.1.1"


class CredentialStepUpRequested(EventPayload):
    """Step-up authentication was requested."""

    SCHEMA_ID = "agentgovern.credential.step-up-requested.v1"
    SINCE = "0.1.1"


class CredentialStepUpGranted(EventPayload):
    """Step-up authentication was granted."""

    SCHEMA_ID = "agentgovern.credential.step-up-granted.v1"
    SINCE = "0.1.1"


class CredentialStepUpDenied(EventPayload):
    """Step-up authentication was denied."""

    SCHEMA_ID = "agentgovern.credential.step-up-denied.v1"
    SINCE = "0.1.1"


class CredentialEvasionDetected(EventPayload):
    """An attempt to bypass credential handling was detected."""

    SCHEMA_ID = "agentgovern.credential.evasion-detected.v1"
    SINCE = "0.1.1"


class CredentialRevoked(EventPayload):
    """A credential was revoked."""

    SCHEMA_ID = "agentgovern.credential.revoked.v1"
    SINCE = "0.1.1"


class CredentialExpired(EventPayload):
    """A credential expired."""

    SCHEMA_ID = "agentgovern.credential.expired.v1"
    SINCE = "0.1.1"


class StopRaised(EventPayload):
    """A stop was raised."""

    SCHEMA_ID = "agentgovern.stop.raised.v1"
    SINCE = "0.1.1"


class StopCompleted(EventPayload):
    """A stop completed."""

    SCHEMA_ID = "agentgovern.stop.completed.v1"
    SINCE = "0.1.1"


class TriggerRejected(EventPayload):
    """A stop trigger was rejected."""

    SCHEMA_ID = "agentgovern.trigger.rejected.v1"
    SINCE = "0.1.1"


EVENTS: tuple[type[EventPayload], ...] = (
    DecisionEvaluated,
    ApprovalRequested,
    ApprovalDelivered,
    ApprovalDeliveryFailed,
    ApprovalWarned,
    ApprovalEscalated,
    ApprovalDecided,
    ApprovalExpired,
    ApprovalCancelled,
    ApprovalFlood,
    ApprovalClaimed,
    ApprovalAssigned,
    ApprovalHandoff,
    ApprovalNeedsChanges,
    DecisionRejected,
    IllegalTransitionRejected,
    IncidentModeChanged,
    GrantIssued,
    GrantUsed,
    GrantRevoked,
    GrantExpired,
    StandingRuleApplied,
    OutcomeDivergence,
    SystemicCoverageFailure,
    AttestationExported,
    SelftestCompleted,
    WritebackFailed,
    HoldPlaced,
    HoldReleased,
    CredentialReferenceResolved,
    CredentialIssuance,
    CredentialIssued,
    CredentialUse,
    CredentialExchangeRejected,
    CredentialStepUpRequested,
    CredentialStepUpGranted,
    CredentialStepUpDenied,
    CredentialEvasionDetected,
    CredentialRevoked,
    CredentialExpired,
    StopRaised,
    StopCompleted,
    TriggerRejected,
)
