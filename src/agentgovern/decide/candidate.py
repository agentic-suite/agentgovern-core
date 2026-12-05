"""Candidates, Cedar requests, session state and the contributor seam (design/decide.md §4.3, §5.3).

A :class:`Candidate` is one possible outcome for one action: a Cedar result for one request (owner
policy or gate set), the engine's default or failure, or a contributor's answer. The engine puts every
candidate into one list and :func:`agentgovern.decide.combine.combine` picks the winner (§4.2).

Contributors are the seam for what Cedar does not decide in 0.1.0 (Q19): stop state (DE-6, a
``first`` contributor), budgets and rate limits (DE-30 to DE-33) and output redaction (EN-2). The
engine holds none in 0.1.0; tests use them to show the outcomes Cedar never makes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from agentgovern.action import Action
from agentgovern.context import RunContext
from agentgovern.decision import Criticality, Outcome, Redaction
from agentgovern.errors import reason


class RuleKind(StrEnum):
    """What kind of rule decided a candidate; the explanation template depends on it (§4.5)."""

    OWNER = "owner"  # a rule in the owner policy (phase A)
    GATE = "gate"  # a rule in the shipped human-gate set (phase B)
    DEFAULT = "default"  # no rule decided: the manifest default (engine.default_deny, engine.default_ask)
    UNKNOWN = "unknown"  # the pair is not a known action (engine.unknown_action)
    FAILURE = "failure"  # the engine could not decide (engine.<code>, or the rule that failed)
    CONTRIBUTOR = "contributor"  # a contributor answered (stop, budgets, rate limits, redaction)


@dataclass(frozen=True)
class SessionState:
    """What the engine reads about the agent for one decision (§6.4, Q10, Q11)."""

    agent_status: str = "unknown"
    agent_class: str = "unknown"
    is_subagent: bool = False


@dataclass(frozen=True)
class Request:
    """One Cedar request: one distinct ``domain.verb`` pair of an action (§5.3).

    ``resource`` is the ``Agentgovern::Tool`` id, the call's tool. ``declared_tool`` is the inventory's
    name for it when the call is that declared tool: the Tool is then a member of
    ``Agentgovern::DeclaredTool::"<declared_tool>"`` (§6.3, Q12). ``context`` holds the §6.2 attributes
    and nothing else: never arguments, prompts or output (DE-5).
    """

    principal: str
    pair: str
    resource: str
    declared_tool: str | None = None
    context: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Candidate:
    """One possible outcome. ``rule`` is the deciding rule's ``@id`` or a reserved ``engine.`` id.

    ``reads`` names the factor dimensions the deciding rule reads (§4.5). ``retry_after``,
    ``redactions`` and ``stop_id`` are the fields ``rate_limit``, ``redact`` and ``stop`` need (§4.1).
    """

    outcome: Outcome
    reason_code: str
    rule: str
    criticality: Criticality
    kind: RuleKind
    pair: str | None = None
    request: Request | None = None
    reads: frozenset[str] = frozenset()
    retry_after: int | None = None
    redactions: tuple[Redaction, ...] = ()
    stop_id: str | None = None

    def __post_init__(self) -> None:
        reason(self.reason_code)  # KeyError for an unregistered code: a candidate is never made up
        if not self.rule:
            raise ValueError("a candidate needs a rule: no outcome without a matched rule (DE-50)")
        if self.request is not None:
            if self.pair is not None and self.pair != self.request.pair:
                raise ValueError(f"pair {self.pair!r} differs from the request's pair {self.request.pair!r}")
            object.__setattr__(self, "pair", self.request.pair)


class Contributor(Protocol):
    """Adds candidates beside Cedar's (§4.3). ``first`` contributors run before Cedar; a stop from one
    ends evaluation. A contributor that raises gives a fail-closed candidate with ``failure_code``."""

    @property
    def name(self) -> str: ...

    @property
    def first(self) -> bool: ...

    @property
    def failure_code(self) -> str: ...

    def contribute(self, action: Action, ctx: RunContext, state: SessionState) -> Sequence[Candidate]: ...
