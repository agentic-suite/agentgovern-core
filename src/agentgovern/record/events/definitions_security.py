"""Security events (RE-31). Payload is minimal in 0.1.0-M1; later items tighten it additively.

Per design/ledger.md §12.1 the type is registered now so the registry is complete and later releases
add no type; the schema is an object with the fields the design already fixes (phase and enforcer
on ``denied``) and nothing else. ``config-changed`` (RE-31 ``recorder-config-changed``) lives in
``definitions_recorder`` as one type (Q3). These events belong to a run, so ``ctx`` is required.
"""

from __future__ import annotations

from agentgovern.decision import EnforcedBy, RecordPhase
from agentgovern.record.events.registry import EventPayload


class Denied(EventPayload):
    """A tool call or request was denied. Carries phase and enforcer; never inferred (RE-13a)."""

    SCHEMA_ID = "agentgovern.denied.v1"

    record_phase: RecordPhase = RecordPhase.UNKNOWN
    enforced_by: EnforcedBy = EnforcedBy.UNKNOWN


class PolicyFired(EventPayload):
    """A policy rule matched."""

    SCHEMA_ID = "agentgovern.policy-fired.v1"


class SecretDetected(EventPayload):
    """A secret-shaped value was found and redacted. Never carries the value."""

    SCHEMA_ID = "agentgovern.secret-detected.v1"


class Revoked(EventPayload):
    """Access or a grant was revoked."""

    SCHEMA_ID = "agentgovern.revoked.v1"


class Halted(EventPayload):
    """A run, agent or the whole system was halted."""

    SCHEMA_ID = "agentgovern.halted.v1"


class DriftDetected(EventPayload):
    """Observed behaviour drifted from its baseline."""

    SCHEMA_ID = "agentgovern.drift-detected.v1"


class ToolSurfaceChanged(EventPayload):
    """The set or shape of tools an agent can reach changed."""

    SCHEMA_ID = "agentgovern.tool-surface-changed.v1"


class CapabilityChanged(EventPayload):
    """An agent's capabilities changed."""

    SCHEMA_ID = "agentgovern.capability-changed.v1"


class AgentDelegation(EventPayload):
    """One agent delegated work to another."""

    SCHEMA_ID = "agentgovern.agent-delegation.v1"


class ModeTransition(EventPayload):
    """The system mode changed (for example enforcement mode)."""

    SCHEMA_ID = "agentgovern.mode-transition.v1"


class SandboxBoundary(EventPayload):
    """A sandbox boundary was crossed or tested."""

    SCHEMA_ID = "agentgovern.sandbox-boundary.v1"


EVENTS: tuple[type[EventPayload], ...] = (
    Denied,
    PolicyFired,
    SecretDetected,
    Revoked,
    Halted,
    DriftDetected,
    ToolSurfaceChanged,
    CapabilityChanged,
    AgentDelegation,
    ModeTransition,
    SandboxBoundary,
)
