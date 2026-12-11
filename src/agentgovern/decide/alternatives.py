"""Permitted alternatives (0.1.0-M4, 4.14; design/decision-controls.md §6, decision C15).

A denied ``domain.verb`` pair has a curated list of candidate pairs the agent may try instead
(``decide/data/alternatives.toml``). A candidate is only a candidate: :func:`permitted_alternatives` offers
it only after the same engine decides the call with that pair as ``allow``. The step is best effort: any
error, or running over its sub-budget, gives no alternatives, and it never changes an outcome. This module
also holds the table, its validation and the lookup. A table that names a pair the vocabulary does not
know is refused when it loads.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import cache
from importlib import resources
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from agentgovern.action import UNKNOWN_PAIR, ActionName, load_vocabulary
from agentgovern.clock import SystemClock
from agentgovern.decide import failure
from agentgovern.decide.candidate import RuleKind
from agentgovern.decision import Outcome

if TYPE_CHECKING:
    from agentgovern.action import Action
    from agentgovern.decide.engine import Evaluation
    from agentgovern.decision import Decision

__all__ = [
    "BUDGET_NS",
    "MAX_RETURNED",
    "MAX_TRIED",
    "SCHEMA",
    "candidates_for",
    "parse_table",
    "permitted_alternatives",
    "table",
]

SCHEMA: Final = "agentgovern.alternatives.v1"
#: Most candidates evaluated for one denied pair (design §6.3).
MAX_TRIED: Final = 8
#: Most alternatives returned for one denied pair (design §6.3).
MAX_RETURNED: Final = 3

#: The step's share of the evaluation budget: a quarter of ``failure.BUDGET_NS`` (50 ms), so 12.5 ms. The
#: engine's own timeout is not extended by it (design §6.3).
BUDGET_NS: Final = failure.BUDGET_NS // 4

#: Winners whose alternatives are worth listing: a rule or the default decided. A failure, an unknown
#: action or a contributor means the engine could not decide as the policy would, so none can be trusted.
_RUNS_FOR = frozenset({RuleKind.OWNER, RuleKind.GATE, RuleKind.DEFAULT})

_TOP_LEVEL = frozenset({"schema", "alternatives"})


def _known(pair: str) -> bool:
    domain, dot, verb = pair.partition(".")
    return bool(dot) and (domain, verb) != UNKNOWN_PAIR and load_vocabulary().is_known(domain, verb)


def parse_table(data: Mapping[str, Any]) -> Mapping[str, tuple[str, ...]]:
    """The validated table of a parsed TOML document. Raises ``ValueError`` on anything unexpected."""
    if set(data) != _TOP_LEVEL or data["schema"] != SCHEMA:
        raise ValueError(f"alternatives table: expected exactly {sorted(_TOP_LEVEL)} and schema {SCHEMA!r}")
    entries = data["alternatives"]
    if not isinstance(entries, Mapping):
        raise ValueError("alternatives table: 'alternatives' must be a table of pair = [pairs]")
    out: dict[str, tuple[str, ...]] = {}
    for denied, candidates in entries.items():
        if not _known(denied):
            raise ValueError(f"alternatives table: {denied!r} is not a vocabulary pair")
        if not isinstance(candidates, list) or not all(isinstance(c, str) for c in candidates):
            raise ValueError(f"alternatives table: {denied!r} must map to a list of pair strings")
        if not candidates:
            raise ValueError(f"alternatives table: {denied!r} has an empty list")
        if len(candidates) > MAX_TRIED:
            raise ValueError(f"alternatives table: {denied!r} lists more than {MAX_TRIED} candidates")
        for candidate in candidates:
            if not _known(candidate):
                raise ValueError(
                    f"alternatives table: {candidate!r} (for {denied!r}) is not a vocabulary pair"
                )
            if candidate == denied:
                raise ValueError(f"alternatives table: {denied!r} lists itself")
        if len(set(candidates)) != len(candidates):
            raise ValueError(f"alternatives table: {denied!r} lists a pair twice")
        out[denied] = tuple(candidates)
    return MappingProxyType(out)


@cache
def table() -> Mapping[str, tuple[str, ...]]:
    """The shipped table, read and validated once. Read-only."""
    from agentgovern.config import parse_toml  # noqa: PLC0415 - keep import agentgovern.decide.engine light

    text = resources.files("agentgovern").joinpath("decide", "data", "alternatives.toml").read_text("utf-8")
    return parse_table(parse_toml(text))


def candidates_for(pair: str, source: Mapping[str, tuple[str, ...]] | None = None) -> tuple[str, ...]:
    """The curated candidate pairs for a denied ``domain.verb`` pair, best first; empty when none."""
    return (table() if source is None else source).get(pair, ())


def _candidate(action: Action, pair: str) -> Action:
    """The call with its pair replaced and its shell segments removed, so the engine decides one pair."""
    domain, _, verb = pair.partition(".")
    attributes = {k: v for k, v in action.resource.attributes.items() if k != "segments"}
    return action.model_copy(
        update={
            "action": ActionName(domain=domain, verb=verb),
            "resource": action.resource.model_copy(update={"attributes": attributes}),
        }
    )


def permitted_alternatives(  # noqa: PLR0913 - the clock, budget and table are seams for tests
    action: Action,
    evaluation: Evaluation,
    evaluate: Callable[[Action], Decision],
    *,
    monotonic_ns: Callable[[], int] | None = None,
    budget_ns: int = BUDGET_NS,
    source: Mapping[str, tuple[str, ...]] | None = None,
) -> list[str]:
    """The curated pairs, at most :data:`MAX_RETURNED`, that ``evaluate`` allows for ``action`` (§6.3).

    Runs only for a ``deny`` that an owner rule, a gate rule or the default decided. ``evaluate`` is the
    engine's full decision, so a pair the gate would ask about is dropped. Best effort: any exception, or
    more than ``budget_ns`` on ``monotonic_ns``, gives ``[]``. Nothing here changes the decision.
    """
    if evaluation.decision.outcome is not Outcome.DENY or evaluation.winner.kind not in _RUNS_FOR:
        return []
    pair = evaluation.winner.pair
    if pair is None:
        return []
    now = monotonic_ns if monotonic_ns is not None else SystemClock().monotonic_ns
    try:
        start = now()
        found: list[str] = []
        for candidate in candidates_for(pair, source)[:MAX_TRIED]:
            if now() - start > budget_ns:
                return []
            decision = evaluate(_candidate(action, candidate))
            if now() - start > budget_ns:
                return []
            if decision.outcome is Outcome.ALLOW:
                found.append(candidate)
                if len(found) == MAX_RETURNED:
                    break
        return found
    except Exception:  # best effort: an alternative is never worth failing a decision for
        return []
