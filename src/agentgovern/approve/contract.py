"""Approval contracts: the request, the stored record, trust and the class mapping (design/approve.md §5).

``approval-request/1.0`` is what a producer submits (IN-61). The stored record ``agentgovern.approval.v1``
embeds the request fields and adds state, trust, timers and the answer log (§5.2, §8.3).

:func:`validate_request` is the one intake check (IN-64, §5.3 and §5.4), in this order:

1. **shape**: strict construction, so an unknown or malformed field is rejected by name; a float is
   rejected (the canonical encoder cannot hash it);
2. **redact** the free text a producer supplied (I9), keeping receipts;
3. **size**: the canonical JSON of the whole request against the cap (default 256 KiB), counted after
   redaction so a placeholder is never cut in half;
4. **trust**: computed per field, never declared (IN-62, §5.5).

A rejection is a :class:`RequestRejected` that names the field; the function has no side effect, so a
rejected request leaves nothing behind.

Trust is a fact about where a value came from. A value is ``trusted`` only when the decision stage
vouches for it, in process, through a :class:`TrustSource` built from the ``Decision`` it received. A
producer cannot reach that object over a wire, and a value that differs from what the stage vouches for is
``unverified``, so a forged field is never trusted. Free text from the agent or a tool is ``untrusted``.

How an ``ask`` maps to an approval class (Q1) is one function, :func:`approval_class_for`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal, Protocol, cast

from pydantic import AfterValidator, Field, ValidationError, model_validator

from agentgovern._model import Model
from agentgovern.action import Action, ActionName, Producer
from agentgovern.canonical import FloatNotAllowedError, canonical_bytes
from agentgovern.context import RunContext
from agentgovern.decide.refusal import RETRYABLE
from agentgovern.decision import Criticality, Decision, LedgerRef, PolicyRef
from agentgovern.errors import REASON_CODES, AgentgovernError, ExitCode
from agentgovern.redact import DEFAULT, Receipt, redact_text

__all__ = [
    "DEFAULT_CLASS_MAP",
    "DEFAULT_MAX_REQUEST_BYTES",
    "FALLBACK_CLASS",
    "RECORD_SCHEMA_ID",
    "REQUEST_SCHEMA",
    "RESOLUTION_SCHEMA",
    "TERMINAL_STATUSES",
    "UNVERIFIED_LABEL",
    "Answer",
    "ApprovalRecord",
    "BlastRadius",
    "ClassMap",
    "ClassMapLike",
    "Quorum",
    "Request",
    "RequestRejected",
    "Resolution",
    "SessionTailItem",
    "State",
    "Trust",
    "TrustSource",
    "Validated",
    "approval_class_for",
    "compute_trust",
    "current_resolution",
    "exit_code_of",
    "resolution_for",
    "validate_request",
]

REQUEST_SCHEMA: Final = "approval-request/1.0"
RESOLUTION_SCHEMA: Final = "resolution/1.0"
RECORD_SCHEMA_ID: Final = "agentgovern.approval.v1"
#: IN-64: the cap on the canonical JSON of a whole request. ``[approval] max_request_bytes`` carries it.
DEFAULT_MAX_REQUEST_BYTES: Final = 262_144
UNKNOWN: Final = "unknown"
#: IN-62: the word a card shows beside a field whose trust is not established (§5.5).
UNVERIFIED_LABEL: Final = "unverified"


def _aware_utc(text: str) -> str:
    """An ISO 8601 instant with a UTC offset (``Z`` or ``+00:00``); anything else is refused."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("must be an ISO 8601 instant in UTC, such as 2030-01-01T00:05:00+00:00") from None
    if moment.tzinfo is None or moment.utcoffset() != timedelta(0):
        raise ValueError("must carry a UTC offset (Z or +00:00): an absolute instant, never local time")
    return text


#: An absolute UTC instant as text (PRD 14 §4: "Absolute UTC"), the form ``Deadline.to_iso`` writes.
UtcInstant = Annotated[str, AfterValidator(_aware_utc)]
PosInt = Annotated[int, Field(ge=1)]
NonNegInt = Annotated[int, Field(ge=0)]
Reversibility = Literal["reversible", "irreversible", "unknown"]


class Trust(StrEnum):
    """Per-field trust (PRD 14 §4). Computed, never declared."""

    TRUSTED = "trusted"
    UNVERIFIED = "unverified"
    UNTRUSTED = "untrusted"


# ---------------------------------------------------------------------------- the request


class BlastRadius(Model):
    """What the action touches (AP-10). Each member may be ``unknown``; nothing is guessed (I3, AP-11)."""

    resource: str = UNKNOWN
    reversibility: Reversibility = UNKNOWN
    affected_estimate: NonNegInt | Literal["unknown"] = UNKNOWN
    credential_class: str = UNKNOWN


class SessionTailItem(Model):
    """One recent call of the session, by title (AP-10). Untrusted text."""

    title: str
    outcome: str


_CLASS_NAME = r"^[a-z][a-z0-9_-]{0,63}$"
_ALTERNATIVE = r"^[a-z_]+\.[a-z_]+$"


def _registered(code: str) -> str:
    if code not in REASON_CODES:
        raise ValueError("must be a registered reason code")
    return code


class _RequestBody(Model):
    """The fields a request and its stored record share (§5.1)."""

    action_identity: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    tool: str = Field(min_length=1)
    server: str | None = None
    action: ActionName
    arguments: dict[str, Any]
    ctx: RunContext
    environment: str
    data_class: str
    class_: str = Field(alias="class", pattern=_CLASS_NAME)
    reason_code: Annotated[str, AfterValidator(_registered)]
    #: The id of the rule that asked, from the decision stage (``Decision.matched_rule``). ``None`` when no
    #: rule is known; the card then shows ``[unknown]`` (AP-11).
    matched_rule: str | None = None
    policy_ref: PolicyRef | None = None
    criticality: Criticality
    expires_at: UtcInstant
    requested_by: Producer
    blast_radius: BlastRadius = BlastRadius()
    session_tail: list[SessionTailItem] = Field(default_factory=list)
    alternatives: list[Annotated[str, Field(pattern=_ALTERNATIVE)]] = Field(default_factory=list)
    decision_ref: LedgerRef | None = None


class Request(_RequestBody):
    """``approval-request/1.0``: what a producer submits (IN-61).

    There is no ``trust`` field: a producer cannot declare any (IN-62). ``action_identity`` is the
    stage's computation (§9), and ``expires_at`` is the deadline after the floor and ceiling (§10.2).
    """

    schema_: Literal["approval-request/1.0"] = Field(alias="schema")


# ---------------------------------------------------------------------------- the resolution (AP-6, AP-7)

#: The five terminal states of graph version 1 (§7.1). Only ``approved`` is an allow.
TERMINAL_STATUSES: Final = ("approved", "denied", "expired", "cancelled", "flood_denied")
ResolutionStatus = Literal["approved", "denied", "expired", "cancelled", "flood_denied", "pending", "unknown"]
#: Who is asking: an ``enforcer`` is denied while a request is pending, a ``status`` read (the CLI, a
#: poll that timed out) is told it is still pending (§6.2, PRD 19 §2).
Read = Literal["enforcer", "status"]


@dataclass(frozen=True)
class _Row:
    code: str
    explanation: str
    hint: str | None


#: §6.2, the one terminal-state to resolution table, plus the two reads of a request that is not
#: resolved. Every sentence is fixed text: no request field, argument or id is ever interpolated.
_ROWS: Final = {
    "approved": _Row("allow_approved", "A human approved the exact action.", None),
    "denied": _Row(
        "deny_denied",
        "A human denied the request.",
        "Do not repeat it; choose a different approach, or ask the approver why it was denied.",
    ),
    "crash": _Row(
        "crash_recovered",
        "The answer could not be recorded, so nothing was approved and the request is denied.",
        "Ask again; the earlier answer is not replayed.",
    ),
    "expired": _Row(
        "human_approval_timeout",
        "No approval arrived before the deadline, so the request is denied.",
        "Ask again with a narrower action, and ask the approver to answer sooner.",
    ),
    "cancelled": _Row(
        "request_cancelled",
        "The request was cancelled by its producer, so the action is denied.",
        "Ask again if the action is still needed.",
    ),
    "flood_denied": _Row(
        "flood_throttled",
        "Too many approval requests arrived too fast, so this one was denied.",
        "Wait for the flood to pass, then ask once instead of repeatedly.",
    ),
    "pending:enforcer": _Row(
        "deny_request_pending",
        "The approval request is still pending, so the action is denied for now.",
        "Stop and ask the user to approve it with `agentgovern pending`, then retry the same call.",
    ),
    "pending:status": _Row(
        "human_approval_required",
        "The approval request is still pending.",
        "Wait for the approver, or ask the user to answer it with `agentgovern pending`.",
    ),
    "unknown": _Row(
        "deny_request_unknown",
        "No approval request with that id exists, so the action is denied.",
        "Raise a new approval request for this action.",
    ),
}
#: The (status, reason code) pairs a resolution may hold. A document outside this set is refused.
_LEGAL: Final = frozenset(
    {
        ("approved", "allow_approved"),
        ("denied", "deny_denied"),
        ("denied", "crash_recovered"),
        ("expired", "human_approval_timeout"),
        ("cancelled", "request_cancelled"),
        ("flood_denied", "flood_throttled"),
        ("pending", "deny_request_pending"),
        ("pending", "human_approval_required"),
        ("unknown", "deny_request_unknown"),
    }
)
#: The codes whose resolution names a person: a human answered.
_HUMAN_ANSWERS: Final = frozenset({"allow_approved", "deny_denied"})
_REQUEST_ID = r"^req_[0-9a-f]{16}$"
_IDENTITY = r"^sha256:[0-9a-f]{64}$"


class Resolution(Model):
    """``resolution/1.0``: what an enforcer or a status read gets back (AP-6)."""

    schema_: Literal["resolution/1.0"] = Field(alias="schema")
    #: ``null`` only for ``unknown``: an id the store does not hold is never echoed.
    request_id: str | None = Field(pattern=_REQUEST_ID)
    status: ResolutionStatus
    #: ``allow`` only for ``approved``. Keeps today's ``ApprovalResolution.outcome`` readable.
    outcome: Literal["allow", "deny"]
    reason_code: str
    explanation: str
    retryable: bool
    rescope_hint: str | None = None
    #: The principal of the answer, or ``null`` when no person answered. Never made up (I3).
    answered_by: str | None = Field(default=None, min_length=1)
    action_identity: str | None = Field(default=None, pattern=_IDENTITY)
    decided_at: UtcInstant | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Resolution:
        if (self.status, self.reason_code) not in _LEGAL:
            if self.reason_code not in REASON_CODES:
                raise ValueError(f"reason_code {self.reason_code!r} is not registered")
            raise ValueError(
                f"status {self.status!r} and reason_code {self.reason_code!r} do not go together"
            )
        if (self.outcome == "allow") != (self.status == "approved"):
            raise ValueError("outcome is allow only for an approved request")
        if self.retryable != (self.reason_code in RETRYABLE):
            raise ValueError("retryable must follow the decide refusal table")
        if self.answered_by is not None and (
            self.reason_code not in _HUMAN_ANSWERS or not self.answered_by.strip()
        ):
            raise ValueError("answered_by is the principal of a human answer, or null")
        if (self.decided_at is not None) != (self.status in TERMINAL_STATUSES):
            raise ValueError("decided_at is set exactly when the request is resolved")
        if (self.request_id is None) != (self.status == "unknown"):
            raise ValueError("request_id is null exactly when the request is unknown")
        if self.action_identity is None and self.status != "unknown":
            raise ValueError("action_identity is required for a request the store holds")
        return self


def resolution_for(  # noqa: PLR0913 - the fields of the one document
    status: ResolutionStatus,
    *,
    request_id: str | None,
    action_identity: str | None,
    decided_at: str | None = None,
    answered_by: str | None = None,
    crash_recovered: bool = False,
    read: Read = "enforcer",
) -> Resolution:
    """The resolution of ``status`` from the one table of §6.2.

    ``crash_recovered`` marks a ``denied`` request that a crash or a ledger failure resolved (§8.4); no
    person answered it, so ``answered_by`` must stay ``None``. ``read`` only matters for ``pending``.
    """
    if crash_recovered and status != "denied":
        raise ValueError("crash_recovered applies only to a denied request")
    key = "crash" if crash_recovered else f"pending:{read}" if status == "pending" else status
    row = _ROWS[key]
    return Resolution(
        schema_="resolution/1.0",
        request_id=request_id,
        status=status,
        outcome="allow" if status == "approved" else "deny",
        reason_code=row.code,
        explanation=row.explanation,
        retryable=row.code in RETRYABLE,
        rescope_hint=row.hint,
        answered_by=answered_by,
        action_identity=action_identity,
        decided_at=decided_at,
    )


def exit_code_of(resolution: Resolution) -> ExitCode:
    """The exit code of a resolution (PRD 19 §2): approved 0, resolved but not approved 3, pending 5."""
    code = REASON_CODES[resolution.reason_code].exit
    if code is None:  # every code in the table has its own exit class
        raise ValueError(f"reason code {resolution.reason_code!r} has no fixed exit code")
    return code


# ---------------------------------------------------------------------------- the stored record


class State(StrEnum):
    """The states of graph version 1 (§7.1): one entry, five terminal."""

    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    FLOOD_DENIED = "flood_denied"


class Quorum(Model):
    """How many distinct approvers an approval needs (D-51, §7.4)."""

    required: PosInt
    of: PosInt

    @model_validator(mode="after")
    def _within(self) -> Quorum:
        if self.required > self.of:
            raise ValueError("quorum.required cannot exceed quorum.of")
        return self


class Answer(Model):
    """One answer in the log (PRD 14 §4). The principal comes from the channel, never from the caller."""

    principal: str
    value: Literal["approve", "deny"]
    at: UtcInstant
    channel: str
    tier: PosInt
    claim_id: str = Field(pattern=r"^cl_[0-9a-f]{12}$")
    rationale_hash: str | None = None


class ApprovalRecord(_RequestBody):
    """``agentgovern.approval.v1``: the stored request (§5.2, §8.3).

    ``request_id`` is minted by the store (``req_<16 hex>``). ``trust`` is what :func:`compute_trust`
    returned at intake. ``expires_at`` is immutable after creation; the store enforces it (§8.3).
    """

    SCHEMA_ID = RECORD_SCHEMA_ID

    request_id: str = Field(pattern=r"^req_[0-9a-f]{16}$")
    state: State
    #: The current ladder tier (§4), 1 first.
    tier: PosInt = 1
    trust: dict[str, Trust]
    created_at: UtcInstant
    session_id: str
    run_id: str
    graph_version: PosInt
    warn_at: UtcInstant | None = None
    escalate_at: UtcInstant | None = None
    decided_at: UtcInstant | None = None
    consumed_at: UtcInstant | None = None
    #: The reservation a prepared answer holds until it commits or aborts (§8.4). A column, not a state.
    tx_pending: str | None = None
    quorum: Quorum | None = None
    answers: list[Answer] = Field(default_factory=list)
    #: The ``resolution/1.0`` document, written at the terminal transition (§5.2).
    resolution: Resolution | None = None

    @model_validator(mode="after")
    def _ids_match_the_run(self) -> ApprovalRecord:
        if self.session_id != self.ctx.session_id:
            raise ValueError("session_id does not match ctx.session_id")
        if self.run_id != self.ctx.run_id:
            raise ValueError("run_id does not match ctx.run_id")
        return self

    @model_validator(mode="after")
    def _resolution_agrees(self) -> ApprovalRecord:
        res = self.resolution
        if res is None:
            return self
        if self.state is State.PENDING:
            raise ValueError("resolution is written only when the request is resolved")
        if res.status != self.state.value:
            raise ValueError("resolution.status does not match state")
        if res.request_id != self.request_id:
            raise ValueError("resolution.request_id does not match request_id")
        if res.action_identity != self.action_identity:
            raise ValueError("resolution.action_identity does not match action_identity")
        return self


def current_resolution(
    record: ApprovalRecord | None, *, read: Read = "enforcer", at: str | None = None
) -> Resolution:
    """What a read of ``record`` says now (§6.1, §6.2): the one function every reader of a request uses.

    A request the store does not have is ``unknown``; one that is not resolved is ``pending`` (read as an
    ``enforcer`` it is a deny, as a ``status`` it says it is still pending); a resolved one is the resolution
    written at its terminal transition. ``at`` stamps a resolved request that has no stored resolution (the
    row cannot normally lack one); it is never made up when the record has its own ``decided_at``.
    """
    if record is None:
        return resolution_for("unknown", request_id=None, action_identity=None)
    if record.resolution is not None:
        return record.resolution
    if record.state is State.PENDING:
        return resolution_for(
            "pending", request_id=record.request_id, action_identity=record.action_identity, read=read
        )
    return resolution_for(
        cast("ResolutionStatus", record.state.value),
        request_id=record.request_id,
        action_identity=record.action_identity,
        decided_at=record.decided_at or at,
    )


# ---------------------------------------------------------------------------- diagnostics


class RequestRejected(AgentgovernError):  # noqa: N818 - named for the outcome, like Refused
    """A request that failed intake (``request_invalid``, USAGE). ``field`` names where (IN-64)."""

    def __init__(self, field: str, problem: str) -> None:
        super().__init__(
            "request_invalid",
            what=f"The approval request field `{field}` is not valid: {problem}",
            now="Nothing was stored",
            next_step="Fix that field and submit the request again",
        )
        #: The dotted path of the field (``ctx.run_id``, ``session_tail.0.title``), or ``$`` for the whole.
        self.field = redact_text(field)


_COMPUTED_TRUST = "trust is computed by agentgovern and cannot be supplied"
_UNKNOWN_FIELDS = "Value error, unknown field(s): "


def _first_problem(exc: ValidationError) -> tuple[str, str]:
    """The field path and a value-free reason of the first error (pydantic's text never holds the input)."""
    first = exc.errors()[0]
    path = [str(p) for p in first["loc"]]
    message = first["msg"]
    if message.startswith(_UNKNOWN_FIELDS):
        name = message.removeprefix(_UNKNOWN_FIELDS).split(", ")[0]
        path = [*path, name]
        message = _COMPUTED_TRUST if path == ["trust"] else "it is not a field of the contract"
    elif first["type"] == "missing":
        message = "it is required"
    return ".".join(path) or "$", message.removeprefix("Value error, ")


def _first_float(obj: object, path: tuple[str, ...]) -> str | None:
    if isinstance(obj, float):
        return ".".join(path)
    items: list[tuple[str, object]] = []
    if isinstance(obj, Mapping):
        items = [(str(k), v) for k, v in obj.items()]
    elif isinstance(obj, list | tuple):
        items = [(str(i), v) for i, v in enumerate(obj)]
    for key, value in items:
        found = _first_float(value, (*path, key))
        if found is not None:
            return found
    return None


# ---------------------------------------------------------------------------- the class mapping (Q1)


class ClassMapLike(Protocol):
    """The shape of a class mapping: ``[approval.mapping]`` in config has it."""

    @property
    def rule(self) -> Mapping[str, str]: ...
    @property
    def reason_code(self) -> Mapping[str, str]: ...
    @property
    def declared_class(self) -> Mapping[str, str]: ...


@dataclass(frozen=True)
class ClassMap:
    """Gate rule id, reason code and declared tool class, each to an approval class."""

    rule: Mapping[str, str]
    reason_code: Mapping[str, str]
    declared_class: Mapping[str, str]


#: What Q1 ships: ``irreversible_action`` and the declared ``irreversible`` and ``money`` are
#: `irreversible`; `gate.external_send` is `external-send`. `bulk` has no producer: only owner mapping
#: reaches it.
DEFAULT_CLASS_MAP: Final = ClassMap(
    rule=MappingProxyType({"gate.external_send": "external-send"}),
    reason_code=MappingProxyType({"irreversible_action": "irreversible"}),
    declared_class=MappingProxyType({"irreversible": "irreversible", "money": "irreversible"}),
)
#: Every other ask: the shortest deadline and the strictest rules, so an unmapped ask fails toward care.
FALLBACK_CLASS: Final = "irreversible"


def approval_class_for(
    *,
    rule_id: str | None,
    reason_code: str,
    declared_class: str | None,
    owner: ClassMapLike | None = None,
) -> str:
    """The approval class of an ``ask`` (Q1, owner decision (b)).

    The owner's mapping overrides the shipped one key by key. The most specific key wins: the matched
    rule id, then the reason code, then the declared tool class; no match is :data:`FALLBACK_CLASS`.
    """
    for key, shipped, chosen in (
        (rule_id, DEFAULT_CLASS_MAP.rule, owner.rule if owner else {}),
        (reason_code, DEFAULT_CLASS_MAP.reason_code, owner.reason_code if owner else {}),
        (declared_class, DEFAULT_CLASS_MAP.declared_class, owner.declared_class if owner else {}),
    ):
        if key is not None and key in {**shipped, **chosen}:
            return {**shipped, **chosen}[key]
    return FALLBACK_CLASS


# ---------------------------------------------------------------------------- trust (IN-62)

#: Fields a request may carry that the decision stage can vouch for: trusted, or else unverified.
_TRUSTABLE: Final = (
    "reason_code",
    "matched_rule",
    "policy_ref",
    "criticality",
    "class",
    "environment",
    "data_class",
    "alternatives",
    "decision_ref",
)
#: Free text from the agent or a tool, or a producer's own label: never trusted (§5.1).
_UNTRUSTED: Final = ("tool", "server", "arguments", "session_tail", "requested_by")


@dataclass(frozen=True)
class TrustSource:
    """What the decision stage vouches for, built in process from the ``Decision`` it received (§5.5).

    It is never part of a request document and never read from a wire. :meth:`fields` gives the values to
    put in the request; :func:`compute_trust` marks a request field ``trusted`` only when it equals them.
    """

    _values: Mapping[str, Any]
    blast_radius: BlastRadius | None = None

    @classmethod
    def from_decision(
        cls,
        decision: Decision,
        action: Action,
        *,
        approval_class: str,
        blast_radius: BlastRadius | None = None,
    ) -> TrustSource:
        return cls(
            {
                "reason_code": decision.reason_code,
                "matched_rule": decision.matched_rule,
                "policy_ref": decision.policy.model_dump(mode="json") if decision.policy else None,
                "criticality": decision.criticality.value,
                "class": approval_class,
                "environment": action.resource.environment,
                "data_class": action.resource.data_class,
                "alternatives": list(decision.permitted_alternatives),
                "decision_ref": decision.ledger_ref.model_dump(mode="json") if decision.ledger_ref else None,
            },
            blast_radius,
        )

    def fields(self) -> dict[str, Any]:
        """The vouched values as request fields (JSON-like, safe to edit)."""
        return {k: (v.copy() if isinstance(v, dict | list) else v) for k, v in self._values.items()}


def compute_trust(request: Request, source: TrustSource | None = None) -> dict[str, Trust]:
    """Per-field trust of ``request`` (§5.5). With no ``source`` nothing a producer sent is trusted."""
    shown = request.model_dump(mode="json")
    out: dict[str, Trust] = {}
    for name in _TRUSTABLE:
        vouched = source is not None and shown[name] == source.fields()[name]
        out[name] = Trust.TRUSTED if vouched else Trust.UNVERIFIED
    stage_radius = source.blast_radius if source is not None else None
    same = stage_radius is not None and shown["blast_radius"] == stage_radius.model_dump(mode="json")
    out["blast_radius"] = Trust.TRUSTED if same else Trust.UNTRUSTED
    for name in _UNTRUSTED:
        out[name] = Trust.UNTRUSTED
    return out


# ---------------------------------------------------------------------------- intake (IN-64)


@dataclass(frozen=True)
class Validated:
    """A request that passed intake: redacted, within the cap, with its computed trust."""

    request: Request
    trust: Mapping[str, Trust]
    #: What redaction removed and where (never the value).
    receipts: tuple[Receipt, ...]
    #: The canonical JSON size of the redacted request, in bytes.
    size: int


def _shape(raw: object) -> Request:
    data = raw.model_dump() if isinstance(raw, Request) else raw
    if not isinstance(data, Mapping) or not all(isinstance(k, str) for k in data):
        raise RequestRejected("$", "the request must be a JSON object with text keys")
    try:
        request = Request(**data)
    except ValidationError as exc:
        raise RequestRejected(*_first_problem(exc)) from None
    found = _first_float(request.model_dump(), ())
    if found is not None:
        raise RequestRejected(found, "a float cannot be hashed; use an integer or a decimal string")
    return request


def _redact(request: Request) -> tuple[Request, tuple[Receipt, ...]]:
    """Redact the free text a producer supplied (§5.4, I9), every field of it.

    ``alternatives`` are limited to ``domain.verb`` by the contract, so a secret cannot fit one, but they go
    through the same redactor all the same: an alternative the redactor would change is not a name, so the
    request is refused (``alternatives.<n>``) and nothing is stored. A placeholder cannot stand in for a name.
    """
    data = request.model_dump()
    receipts: list[Receipt] = []

    def clean(value: Any, path: str) -> Any:  # noqa: ANN401 - any JSON-like value
        done = DEFAULT.value(value, path)
        receipts.extend(done.receipts)
        return done.value

    for name in ("tool", "server", "arguments", "requested_by", "session_tail", "matched_rule"):
        data[name] = clean(data[name], f"$.{name}")
    for name in ("environment", "data_class"):
        data[name] = clean(data[name], f"$.{name}")
    for member in ("resource", "credential_class"):
        data["blast_radius"][member] = clean(data["blast_radius"][member], f"$.blast_radius.{member}")
    for index, alternative in enumerate(data["alternatives"]):
        if clean(alternative, f"$.alternatives[{index}]") != alternative:
            raise RequestRejected(
                f"alternatives.{index}", "an alternative is a `domain.verb` name and holds nothing to redact"
            )
    return Request.model_validate(data), tuple(receipts)


def _size(request: Request, max_bytes: int) -> int:
    data = request.model_dump()
    try:
        size = len(canonical_bytes(data))
    except (FloatNotAllowedError, TypeError, ValueError):
        raise RequestRejected("$", "the request cannot be encoded as canonical JSON") from None
    if size <= max_bytes:
        return size
    sizes = {name: len(canonical_bytes(value)) for name, value in data.items()}
    largest = max(sizes, key=lambda name: sizes[name])
    raise RequestRejected(
        largest,
        f"the request is {size} bytes, over the limit of {max_bytes} bytes, and `{largest}` is the "
        f"largest field at {sizes[largest]} bytes",
    )


def validate_request(
    raw: object,
    *,
    max_bytes: int = DEFAULT_MAX_REQUEST_BYTES,
    source: TrustSource | None = None,
) -> Validated:
    """Shape, then redact, then size, then trust (§5.3, §5.4). Raises :class:`RequestRejected`.

    ``raw`` is the producer's JSON-like object (or a :class:`Request`, which is checked again, never
    trusted). ``source`` is the decision stage's vouching, given only by in-process code (§5.5).
    """
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("max_bytes must be a positive int")
    request = _shape(raw)
    request, receipts = _redact(request)
    size = _size(request, max_bytes)
    return Validated(request, MappingProxyType(compute_trust(request, source)), receipts, size)
