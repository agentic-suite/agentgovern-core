"""The filesystem spool bus driver (6.23, AP-95, design/approve.md §17.2, PRD 14 §10a).

Layout, under ``<store>/spool/`` (directories 0700, files 0600; the hook spool, ``spool/hook/``, shares
nothing with it)::

    jobs/   one file per job: <job_id>.<kind>.<request_id>.job, published whole
    done/   acked jobs; a job file that could not be read ends here as <name>.lost
    locks/  jobs.lock: the single-owner lock

A job is written to a hidden temp file, fsynced, and hard-linked to its name (``layout.create_file_atomic``),
so a reader sees the whole job or none, and never one that is not on disk. The owner holds an exclusive
``flock`` for its life; a second owner refuses to start. The kernel drops the lock when the owner dies, so
a killed owner never blocks the next one. One machine only: ``flock`` means nothing on a network share.

The file name carries the kind and request id, so a file whose content cannot be read can still be
reported as a loss (AP-95: every loss is an event).
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import stat
from collections.abc import Iterator
from pathlib import Path

from agentgovern import layout
from agentgovern.approve.bus import Job, JobFormatError, LossFn
from agentgovern.clock import Clock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import (
    FILE_MODE,
    create_file_atomic,
    ensure_dir,
    ensure_private_subdir,
    fsync_dir,
)

__all__ = ["MAX_JOB_BYTES", "BusOwnedError", "SpoolBus"]

#: A job file is a few hundred bytes; anything larger is not a job.
MAX_JOB_BYTES = 4096
_SUFFIX = ".job"
_LOCK_NAME = "jobs.lock"
_LOST = ".lost"
_UMASK = 0o077


class BusOwnedError(AgentgovernError):
    """Another process owns the spool, or its lock cannot be trusted (``bus_locked``). Nothing started."""

    def __init__(self, what: str, next_step: str) -> None:
        super().__init__("bus_locked", what=what, now="The job spool was not started", next_step=next_step)


def _parts(name: str) -> tuple[str, str, str] | None:
    """``(job_id, kind, request_id)`` from a spool file name, or ``None``."""
    pieces = name.split(".")
    if len(pieces) != 4 or pieces[3] != _SUFFIX[1:] or not all(pieces[:3]):
        return None
    return pieces[0], pieces[1], pieces[2]


class SpoolBus:
    """One owner per spool. ``publish`` and ``ack`` are durable before they return."""

    def __init__(self, store: Path, clock: Clock, on_loss: LossFn) -> None:
        spool = ensure_dir(store, "spool")
        self._jobs = ensure_private_subdir(spool / "jobs")
        self._done = ensure_private_subdir(spool / "done")
        self._locks = ensure_private_subdir(spool / "locks")
        self._clock = clock
        self._on_loss = on_loss
        self._fd: int | None = self._take_lock(self._locks / _LOCK_NAME)
        try:
            self._sweep_temp_files()
        except BaseException:
            self.close()
            raise

    # -- ownership ------------------------------------------------------------------------------

    @staticmethod
    def _take_lock(path: Path) -> int:
        old = layout.hold_umask(_UMASK)
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, FILE_MODE)
        except OSError as exc:
            raise BusOwnedError(
                f"The job spool lock {path} cannot be opened ({exc.strerror})",
                "Check the permissions of the store directory, then start again",
            ) from exc
        finally:
            layout.release_umask(old)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise BusOwnedError(
                    f"The job spool lock {path} is not a regular file", "Move it aside, then start again"
                )
            mode = stat.S_IMODE(info.st_mode)
            if mode != FILE_MODE:
                raise BusOwnedError(
                    f"The job spool lock {path} has mode {mode:o}, not {FILE_MODE:o}",
                    f"Run chmod {FILE_MODE:o} on it, then start again",
                )
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                owner = os.pread(fd, 32, 0).decode("ascii", "replace").strip()
                raise BusOwnedError(
                    f"Another process owns the job spool (pid {owner or 'unknown'})",
                    "Stop that process, then start again",
                ) from None
            os.ftruncate(fd, 0)
            os.pwrite(fd, str(os.getpid()).encode("ascii"), 0)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def close(self) -> None:
        """Release the lock. Safe to call twice."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        os.close(fd)  # closing the descriptor releases the flock

    def __enter__(self) -> SpoolBus:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _require_open(self) -> None:
        if self._fd is None:
            raise RuntimeError("the job spool is closed")

    def _sweep_temp_files(self) -> None:
        """Remove temp files a killed publish left behind. Safe: this process owns the spool."""
        with os.scandir(self._jobs) as entries:
            stale = [e.name for e in entries if e.name.startswith(".")]
        for name in stale:
            with contextlib.suppress(OSError):
                (self._jobs / name).unlink()

    # -- the bus --------------------------------------------------------------------------------

    @staticmethod
    def _name(job: Job) -> str:
        return f"{job.job_id}.{job.kind}.{job.request_id}{_SUFFIX}"

    def publish(self, job: Job) -> None:
        self._require_open()
        try:
            create_file_atomic(self._jobs / self._name(job), job.to_bytes())
        except FileExistsError:
            return  # the same job is already queued
        except Exception:  # a full disk or a loose mode is a loss, never an intake failure
            self._on_loss(job.kind, job.request_id, "publish_failed")

    def consume(self) -> Iterator[Job]:
        self._require_open()
        with os.scandir(self._jobs) as entries:
            names = sorted(e.name for e in entries if not e.name.startswith(".") and e.name.endswith(_SUFFIX))
        for name in names:
            job = self._read(name)
            if job is not None and job.not_before <= self._clock.now():
                yield job

    def ack(self, job: Job) -> None:
        self._require_open()
        name = self._name(job)
        try:
            os.rename(self._jobs / name, self._done / name)
        except FileNotFoundError:
            return
        fsync_dir(self._done)
        fsync_dir(self._jobs)

    # -- reading --------------------------------------------------------------------------------

    def _read(self, name: str) -> Job | None:
        """The job in ``name``, ``None`` if it is gone or was lost (reported once, then set aside)."""
        parts = _parts(name)
        try:
            data = self._read_bytes(self._jobs / name)
            job = Job.from_bytes(data)
            if parts is None or (job.job_id, job.kind, job.request_id) != parts:
                raise JobFormatError("file name and content disagree")
        except FileNotFoundError:
            return None  # acked by another reader between the listing and the read
        except (OSError, JobFormatError):
            self._lose(name, parts)
            return None
        return job

    @staticmethod
    def _read_bytes(path: Path) -> bytes:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.EINVAL, "not a regular file")
            data = os.read(fd, MAX_JOB_BYTES + 1)
        finally:
            os.close(fd)
        if len(data) > MAX_JOB_BYTES:
            raise JobFormatError("job file is too large")
        return data

    def _lose(self, name: str, parts: tuple[str, str, str] | None) -> None:
        """Set an unreadable file aside so the loss is reported once, then report it."""
        kind, request_id = (parts[1], parts[2]) if parts is not None else ("unknown", "unknown")
        with contextlib.suppress(OSError):
            os.rename(self._jobs / name, self._done / f"{name}{_LOST}")
            fsync_dir(self._done)
            fsync_dir(self._jobs)
        self._on_loss(kind, request_id, "unreadable_job_file")
