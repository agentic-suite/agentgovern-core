"""Decision (``agentgovern.decision.v1``, PRD 14 §3; design/base.md §4.4).

M0 defines the model, the enums and the combination order as data. The combining function and
everything that fills a Decision belong to M3.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from agentgovern._model import Model


class Outcome(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"
    RATE_LIMIT = "rate_limit"
    REDACT = "redact"
    STOP = "stop"


class Criticality(StrEnum):
    NONE = "none"
    LOW = "low"
    MED = "med"
    HIGH = "high"
    CRITICAL = "critical"


class EnforcedBy(StrEnum):
    HOOK = "hook"
    PROXY = "proxy"
    CREDENTIALS = "credentials"
    STOP = "stop"
    NONE = "none"
    UNKNOWN = "unknown"  # not observed (design/base.md §4.4, Q4)


class RecordPhase(StrEnum):
    PRE = "pre"
    POST = "post"
    UNKNOWN = "unknown"


#: Strongest first: stop > deny > ask > rate_limit > redact > allow. Data only; combining is M3.
COMBINATION_ORDER: tuple[str, ...] = tuple(
    o.value
    for o in (Outcome.STOP, Outcome.DENY, Outcome.ASK, Outcome.RATE_LIMIT, Outcome.REDACT, Outcome.ALLOW)
)


class Factor(Model):
    dimension: str
    value: Any
    contribution: str


class PolicyRef(Model):
    version: str
    hash: str
    posture: str
    packs: list[str] = Field(default_factory=list)


class Redaction(Model):
    class_: str = Field(alias="class")
    count: int
    location: str


class ContextIds(Model):
    freeze_id: str | None = None
    break_glass_id: str | None = None
    stop_id: str | None = None


class LedgerRef(Model):
    ledger_id: str
    seq: int


class Decision(Model):
    SCHEMA_ID = "agentgovern.decision.v1"

    outcome: Outcome
    reason_code: str
    criticality: Criticality
    explanation: str
    factors: list[Factor] = Field(default_factory=list)
    matched_rule: str | None = None
    policy: PolicyRef | None = None
    budget_state: dict[str, int] = Field(default_factory=dict)
    retry_after: int | None = None
    ask_id: str | None = None
    redactions: list[Redaction] = Field(default_factory=list)
    permitted_alternatives: list[str] = Field(default_factory=list)
    suggested_change: str | None = None
    context_ids: ContextIds | None = None
    shadow: bool = False
    enforced_by: EnforcedBy = EnforcedBy.UNKNOWN
    record_phase: RecordPhase = RecordPhase.UNKNOWN
    ledger_ref: LedgerRef | None = None
