"""Writer start-up recovery (design/ledger.md §5.4 and §7).

1.2 puts only the torn-tail handling here. Gap records (1.7) and transaction recovery (1.4) are added
by their own items: ``start_up`` is the one place the writer calls before its first append.

Q8: the writer truncates an incomplete final line and nothing else, always after the sink has saved the
fragment aside. Any other damage (a complete line that does not parse, a hash mismatch, a ``seq`` gap)
is never repaired: the writer refuses to start.
"""

from __future__ import annotations

from agentgovern.errors import AgentgovernError
from agentgovern.record.ledger.sink import RecoveryReport, Sink, Tip


def start_up(sink: Sink) -> tuple[Tip | None, RecoveryReport]:
    """Recover an incomplete final line, then read the tip of the last complete record.

    Returns the tip (``None`` for an empty ledger) and what was recovered. A tip that cannot be read
    from the last complete record is ``chain_broken``: the writer does not repair it.
    """
    report = sink.recover()
    try:
        return sink.tip(), report
    except (ValueError, KeyError, TypeError) as exc:
        raise AgentgovernError(
            "chain_broken",
            what=f"The last complete ledger record cannot be read ({exc.__class__.__name__}).",
            now="The ledger did not start and nothing was changed.",
            next_step="Run `agentgovern verify` to find the damage; the writer never repairs it.",
        ) from exc
