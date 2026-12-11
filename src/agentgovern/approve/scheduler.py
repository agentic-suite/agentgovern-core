"""Deadlines, warnings and recovery (6.8; design/approve.md §10; AP-3, AP-4, AP-5).

Three parts:

* :func:`plan_deadlines` is the Q3 (a) rule at intake: an out-of-range producer deadline is clamped between
  the class floor and ceiling, never rejected, and the clamp is returned so intake (6.2) can record it in
  ``approval.requested``. This module only computes it.
* :class:`Scheduler` makes expiry and warnings timely. It is never what makes expiry true: every read that
  can lead to an allow expires a late request itself (§10.3, ``store.get`` and ``lifecycle.consume``).
* Recovery on start (AP-5): a timer already past when the scheduler starts fires once, and its event
  carries ``marker = "scheduler-recovered"``. "Once" is by compare-and-set: the state for expiry, the
  per-timer ``*_fired_us`` column for warn and escalate. A request that is overdue at start is expired,
  not warned.

The scheduler does not deliver. A warning is a ledger event plus one ``warn`` job per enabled channel of the
request's tier, published on the :class:`~agentgovern.approve.bus.Bus`. Escalation tier moves are a later
ticket: :data:`EscalateHook` is the one place they plug in, and nothing here decides who is asked next.
"""

from __future__ import annotations

import contextlib
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal

from agentgovern.approve import lifecycle
from agentgovern.approve.bus import new_job
from agentgovern.approve.contract import ApprovalRecord, State
from agentgovern.approve.store import Event
from agentgovern.errors import AgentgovernError

if TYPE_CHECKING:
    from agentgovern.approve.bus import Bus
    from agentgovern.approve.store import ApprovalStore
    from agentgovern.clock import TimeGuard
    from agentgovern.config import ApprovalRouting, ClassRouting

__all__ = [
    "MARKER",
    "WARNED_TYPE",
    "Clamp",
    "Deadlines",
    "EscalateHook",
    "Scheduler",
    "TickResult",
    "plan_deadlines",
]

#: The payload ``marker`` of an event a recovery pass wrote (AP-5).
MARKER: Final = "scheduler-recovered"
WARNED_TYPE: Final = "agentgovern.approval.warned.v2"

#: Called for each due escalate timer, before the timer is marked fired (AP-5), with the request, the
#: effective time and the marker (or ``None``). It must be safe to run again for the same timer: a crash or a
#: raised ``AgentgovernError`` or ``OSError`` leaves the timer due. The ladder supplies it; there is no ladder
#: logic here.
EscalateHook = Callable[[ApprovalRecord, datetime, str | None], None]


# ---------------------------------------------------------------------------- deadlines (§10.2, Q3)


@dataclass(frozen=True)
class Clamp:
    """What changed a producer's deadline: for the ``approval.requested`` event that intake writes."""

    requested_s: int
    applied_s: int
    #: The limit that applied: ``floor`` raised it, ``ceiling`` lowered it.
    bound: Literal["floor", "ceiling"]
    floor_s: int
    ceiling_s: int


@dataclass(frozen=True)
class Deadlines:
    """The persisted instants of a new request. ``expires_at`` is immutable once the request exists."""

    expires_at: datetime
    #: ``None`` for a class with ``warning_s = 0``: no warning is asked for.
    warn_at: datetime | None
    clamp: Clamp | None = None


def plan_deadlines(
    klass: ClassRouting, now: datetime, requested_expires_at: datetime | None = None
) -> Deadlines:
    """``expires_at`` and ``warn_at`` for a request created at ``now`` (§10.1, §10.2, Q3 (a)).

    An internal ask (no ``requested_expires_at``) gets the class deadline. A producer's value becomes a
    whole number of seconds from ``now`` and is clamped between the class floor and ceiling; a producer can
    shorten the wait, never lengthen it beyond the ceiling. The warning is ``warning_s`` before the
    deadline, and never before ``now``.
    """
    clamp: Clamp | None = None
    if requested_expires_at is None:
        seconds = klass.deadline_s
    else:
        asked = math.ceil((requested_expires_at - now).total_seconds())
        seconds = klass.clamp(asked)
        if seconds != asked:
            bound: Literal["floor", "ceiling"] = "floor" if seconds > asked else "ceiling"
            clamp = Clamp(asked, seconds, bound, klass.floor_s, klass.ceiling_s)
    expires_at = now + timedelta(seconds=seconds)
    warn_at = max(now, expires_at - timedelta(seconds=klass.warning_s)) if klass.warning_s > 0 else None
    return Deadlines(expires_at, warn_at, clamp)


# ---------------------------------------------------------------------------- the scheduler (§10.3)


@dataclass(frozen=True)
class TickResult:
    """What one pass did. Ids are in firing order."""

    expired: tuple[str, ...] = ()
    warned: tuple[str, ...] = ()
    escalated: tuple[str, ...] = ()
    #: Timers that fired but whose event or jobs could not be written (a warning is advisory; it is not
    #: retried).
    failed: tuple[str, ...] = ()
    #: The guard could not persist its mark, so only expiry ran, by the in-memory time (§10.4).
    degraded: bool = False


class Scheduler:
    """One scheduler per process that holds the approval store (§10.3). It uses the store's time only."""

    def __init__(
        self,
        store: ApprovalStore,
        bus: Bus,
        routing: ApprovalRouting,
        guard: TimeGuard,
        *,
        escalate: EscalateHook | None = None,
    ) -> None:
        self._store = store
        self._bus = bus
        self._routing = routing
        self._guard = guard
        self._escalate = escalate

    # -- one pass ---------------------------------------------------------------------------------

    def recover(self) -> TickResult:
        """The first pass after start (AP-5): every timer already past fires once, marked recovered."""
        return self._pass(MARKER)

    def tick(self) -> TickResult:
        """One pass in normal running: fire what is due."""
        return self._pass(None)

    def next_wake(self) -> datetime | None:
        """The earliest unfired timer of a pending request, or ``None`` when there is none."""
        return self._store.next_timer()

    def _time(self) -> tuple[datetime, bool]:
        try:
            return self._store.now(), False
        except OSError:  # the guard cannot persist: use its in-memory mark, and only expire (§10.4)
            return self._store.expiry_now(), True

    def _pass(self, marker: str | None) -> TickResult:
        now, degraded = self._time()
        kinds = {"expire"} if degraded else {"expire", "warn"}
        if self._escalate is not None and not degraded:
            kinds.add("escalate")
        due = sorted(self._store.due(now, frozenset(kinds)), key=lambda d: (d.at, d.request_id, d.kind))
        overdue = {d.request_id for d in due if d.kind == "expire"}
        expired: list[str] = []
        warned: list[str] = []
        escalated: list[str] = []
        failed: list[str] = []
        for item in due:
            rid = item.request_id
            if item.kind == "expire":
                if lifecycle.transition(self._store, rid, "expire", caller="scheduler", marker=marker):
                    expired.append(rid)
            elif rid in overdue:
                continue  # a request overdue at start is expired, not warned or escalated
            elif item.kind == "warn":
                outcome = self._warn(rid, now, marker)
                if outcome == "fired":
                    warned.append(rid)
                elif outcome == "failed":
                    warned.append(rid)
                    failed.append(rid)
            elif self._escalate is not None:
                outcome = self._fire_escalate(rid, now, marker, item.at)
                if outcome == "fired":
                    escalated.append(rid)
                elif outcome == "failed":
                    failed.append(rid)
        with contextlib.suppress(AgentgovernError, OSError):  # queued deny events; the next pass retries
            self._store.flush_outbox()
        return TickResult(tuple(expired), tuple(warned), tuple(escalated), tuple(failed), degraded)

    def _warn(
        self, request_id: str, now: datetime, marker: str | None
    ) -> Literal["fired", "failed", "skipped"]:
        record = self._store.read(request_id)
        if record is None or record.state is not State.PENDING:
            return "skipped"
        if not self._store.mark_fired(request_id, "warn"):  # another pass or instance fired it
            return "skipped"
        payload: dict[str, object] = {"request_id": request_id}
        if marker is not None:
            payload["marker"] = marker
        try:
            self._store.append_event(Event(WARNED_TYPE, payload, record.ctx.model_dump(mode="json")))
            for channel in self._active_channels(record):
                self._bus.publish(
                    new_job(
                        self._guard.clock,
                        kind="warn",
                        request_id=request_id,
                        tier=record.tier,
                        channel=channel,
                        not_before=now,
                    )
                )
        except (AgentgovernError, OSError):
            return "failed"
        return "fired"

    def _fire_escalate(
        self, request_id: str, now: datetime, marker: str | None, at: datetime
    ) -> Literal["fired", "failed", "skipped"]:
        """Run the hook, then mark the timer fired (AP-5, AP-42).

        The mark comes after the hook, so a crash or a failure in between leaves the timer due and the next
        pass runs the hook again. That is safe: the move is a compare-and-set on ``from_tier``, so a hook
        that already moved the tier cannot move it twice. A move also rewrites the timer for the next tier as
        a new, unfired one, so the mark here is for the timer that was due (``at``) and finds nothing to mark
        after a move; it retires only a timer the hook left in place (a no-op, or a stale tier).
        """
        record = self._store.read(request_id)
        if record is None or record.state is not State.PENDING or self._escalate is None:
            return "skipped"
        try:
            self._escalate(record, now, marker)
        except (AgentgovernError, OSError):  # the timer stays due: the next pass tries again
            return "failed"
        self._store.mark_fired(request_id, "escalate", at=at)
        return "fired"

    def _active_channels(self, record: ApprovalRecord) -> list[str]:
        """The enabled channels of the request's class at its current tier (§10.3: every active channel)."""
        klass = self._routing.classes.get(record.class_)
        if klass is None:
            return []
        tier = next((t for t in klass.tiers if t.number == record.tier), None)
        if tier is None:
            return []
        return [c for c in tier.channels if self._routing.channels.get(c, False)]

    # -- the loop ---------------------------------------------------------------------------------

    def run(self, stop: threading.Event, *, max_sleep_s: float = 5.0, min_sleep_s: float = 0.05) -> None:
        """Recover, then tick until ``stop`` is set, waking at the earliest timer (§10.3).

        The wait is a ``threading.Event`` wait, not a clock read; time itself comes from the store's guard.
        """
        self.recover()
        while not stop.is_set():
            self.tick()
            wake = self.next_wake()
            wait = max_sleep_s
            if wake is not None:
                now, _ = self._time()
                wait = min(max_sleep_s, max(min_sleep_s, (wake - now).total_seconds()))
            stop.wait(wait)
