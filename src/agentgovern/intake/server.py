"""Daemon side of the hook socket: bounded queue, one worker, spool drain (2.3, IN-8, X-6, design §7.5, §8).

Connection threads only validate, enqueue and wait. One worker thread owns the ledger and runs the
:class:`~agentgovern.intake.pipeline.Pipeline`, so records are appended in order, one at a time.

Backpressure: the queue is bounded (default 1024). When it is full a ``pre`` frame gets an immediate
deny (``engine_unavailable``) in guard mode, and every other frame gets ``ok: false`` with the same
reason and the message ``busy``; the hook then spools the frame and the drain replays it. Nothing is
dropped by the daemon: a frame is either recorded, answered with a refusal the hook acts on, or still
in the spool.

The worker drains the hook spool at start and every ``drain_interval`` seconds (default 5 s), and ends
runs with no activity as ``abandoned`` on the same tick.
"""

from __future__ import annotations

import contextlib
import json
import queue
import threading
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentgovern.clock import Clock, SystemClock
from agentgovern.errors import AgentgovernError
from agentgovern.intake.pipeline import Pipeline, Reply
from agentgovern.intake.spool import DEFAULT_MAX_BYTES, DrainResult, Dropped, SpooledFrame, drain, spool_frame
from agentgovern.service.socket import PROTOCOL_VERSION, PhaseHandler, encode_body, error_reply

__all__ = ["DEFAULT_QUEUE_SIZE", "IntakeService"]

DEFAULT_QUEUE_SIZE = 1024
DEFAULT_DRAIN_INTERVAL = 5.0
#: Longest a connection thread waits for the worker before it answers ``engine_unavailable``.
DEFAULT_WAIT = 10.0
_POLL = 0.1
_NS = 1_000_000_000
_BUSY = "busy"
_UNAVAILABLE = "engine_unavailable"
_PHASES = ("pre", "post", "event")


@dataclass
class _Job:
    phase: str
    payload: object
    done: threading.Event = field(default_factory=threading.Event)
    reply: Reply | None = None
    #: Monotonic ns when the connection thread queued it: how long the hook has been waiting.
    queued_at: int = 0


def _wire(req_id: object, reply: Reply) -> dict[str, Any]:
    if reply.ok:
        return {"v": PROTOCOL_VERSION, "id": req_id, "ok": True, "payload": reply.payload}
    return error_reply(req_id, reply.reason or _UNAVAILABLE, reply.message or "The frame was refused.")


class IntakeService:
    """The queue, the worker loop and the spool drain around one pipeline."""

    def __init__(  # noqa: PLR0913 - one keyword per tunable, all with defaults
        self,
        pipeline: Pipeline,
        store: Path,
        *,
        queue_size: int = DEFAULT_QUEUE_SIZE,
        drain_interval: float = DEFAULT_DRAIN_INTERVAL,
        wait: float = DEFAULT_WAIT,
        abandoned_after_seconds: int | None = None,
        clock: Clock | None = None,
        spool_max_bytes: int = DEFAULT_MAX_BYTES,
        hook_deadline_ms: int = 100,
        ask: PhaseHandler | None = None,
        lock: AbstractContextManager[Any] | None = None,
    ) -> None:
        #: What the worker holds while it appends to the ledger. The approval stage's threads write to the
        #: same ledger, under the store's commit lock, so the worker takes that lock too (design/approve.md
        #: §8.4); ``None`` when nothing else writes.
        self._lock: AbstractContextManager[Any] = lock if lock is not None else contextlib.nullcontext()
        #: The ``ask`` phase (design/approve.md §14.4), e.g. :meth:`agentgovern.intake.ask.AskService.handle`.
        self._ask = ask
        self._pipeline = pipeline
        self._store = store
        self._queue: queue.Queue[_Job] = queue.Queue(maxsize=queue_size)
        self._interval = int(drain_interval * _NS)
        self._wait = wait
        self._abandoned = abandoned_after_seconds
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._spool_max = spool_max_bytes
        self._deadline_ns = hook_deadline_ms * 1_000_000
        self.busy = 0  # frames refused because the queue was full
        self.spool_failed = 0  # busy denies whose frame could not be spooled (no record of them)
        self.handled = 0

    # ------------------------------------------------------------------ connection side

    def phases(self) -> dict[str, PhaseHandler]:
        """The socket phases this service answers, for ``service.socket.handle_request``."""
        served: dict[str, PhaseHandler] = dict.fromkeys(_PHASES, self.submit)
        if self._ask is not None:
            served["ask"] = self._ask  # on the connection thread, not the worker: it needs the peer (§14.4)
        return served

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        """Enqueue one validated request and wait for the worker's reply."""
        phase, req_id, payload = str(request["phase"]), request.get("id"), request.get("payload")
        job = _Job(phase, payload, queued_at=self._clock.monotonic_ns())
        try:
            self._queue.put_nowait(job)
        except queue.Full:
            self.busy += 1
            reply = self._pipeline.deny_reply(phase, payload, _UNAVAILABLE, _BUSY)
            if reply.ok:  # a deny the hook will print: leave the frame so the drain records it (§7.5)
                self._spool_deny(request, reply)
            return _wire(req_id, reply)
        if not job.done.wait(self._wait) or job.reply is None:
            return error_reply(req_id, _UNAVAILABLE, "The daemon did not answer in time.")
        return _wire(req_id, job.reply)

    def _spool_deny(self, request: dict[str, Any], reply: Reply) -> None:
        body = request.get("payload")
        if not isinstance(body, dict) or type(body.get("observed_at")) is not int:
            return
        answer = {
            "stdout": reply.payload.get("answer", ""),
            "exit": reply.payload.get("exit"),
            "deny_reason": _UNAVAILABLE,
        }
        spooled = {**request, "payload": {**body, "spooled": True, "hook_answer": answer}}
        try:
            spool_frame(
                self._store,
                observed_at_ms=body["observed_at"],
                body=encode_body(spooled),
                max_bytes=self._spool_max,
            )
        except AgentgovernError:
            self.spool_failed += 1

    # ------------------------------------------------------------------ worker side

    def run(self, stop: threading.Event) -> None:
        """Serve the queue until ``stop`` is set and the queue is empty. Call from the writer's thread."""
        with self._lock:
            self._safe_drain()
        last = self._clock.monotonic_ns()
        while True:
            try:
                job: _Job | None = self._queue.get(timeout=_POLL)
            except queue.Empty:
                job = None
                if stop.is_set():
                    break
            if job is not None:
                with self._lock:
                    job.reply = self._pipeline.handle(job.phase, self._stale(job))
                self.handled += 1
                job.done.set()
            now = self._clock.monotonic_ns()
            if now - last >= self._interval:
                last = now
                self.tick()

    def _stale(self, job: _Job) -> object:
        """The payload to take. A guard ``pre`` frame that waited past the hook's deadline was already denied
        by the hook (static deny), so it is recorded as that deny; deciding now could record an allow for a
        call that never ran."""
        body = job.payload
        waited = self._clock.monotonic_ns() - job.queued_at
        if (
            job.phase != "pre"
            or waited <= self._deadline_ns
            or not isinstance(body, dict)
            or body.get("mode") != "guard"
        ):
            return body
        answer = {"stdout": "", "exit": 0, "deny_reason": _UNAVAILABLE}
        return {**body, "spooled": True, "hook_answer": answer}

    def tick(self) -> None:
        """The periodic work: drain the spool, end abandoned runs. Never raises."""
        with self._lock:
            self._safe_drain()
            if self._abandoned is not None:
                try:
                    self._pipeline.sweep(self._abandoned)
                except Exception:  # the sweep retries on the next tick; the intake must go on
                    return

    def _safe_drain(self) -> None:
        try:
            self.drain_spool()
        except Exception:  # an unreadable spool must not stop the worker; the next tick retries
            return

    def drain_spool(self) -> DrainResult:
        """Replay spooled frames in order; stops at the first frame the ledger could not take."""
        return drain(self._store, self._replay, on_gap=self._gap)

    def _replay(self, frame: SpooledFrame) -> None:
        try:
            body = json.loads(frame.body)
        except ValueError:
            body = None
        phase = body.get("phase") if isinstance(body, dict) else None
        payload = body.get("payload") if isinstance(body, dict) else None
        reply = self._pipeline.handle(phase if isinstance(phase, str) else "", payload, recovered=True)
        if not reply.recorded:
            raise OSError("the ledger could not take the replayed frame")  # keeps the frame and the order

    def _gap(self, dropped: Dropped) -> None:
        self._pipeline.spool_gap(dropped.count, dropped.first_observed_at, dropped.last_observed_at)
