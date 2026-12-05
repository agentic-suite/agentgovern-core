"""The Cedar binding: handles, validation, evaluation and result mapping (design/decide.md §5).

This is the only module that imports ``cedarpy`` (Q1), and only inside functions, so importing the
engine does not load the binding (hazard 5). Rules for the code, from the probe (§5.5):

1. Always pass the schema. Without it an erroring ``forbid`` is skipped and the result can be Allow.
2. Any entry in ``diagnostics.errors`` fails closed, whatever ``decision`` says.
3. Never pass ``verbose``: it prints policies to stdout, and a hook's stdout is the harness answer.
4. Never parse policy text per decision: handles are built once per policy snapshot.
5. Build the (empty) entities handle with the schema. It then holds the action entities and their
   groups; without them a rule scoped to a group (``action in Action::"payment"``) never matches.

Handles (§5.2): the schema handle, the owner set and the gate set. Each set is parsed once, its rules
are read from their annotations, and it is rebuilt from Cedar's JSON form so that every policy id is
its ``@id`` (Cedar's own ids are positional, ``policy0``, ``policy1``, ...); ``diagnostics.reasons``
then names rules by ``@id``. Both sets are validated against the schema.

This module refuses only what it cannot map: a rule with no ``@id`` or a repeated one, a reserved id
(``engine.`` and ``gate.`` in the owner set; the gate set uses ``gate.`` only), no ``@reason_code`` or
an unregistered one, an unknown ``@criticality`` or ``@human_gate`` value, and templates. The owner-file
rules beyond these (id grammar, the allowed reason codes, source positions) belong to the policy loader.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from agentgovern.decide import failure
from agentgovern.decide.candidate import Candidate, Request, RuleKind
from agentgovern.decision import Criticality, Outcome
from agentgovern.errors import REASON_CODES

if TYPE_CHECKING:
    import cedarpy

Phase = Literal["owner", "gate"]
ProblemKind = Literal["schema", "parse", "annotation", "validation"]

NAMESPACE = "Agentgovern"
#: Id prefixes the owner policy may not use (design/decide.md §4.4); the gate set uses ``gate.`` only.
RESERVED_PREFIXES = ("engine.", "gate.")
GATE_PREFIX = "gate."

_POSITIONAL = re.compile(r"\Apolicy(\d+)\Z")
_FAILING_POLICY = re.compile(r"policy `([^`]+)`")
_BUILD_FAILED = "failed to build request"
#: Context attributes named as the factor dimension they feed (§4.5); others keep their own name.
_DIMENSION_OF = {"session": "session_state"}
_RISK = tuple(Criticality)  # the Cedar context carries risk as 0..4


class BindingUnavailableError(RuntimeError):
    """``cedarpy`` cannot be imported. The engine denies ``engine_unavailable``."""


@dataclass(frozen=True)
class Problem:
    """One reason a schema or policy set was refused.

    ``index`` is the statement's position in the text (from Cedar's positional id) when Cedar names
    one; ``policy_id`` is its ``@id`` when it has one. A parse problem has neither: the loader's
    statement splitter finds the place.
    """

    kind: ProblemKind
    message: str
    policy_id: str | None = None
    index: int | None = None


class CedarLoadError(ValueError):
    """The schema or a policy set was refused. ``problems`` says why, first problem first."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        self.problems = tuple(problems)
        super().__init__("; ".join(p.message for p in self.problems))


@dataclass(frozen=True)
class RuleInfo:
    """What the engine reads from one rule: effect and annotations, and the dimensions it reads."""

    id: str
    effect: Literal["permit", "forbid"]
    reason_code: str
    criticality: Criticality | None
    human_gate: bool
    reads: frozenset[str]


@dataclass(frozen=True)
class PolicyHandle:
    """One parsed, validated policy set whose policy ids are the rules' ``@id``."""

    policies: cedarpy.PolicySet
    rules: Mapping[str, RuleInfo]


@dataclass(frozen=True)
class Handles:
    """Everything one policy snapshot evaluates with; built once, never per decision."""

    schema: cedarpy.Schema
    owner: PolicyHandle
    gate: PolicyHandle
    entities: cedarpy.Entities


def _binding() -> Any:  # noqa: ANN401 - the cedarpy module
    try:
        import cedarpy  # noqa: PLC0415 - lazy: only the first decision loads the binding
    except Exception as exc:
        raise BindingUnavailableError(f"the Cedar binding cannot be imported ({type(exc).__name__})") from exc
    return cedarpy


# ---- loading -------------------------------------------------------------------------------------


def load_schema(text: str) -> cedarpy.Schema:
    """The schema handle; :class:`CedarLoadError` (kind ``schema``) when it does not compile."""
    binding = _binding()
    try:
        schema: cedarpy.Schema = binding.Schema.from_str(text)
    except ValueError as exc:
        raise CedarLoadError([Problem("schema", str(exc))]) from None
    return schema


def parse_json(text: str) -> dict[str, Any]:
    """Cedar's JSON form of ``text`` (comments and spacing gone); :class:`CedarLoadError` on a parse error."""
    binding = _binding()
    try:
        doc: dict[str, Any] = json.loads(binding.policies_to_json_str(text))
    except ValueError as exc:
        raise CedarLoadError([Problem("parse", str(exc))]) from None
    return doc


def _index(positional: str) -> int | None:
    found = _POSITIONAL.match(positional)
    return int(found.group(1)) if found else None


def _reads(policy: Mapping[str, Any]) -> frozenset[str]:
    """The factor dimensions a rule reads: ``action`` when its scope names one, and each context attribute."""
    found: set[str] = set()
    if policy.get("action", {}).get("op") != "All":
        found.add("action")

    def walk(node: object) -> None:
        if isinstance(node, Mapping):
            for op in (".", "has"):
                access = node.get(op)
                if isinstance(access, Mapping) and access.get("left") == {"Var": "context"}:
                    attr = str(access.get("attr"))
                    found.add(_DIMENSION_OF.get(attr, attr))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(policy.get("conditions", []))
    return frozenset(found)


def _rule(positional: str, policy: Mapping[str, Any], phase: Phase) -> tuple[RuleInfo | None, list[Problem]]:
    index = _index(positional)
    notes: Mapping[str, str] = policy.get("annotations", {})
    rule_id = notes.get("id")
    if not rule_id:
        return None, [Problem("annotation", "a rule has no @id", None, index)]
    problems: list[Problem] = []

    def bad(message: str) -> None:
        problems.append(Problem("annotation", f"rule {rule_id}: {message}", rule_id, index))

    if phase == "gate" and not rule_id.startswith(GATE_PREFIX):
        bad(f"a gate rule id must start with {GATE_PREFIX!r}")
    if phase == "owner" and rule_id.startswith(RESERVED_PREFIXES):
        bad(f"the id prefixes {', '.join(RESERVED_PREFIXES)} are reserved")
    code = notes.get("reason_code")
    if not code:
        bad("no @reason_code")
    elif code not in REASON_CODES:
        bad(f"@reason_code {code!r} is not a registered reason code")
    level = notes.get("criticality")
    criticality: Criticality | None = None
    if level is not None:
        try:
            criticality = Criticality(level)
        except ValueError:
            bad(f"@criticality {level!r} is not one of {', '.join(c.value for c in Criticality)}")
    gate = notes.get("human_gate")
    if gate is not None and gate != "required":
        bad(f'@human_gate {gate!r} is not "required"')
    if problems:
        return None, problems
    effect: Literal["permit", "forbid"] = "forbid" if policy.get("effect") == "forbid" else "permit"
    info = RuleInfo(rule_id, effect, str(code), criticality, gate == "required", _reads(policy))
    return info, []


def validate(text: str, schema: cedarpy.Schema) -> tuple[Problem, ...]:
    """Validation problems of ``text`` against ``schema``, naming each rule by ``@id`` and position."""
    result = _binding().validate_policies(text, schema)
    names: Mapping[str, str] = result.id_annotations_by_policy_id
    out: list[Problem] = []
    for error in result.errors:
        positional = error.policy_id
        rule_id = names.get(positional) or None
        message = error.error
        if rule_id:
            message = message.replace(f"`{positional}`", f"`{rule_id}`")
        out.append(Problem("validation", message, rule_id, _index(positional)))
    return tuple(out)


def load_policies(text: str, schema: cedarpy.Schema, *, phase: Phase) -> PolicyHandle:
    """Parse, read annotations, validate and rebuild one policy set; :class:`CedarLoadError` if refused."""
    doc = parse_json(text)
    problems: list[Problem] = [
        Problem("annotation", "Cedar templates are not supported in 0.1.0", index=_index(positional))
        for positional in doc.get("templates", {})
    ]
    rules: dict[str, RuleInfo] = {}
    statics: dict[str, Any] = {}
    for positional, policy in doc.get("staticPolicies", {}).items():
        info, found = _rule(positional, policy, phase)
        problems.extend(found)
        if info is None:
            continue
        if info.id in rules:
            twice = Problem("annotation", f"@id {info.id!r} is used twice", info.id, _index(positional))
            problems.append(twice)
            continue
        rules[info.id] = info
        statics[info.id] = policy
    if problems:
        raise CedarLoadError(problems)
    invalid = validate(text, schema)
    if invalid:
        raise CedarLoadError(invalid)
    rebuilt = json.dumps({"staticPolicies": statics, "templates": {}, "templateLinks": []})
    return PolicyHandle(_binding().PolicySet.from_json_str(rebuilt), rules)


def load_handles(*, schema_text: str, owner_text: str, gate_text: str) -> Handles:
    """Build the handles of one snapshot: schema, owner set (phase A), gate set (phase B)."""
    binding = _binding()
    schema = load_schema(schema_text)
    return Handles(
        schema=schema,
        owner=load_policies(owner_text, schema, phase="owner"),
        gate=load_policies(gate_text, schema, phase="gate"),
        # No entities of our own (§5.2), but the handle is built with the schema: that adds the action
        # entities and their groups. Without it ``action in Action::"payment"`` never matches.
        entities=binding.Entities.from_json_str("[]", schema),
    )


# ---- evaluation ----------------------------------------------------------------------------------


def _cedar_request(request: Request) -> dict[str, Any]:
    """The dict form, so any id is data and never Cedar syntax (§5.3). Entities stay empty (§5.2)."""
    return {
        "principal": {"type": f"{NAMESPACE}::Agent", "id": request.principal},
        "action": {"type": f"{NAMESPACE}::Action", "id": request.pair},
        "resource": {"type": f"{NAMESPACE}::{request.resource_type}", "id": request.resource},
        "context": dict(request.context),
    }


def _risk(request: Request) -> Criticality:
    """The pair's effective risk, from the request context; ``high`` when it is missing or odd."""
    value = request.context.get("risk")
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(_RISK):
        return _RISK[value]
    return Criticality.HIGH


def _failed(
    errors: Sequence[str], handle: PolicyHandle, request: Request, on_error: failure.OnError
) -> Candidate:
    if any(e.startswith(_BUILD_FAILED) for e in errors):  # our request does not fit the schema: our bug
        return failure.candidate("engine_unavailable", on_error=on_error, request=request)
    rule = next(
        (m.group(1) for e in errors for m in _FAILING_POLICY.finditer(e) if m.group(1) in handle.rules), None
    )
    return failure.candidate("policy_evaluation_error", on_error=on_error, rule=rule, request=request)


def _map(  # noqa: PLR0913 - one result and everything needed to read it
    phase: Phase,
    handle: PolicyHandle,
    result: Any,  # noqa: ANN401 - cedarpy.AuthzResult
    request: Request,
    *,
    default: Outcome,
    on_error: failure.OnError,
) -> list[Candidate]:
    errors = list(result.diagnostics.errors)
    decision = result.decision.value
    reasons = sorted(result.diagnostics.reasons)
    if errors or decision not in ("Allow", "Deny"):
        failed = _failed(errors, handle, request, on_error)
        if decision != "Deny" or failed.reason_code != "policy_evaluation_error":
            return [failed]
        # Cedar skips the erroring rule, but a forbid it names in a Deny did match. It stays a candidate
        # beside the fault, so a fault that would only ask (on_error = "ask") never loosens it (§4.2).
        return [
            failed,
            *_matched(phase, handle, reasons, decision=decision, request=request, on_error=on_error),
        ]
    if not reasons:
        if phase == "gate":
            return []
        code = "default_deny" if default is Outcome.DENY else "default_ask"
        return [Candidate(default, code, f"engine.{code}", _risk(request), RuleKind.DEFAULT, request=request)]
    return _matched(phase, handle, reasons, decision=decision, request=request, on_error=on_error)


def _matched(  # noqa: PLR0913 - one result and everything needed to read it
    phase: Phase,
    handle: PolicyHandle,
    reasons: Sequence[str],
    *,
    decision: str,
    request: Request,
    on_error: failure.OnError,
) -> list[Candidate]:
    """One candidate per rule Cedar names in ``reasons``; fail closed when one does not fit."""
    out: list[Candidate] = []
    for rule_id in reasons:
        info = handle.rules.get(rule_id)
        if info is None:  # Cedar named a policy the handle does not know: fail closed
            return [failure.candidate("engine_unavailable", on_error=on_error, request=request)]
        if (info.effect == "forbid") != (decision == "Deny"):
            # Allow comes from permits and Deny from forbids. A reason that contradicts the answer
            # means the binding is broken; a Deny must never become an allow (§5.4): fail closed.
            return [failure.candidate("engine_unavailable", on_error=on_error, request=request)]
        if info.effect == "forbid":
            outcome = Outcome.DENY
        elif phase == "gate" or info.human_gate:
            outcome = Outcome.ASK
        else:
            outcome = Outcome.ALLOW
        out.append(
            Candidate(
                outcome,
                info.reason_code,
                info.id,
                info.criticality or _risk(request),
                RuleKind.GATE if phase == "gate" else RuleKind.OWNER,
                request=request,
                reads=info.reads,
            )
        )
    return out


def evaluate(
    handles: Handles, request: Request, *, default: Outcome, on_error: failure.OnError = "deny"
) -> list[Candidate]:
    """Phase A (owner policy) then phase B (gate set) for one request, as candidates (§5.4).

    ``default`` is the manifest default for an action no owner rule decides: ``deny`` or ``ask`` (Q4).
    """
    if default not in (Outcome.DENY, Outcome.ASK):
        raise ValueError(f"the policy default must be deny or ask, not {default.value}")
    binding = _binding()
    cedar_request = _cedar_request(request)
    out: list[Candidate] = []
    phases: tuple[tuple[Phase, PolicyHandle], ...] = (("owner", handles.owner), ("gate", handles.gate))
    for phase, handle in phases:
        result = binding.is_authorized(cedar_request, handle.policies, handles.entities, handles.schema)
        out.extend(_map(phase, handle, result, request, default=default, on_error=on_error))
    return out
