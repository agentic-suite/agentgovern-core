"""The in-process bus driver: a bounded queue in the daemon or library process (6.23, design §17.2).

The default driver. Jobs lost at process exit are recovered from the store (§17.3), so nothing here is
durable. A full queue drops the new job and reports it through ``on_loss``; ``publish`` never blocks
and never raises (AP-44: intake never blocks on delivery).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator

from agentgovern.approve.bus import Job, LossFn
from agentgovern.clock import Clock

__all__ = ["DEFAULT_CAPACITY", "InProcBus"]

DEFAULT_CAPACITY = 1024


class InProcBus:
    """Publish order is consume order. A job stays queued until it is acked."""

    def __init__(self, clock: Clock, on_loss: LossFn, *, capacity: int = DEFAULT_CAPACITY) -> None:
        if capacity < 1:
            raise ValueError("capacity must be 1 or more")
        self._clock = clock
        self._on_loss = on_loss
        self._capacity = capacity
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def publish(self, job: Job) -> None:
        with self._lock:
            if job.job_id in self._jobs:
                return
            if len(self._jobs) >= self._capacity:
                full = True
            else:
                full = False
                self._jobs[job.job_id] = job
        if full:
            self._on_loss(job.kind, job.request_id, "queue_overflow")

    def consume(self) -> Iterator[Job]:
        with self._lock:
            snapshot = list(self._jobs.values())
        for job in snapshot:
            with self._lock:
                queued = job.job_id in self._jobs
            if queued and job.not_before <= self._clock.now():
                yield job

    def ack(self, job: Job) -> None:
        with self._lock:
            self._jobs.pop(job.job_id, None)

    def close(self) -> None:
        return None
