"""The approval stage, opened one way (design/approve.md §5.8, §10.3, §17, I10).

The daemon and the library (the SDK with no daemon holding the ledger lock) both need the same parts around
one approval store: the store itself, crash recovery of its transactions, the job bus, the one intake, the
answer pipeline, the scheduler with the escalation hook, the bus consumer and the ``ask`` socket service.
:func:`open_stage` is the one place that builds them, so the two modes cannot drift apart.

The stage runs in one of two ways. The daemon calls :meth:`ApprovalStage.start`: a scheduler thread and a
consumer thread run until :meth:`ApprovalStage.stop`. The library has no thread of its own to spare (its one
worker owns the ledger), so it calls :meth:`ApprovalStage.pump` after each frame: one scheduler pass and one
drain of the bus, on that worker.

Every write the stage makes goes through the store, which holds ``commit_lock`` for the ledger. Whoever else
appends to that ledger while the stage's threads run (the daemon's pipeline worker) must hold the same lock:
:attr:`ApprovalStage.lock`.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from agentgovern.approve import lifecycle
from agentgovern.approve.answer import AnswerPipeline, Arrival, ConfigRoster
from agentgovern.approve.bus import JOB_KINDS, Bus, new_job
from agentgovern.approve.bus.delivery import RetryPolicy
from agentgovern.approve.bus.inproc import InProcBus
from agentgovern.approve.bus.spool import SpoolBus
from agentgovern.approve.channels.base import Authenticated, Channel
from agentgovern.approve.claims import ClaimChecker
from agentgovern.approve.consumer import Consumer
from agentgovern.approve.contract import Resolution, current_resolution
from agentgovern.approve.escalation import EscalationStore, ladders, make_escalate_hook
from agentgovern.approve.flood import FloodControl, republish_digests
from agentgovern.approve.intake import ApprovalIntake
from agentgovern.approve.scheduler import Scheduler
from agentgovern.approve.store import ApprovalStore, Event, load_store
from agentgovern.approve.store.sqlite import SQLITE
from agentgovern.clock import Clock, TimeGuard
from agentgovern.errors import AgentgovernError
from agentgovern.intake.ask import AskService
from agentgovern.log import get_logger

if TYPE_CHECKING:
    from agentgovern.approve.scheduler import EscalateHook
    from agentgovern.config import ApprovalRouting, Config
    from agentgovern.record.ledger.writer import Ledger

__all__ = ["JOB_LOST_TYPE", "AnswerEntry", "ApprovalStage", "JobLosses", "open_stage"]

JOB_LOST_TYPE: Final = "agentgovern.approval.job-lost.v2"
#: The bus's loss causes and the ``job-lost.v2`` cause each is written as (§17.3, §6.1 of approve-ops). A
#: cause not named here is logged only. Every loss writes v2; nothing writes v1 (Q9).
_LOSS_CAUSES: Final = {
    "queue_overflow": "overflow",
    "unreadable_job_file": "unreadable",
    "publish_failed": "publish_failed",
    "request_unknown": "request_unknown",
}
#: The ``detail`` of each cause: a fixed phrase, never text from a job or an exception.
_LOSS_DETAILS: Final = {
    "overflow": "the bus queue was full",
    "unreadable": "the job file could not be read",
    "publish_failed": "the bus could not publish the job",
    "request_unknown": "the store holds no request for the job",
}
#: What the spool names a job file it could not read (its kind and request id are then not known).
_UNREAD: Final = "unknown"
_CONSUMER_INTERVAL: Final = 0.25
_log = get_logger("approve.stage")


class AnswerEntry:
    """The answer pipeline as the ``ask`` service calls it: ``(answer, claim, principal) -> resolution``.

    The service has already done the channel's step 1 and holds the :class:`Authenticated` principal; this
    turns it into the :class:`~agentgovern.approve.answer.Arrival` the pipeline takes and runs the six steps.
    A refused answer raises the pipeline's own error (the service turns it into the reply); an accepted one
    returns what the request reads as now.
    """

    def __init__(self, pipeline: AnswerPipeline, store: ApprovalStore) -> None:
        self._pipeline = pipeline
        self._store = store

    def __call__(self, answer: Mapping[str, Any], claim: str, principal: Authenticated, /) -> Resolution:
        del claim  # it is the answer's own ``claim`` field, which the pipeline reads
        arrival = Arrival(
            channel=principal.channel,
            principal=principal.principal,
            peer_uid_ok=True,  # the service refused any other peer before it got here
            tty=principal.tty is not None,  # the terminal names the TTY it attested; no other channel has one
            signature_ok=True,  # a channel that is not the terminal verified its HMAC and window in step 1
        )
        result = self._pipeline.answer(dict(answer), arrival)
        error = result.to_error()
        if error is not None:
            raise error
        return current_resolution(self._store.get(result.request_id or ""), read="status")


@dataclass
class ApprovalStage:
    """The parts of one opened stage. Close it with :meth:`close` after :meth:`stop`."""

    store: ApprovalStore
    intake: ApprovalIntake
    answers: AnswerPipeline
    bus: Bus
    scheduler: Scheduler
    consumer: Consumer
    #: What anyone else who appends to the stage's ledger must hold while the stage's threads run.
    lock: Any
    _threads: list[threading.Thread]
    _halt: threading.Event
    _recovered: bool = False
    #: The bus's loss writer; its kept losses are written again after each pass (AP-95).
    losses: JobLosses | None = None

    # ------------------------------------------------------------------ the ask socket phase

    def ask_service(self, **options: Any) -> AskService:  # noqa: ANN401 - AskService's own keywords
        """The ``ask`` phase of the daemon socket over this stage: answers go to the answer pipeline and a
        producer's ``create`` goes to the intake (§14.4)."""
        return AskService(
            self.store,
            accept=AnswerEntry(self.answers, self.store),
            raise_request=self.intake.submit,
            **options,
        )

    # ------------------------------------------------------------------ running

    def pump(self) -> None:
        """One scheduler pass and one drain of the bus, on the caller's thread (the library's worker).

        The first pass is the recovery pass (AP-5): a timer already past fires once, marked recovered. A
        failure is logged and never reaches the caller: the stage retries on the next call, and a recovery
        pass that failed is the next call's pass again, so no timer already past fires without the marker.
        """
        try:
            if not self._recovered:
                self.scheduler.recover()
                self._recovered = True  # only once it has returned: a failed pass is tried again (AP-5)
            else:
                self.scheduler.tick()
            self.consumer.drain()
        except Exception as exc:
            _log.warning("approval stage pass failed", extra={"cause": type(exc).__name__})
        self._flush_losses()

    def start(self, stop: threading.Event | None = None) -> None:
        """Run the scheduler and the consumer on their own threads until :meth:`stop` (the daemon)."""
        if self._threads:
            return
        halt = stop if stop is not None else self._halt
        self._halt = halt
        for name, target in (("scheduler", self._schedule), ("consumer", self._consume)):
            thread = threading.Thread(
                target=target, args=(halt,), name=f"agentgovern-approve-{name}", daemon=True
            )
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        """Stop the threads and wait for them. Safe to call twice, and when :meth:`start` never ran."""
        self._halt.set()
        for thread in self._threads:
            thread.join(timeout=10)
        self._threads.clear()

    def close(self) -> None:
        """Stop, then close the bus and the store. The ledger is the caller's."""
        self.stop()
        with contextlib.suppress(Exception):
            self.bus.close()
        self.store.close()

    def _schedule(self, halt: threading.Event) -> None:
        recovered = False
        while not halt.is_set():
            wait = 5.0
            try:
                # AP-5: retried until it succeeds, so a past timer fires once, marked recovered.
                if not recovered:
                    self.scheduler.recover()
                    recovered = True
                self.scheduler.tick()
                wake = self.scheduler.next_wake()
                if wake is not None:
                    wait = min(wait, max(0.05, (wake - self.store.now()).total_seconds()))
            except Exception as exc:  # the next pass retries; a thread that died would stop every deadline
                _log.warning("scheduler pass failed", extra={"cause": type(exc).__name__})
            halt.wait(wait)

    def _consume(self, halt: threading.Event) -> None:
        while not halt.is_set():
            try:
                self.consumer.drain()
            except Exception as exc:
                _log.warning("bus consumer pass failed", extra={"cause": type(exc).__name__})
            self._flush_losses()
            halt.wait(_CONSUMER_INTERVAL)

    def _flush_losses(self) -> None:
        if self.losses is not None:
            self.losses.flush()


class JobLosses:
    """The bus's ``on_loss``: every lost job is one ``job-lost.v2`` event (§17.3, AP-95).

    A job for a request the store does not hold is written once per ``(request_id, kind)`` for the life of
    this object, so a redelivery does not write another. A loss the ledger cannot take is kept in memory and
    written by the next :meth:`flush` or the next loss that succeeds; it is never dropped silently. If the
    process ends first, the start-up rebuild (§17.3) and the recording-gap event cover it.
    """

    def __init__(self, holder: list[ApprovalStore]) -> None:
        self._holder = holder
        self._lock = threading.Lock()  # guards the two collections only: never held across a ledger append
        self._unknown: set[tuple[str, str]] = set()
        self._pending: list[dict[str, Any]] = []

    @property
    def pending(self) -> int:
        """How many losses are kept for the next successful append."""
        with self._lock:
            return len(self._pending)

    def __call__(self, kind: str, request_id: str, cause: str) -> None:
        mapped = _LOSS_CAUSES.get(cause)
        _log.warning("job lost", extra={"job_kind": kind, "request_id": request_id, "cause": cause})
        if mapped is None or not self._holder:
            return
        payload: dict[str, Any] = {
            "kind": kind if kind in JOB_KINDS else None,
            "request_id": None if request_id in ("", _UNREAD) else request_id,
            "cause": mapped,
            "detail": _LOSS_DETAILS[mapped],
        }
        with self._lock:
            if mapped == "request_unknown":
                key = (request_id, kind)
                if key in self._unknown:
                    return
                self._unknown.add(key)
            self._pending.append(payload)
        self.flush()

    def flush(self) -> None:
        """Write the kept losses in order; stop at the first the ledger cannot take, and keep it."""
        while self._holder:
            with self._lock:
                if not self._pending:
                    return
                payload = self._pending.pop(0)
            try:
                self._holder[0].append_event(Event(JOB_LOST_TYPE, payload, None))
            except Exception as exc:  # the ledger is down: kept, and the log names the cause
                with self._lock:
                    self._pending.insert(0, payload)
                _log.warning("job-lost event kept", extra={"cause": type(exc).__name__})
                return


def _losses(holder: list[ApprovalStore]) -> JobLosses:
    """The bus's ``on_loss`` over the open store in ``holder``."""
    return JobLosses(holder)


def _retry(config: Config) -> RetryPolicy:
    """Q16 (a): the ``[bus]`` numbers. A backoff list shorter than the attempts repeats its last wait."""
    waits = [float(wait) for wait in config.bus.backoff_s]
    waits += [waits[-1]] * max(0, config.bus.attempts - len(waits))
    return RetryPolicy(config.bus.attempts, tuple(waits))


def _rebuild_jobs(
    store: ApprovalStore, bus: Bus, routing: ApprovalRouting, clock: Clock, now: datetime
) -> None:
    """§17.3: the queue is rebuilt from the store at start. A pending request gets one ``deliver`` job on the
    first enabled channel of its tier; the consumer's key check keeps a delivery already made from repeating,
    and an unfired timer is the scheduler's own to find."""
    for record in store.list_pending():
        klass = routing.classes.get(record.class_)
        tier = None if klass is None else next((t for t in klass.tiers if t.number == record.tier), None)
        names = [] if tier is None else [c for c in tier.channels if routing.channels.get(c, False)]
        if names:
            bus.publish(
                new_job(
                    clock,
                    kind="deliver",
                    request_id=record.request_id,
                    tier=record.tier,
                    channel=names[0],
                    not_before=now,
                )
            )


def open_stage(  # noqa: PLR0913 - what a daemon and the library each hand in, once
    store_dir: Path,
    config: Config,
    *,
    ledger: Ledger,
    guard: TimeGuard,
    routing: Callable[[], ApprovalRouting],
    channels: Mapping[str, Channel] | None = None,
) -> ApprovalStage:
    """Open the approval stage over ``store_dir`` (§5.8): the one construction of daemon and library.

    In order: the SQLite store under the store directory; crash recovery of its transactions (a prepared
    answer whose ``approval.decided`` is in the ledger is finished, any other is aborted, §8.4), which the
    caller runs before it opens the ledger's intake; the bus the config names; the intake with its flood
    control; the answer pipeline over the roster the trusted config layers give; the scheduler with the
    escalation hook; the consumer. The jobs the store says are owed are queued again (§17.3), the unclaimed
    flood digests too.

    Raises :class:`~agentgovern.errors.AgentgovernError` when the store cannot be opened or the routing does
    not load: the caller decides whether that is fatal (§19).
    """
    store = load_store(SQLITE, store_dir, ledger=ledger, guard=guard)
    try:
        trusted = routing()
        lifecycle.recover(store)
        clock = guard.clock
        holder: list[ApprovalStore] = [store]
        lost = _losses(holder)
        bus: Bus = (
            SpoolBus(store_dir, clock, lost) if config.bus.driver == "spool" else InProcBus(clock, lost)
        )
        try:
            intake = ApprovalIntake(
                store, trusted, bus=bus, clock=clock, flood=FloodControl(config.approval.flood)
            )
            answers = AnswerPipeline(store, ConfigRoster(routing), claims=ClaimChecker(store))
            escalate = _escalation(store, bus, clock, trusted)
            scheduler = Scheduler(store, bus, trusted, guard, escalate=escalate)
            consumer = Consumer(
                store,
                bus,
                trusted,
                clock,
                on_loss=lost,
                channels=channels,
                policy=_retry(config),
                window_s=config.approval.flood.window_s,
            )
            _rebuild_jobs(store, bus, trusted, clock, store.now())
            republish_digests(store, bus, clock)
        except BaseException:
            bus.close()
            raise
    except BaseException:
        store.close()
        raise
    return ApprovalStage(
        store,
        intake,
        answers,
        bus,
        scheduler,
        consumer,
        store.commit_lock,
        [],
        threading.Event(),
        losses=lost,
    )


def _escalation(
    store: ApprovalStore, bus: Bus, clock: Clock, trusted: ApprovalRouting
) -> EscalateHook | None:
    """The escalation hook, or ``None`` for a store that cannot move a tier when no class has a ladder.

    A class with a ladder over a store with no ``advance_tier`` would never reach its later tiers: nobody
    after tier 1 would be asked, and nothing would say so (K21). That is refused here, so the stage does not
    open and asks are ``approval_store_unavailable`` (§19), rather than run with the ladder dropped.
    """
    if isinstance(store, EscalationStore):
        return make_escalate_hook(store, bus, clock, trusted)
    climbing = [klass.name for klass in ladders(trusted)]
    if climbing:
        raise AgentgovernError(
            "approval_store_unavailable",
            what=(
                "The approval store cannot move a request to its next tier, and the class "
                f"`{', '.join(climbing)}` configures an escalation ladder"
            ),
            now="The approval stage was not opened, so no approval can be asked",
            next_step="Use a store with escalation, or remove the ladder from the class in the user config",
        )
    return None


def unavailable(cause: BaseException) -> str:
    """The text the logs carry for a stage that could not open (never the exception's own message)."""
    return type(cause).__name__ if not isinstance(cause, AgentgovernError) else cause.reason
