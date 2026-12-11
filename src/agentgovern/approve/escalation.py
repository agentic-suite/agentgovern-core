"""The escalation ladder (6.21, AP-42; design/approve.md §15, §10.1, §12.1, §17).

A ladder is the ordered tiers of one approval class (:class:`~agentgovern.config.Tier`, tier 1 first). Tier 1
is the class's own roster and channels and starts at creation. Each later tier starts ``delay_s`` seconds
after the request was **created** (not after the previous tier), so ``escalate_at`` is always one absolute
instant, persisted on the request (AP-5).

Three rules shape the module:

* **Escalation changes who is asked, never the outcome or the deadline.** :func:`escalate` moves the ladder
  tier and the next timer. It never touches the state, the resolution or ``expires_at``. A request nobody
  answers ends ``expired`` at its original deadline (J4); a tier whose start falls at or after ``expires_at``
  is never reached (§15.2).
* **The earlier tier's claims are revoked in the same store transaction as the move** (AP-22), so there is no
  instant at which both tiers can answer. The change, the revocation and the ``approval.escalated`` event
  commit together; the event reaches the ledger through the store's outbox, as a deny-direction change does
  (§7.3).
* **A claim secret never rides on a job** (§17.1). Delivery jobs for the new tier only say "deliver tier N on
  channel C"; the channel asks the store for a claim when it presents the card (§12.2, Q10).

The scheduler reaches this module through :func:`make_escalate_hook`, which fits its ``EscalateHook``
(``(record, now, marker) -> None``). The scheduler runs the hook first and marks the ``escalate`` timer fired
after it (AP-5): a crash or a failure before the move leaves the timer due, and the next pass moves the
request. :meth:`EscalationStore.advance_tier` writes the next tier's timer as a fresh, unfired one in the
move's own transaction, so a later tier fires in its turn, and the scheduler's mark (for the timer instant it
found due) then has nothing to mark. The move is also a compare-and-set on the tier, so running the hook
again, or a second scheduler, cannot escalate twice.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal, Protocol, runtime_checkable

from agentgovern.approve.bus import Bus, Job, new_job
from agentgovern.approve.contract import ApprovalRecord, State
from agentgovern.approve.store import ApprovalStore, Event
from agentgovern.canonical import digest
from agentgovern.clock import Clock
from agentgovern.config import ANSWERING_CHANNELS, ApprovalRouting, ClassRouting, Tier
from agentgovern.errors import AgentgovernError
from agentgovern.log import get_logger

if TYPE_CHECKING:
    from agentgovern.approve.scheduler import EscalateHook

__all__ = [
    "ESCALATED_TYPE",
    "RECOVERED",
    "Escalated",
    "EscalationStore",
    "Marker",
    "TierStart",
    "escalate",
    "escalate_at_for",
    "ladder_preview",
    "ladders",
    "make_escalate_hook",
    "reachable_tiers",
    "roster_version",
    "shows_exact_time_left",
    "terminal_only_ladders",
    "tier_starts",
]

ESCALATED_TYPE: Final = "agentgovern.approval.escalated.v2"
#: The marker a timer that fired late carries after a restart (AP-5, §10.3).
RECOVERED: Final = "scheduler-recovered"
Marker = Literal["scheduler-recovered"]
_log = get_logger("approve.escalation")


# ---------------------------------------------------------------------------- when each tier starts


@dataclass(frozen=True)
class TierStart:
    """A ladder tier after the first, and the absolute instant at which it starts."""

    tier: int
    at: datetime


def _instant(value: datetime | str) -> datetime:
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    if moment.tzinfo is None:
        raise ValueError("an instant must be timezone-aware")
    return moment


def tier_starts(
    created_at: datetime | str, expires_at: datetime | str, tiers: Sequence[Tier]
) -> tuple[TierStart, ...]:
    """Each later tier's ``escalate_at``: ``created_at + delay``, for the tiers that start **before**
    ``expires_at`` (§15.2). A shorter deadline drops the tiers that would start at or after it (§15.4).

    ``tiers`` is the class's full list, tier 1 first; tier 1 is not listed, because it starts at creation.
    """
    created, expires = _instant(created_at), _instant(expires_at)
    starts = [TierStart(t.number, created + timedelta(seconds=t.delay_s)) for t in tiers if t.number > 1]
    return tuple(s for s in starts if s.at < expires)


def reachable_tiers(created_at: datetime | str, expires_at: datetime | str, tiers: Sequence[Tier]) -> int:
    """How many ladder tiers this request can reach, tier 1 included. At least 1."""
    return 1 + len(tier_starts(created_at, expires_at, tiers))


def escalate_at_for(
    created_at: datetime | str, expires_at: datetime | str, tiers: Sequence[Tier], *, after_tier: int = 1
) -> str | None:
    """The persisted ``escalate_at`` for the tier that follows ``after_tier``, or ``None`` when no later
    tier is reachable before ``expires_at``.

    Intake passes ``after_tier=1`` to ``store.create(escalate_at=...)``; :func:`escalate` computes the
    value for the tier after the one it just moved to.
    """
    for start in tier_starts(created_at, expires_at, tiers):
        if start.tier > after_tier:
            return start.at.isoformat()
    return None


def shows_exact_time_left(record: ApprovalRecord, tiers: Sequence[Tier]) -> bool:
    """True when the card for ``record`` is the last tier's: it then shows the exact time left (AP-42).

    "Last" is the last tier this request can reach, so a shortened deadline that drops tiers makes an
    earlier tier the last one (§15.4). A request that can only ever reach tier 1 has no ladder to be the
    last of, so it does not. The caller passes the result to :func:`agentgovern.approve.card.render`.
    """
    reachable = reachable_tiers(record.created_at, record.expires_at, tiers)
    return reachable > 1 and record.tier >= reachable


def roster_version(tier: Tier) -> str:
    """The digest of a tier's effective roster (PRD 23 §4): its name and sorted members."""
    return digest({"roster": tier.roster, "members": sorted(tier.members)})


# ---------------------------------------------------------------------------- the store's part


@runtime_checkable
class EscalationStore(ApprovalStore, Protocol):
    """An :class:`~agentgovern.approve.store.ApprovalStore` that can move a request's ladder tier.

    One method beyond the store contract of §8.1. It has to be the store's own, because the move, the claim
    revocation, the timer rewrite and the event must commit together (§15.2).
    """

    def advance_tier(
        self,
        request_id: str,
        *,
        from_tier: int,
        to_tier: int,
        escalate_at: str | None,
        event: Callable[[Sequence[str]], Event],
    ) -> list[str] | None:
        """One transaction, or nothing.

        Only when the request is ``pending`` and at ``from_tier`` (a compare-and-set): set its tier to
        ``to_tier``; revoke the unused claims of ``from_tier`` (``revoke_claims(tier=from_tier)``); set the
        ``escalate`` timer to ``escalate_at`` (``None``: no later tier) as a fresh, unfired timer; and queue
        ``event(revoked_claim_ids)`` in the store's outbox. Return the revoked claim ids, or ``None`` when
        the compare-and-set lost. ``state``, ``resolution`` and ``expires_at`` are never changed.
        """
        ...


@dataclass(frozen=True)
class Escalated:
    """What one escalation did."""

    request_id: str
    from_tier: int
    to_tier: int
    revoked_claim_ids: tuple[str, ...]
    roster_version: str
    #: The ``escalate_at`` now stored for the tier after this one, or ``None``.
    next_escalate_at: str | None
    #: The delivery jobs queued for the new tier. Empty when no channel of the tier is enabled.
    jobs: tuple[Job, ...]


def escalate(  # noqa: PLR0913, PLR0911 - the store, the bus, the clock and the class are all injected
    store: EscalationStore,
    bus: Bus,
    clock: Clock,
    klass: ClassRouting,
    request_id: str,
    *,
    channels: Mapping[str, bool],
    marker: Marker | None = None,
) -> Escalated | None:
    """Move ``request_id`` to its next ladder tier. The scheduler calls this when an ``escalate`` timer is
    due (§10.3, §15.2). ``marker`` is ``"scheduler-recovered"`` when the timer was already overdue at start
    (AP-5); ``channels`` maps a channel name to whether it is enabled.

    Returns ``None``, having changed nothing, when there is nothing to do: the request is gone, resolved,
    or past its deadline (expiry wins); the class has no later tier; the next tier would start at or after
    ``expires_at``; its time has not come; or another caller moved the request first. A stale ``escalate``
    timer that can never fire is retired with ``mark_fired`` so the scheduler stops finding it.

    One tier per call. After a long outage several tiers may be overdue; each is moved to in turn and each
    writes its own ``approval.escalated`` with the marker.
    """
    record = store.read(request_id)
    if record is None or record.state is not State.PENDING:
        return None
    expires = datetime.fromisoformat(record.expires_at)
    now = store.expiry_now()
    if now >= expires:
        return None  # expiry wins, and it is never revived (G7)
    from_tier = record.tier
    tiers = klass.tiers
    target = next((t for t in tiers if t.number == from_tier + 1), None)
    if target is None:
        store.mark_fired(request_id, "escalate")
        return None
    created = datetime.fromisoformat(record.created_at)
    start = created + timedelta(seconds=target.delay_s)
    if start >= expires:
        store.mark_fired(request_id, "escalate")  # a shortened deadline dropped this tier (§15.4)
        return None
    if now < start:
        return None
    next_at = escalate_at_for(created, expires, tiers, after_tier=target.number)
    version = roster_version(target)
    ctx = record.ctx.model_dump(mode="json")

    def build(revoked: Sequence[str]) -> Event:
        payload: dict[str, object] = {
            "request_id": request_id,
            "from_tier": from_tier,
            "to_tier": target.number,
            "revoked_claim_ids": list(revoked),
            "roster_version": version,
        }
        if marker is not None:
            payload["marker"] = marker
        return Event(ESCALATED_TYPE, payload, ctx)

    revoked_ids = store.advance_tier(
        request_id, from_tier=from_tier, to_tier=target.number, escalate_at=next_at, event=build
    )
    if revoked_ids is None:
        return None
    with contextlib.suppress(AgentgovernError, OSError):  # still queued; the next flush retries
        store.flush_outbox()
    # The move has committed. A crash from here loses only jobs, and the store rebuilds them (§17.3).
    deliver = [c for c in target.channels if channels.get(c, False)]
    jobs = tuple(
        new_job(clock, kind="deliver", request_id=request_id, tier=target.number, channel=c)
        for c in deliver[:1]  # the rest of the tier's list is the failover chain of §17.4
    )
    for job in jobs:
        bus.publish(job)
    return Escalated(request_id, from_tier, target.number, tuple(revoked_ids), version, next_at, jobs)


def make_escalate_hook(
    store: EscalationStore,
    bus: Bus,
    clock: Clock,
    routing: ApprovalRouting,
    *,
    on_escalated: Callable[[Escalated], None] | None = None,
) -> EscalateHook:
    """The ``escalate=`` argument of :class:`~agentgovern.approve.scheduler.Scheduler` (6.8).

    The scheduler calls the hook ``(record, now, marker)`` for each due ``escalate`` timer and marks the
    timer fired after the hook returns, so a hook that raises is called again on the next pass. The hook
    looks up the request's class and the enabled channels in the trusted ``routing`` and calls
    :func:`escalate`. ``on_escalated`` sees each tier move that happened.

    Only ``None`` and ``"scheduler-recovered"`` are markers; anything else is a bug in the caller and raises
    ``ValueError`` rather than being written into the ledger.
    """

    def hook(record: ApprovalRecord, now: datetime, marker: str | None) -> None:
        del now  # the store's own clock decides, as for every other timer
        if marker is not None and marker != RECOVERED:
            raise ValueError(f"unknown scheduler marker {marker!r}")
        klass = routing.classes.get(record.class_)
        if klass is None:
            _log.warning("escalate timer for an unknown class", extra={"request_id": record.request_id})
            return
        moved = escalate(
            store,
            bus,
            clock,
            klass,
            record.request_id,
            channels=routing.channels,
            marker=RECOVERED if marker == RECOVERED else None,
        )
        if moved is not None and on_escalated is not None:
            on_escalated(moved)

    return hook


# ---------------------------------------------------------------------------- the doctor preview (K21)


def _row(tier: Tier) -> str:
    who = ", ".join(tier.members) if tier.members else "nobody"
    named = "default roster" if tier.default else (tier.roster or "no roster")
    return (
        f"tier {tier.number} {named} ({who}) via "
        f"{'/'.join(tier.channels) or 'no channel'} at {tier.delay_s} s"
    )


def ladders(routing: ApprovalRouting) -> list[ClassRouting]:
    """The classes that have a ladder: more than one tier."""
    return [k for k in routing.classes.values() if len(k.tiers) > 1]


def ladder_preview(routing: ApprovalRouting) -> list[str]:
    """One line per class with a ladder: who is asked, through which channel, after what delay, with what
    deadline (§15.4, K21). Reads the trusted routing only."""
    return [
        f"{k.name}: " + "; ".join(_row(t) for t in k.tiers) + f"; deadline {k.deadline_s} s, never extended"
        for k in ladders(routing)
    ]


def terminal_only_ladders(routing: ApprovalRouting) -> list[str]:
    """The classes whose every tier can only reach the same one channel, the terminal (Q14 (b)).

    In 0.1.0 the terminal is the only answering channel, so a second tier asks the same terminal again.
    The ladder works and is tested; the warning is that it is not yet a second person or device.
    """
    names: list[str] = []
    for klass in ladders(routing):
        reach = {
            c
            for tier in klass.tiers
            for c in tier.channels
            if routing.channels.get(c, False) and c in ANSWERING_CHANNELS
        }
        if len(reach) <= 1:
            names.append(klass.name)
    return names
