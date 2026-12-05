"""Combination: many candidates, one winner (DE-2; design/decide.md §4.2).

The winner is chosen by, in turn:

1. outcome, in ``COMBINATION_ORDER`` (``stop > deny > ask > rate_limit > redact > allow``);
2. higher criticality;
3. rule id, ascending by bytes;
4. pair, ascending by bytes, then reason code: only so that a full tie (the same default rule for two
   shell segments, say) never depends on the order of rules, files or segments.

Every candidate from every request, both phases and every contributor goes into the one list.
"""

from __future__ import annotations

from collections.abc import Iterable

from agentgovern.decide.candidate import Candidate
from agentgovern.decision import COMBINATION_ORDER, Criticality

_OUTCOME_RANK = {name: rank for rank, name in enumerate(COMBINATION_ORDER)}  # stop is 0, the strongest
_CRITICALITY_RANK = {c: rank for rank, c in enumerate(Criticality)}  # none < low < med < high < critical


def sort_key(candidate: Candidate) -> tuple[int, int, bytes, bytes, bytes]:
    """The key :func:`combine` minimizes: the strongest candidate sorts first."""
    return (
        _OUTCOME_RANK[candidate.outcome.value],
        -_CRITICALITY_RANK[candidate.criticality],
        candidate.rule.encode("utf-8"),
        (candidate.pair or "").encode("utf-8"),
        candidate.reason_code.encode("utf-8"),
    )


def combine(candidates: Iterable[Candidate]) -> Candidate:
    """The winning candidate. ``ValueError`` when there is none: the engine always adds one."""
    pool = list(candidates)
    if not pool:
        raise ValueError("combine() needs at least one candidate")
    return min(pool, key=sort_key)
