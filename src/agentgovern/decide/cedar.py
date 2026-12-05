"""The Cedar binding: handles, validation, evaluation and result mapping (design/decide.md §5).

This is the only module that imports ``cedarpy`` (Q1), and only inside functions, so importing the
engine does not load the binding (hazard 5). Rules for the code, from the probe (§5.5):

1. Always pass the schema. Without it an erroring ``forbid`` is skipped and the result can be Allow.
2. Any entry in ``diagnostics.errors`` fails closed, whatever ``decision`` says.
3. Never pass ``verbose``: it prints policies to stdout, and a hook's stdout is the harness answer.
4. Never parse policy text per decision: handles are built once per policy snapshot.
5. Build the (empty) entities handle with the schema. It then holds the action entities and their
   groups; without them a rule scoped to a group (``action in Action::"payment"``) never matches. A
   declared tool's call adds one entity, its ``Tool`` in its ``DeclaredTool`` (§6.3), built once per
   tool with the schema, so a name outside the inventory fails closed.
6. Measure policy text before Cedar parses it (:func:`check_nesting`). Policy files are untrusted
   input (§24), and Cedar's parser has no nesting limit: deep nesting overflows the native stack and
   the process dies (SIGSEGV), where no handler can turn it into ``policy_unavailable``.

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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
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
#: The deepest a rule's JSON form may nest so that its set can be rebuilt from JSON (§5.2): the
#: binding reads JSON at most 127 containers deep, and the rebuilt set adds two around each rule.
#: A chain of about 60 ``||`` or ``&&`` terms reaches it.
_MAX_JSON_DEPTH = 125
#: The most (tool, declared tool) entity handles one snapshot keeps (:func:`_entities`). The inventory
#: bounds the declared tools; this bounds the spellings of a tool an owner's code may build Actions with.
MAX_MEMBERS = 4096

#: The most brackets (``(``, ``[``, ``{``) policy text may nest, the rule's ``when { }`` included.
#: Measured with cedarpy 4.12.2, Cedar's parser uses about 10 KiB of native stack per bracket: a
#: 512 KiB thread stack overflows at 48 levels and the 8 MiB main stack near 700. The shipped
#: policy nests 3 deep.
MAX_NESTING = 32
#: The most levels an expression may stack: brackets plus operator links (``&&`` chains, nested
#: ``if``, ``.`` access, ``!``). A link costs up to about 2 KiB; an 8 MiB stack overflows near
#: 15,000 ``&&`` or 5,000 nested ``if``. Text at both limits loads on a 512 KiB thread stack. Cedar
#: itself cannot rebuild a set whose expression is more than about 60 operators deep (§5.2).
MAX_DEPTH = 128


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
    """Everything one policy snapshot evaluates with; built once, never per decision.

    ``members`` keeps, per (tool, declared tool), ``entities`` plus that ``Tool`` as a member of its
    ``DeclaredTool`` (§6.3): built on the first call of that declared tool, then reused.
    """

    schema: cedarpy.Schema
    owner: PolicyHandle
    gate: PolicyHandle
    entities: cedarpy.Entities
    members: dict[tuple[str, str], cedarpy.Entities] = field(default_factory=dict, compare=False, repr=False)


def _binding() -> Any:  # noqa: ANN401 - the cedarpy module
    try:
        import cedarpy  # noqa: PLC0415 - lazy: only the first decision loads the binding
    except Exception as exc:
        raise BindingUnavailableError(f"the Cedar binding cannot be imported ({type(exc).__name__})") from exc
    return cedarpy


# ---- nesting limits ------------------------------------------------------------------------------

#: One token: a string, a comment, a two-character operator, a word, a number, or one character.
#: Strings and comments are lexed exactly as Cedar lexes them (an unterminated string is one ``"``,
#: and a comment ends at ``\r`` too), so all text Cedar reads as code is measured.
_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n\r]*|::|&&|\|\||[=!<>]=|[A-Za-z_][A-Za-z0-9_]*|[0-9]+|\S')
#: Operator links by precedence, loosest first, as Cedar's grammar nests them.
_IF, _OR, _AND, _REL, _ADD, _MUL, _UNARY, _MEMBER = range(8)
_KINDS = _MEMBER + 1
_LINKS = {"if": _IF, "||": _OR, "&&": _AND, "+": _ADD, "*": _MUL, "!": _UNARY, ".": _MEMBER}
_LINKS.update(dict.fromkeys(("==", "!=", "<", "<=", ">", ">=", "in", "has", "like", "is"), _REL))
_OPEN, _CLOSE = ("(", "[", "{"), (")", "]", "}")
#: A new operand starts: a sibling after ``,`` or ``:`` (the whole level), a branch after ``then`` or
#: ``else`` (all but the ``if`` links).
_FRESH = {",": 0, ":": 0, "then": _IF + 1, "else": _IF + 1}


def _too_deep(text: str) -> str | None:
    """Why ``text`` nests past :data:`MAX_NESTING` or :data:`MAX_DEPTH`, or None.

    Each open bracket is a level that counts its links per precedence. A link adds one level and ends
    the tighter links before it, which are now its left operand: ``a.b == c || d`` stacks three, not
    four. A closing bracket drops its level. ``depth`` is the open brackets plus every count on them.
    """
    levels = [[0] * _KINDS]
    depth = 0
    operand = False  # the lexeme before ends an operand, so a ``-`` is binary
    for found in _TOKEN.finditer(text):
        lexeme = found.group()
        if lexeme.startswith("//"):
            continue
        top = levels[-1]
        link = (_ADD if operand else _UNARY) if lexeme == "-" else _LINKS.get(lexeme)
        if link is not None:
            depth += 1 - sum(top[link + 1 :])
            top[link] += 1
            top[link + 1 :] = [0] * (_KINDS - link - 1)
        elif lexeme in _OPEN:
            levels.append([0] * _KINDS)
            depth += 1
        elif lexeme in _CLOSE:
            if len(levels) > 1:
                depth -= 1 + sum(levels.pop())
        elif lexeme in _FRESH:
            keep = _FRESH[lexeme]
            depth -= sum(top[keep:])
            top[keep:] = [0] * (_KINDS - keep)
        if len(levels) - 1 > MAX_NESTING:
            return f"a rule nests more than {MAX_NESTING} brackets deep, the most agentgovern reads"
        if depth > MAX_DEPTH:
            return f"an expression nests more than {MAX_DEPTH} operators deep, the most agentgovern reads"
        word = lexeme[0] == '"' or lexeme[0] == "_" or lexeme[0].isalnum()
        operand = lexeme in _CLOSE or (link is None and lexeme not in _FRESH and word)
    return None


def check_nesting(text: str) -> None:
    """Refuse ``text`` (:class:`CedarLoadError`, kind ``parse``) when it nests too deep for Cedar."""
    problem = _too_deep(text)
    if problem is not None:
        raise CedarLoadError([Problem("parse", problem)])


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
    check_nesting(text)
    try:
        doc: dict[str, Any] = json.loads(binding.policies_to_json_str(text))
    except (ValueError, RecursionError) as exc:
        raise CedarLoadError([Problem("parse", str(exc))]) from None
    deep: list[Problem] = []
    for positional, policy in doc.get("staticPolicies", {}).items():
        if _json_depth(policy) > _MAX_JSON_DEPTH:  # parsed, but the set could not be rebuilt (§5.2)
            name = policy.get("annotations", {}).get("id") or positional
            message = (
                f"rule {name}: its condition nests too deep for Cedar to load; split it into several rules"
            )
            deep.append(Problem("parse", message, name, _index(positional)))
    if deep:
        raise CedarLoadError(deep)
    return doc


def _json_depth(node: object) -> int:
    """The containers on the deepest path of a JSON value (a scalar is 0), walked without recursion."""
    deepest = 0
    stack: list[tuple[object, int]] = [(node, 1)]
    while stack:
        current, level = stack.pop()
        if isinstance(current, Mapping):
            children: Iterable[object] = current.values()
        elif isinstance(current, list):
            children = current
        else:
            continue
        deepest = max(deepest, level)
        stack.extend((child, level + 1) for child in children)
    return deepest


def _index(positional: str) -> int | None:
    found = _POSITIONAL.match(positional)
    return int(found.group(1)) if found else None


def _reads(policy: Mapping[str, Any]) -> frozenset[str]:
    """The factor dimensions a rule reads: ``action`` when its scope or a condition tests it, and each
    context attribute."""
    found: set[str] = set()
    if policy.get("action", {}).get("op") != "All":
        found.add("action")
    stack: list[object] = [policy.get("conditions", [])]  # walked without recursion: conditions nest
    while stack:
        node = stack.pop()
        if isinstance(node, Mapping):
            if node.get("Var") == "action":  # ``action in [...]`` or ``action == ...`` in a when/unless
                found.add("action")
            for op in (".", "has"):
                access = node.get(op)
                if isinstance(access, Mapping) and access.get("left") == {"Var": "context"}:
                    attr = str(access.get("attr"))
                    found.add(_DIMENSION_OF.get(attr, attr))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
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
    """Validation problems of ``text`` against ``schema``, naming each rule by ``@id`` and position.

    Cedar parses ``text`` again here, so it is measured first (:class:`CedarLoadError` when too deep).
    """
    check_nesting(text)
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
    try:
        policies = _binding().PolicySet.from_json_str(rebuilt)
    except ValueError as exc:  # parse_json refuses what is too deep to rebuild, so this is unexpected
        raise CedarLoadError([Problem("parse", f"Cedar could not rebuild the policy set: {exc}")]) from None
    return PolicyHandle(policies, rules)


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
    """The dict form, so any id is data and never Cedar syntax (§5.3). The resource is always a Tool."""
    return {
        "principal": {"type": f"{NAMESPACE}::Agent", "id": request.principal},
        "action": {"type": f"{NAMESPACE}::Action", "id": request.pair},
        "resource": {"type": f"{NAMESPACE}::Tool", "id": request.resource},
        "context": dict(request.context),
    }


def _entities(handles: Handles, request: Request) -> cedarpy.Entities:
    """The entities of one request: the snapshot's, plus the call's ``Tool`` as a member of its
    ``DeclaredTool`` when the call is a declared tool's (§6.3, Q12). The ids are data (JSON), and the
    entity is checked against the schema: ``ValueError`` for a name the schema does not declare."""
    if request.declared_tool is None:
        return handles.entities
    key = (request.resource, request.declared_tool)
    found = handles.members.get(key)
    if found is None:
        parent = {"type": f"{NAMESPACE}::DeclaredTool", "id": request.declared_tool}
        uid = {"type": f"{NAMESPACE}::Tool", "id": request.resource}
        member = {"uid": uid, "attrs": {}, "parents": [parent]}
        found = handles.entities.with_added_json_str(json.dumps([member]), handles.schema)
        if len(handles.members) < MAX_MEMBERS:
            handles.members[key] = found
    return found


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
    # Cedar lists errors in the rules' file order; the first failing id by bytes does not depend on it.
    failing = {m.group(1) for e in errors for m in _FAILING_POLICY.finditer(e) if m.group(1) in handle.rules}
    rule = min(failing, key=lambda rule_id: rule_id.encode("utf-8"), default=None)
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
    try:
        entities = _entities(handles, request)
    except ValueError:  # a declared tool the composed schema does not have: our bug, never an allow
        return [failure.candidate("engine_unavailable", on_error=on_error, request=request)]
    out: list[Candidate] = []
    phases: tuple[tuple[Phase, PolicyHandle], ...] = (("owner", handles.owner), ("gate", handles.gate))
    for phase, handle in phases:
        result = binding.is_authorized(cedar_request, handle.policies, entities, handles.schema)
        out.extend(_map(phase, handle, result, request, default=default, on_error=on_error))
    return out
