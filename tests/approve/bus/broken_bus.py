"""A deliberately broken spool driver: the bus conformance suite must fail it (AP-95, design §17.5).

Every defect is one the suite exists to catch:

* no single-owner lock, so a second owner starts;
* ``publish`` writes the final file in place with no fsync, so a reader can see a job that is not on disk;
* ``consume`` deletes a job as it hands it out, so an unacked job is never delivered again and a kill
  loses it;
* an unreadable job file is skipped without telling anyone.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from agentgovern.approve.bus import Bus, Job, JobFormatError, LossFn
from agentgovern.clock import Clock
from agentgovern.layout import ensure_dir, ensure_private_subdir
from agentgovern.testing.conformance.approvals import BusDriver


class BrokenSpoolBus:
    def __init__(self, store: Path, clock: Clock, on_loss: LossFn) -> None:
        self._jobs = ensure_private_subdir(ensure_dir(store, "spool") / "jobs")
        self._clock = clock
        self._on_loss = on_loss

    def publish(self, job: Job) -> None:
        with open(self._jobs / f"{job.job_id}.job", "wb") as handle:
            handle.write(job.to_bytes())

    def consume(self) -> Iterator[Job]:
        for name in sorted(os.listdir(self._jobs)):
            path = self._jobs / name
            try:
                job = Job.from_bytes(path.read_bytes())
            except (OSError, JobFormatError):
                continue
            if job.not_before <= self._clock.now():
                path.unlink()
                yield job

    def ack(self, job: Job) -> None:
        return None

    def close(self) -> None:
        return None


def _make(directory: Path, clock: Clock, on_loss: LossFn) -> Bus:
    return BrokenSpoolBus(directory, clock, on_loss)


def _lose(_bus: Bus, directory: Path) -> tuple[str, str]:
    (directory / "spool" / "jobs" / "01JLOST.deliver.req_lost.job").write_bytes(b"{torn")
    return "deliver", "req_lost"


#: It claims to be durable and exclusive; the suite checks that it is not.
BROKEN = BusDriver("broken-spool", _make, _lose, durable=True, exclusive=True)
