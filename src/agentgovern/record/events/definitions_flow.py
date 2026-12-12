"""Flow events (RE-32): decision, approval, credential, stop, trigger, hold, grant and misc.

Minimal in 0.1.0-M1 (design/ledger.md §12.1): every type is registered with its release in ``since``
and an object payload that later milestones fill additively (PRD 16 §2).
Decision events (``decision.evaluated``, ``decision-rejected``, ``standing-rule-applied``,
``approval.decided``, ``approval.expired``; ``denied`` is in security) derive from ``DecisionRecord``
and carry ``record_phase`` and ``enforced_by``, each defaulting to ``unknown`` (RE-13a).
The ``approval.*.v1`` payloads are shipped, open and empty, so they stay that way (Q19 option (b),
design/approve.md §24). Typed payloads are ``v2`` types, added by the work item that writes the event once
the design fixes its fields (``warned``, ``escalated`` and ``flood`` first). The M6 events that did not
exist before (``answer-rejected``, ``late-answer``, ``job-lost``) are typed ``v1``. ``job-lost.v2`` adds the
causes a failed publish and an unknown request, and a fixed ``detail``; ``v1`` stays registered, unwritten.
``credential.*``, ``stop.*`` and ``trigger.*`` are ``since 0.1.1``. ``ctx`` is required unless the
event is not about a run (holds, incident mode, self-test, attestation, systemic failure): a type may
later loosen to nullable, but never tighten, so the default is required.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from agentgovern.record.events.phase import DecisionRecord
from agentgovern.record.events.registry import EventPayload

#: The marker a timer that fired late carries after a restart (design/approve.md §10.3, AP-5).
Marker = Literal["scheduler-recovered"]
Tier = Annotated[int, Field(ge=1)]


class DecisionEvaluated(DecisionRecord):
    """A Decision was reached for an action. Carries phase and enforcer (RE-13a)."""

    SCHEMA_ID = "agentgovern.decision.evaluated.v1"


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


class ApprovalDecided(DecisionRecord):
    """An approver decided; bound to the exact action (I6)."""

    SCHEMA_ID = "agentgovern.approval.decided.v1"


class ApprovalExpired(DecisionRecord):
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


class ApprovalWarnedV2(EventPayload):
    """An approval is close to its timeout (§10.3)."""

    SCHEMA_ID = "agentgovern.approval.warned.v2"

    request_id: str
    marker: Marker | None = None


class ApprovalEscalatedV2(EventPayload):
    """An approval moved to the next ladder tier; the deadline did not change (§15.2)."""

    SCHEMA_ID = "agentgovern.approval.escalated.v2"

    request_id: str
    from_tier: Tier
    to_tier: Tier
    revoked_claim_ids: list[str] = Field(default_factory=list)
    #: Digest of the effective roster of the new tier (PRD 23 §4).
    roster_version: str
    marker: Marker | None = None


class ApprovalFloodV2(EventPayload):
    """Approval requests exceeded the flood limit: one event per trip (§16.3)."""

    SCHEMA_ID = "agentgovern.approval.flood.v2"

    #: The bucket that tripped: ``agent:<id>``, ``session:<id>`` or ``env:<name>``.
    key: str
    burst: Tier
    per_minute: Tier
    window_s: Tier
    at: str


class ApprovalAnswerRejected(EventPayload):
    """An answer failed a step of the answer pipeline; approval state is untouched (§12.3)."""

    SCHEMA_ID = "agentgovern.approval.answer-rejected.v1"
    #: A bad channel or an unknown claim has no run to point at.
    CTX_NULLABLE = True

    #: Which of the six steps failed, 1 (channel authenticity) to 6 (commit).
    step: Annotated[int, Field(ge=1, le=6)]
    #: The registered reason code of the cause (a plain string, as ``Decision.reason_code`` is: a code list in
    #: the schema would change a shipped schema whenever a code is added). Never the claim secret, never a
    #: value from the answer.
    cause: str
    request_id: str | None = None
    claim_id: str | None = None
    channel: str | None = None
    #: The authenticated principal, when the channel established one.
    principal: str | None = None


class ApprovalLateAnswer(EventPayload):
    """An answer arrived after the request was resolved or expired (§12.4, AP-23)."""

    SCHEMA_ID = "agentgovern.approval.late-answer.v1"

    request_id: str
    #: The state the request was already in.
    state: str
    #: The principal whose answer won, when a person resolved it.
    winner: str | None = None
    decided_at: str
    principal: str | None = None
    channel: str | None = None
    claim_id: str | None = None


class ApprovalJobLost(EventPayload):
    """A bus job was lost: an unreadable job file or a queue overflow (§17.3, AP-95)."""

    SCHEMA_ID = "agentgovern.approval.job-lost.v1"
    CTX_NULLABLE = True

    #: ``deliver``, ``warn``, ``escalate``, ``digest`` or ``expire``; ``null`` when the file cannot be read.
    kind: Literal["deliver", "warn", "escalate", "digest", "expire"] | None = None
    request_id: str | None = None
    cause: Literal["unreadable", "overflow"]


class ApprovalJobLostV2(EventPayload):
    """A bus job was lost: unreadable, queue overflow, failed publish or unknown request (§17.3, AP-95)."""

    SCHEMA_ID = "agentgovern.approval.job-lost.v2"
    CTX_NULLABLE = True

    #: ``deliver``, ``warn``, ``escalate``, ``digest`` or ``expire``; ``null`` when the file cannot be read.
    kind: Literal["deliver", "warn", "escalate", "digest", "expire"] | None = None
    #: ``null`` when the job could not be read.
    request_id: str | None = None
    cause: Literal["unreadable", "overflow", "publish_failed", "request_unknown"]
    #: A fixed phrase for the cause. Never text from the job or from an exception.
    detail: str


class DecisionRejected(DecisionRecord):
    """A decision was rejected before it took effect."""

    SCHEMA_ID = "agentgovern.decision-rejected.v1"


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


class StandingRuleApplied(DecisionRecord):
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
    ApprovalWarnedV2,
    ApprovalEscalatedV2,
    ApprovalFloodV2,
    ApprovalAnswerRejected,
    ApprovalLateAnswer,
    ApprovalJobLost,
    ApprovalJobLostV2,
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
