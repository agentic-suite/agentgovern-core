"""A read-only look at a session's recent decisions (design/approve.md §11.2, Q13(a)).

The approval card's Session block lists the last calls of the session by title. The title is the action's
``domain.verb`` and the tool, and the outcome is the decision's, so a card never shows argument text or a
prompt. Nothing here writes: it reads the ledger's sink backward from the tip, a bounded number of records,
and stops as soon as it has enough. A session with no decision on record yields an empty list, which the
card shows as ``[unknown]`` (I3), never a guess.

Only ``decision.evaluated`` and ``denied`` records count: they are the records a decision writes, so the
list is what policy decided, not what a tool then did.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from agentgovern.record.ledger.writer import Ledger

__all__ = ["DEFAULT_N", "DEFAULT_SCAN", "RecentDecision", "recent_decisions"]

#: Q13(a): the card lists the last 5 calls.
DEFAULT_N: Final = 5
#: The most records read back from the tip for one session, so an ask never waits on a long ledger. Fewer
#: decisions found than asked for is a short list, not an error.
DEFAULT_SCAN: Final = 4096
_STEP: Final = 256
_TYPES: Final = frozenset({"agentgovern.decision.evaluated.v1", "agentgovern.denied.v1"})
_PREFILTER: Final = (b"agentgovern.decision.evaluated", b"agentgovern.denied")


@dataclass(frozen=True)
class RecentDecision:
    """One decided call: ``title`` is ``domain.verb (tool)``, ``outcome`` the decision's outcome."""

    title: str
    outcome: str


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _decision_of(  # noqa: PLR0911 - one return per rule
    record: Mapping[str, Any], session_id: str
) -> RecentDecision | None:
    if record.get("type") not in _TYPES:
        return None
    ctx = record.get("ctx")
    if not isinstance(ctx, Mapping) or ctx.get("session_id") != session_id:
        return None
    body = record.get("payload")
    if not isinstance(body, Mapping):
        return None
    action, decision = body.get("action"), body.get("decision")
    if not isinstance(action, Mapping) or not isinstance(decision, Mapping):
        return None
    name, resource = action.get("action"), action.get("resource")
    if not isinstance(name, Mapping) or not isinstance(resource, Mapping):
        return None
    domain, verb = _text(name.get("domain")), _text(name.get("verb"))
    outcome = _text(decision.get("outcome"))
    if domain is None or verb is None or outcome is None:
        return None
    tool = _text(resource.get("tool"))
    return RecentDecision(f"{domain}.{verb} ({tool})" if tool else f"{domain}.{verb}", outcome)


def recent_decisions(
    ledger: Ledger, session_id: str, n: int = DEFAULT_N, *, scan: int = DEFAULT_SCAN
) -> list[RecentDecision]:
    """The last ``n`` decisions of ``session_id`` on ``ledger``, oldest first.

    Reads at most ``scan`` records back from the tip. A line that does not parse is skipped: a card is
    better with a shorter list than not shown.
    """
    tip = ledger.tip
    if tip is None or n < 1:
        return []
    found: list[RecentDecision] = []
    hi, seen = tip.seq, 0
    while hi >= 0 and seen < scan and len(found) < n:
        lo = max(0, hi - min(_STEP, scan - seen) + 1)  # never read past the scan bound, even mid-step
        for line in reversed(list(ledger.sink.read(lo, hi))):
            seen += 1
            if not any(mark in line for mark in _PREFILTER):
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            got = _decision_of(record, session_id) if isinstance(record, Mapping) else None
            if got is not None:
                found.append(got)
                if len(found) == n:
                    break
        hi = lo - 1
    found.reverse()
    return found
