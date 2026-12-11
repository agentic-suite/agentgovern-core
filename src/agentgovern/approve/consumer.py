"""The bus consumer of the approval stage: delivery, warning and digest (design/approve.md §17, AP-95).

"The queue moves, the store decides." :func:`~agentgovern.approve.bus.consume_once` reads the request state
first and gives each job to :class:`Consumer`, which handles it by its kind:

* ``deliver`` goes to the channels of the request's current tier, with bounded retry and then failover
  (§17.4); each attempt writes ``approval.delivered`` or ``approval.delivery-failed``. The terminal is a pull
  channel (Q9 (a)): its delivery lists the request for ``agentgovern pending`` and pushes nothing, so no claim
  is issued here; the terminal opens its own.
* ``warn`` is one attempt per channel with no retry, recorded the same way with ``kind = warn``.
* ``digest`` is the one notice of a flood trip (§16.3), handled though its request is terminal.
* ``escalate`` and ``expire`` jobs have no producer in 0.1.0 (the scheduler acts on those timers itself), so
  one that arrives is acked and logged.

A job holds ids and a time only; the card is rendered here from the store, and no claim secret ever passes
through a job or an event. Delivery runs on the consumer, never on the intake path (§17.4).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from agentgovern.approve.bus import Bus, ConsumeResult, DeliveryKey, Job, consume_once
from agentgovern.approve.bus.delivery import Attempt, RetryPolicy, deliver_and_requeue
from agentgovern.approve.card import render
from agentgovern.approve.channels.base import Channel
from agentgovern.approve.channels.terminal import TerminalChannel
from agentgovern.approve.contract import ApprovalRecord
from agentgovern.approve.escalation import shows_exact_time_left
from agentgovern.approve.flood import DELIVERED_TYPE, deliver_digest
from agentgovern.approve.store import ApprovalStore, Event
from agentgovern.clock import Clock
from agentgovern.config import ApprovalRouting
from agentgovern.log import get_logger

__all__ = ["DELIVERY_FAILED_TYPE", "Consumer", "default_channels"]

DELIVERY_FAILED_TYPE: Final = "agentgovern.approval.delivery-failed.v1"
_log = get_logger("approve.consumer")


def default_channels() -> dict[str, Channel]:
    """The channels 0.1.0 ships: the terminal (``config.CHANNEL_NAMES``)."""
    return {"terminal": TerminalChannel()}


def _run(coroutine: Any) -> Any:  # noqa: ANN401 - the result of a channel's ``deliver``
    """Run a channel's coroutine to its end from a plain thread (the consumer's or the library worker's)."""
    return asyncio.run(coroutine)


class Consumer:
    """Drains the bus once per call. Idempotent: the store, not the job, says what is still to do."""

    def __init__(  # noqa: PLR0913 - the collaborators of §17, all injected
        self,
        store: ApprovalStore,
        bus: Bus,
        routing: ApprovalRouting,
        clock: Clock,
        *,
        on_loss: Callable[[str, str, str], None],
        channels: Mapping[str, Channel] | None = None,
        policy: RetryPolicy | None = None,
        window_s: int = 30,
    ) -> None:
        self._store = store
        self._bus = bus
        self._routing = routing
        self._clock = clock
        self._on_loss = on_loss
        self._channels = dict(channels) if channels is not None else default_channels()
        self._policy = policy if policy is not None else RetryPolicy()
        self._window_s = window_s
        self._lock = threading.Lock()  # one drain at a time, whatever thread asks
        self._delivered: set[DeliveryKey] = set()
        self._loaded: set[str] = set()

    # ------------------------------------------------------------------ draining

    def drain(self) -> list[ConsumeResult]:
        """Handle every due job once. A job that fails stays on the bus and comes back (at-least-once)."""
        with self._lock:
            return consume_once(
                self._bus,
                self._handle,
                state_of=self._state_of,
                already_delivered=self._already_delivered,
                on_loss=self._on_loss,
                tier_of=self._tier_of,
            )

    def _state_of(self, request_id: str) -> str | None:
        record = self._store.get(request_id)
        return None if record is None else record.state.value

    def _tier_of(self, request_id: str) -> int | None:
        record = self._store.read(request_id)
        return None if record is None else record.tier

    def _handle(self, job: Job) -> None:
        if job.kind == "deliver":
            self._deliver(job)
        elif job.kind == "warn":
            self._warn(job)
        elif job.kind == "digest":
            deliver_digest(self._store, job, window_s=self._window_s)
        else:  # escalate, expire: the scheduler acts on those timers itself
            _log.info("job has no handler", extra={"job_kind": job.kind, "request_id": job.request_id})

    # ------------------------------------------------------------------ delivery (§17.4)

    def _deliver(self, job: Job) -> None:
        record = self._need(job)
        step = deliver_and_requeue(
            self._bus,
            job,
            channels=self._tier_channels(record, job.tier),
            deliver=lambda current: self._attempt(record, current),
            on_attempt=lambda channel, attempt, ok, cause: self._note(
                record, job, channel, attempt, ok, cause, kind="deliver"
            ),
            clock=self._clock,
            policy=self._policy,
        )
        if step.status == "exhausted":
            _log.warning("delivery gave up", extra={"request_id": job.request_id, "cause": step.cause})

    def _warn(self, job: Job) -> None:
        """One attempt on the job's channel: a warning is not retried (the deadline is what matters)."""
        record = self._need(job)
        result = self._attempt(record, job)
        self._note(record, job, job.channel, job.attempt, result.ok, result.cause, kind="warn")

    def _need(self, job: Job) -> ApprovalRecord:
        record = self._store.read(job.request_id)
        if record is None:
            raise LookupError("the request is gone")  # leaves the job for the next pass, which counts it lost
        return record

    def _tier_channels(self, record: ApprovalRecord, tier: int) -> Sequence[str]:
        """The enabled channels of the request's class at ``tier``, in the ladder's order (§17.4)."""
        klass = self._routing.classes.get(record.class_)
        step = None if klass is None else next((t for t in klass.tiers if t.number == tier), None)
        if step is None:
            return ()
        return [name for name in step.channels if self._routing.channels.get(name, False)]

    def _attempt(self, record: ApprovalRecord, job: Job) -> Attempt:
        channel = self._channels.get(job.channel)
        if channel is None:
            return Attempt(False, "channel_not_configured")
        klass = self._routing.classes.get(record.class_)
        last = klass is not None and shows_exact_time_left(record, klass.tiers)  # AP-42
        card = render(record, now=self._store.now(), can_answer=False, exact_time_left=last)
        delivery = _run(channel.deliver(card, None))  # pull channels: no claim; the terminal opens its own
        return Attempt(bool(delivery.ok), None if delivery.ok else "channel_failed")

    def _note(  # noqa: PLR0913, PLR0917 - the fields of one delivery event
        self,
        record: ApprovalRecord,
        job: Job,
        channel: str,
        attempt: int,
        ok: bool,
        cause: str | None,
        *,
        kind: str,
    ) -> None:
        """The event of one attempt, then the key is remembered so a redelivered job is not sent twice."""
        payload: dict[str, Any] = {
            "request_id": record.request_id,
            "kind": kind,
            "channel": channel,
            "tier": job.tier,
            "attempt": attempt,
        }
        known = self._channels.get(channel)
        if ok and known is not None:
            payload["wake_up"] = known.can_answer is not True  # a channel that cannot answer only wakes up
        if not ok:
            payload["cause"] = cause or "delivery_failed"
        kind_type = DELIVERED_TYPE if ok else DELIVERY_FAILED_TYPE
        self._store.append_event(Event(kind_type, payload, record.ctx.model_dump(mode="json")))
        if ok and kind == "deliver":
            self._delivered.add((record.request_id, "deliver", job.tier, channel, attempt))

    # ------------------------------------------------------------------ idempotency (§17.3)

    def _already_delivered(self, key: DeliveryKey) -> bool:
        """True when ``approval.delivered`` is on record for ``key``: in this process, or in the ledger (read
        once per session, so a restart does not deliver again)."""
        if key in self._delivered:
            return True
        if key[1] != "deliver":
            return False
        record = self._store.read(key[0])
        if record is None or record.ctx.session_id in self._loaded:
            return False
        self._loaded.add(record.ctx.session_id)
        for event in self._store.export_session(record.ctx.session_id):
            body = event.payload
            tier, attempt = body.get("tier"), body.get("attempt")
            if event.type != DELIVERED_TYPE or body.get("kind") != "deliver":
                continue
            if type(tier) is int and type(attempt) is int:
                found = (str(body.get("request_id")), "deliver", tier, str(body.get("channel")), attempt)
                self._delivered.add(found)
        return key in self._delivered
