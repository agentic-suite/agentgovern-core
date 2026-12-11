"""Flood control (6.22; design/approve.md §16, Q15(a); IN-65, AP-43).

A stuck loop must not bury the approver. Every new ask takes one token from each of four buckets, in this
order: ``agent:<id>``, ``session:<id>``, ``env:<name>``, ``uid:<uid>``. A bucket holds ``burst`` tokens and
refills ``per_minute`` a minute (``[approval.flood]``). Only the **narrow** buckets, agent and session, trip:
when an ask finds one empty, it is tripped for ``window_s``, and that ask and every new ask that needs a held
bucket is denied ``flood_throttled``, stored as a ``flood_denied`` request (§7.1). One ``approval.flood``
event is written per trip, and one digest job is made for the whole trip, so the approver gets one message
however many asks were denied. Nothing in a trip is ever sent to a person per ask.

The **broad** buckets, env and uid, are shared by every source of the user, so they only cap total volume
(``env_burst``, ``env_per_minute``, ``uid_burst``, ``uid_per_minute``; five times the agent's by default). An
ask the narrow buckets admit but a broad bucket cannot cover is denied ``flood_throttled`` and stored
``flood_denied``, with no trip, no hold, no event and no digest: it never blocks another source (J5,
M6-CR-REV-4). Only an ask the narrow buckets admit spends a token from a broad bucket.

* **Pending requests are left alone.** A trip denies new asks only; a request already ``pending`` stays
  answerable (§16.1).
* **An identical ask is not a new ask.** The identity lookup runs before this module, so a retry of one
  action finds its one request and takes no token (Q22).
* **A denied ask takes no token.** Only an admitted ask spends tokens, from every bucket at once.
* **Integer arithmetic, absolute instants, persisted.** A token is :data:`UNITS` units and a bucket refills
  ``per_minute`` units a microsecond, so there is no float to drift. Tokens and the instant they were
  counted at are rows of the store (``buckets``), written in the create transaction, so a restart gives a
  flooder no fresh burst and a clock that moves back refills nothing (``max(0, ...)``).
* **A trip freezes the refill.** A tripped bucket holds no tokens and does not refill until the window ends,
  then refills from the instant it ended.
* **Counts, never content.** A trip keeps the number denied, short hashes of at most
  :data:`MAX_IDENTITIES` identities and at most :data:`MAX_PAIRS` tool and action pairs: enough for the one
  digest, nothing an agent wrote.

The uid bucket is keyed by the producer's OS user. In 0.1.0 every producer runs as the daemon's own user, so
it is a global bucket (§16.2), which is why it caps and never trips. Where the producer's uid is not known
the process uid is used; ``uid_of`` is the seam for the day it is.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

from agentgovern.approve.bus import Bus, Job, new_job
from agentgovern.approve.store import Admission, ApprovalStore, Bucket, BucketTx, Event, Trip

if TYPE_CHECKING:
    from agentgovern.approve.contract import Request
    from agentgovern.clock import Clock
    from agentgovern.config import Flood

__all__ = [
    "DELIVERED_TYPE",
    "FLOOD_TYPE",
    "MAX_IDENTITIES",
    "MAX_PAIRS",
    "MAX_PAIR_CHARS",
    "UNITS",
    "Digest",
    "FloodControl",
    "claim_digest",
    "deliver_digest",
    "digest_job",
    "republish_digests",
    "trip_of",
]

FLOOD_TYPE: Final = "agentgovern.approval.flood.v2"
#: The event of a delivery attempt, also the digest (§16.3, §17.4): ``kind = digest`` marks the digest.
DELIVERED_TYPE: Final = "agentgovern.approval.delivered.v1"
#: One token, in the integer units a bucket counts in: one minute in microseconds, so ``per_minute`` is
#: also the refill in units per microsecond.
UNITS: Final = 60_000_000
MAX_IDENTITIES: Final = 1_000
MAX_PAIRS: Final = 20
#: The longest ``"<tool> <domain.verb>"`` key kept in a trip: the tool name is an agent's own text.
MAX_PAIR_CHARS: Final = 80
#: How many of :meth:`FloodControl.keys_for` are narrow (agent, session): the only buckets that trip.
NARROW: Final = 2
#: The pairs a digest names.
TOP_PAIRS: Final = 5

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICRO = timedelta(microseconds=1)


def _us(moment: datetime) -> int:
    return (moment - _EPOCH) // _MICRO


def _at(us: int) -> datetime:
    return _EPOCH + timedelta(microseconds=us)


@dataclass(frozen=True)
class Digest:
    """What the one digest of a trip says (§16.3): counts and the top tool and action pairs."""

    trip_id: str
    keys: tuple[str, ...]
    denied: int
    distinct: int
    top: tuple[tuple[str, int], ...]
    window_s: int

    def text(self) -> str:
        pairs = ", ".join(f"{pair} x{n}" for pair, n in self.top) or "none"
        return (
            f"Approval flood: {self.denied} asks denied in {self.window_s}s "
            f"({self.distinct} distinct actions) after {', '.join(self.keys)} ran out. Top: {pairs}."
        )


class FloodControl:
    """The admission policy of the approval stage; pass :meth:`admit` to :meth:`ApprovalStore.create`."""

    def __init__(self, config: Flood, *, uid_of: Callable[[], int] = os.getuid) -> None:
        self._burst = config.burst
        self._per_minute = config.per_minute
        self._limits = {
            "env": (config.env_burst, config.env_per_minute),
            "uid": (config.uid_burst, config.uid_per_minute),
        }
        self._window_s = config.window_s
        self._uid_of = uid_of

    @property
    def window_s(self) -> int:
        return self._window_s

    def keys_for(self, req: Request) -> tuple[str, ...]:
        """The four buckets an ask draws from, in the order that names a trip (§16.2)."""
        ctx = req.ctx
        return (
            f"agent:{ctx.agent_id}",
            f"session:{ctx.session_id}",
            f"env:{req.environment}",
            f"uid:{self._uid_of()}",
        )

    # ------------------------------------------------------------------ the policy

    def admit(self, tx: BucketTx, req: Request, request_id: str, now: datetime) -> Admission:
        """One ask, inside the create transaction. See the module docstring for the rules."""
        now_us = _us(now)
        keys = self.keys_for(req)
        stored = tx.buckets(keys)
        fresh = {key: self._current(stored.get(key), key, now_us) for key in keys}
        narrow, broad = keys[:NARROW], keys[NARROW:]
        held = [fresh[key] for key in narrow if fresh[key].held_until_us is not None]
        if held:  # a trip is running: this ask is one more denied (§16.3), and takes nothing
            trip_id = held[0].trip_id or ""
            self._note(tx, trip_id, req)
            return Admission(False, tx.get_trip(trip_id), opened=False)
        empty = [key for key in narrow if fresh[key].tokens_u < UNITS]
        if not empty and any(fresh[key].tokens_u < UNITS for key in broad):
            for key in keys:  # over a volume cap: denied with no trip and no hold, and nothing is spent
                tx.put_bucket(fresh[key])
            return Admission(False)
        if not empty:
            for key in keys:
                bucket = fresh[key]
                tx.put_bucket(Bucket(key, bucket.tokens_u - UNITS, bucket.updated_us))
            return Admission(True)
        ends_us = now_us + self._window_s * 1_000_000
        trip_id = f"trip_{request_id}"
        for key in keys:  # a denied ask spends nothing: the refill is kept, the tripped keys are held
            bucket = fresh[key]
            if key in empty:
                tx.put_bucket(Bucket(key, 0, ends_us, trip_id, ends_us))
            else:
                tx.put_bucket(bucket)
        tx.open_trip(Trip(trip_id, tuple(empty), request_id, now_us, ends_us))
        self._note(tx, trip_id, req)
        tx.enqueue(self._event(req, tuple(empty), trip_id, now))
        return Admission(False, tx.get_trip(trip_id), opened=True)

    def _current(self, bucket: Bucket | None, key: str, now_us: int) -> Bucket:
        """``bucket`` as it stands at ``now_us``: refilled, or still held, or full when never seen."""
        burst, per_minute = self._limits.get(key.partition(":")[0], (self._burst, self._per_minute))
        capacity = burst * UNITS
        if bucket is None:
            return Bucket(key, capacity, now_us)
        if bucket.held_until_us is not None and bucket.held_until_us > now_us:
            return bucket  # held: no refill until the window ends
        elapsed = max(0, now_us - bucket.updated_us)
        tokens = min(capacity, bucket.tokens_u + elapsed * per_minute)
        return Bucket(key, tokens, max(now_us, bucket.updated_us))

    @staticmethod
    def _note(tx: BucketTx, trip_id: str, req: Request) -> None:
        kind = f" {req.action.domain}.{req.action.verb}"
        pair = req.tool[: max(0, MAX_PAIR_CHARS - len(kind))] + kind  # the tool name is an agent's own text
        tx.note_denied(
            trip_id,
            req.action_identity.removeprefix("sha256:")[:12],
            pair,
            max_identities=MAX_IDENTITIES,
            max_pairs=MAX_PAIRS,
        )

    def _event(self, req: Request, keys: tuple[str, ...], trip_id: str, now: datetime) -> Event:
        """``approval.flood.v2``. The schema names one ``key``: the first bucket that ran out; the rest are
        extra fields (the payload allows them)."""
        return Event(
            FLOOD_TYPE,
            {
                "key": keys[0],
                "keys": list(keys),
                "trip_id": trip_id,
                "burst": self._burst,
                "per_minute": self._per_minute,
                "window_s": self._window_s,
                "at": now.astimezone(UTC).isoformat(),
            },
            req.ctx.model_dump(mode="json"),
        )


# ---------------------------------------------------------------------------- the one digest (§16.3)


def digest_job(clock: Clock, trip: Trip) -> Job:
    """The digest job of a trip: due when the window ends, tied to the request that tripped it."""
    return new_job(
        clock,
        kind="digest",
        request_id=trip.request_id,
        tier=1,
        channel="",
        not_before=_at(trip.ends_us),
    )


def _digest_of(trip: Trip, window_s: int) -> Digest:
    top = sorted(trip.pairs.items(), key=lambda item: (-item[1], item[0]))[:TOP_PAIRS]
    return Digest(trip.trip_id, trip.keys, trip.denied, len(trip.identities), tuple(top), window_s)


def claim_digest(store: ApprovalStore, trip_id: str, *, window_s: int) -> Digest | None:
    """The digest of ``trip_id``, to one caller only: a second call, or a restart, gets ``None``.

    This claims before anything is written. :func:`deliver_digest` does not use it: it claims after its event
    is appended, so a ledger that fails leaves the digest redeliverable.
    """
    trip = store.flood_trip(trip_id)
    if trip is None or not store.claim_digest(trip_id):
        return None
    return _digest_of(trip, window_s)


def republish_digests(store: ApprovalStore, bus: Bus, clock: Clock) -> int:
    """After a restart: a job for every trip whose digest was not claimed (§17.3). Returns how many."""
    trips = store.digest_pending()
    for trip in trips:
        bus.publish(digest_job(clock, trip))
    return len(trips)


def trip_of(job: Job) -> str:
    """The trip a ``digest`` job is about: the request that tripped it names it (``trip_<request_id>``)."""
    if job.kind != "digest":
        raise ValueError(f"only a digest job names a trip, not {job.kind!r}")
    return f"trip_{job.request_id}"


def deliver_digest(store: ApprovalStore, job: Job, *, window_s: int) -> bool:
    """Handle the one ``digest`` job of a trip (§16.3): one ``approval.delivered`` with ``kind = digest``.

    The event holds the counts the approver is told (asks denied, distinct identities, the top tool and verb
    pairs, the keys that ran out and the window) and nothing an agent wrote. It carries no claim: a digest
    is a notification, not a request, so there is nothing to answer. The claim on the trip is what makes it
    one: a second job, a redelivery or a restart finds the digest already claimed and writes nothing.

    The claim is made after the event is appended, both under the store's commit lock, so no second caller
    sees the digest unclaimed in between. When the append raises (the ledger is down) nothing is claimed, the
    job is redelivered and writes it then (AP-43, AP-95). Returns ``True`` when this call wrote the event.
    """
    trip_id = trip_of(job)
    with store.commit_lock:
        trip = store.flood_trip(trip_id)
        if trip is None or trip.digest_claimed:
            return False
        digest = _digest_of(trip, window_s)
        record = store.read(job.request_id)
        store.append_event(
            Event(
                DELIVERED_TYPE,
                {
                    "kind": "digest",
                    "trip_id": digest.trip_id,
                    "request_id": job.request_id,
                    "keys": list(digest.keys),
                    "denied": digest.denied,
                    "distinct": digest.distinct,
                    "top": [{"pair": pair, "count": n} for pair, n in digest.top],
                    "window_s": digest.window_s,
                },
                None if record is None else record.ctx.model_dump(mode="json"),
            )
        )
        store.claim_digest(trip_id)
    return True
