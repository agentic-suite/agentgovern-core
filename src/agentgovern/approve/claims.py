"""Claims: wire form, check, lockout and the one outward error (6.12, AP-22; design/approve.md §12.1).

Decisions applied: Q10 (a), Q18 (b), Q21 (a).

A claim is a 128-bit secret from the OS CSPRNG. The store keeps only its keyed hash (Q21), single use and
bound to one request, channel and ladder tier. This module is what stands between a string a channel hands
over and the store:

* **Wire form.** ``<claim_id>.<32 hex>`` (:func:`parse_wire`). Anything else is not a claim. A parsed claim
  has no ``repr`` for its secret, and no error, event or log line in this module ever holds the secret or the
  text it came from.
* **Constant time.** The hash comparison is the store's ``check_claim``
  (``hmac.compare_digest``; an unknown id is compared against a dummy hash, so timing does not say whether the
  id exists). :meth:`ClaimChecker.check` always makes that one call, also for text that does not parse (it
  probes with an id that cannot exist), so a malformed claim does the same work as a wrong one.
* **Uniform outward error (PRD 06 §4).** :func:`uniform_refusal` and :data:`UNIFORM_WHAT` are the only words
  a caller outside the pipeline hears for a failure at step 1 (channel) or step 2 (claim): same body for
  every cause, no step number. The real cause is the ``cause`` of the :class:`ClaimCheck`, for the log.
* **Attempts and lockout (Q18 (b)).** :class:`Attempts` counts failed checks per presented claim id in memory;
  after :data:`MAX_ATTEMPTS` the id is locked until the process restarts, and a locked claim fails even with
  the right secret. The counter is bounded, writes nothing to the store, and so keeps the request row, the
  answers and ``used_at`` exactly as they were (AP-21). It limits noise, not guessing: 128 bits are not
  guessable. A claim id is not secret, so anyone who knows one can lock it; the owner then ``open``s a new
  claim (Q10), which :func:`reissue` issues.

Step 2 accepts a claim whose deadline has passed: the secret was right, and the pipeline's step 4 is the one
that says "expired at <time>" (§12.3). Only a used, revoked, wrong, unknown or locked claim fails here.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from agentgovern.errors import AgentgovernError

if TYPE_CHECKING:
    from agentgovern.approve.store import ApprovalStore, Claim, ClaimResult

__all__ = [
    "CLAIM_ID_PATTERN",
    "MAX_ATTEMPTS",
    "UNIFORM_NEXT",
    "UNIFORM_NOW",
    "UNIFORM_WHAT",
    "Attempts",
    "ClaimCheck",
    "ClaimChecker",
    "ParsedClaim",
    "parse_wire",
    "reissue",
    "uniform_refusal",
]

CLAIM_ID_PATTERN: Final = re.compile(r"cl_[0-9a-f]{12}")
_WIRE: Final = re.compile(r"(cl_[0-9a-f]{12})\.([0-9a-f]{32})")
#: ``cl_`` + 12 hex, a dot, 32 hex.
_WIRE_LENGTH: Final = 48
#: Q18 (b): failures before an id is locked.
MAX_ATTEMPTS: Final = 5
#: The most ids the counter remembers; the oldest is dropped first.
_TABLE_SIZE: Final = 4096
#: A claim id that the store never issues is probed for text that is not a claim, so the work is the same.
_PROBE_ID: Final = "cl_000000000000"
_PROBE_SECRET: Final = bytes(16)

#: The one sentence a caller hears for a failure at step 1 or 2, whatever the cause.
UNIFORM_WHAT: Final = "The answer could not be accepted"
UNIFORM_NOW: Final = "Nothing was approved or denied and the request is unchanged"
UNIFORM_NEXT: Final = "Open the request again in a terminal with `agentgovern pending` and answer there"


def uniform_refusal() -> AgentgovernError:
    """The one outward error for a failure at step 1 or 2 (PRD 06 §4): same code, same text, every cause."""
    return AgentgovernError("claim_invalid", what=UNIFORM_WHAT, now=UNIFORM_NOW, next_step=UNIFORM_NEXT)


@dataclass(frozen=True)
class ParsedClaim:
    """A claim string taken apart. The secret has no ``repr`` and is never part of ``str``."""

    claim_id: str
    secret: bytes = field(repr=False)

    def __str__(self) -> str:
        return f"ParsedClaim({self.claim_id})"


def parse_wire(wire: object) -> ParsedClaim | None:
    """``<claim_id>.<32 hex>`` as a :class:`ParsedClaim`, or ``None`` for anything else.

    Never raises and never echoes ``wire``. Only lower-case ASCII hex of the exact length is a claim.
    """
    if type(wire) is not str or len(wire) != _WIRE_LENGTH:
        return None
    found = _WIRE.fullmatch(wire)
    if found is None:
        return None
    return ParsedClaim(found.group(1), bytes.fromhex(found.group(2)))


class Attempts:
    """Failed claim checks per presented claim id, in memory (Q18 (b)). Thread-safe and bounded."""

    def __init__(self, limit: int = MAX_ATTEMPTS, table_size: int = _TABLE_SIZE) -> None:
        if limit < 1 or table_size < 1:
            raise ValueError("the lockout limit and the table size must be positive")
        self.limit = limit
        self._size = table_size
        self._lock = threading.Lock()
        self._failures: OrderedDict[str, int] = OrderedDict()

    def locked(self, claim_id: str) -> bool:
        with self._lock:
            return self._failures.get(claim_id, 0) >= self.limit

    def fail(self, claim_id: str) -> int:
        """Count one failure of ``claim_id`` and return its total."""
        with self._lock:
            total = self._failures.pop(claim_id, 0) + 1
            self._failures[claim_id] = total
            while len(self._failures) > self._size:
                self._failures.popitem(last=False)
            return total

    def clear(self, claim_id: str) -> None:
        with self._lock:
            self._failures.pop(claim_id, None)

    def count(self, claim_id: str) -> int:
        with self._lock:
            return self._failures.get(claim_id, 0)


@dataclass(frozen=True)
class ClaimCheck:
    """What step 2 found. ``ok`` is the only thing the pipeline's caller may act on.

    ``cause`` is the registered reason code to log when ``ok`` is false (``claim_invalid``, ``used_claim``,
    ``revoked_claim`` or ``approval_store_unavailable``); it never reaches the outside
    (:func:`uniform_refusal`).
    ``scope`` names the request, channel and ladder tier of a claim whose secret was right, for the binding
    step. ``claim_id`` is the id as presented, only when it is well formed (so a log line cannot be made to
    hold attacker text).
    """

    ok: bool
    cause: str | None
    scope: ClaimResult | None
    claim_id: str | None
    parsed: ParsedClaim | None = field(default=None, repr=False)


#: What a store status means at step 2. ``expired`` is a right secret on a late request: step 4 reports it.
_CAUSE: Final = {
    "unknown": "claim_invalid",
    "mismatch": "claim_invalid",
    "used": "used_claim",
    "revoked": "revoked_claim",
}
_COUNTED: Final = frozenset({"unknown", "mismatch", "used", "revoked"})


class ClaimChecker:
    """Step 2 of the answer pipeline: read-only, constant time, locked after repeated failures."""

    def __init__(self, store: ApprovalStore, attempts: Attempts | None = None) -> None:
        self._store = store
        self.attempts = attempts if attempts is not None else Attempts()

    def check(self, wire: object) -> ClaimCheck:
        """Check ``wire`` against the store. Always asks the store once, whatever ``wire`` is."""
        parsed = parse_wire(wire)
        probe = parsed if parsed is not None else ParsedClaim(_PROBE_ID, _PROBE_SECRET)
        try:
            result = self._store.check_claim(probe.claim_id, probe.secret)
        except Exception:  # a store that cannot answer is a failed check, never an accept
            return ClaimCheck(False, "approval_store_unavailable", None, probe.claim_id if parsed else None)
        if parsed is None:
            return ClaimCheck(False, "claim_invalid", None, None)
        locked = self.attempts.locked(parsed.claim_id)
        if result.status in _COUNTED:
            self.attempts.fail(parsed.claim_id)
        if locked:
            return ClaimCheck(False, "claim_invalid", None, parsed.claim_id)
        if result.status in _CAUSE:
            return ClaimCheck(False, _CAUSE[result.status], None, parsed.claim_id)
        return ClaimCheck(True, None, result, parsed.claim_id, parsed)


def reissue(store: ApprovalStore, request_id: str, channel: str, tier: int) -> Claim:
    """A new claim for ``channel`` after revoking the unused claims of this request at ``tier`` (Q10 (a)).

    The ``open`` op of the terminal uses it: a re-open revokes the earlier unused claim, so one terminal
    holds one live claim. The store can revoke by tier and not by channel, so a second answering channel
    (0.1.1) would lose its claim to a terminal re-open; with the terminal as the only channel that does not
    arise. Raises ``request_not_decisionable`` when the request is not pending or is past its deadline.
    """
    store.revoke_claims(request_id, tier=tier)
    return store.issue_claim(request_id, channel, tier)
