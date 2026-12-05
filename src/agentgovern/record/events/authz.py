"""``authorization.source`` taxonomy and its derivation (1.18, RE-33, design/ledger.md 12.4).

One versioned taxonomy for how a tool call was authorized, stored as
``authorization: {source, taxonomy: 1, ...}`` in the payload of events that record a tool call's
outcome. The source is *derived from observed evidence* by :func:`derive_authorization`; it is never
inferred from ``outcome=ok`` (RE-33), and absent or conflicting evidence is ``unknown`` (I3).
A classifier approval is ``classifier``, never a human source.

The intake pipeline (``intake/pipeline.py``) writes ``authorization`` into the payload of every
``decision.evaluated``, ``denied`` and ``tool.result`` record it appends. A denial is ``by: system`` when
agentgovern failed closed (the reason code's exit is ``FAIL_CLOSED``) and ``by: policy`` otherwise
(design/decide.md §16, Q31). The event models do not declare the field: it is an added payload key their
``v1`` schemas allow. :func:`authorization_schema` is the fragment a later schema version embeds.

``manifest`` (DE-83) is deliberately not in taxonomy 1 (Q25); it arrives with DE-83 as a minor bump.
"""

from __future__ import annotations

from typing import Any, Final, Literal

from pydantic import ConfigDict, Field, model_validator

from agentgovern._model import Model

TAXONOMY: Final = 1

#: RE-33, in the order the requirement lists them.
SOURCES: Final = (
    "human-once",
    "human-remembered",
    "rule",
    "classifier",
    "hook",
    "bypass",
    "not-required",
    "denied",
    "unknown",
)

#: Who denied, for ``source = denied`` (Q25).
DENIED_BY: Final = ("policy", "human", "classifier", "stop", "system")


class Authorization(Model):
    """The ``authorization`` object in an event payload."""

    source: str
    taxonomy: int = Field(default=TAXONOMY, strict=True, ge=1)
    by: str | None = None  # denied only
    request_id: str | None = None  # human-once: the approval request (design 12.4)
    grant_id: str | None = None  # human-remembered: the grant (PRD 23 section 3)

    @model_validator(mode="after")
    def _shape(self) -> Authorization:
        if self.taxonomy != TAXONOMY:
            return self  # a later taxonomy may add sources and fields; keep it readable
        if self.source not in SOURCES:
            raise ValueError(f"unknown authorization source {self.source!r} (taxonomy {TAXONOMY})")
        required = {"denied": "by", "human-once": "request_id", "human-remembered": "grant_id"}
        for field in ("by", "request_id", "grant_id"):
            present = getattr(self, field) is not None
            if present != (required.get(self.source) == field):
                raise ValueError(
                    f"{field!r} is {'not allowed' if present else 'required'} for source {self.source!r}"
                )
        if "" in (self.request_id, self.grant_id):
            raise ValueError("'request_id' and 'grant_id' may not be empty")
        if self.by is not None and self.by not in DENIED_BY:
            raise ValueError(f"'by' must be one of {', '.join(DENIED_BY)}")
        return self


class Evidence(Model):
    """What was observed about one tool call. There is no outcome field, on purpose (RE-33).

    Strict construction rejects unknown fields, so ``outcome=ok`` cannot be passed in. Types are
    strict too: ``"yes"`` or ``1`` is not an observed ``True``, and an empty id is no id.
    """

    model_config = ConfigDict(strict=True)

    #: Who answered an approval: a person, or a model/classifier. Never guessed from anything else.
    approver: Literal["human", "classifier"] | None = None
    #: The approval request answered (a person's one-time answer).
    approval_request_id: str | None = Field(default=None, min_length=1)
    #: The standing grant a person created that this call used.
    grant_id: str | None = Field(default=None, min_length=1)
    #: The matched rule's effect, when a rule matched.
    rule_effect: Literal["allow", "ask", "deny"] | None = None
    #: A harness hook returned allow.
    hook_allowed: bool = False
    #: The harness ran in a permission-bypass mode.
    bypass_mode: bool = False
    #: The tool needs no authorization (a class the harness never asks about).
    not_required: bool = False
    #: Who denied. Unrecognised values are not trusted.
    denied_by: str | None = None


def derive_authorization(evidence: Evidence) -> Authorization:
    """Return the authorization source the evidence supports; ``unknown`` when it supports none.

    Rules: a recorded denial wins (``denied`` with who); a denial by a person also needs
    ``approver == "human"``, else it is ``unknown``. Otherwise each source needs its own
    positive evidence; a human source needs ``approver == "human"`` and the id that backs it
    (request for ``human-once``, grant for ``human-remembered``). Exactly one candidate wins; two
    or more is ``unknown`` rather than a guess.
    """
    if evidence.denied_by is not None:
        unbacked = evidence.denied_by == "human" and evidence.approver != "human"
        if evidence.denied_by in DENIED_BY and not unbacked:
            return Authorization(source="denied", by=evidence.denied_by)
        return Authorization(source="unknown")

    candidates: list[Authorization] = []
    if evidence.approver == "human" and evidence.grant_id is not None:
        candidates.append(Authorization(source="human-remembered", grant_id=evidence.grant_id))
    if evidence.approver == "human" and evidence.approval_request_id is not None:
        candidates.append(Authorization(source="human-once", request_id=evidence.approval_request_id))
    if evidence.approver == "classifier":
        candidates.append(Authorization(source="classifier"))
    if evidence.rule_effect == "allow":
        candidates.append(Authorization(source="rule"))
    if evidence.hook_allowed:
        candidates.append(Authorization(source="hook"))
    if evidence.bypass_mode:
        candidates.append(Authorization(source="bypass"))
    if evidence.not_required:
        candidates.append(Authorization(source="not-required"))
    if len(candidates) == 1:
        return candidates[0]
    return Authorization(source="unknown")


def authorization_schema() -> dict[str, Any]:
    """JSON Schema fragment for the ``authorization`` object, for embedding in event schemas."""
    return {
        "type": "object",
        "properties": {
            "source": {"type": "string", "enum": list(SOURCES)},
            "taxonomy": {"type": "integer", "minimum": 1},
            "by": {"type": "string", "enum": list(DENIED_BY)},
            "request_id": {"type": "string", "minLength": 1},
            "grant_id": {"type": "string", "minLength": 1},
        },
        "required": ["source"],
    }
