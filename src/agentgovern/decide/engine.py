"""The one decision seam (design/intake.md §7.4, Q1).

Every intake path (daemon, library, LangGraph adapter) asks a ``Decider`` and nothing else. Until the
Cedar engine lands (0.1.0-M3) the only decider is :class:`NoPolicyDecider`: no policy is loaded, so
every action is denied with ``policy_unavailable`` (DE-11). There is no interim rule logic, so M3
replaces this class instead of competing with it (I10).
"""

from __future__ import annotations

from typing import Protocol

from agentgovern.action import Action
from agentgovern.context import RunContext
from agentgovern.decision import Criticality, Decision, Outcome


class Decider(Protocol):
    """``(action, ctx) -> Decision``. Deterministic; no model, network or randomness (DE-4)."""

    def decide(self, action: Action, ctx: RunContext) -> Decision: ...


class NoPolicyDecider:
    """Denies every action with ``policy_unavailable`` (DE-11). Replaced by the Cedar engine in M3."""

    def decide(self, action: Action, ctx: RunContext) -> Decision:
        return Decision(
            outcome=Outcome.DENY,
            reason_code="policy_unavailable",
            criticality=Criticality.HIGH,
            explanation="No policy is loaded, so every action is denied.",
        )


def default_decider() -> Decider:
    """The decider every intake path uses unless a test injects another."""
    return NoPolicyDecider()
