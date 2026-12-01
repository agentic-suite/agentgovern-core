"""The writer lock (design/ledger.md §5.2, RE-2).

One advisory ``flock`` on ``ledger/writer.lock`` for the life of the writer. The kernel drops it when the
process dies, so a ``kill -9`` never leaves a lock that blocks the next start. The file also holds the
owner (``pid``, ``started_at``, ``state``, ``host``) so a second writer can say who has the lock and the
next writer can tell a crash (``running``) from a clean stop (``stopped``). Winning the ``flock`` already
proves the previous owner is gone, so the recorded pid is only named in messages: pids are reused
(containers restart at pid 1) and never decide staleness.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import stat
from dataclasses import dataclass
from pathlib import Path

from agentgovern import canonical
from agentgovern.clock import Clock
from agentgovern.errors import AgentgovernError
from agentgovern.layout import FILE_MODE
from agentgovern.record.ledger.envelope import ts_text

RUNNING = "running"
STOPPED = "stopped"


@dataclass(frozen=True)
class LockOwner:
    """What the lock file said when it was read."""

    pid: int
    started_at: str
    state: str
    host: str


_MAX_OWNER_BYTES = 4096


def _read_owner(raw: bytes) -> LockOwner | None:
    """The owner recorded in ``raw``, or ``None`` when it is empty, torn or not an owner record."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    pid, state = data.get("pid"), data.get("state")
    if not isinstance(pid, int) or isinstance(pid, bool) or state not in (RUNNING, STOPPED):
        return None
    return LockOwner(pid, str(data.get("started_at", "")), state, str(data.get("host", "")))


class WriterLock:
    """Exclusive, non-blocking writer lock with an owner record.

    ``stale`` and ``previous`` are set by ``acquire``: stale means the previous owner recorded
    ``running`` and no longer holds the ``flock``, so it died without a clean stop.
    """

    def __init__(self, path: Path, clock: Clock) -> None:
        self.path = path
        self._clock = clock
        self._fd: int | None = None
        self._started_at = ""
        self._previous_raw = b""
        self.stale = False
        self.previous: LockOwner | None = None

    def acquire(self) -> None:
        """Take the lock or raise ``ledger_locked`` at once. No waiting, no retry.

        The lock file must be a regular 0600 file. Any failure closes the descriptor.
        """
        if self._fd is not None:
            return
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, FILE_MODE)
        except OSError as exc:
            raise self._unusable(f"cannot be opened ({exc.strerror})") from exc
        try:
            self._take(fd)
        except OSError as exc:
            self._fd = None
            os.close(fd)
            raise self._unusable(f"cannot be locked or written ({exc.strerror})") from exc
        except BaseException:
            self._fd = None
            os.close(fd)
            raise

    def _take(self, fd: int) -> None:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise self._unusable("is not a regular file")
        mode = stat.S_IMODE(info.st_mode)
        if mode != FILE_MODE:
            raise AgentgovernError(
                "store_mode_loose",
                what=f"The ledger lock file {self.path} has mode {mode:o}, not {FILE_MODE:o}.",
                now="The ledger did not start.",
                next_step=f"Run chmod {FILE_MODE:o} on it and try again.",
            )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _locked(_read_owner(os.pread(fd, _MAX_OWNER_BYTES, 0))) from None
        self._previous_raw = os.pread(fd, _MAX_OWNER_BYTES, 0)
        self.previous = _read_owner(self._previous_raw)
        self.stale = self.previous is not None and self.previous.state == RUNNING
        self._started_at = ts_text(self._clock.now())
        self._fd = fd
        self._write(RUNNING)

    def _unusable(self, why: str) -> AgentgovernError:
        return AgentgovernError(
            "store_unwritable",
            what=f"The ledger lock file {self.path} {why}.",
            now="The ledger did not start.",
            next_step="Remove the link or fix the permissions on the ledger directory.",
        )

    def release(self) -> None:
        """Mark a clean stop and drop the lock. Safe to call twice."""
        if self._fd is None:
            return
        try:
            self._write(STOPPED)
        finally:
            self._drop()

    def abandon(self) -> None:
        """Drop the lock and put back what the previous owner left: a start that failed after recovery
        is not a clean stop, so the next start must still see the stale lock (design §7.1)."""
        if self._fd is None:
            return
        try:
            os.ftruncate(self._fd, 0)
            os.pwrite(self._fd, self._previous_raw, 0)
            os.fsync(self._fd)
        finally:
            self._drop()

    def _drop(self) -> None:
        assert self._fd is not None  # noqa: S101 - callers hold the lock
        fd, self._fd = self._fd, None
        os.close(fd)  # closing the descriptor releases the flock

    def _write(self, state: str) -> None:
        assert self._fd is not None  # noqa: S101 - callers hold the lock
        body = canonical.canonical_bytes(
            {
                "pid": os.getpid(),
                "started_at": self._started_at,
                "state": state,
                "host": socket.gethostname(),
            }
        )
        os.ftruncate(self._fd, 0)
        os.pwrite(self._fd, body, 0)
        os.fsync(self._fd)


def _locked(owner: LockOwner | None) -> AgentgovernError:
    if owner is None:
        who = "an owner that is unknown (the lock file is unreadable)"
        stop = "Stop the other writer"
    else:
        who = (
            f"process {owner.pid} on {owner.host or 'unknown host'}, started {owner.started_at or 'unknown'}"
        )
        stop = f"Stop process {owner.pid} (for example `kill {owner.pid}`)"
    return AgentgovernError(
        "ledger_locked",
        what=f"Another writer holds the ledger lock: {who}.",
        now="Nothing was written.",
        next_step=f"{stop}, then try again.",
    )
