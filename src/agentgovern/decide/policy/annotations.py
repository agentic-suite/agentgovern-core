"""Rule annotations: ``@id``, ``@reason_code``, ``@criticality``, ``@human_gate`` (design/decide.md §9.3).

Read from Cedar's parsed JSON form of one policy. Every problem in a rule is collected, so ``check``
can report them all at once; any problem refuses the load (DE-10, Q20).

* ``@id`` is required, matches ``[a-z0-9][a-z0-9._-]{0,63}``, and is unique across files (the loader
  checks that). Owner rules may not use the reserved ``engine.`` and ``gate.`` prefixes; rules of the
  shipped gate set must use ``gate.``.
* ``@reason_code`` is required and is one of the four registered Decide codes a rule may carry; no
  custom codes in 0.1.0.
* ``@criticality`` is optional; without it the engine uses the pair's effective risk (§4.4).
* ``@human_gate("required")`` is optional, on ``permit`` only, and makes a match ``ask``.
* Any other annotation is kept as a tag and ignored by the engine.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from agentgovern.decision import Criticality

#: The registered Decide codes a rule may carry (Q20).
REASON_CODES: tuple[str, ...] = (
    "policy_match",
    "irreversible_action",
    "human_gate_required",
    "agent_probation",
)
#: Rule-id prefixes the engine and the shipped gate set own (§4.4).
RESERVED_PREFIXES: tuple[str, ...] = ("engine.", "gate.")
GATE_PREFIX = "gate."
ID_PATTERN = "[a-z0-9][a-z0-9._-]{0,63}"
HUMAN_GATE_REQUIRED = "required"

_ID = re.compile(ID_PATTERN, re.ASCII)
_KNOWN = frozenset({"id", "reason_code", "criticality", "human_gate"})

Effect = Literal["permit", "forbid"]


@dataclass(frozen=True)
class RuleMeta:
    """What the engine reads from one rule's annotations."""

    id: str
    effect: Effect
    reason_code: str
    criticality: Criticality | None
    human_gate: bool
    #: Every other annotation, sorted by name: kept, never read by the engine (DE-10 "tags").
    tags: tuple[tuple[str, str | None], ...] = ()


@dataclass(frozen=True)
class Problem:
    """One annotation problem. ``annotation`` (``"@id"``) is where to point, None for the rule itself."""

    annotation: str | None
    message: str


class AnnotationError(ValueError):
    """A rule's annotations break the rules above; ``problems`` lists every one."""

    def __init__(self, problems: list[Problem]) -> None:
        self.problems = problems
        super().__init__("; ".join(p.message for p in problems))


def _read_id(value: str | None, present: bool, *, gate: bool) -> Problem | None:
    if not present:
        return Problem("@id", "a rule has no @id")
    if value is None or not _ID.fullmatch(value):
        return Problem("@id", f"@id {value!r} must match {ID_PATTERN}")
    if gate and not value.startswith(GATE_PREFIX):
        return Problem("@id", f"@id {value!r}: a gate rule id starts with {GATE_PREFIX}")
    if not gate and value.startswith(RESERVED_PREFIXES):
        return Problem("@id", f"@id {value!r} is reserved: engine. and gate. ids belong to agentgovern")
    return None


def read_rule(policy: Mapping[str, Any], *, gate: bool = False) -> RuleMeta:
    """The annotations of one parsed policy, or :class:`AnnotationError` listing every problem."""
    notes: Mapping[str, str | None] = policy.get("annotations") or {}
    effect: Effect = "forbid" if policy.get("effect") == "forbid" else "permit"
    problems: list[Problem] = []

    rule_id = notes.get("id")
    bad_id = _read_id(rule_id, "id" in notes, gate=gate)
    if bad_id is not None:
        problems.append(bad_id)
    name = rule_id if bad_id is None else "(no @id)" if "id" not in notes else repr(rule_id)

    reason_code = notes.get("reason_code")
    if "reason_code" not in notes:
        problems.append(Problem("@reason_code", f"rule {name} has no @reason_code"))
    elif reason_code not in REASON_CODES:
        problems.append(
            Problem(
                "@reason_code",
                f"rule {name}: @reason_code {reason_code!r} is not one of {', '.join(REASON_CODES)}",
            )
        )

    criticality: Criticality | None = None
    if "criticality" in notes:
        level = notes["criticality"]
        if level in {c.value for c in Criticality}:
            criticality = Criticality(level)
        else:
            allowed = ", ".join(c.value for c in Criticality)
            problems.append(
                Problem("@criticality", f"rule {name}: @criticality {level!r} is not one of {allowed}")
            )

    human_gate = "human_gate" in notes
    if human_gate and notes["human_gate"] != HUMAN_GATE_REQUIRED:
        problems.append(
            Problem("@human_gate", f'rule {name}: @human_gate takes only "{HUMAN_GATE_REQUIRED}"')
        )
    elif human_gate and effect == "forbid":
        problems.append(Problem("@human_gate", f"rule {name}: @human_gate is allowed on permit rules only"))

    if problems or rule_id is None or reason_code is None:  # the last two are implied by no problems
        raise AnnotationError(problems)
    tags = tuple(sorted((k, v) for k, v in notes.items() if k not in _KNOWN))
    return RuleMeta(rule_id, effect, reason_code, criticality, human_gate, tags)
